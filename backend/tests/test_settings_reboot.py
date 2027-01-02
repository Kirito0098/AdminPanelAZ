"""Deferred reboot execution must outlive the request session that scheduled it.

Regression for core-04-F1: the timer callback used the ORM ``admin`` from
``require_admin``. By the time it ran, ``get_db`` had closed the request session
with the instance expired, so ``admin.id`` raised DetachedInstanceError: no
``settings_reboot_execute`` audit row, no notification, and the reboot record was
flipped to ``failed`` even though the reboot happened.
"""

import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import (
    AdminPanelNotification,
    Node,
    NodeStatus,
    ServerRebootRecord,
    User,
    UserActionLog,
    UserRole,
)
from app.routers import settings_reboot
from app.services import server_reboot
from app.services.admin_notify import admin_notify_service


class _ManualTimer:
    """``threading.Timer`` stand-in: the scheduled callback runs only when asked.

    Running on ``start()`` would execute before the request returns, when the
    request session is still open — exactly the state the bug does not reproduce in.
    """

    instances: list["_ManualTimer"] = []

    def __init__(self, interval: float, function):
        self.interval = interval
        self.function = function
        self.daemon = False
        self.cancelled = False
        self.started = False
        _ManualTimer.instances.append(self)

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True

    def run(self) -> None:
        self.function()


class _ThreadingShim:
    """Delegates to the real module except for Timer, which the test drives by hand."""

    Timer = _ManualTimer

    def __getattr__(self, name):
        return getattr(threading, name)


class _FakeAdapter:
    def __init__(self) -> None:
        self.reboot_calls = 0

    def reboot(self) -> str:
        self.reboot_calls += 1
        return "reboot scheduled"


@pytest.fixture
def session_factory(tmp_path):
    # A file DB gives each session its own connection, like production: the timer
    # callback must see the committed record after the request session is gone.
    engine = create_engine(
        f"sqlite:///{tmp_path / 'reboot.db'}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


@pytest.fixture
def seeded(session_factory):
    with session_factory() as db:
        node = Node(
            name="node-1",
            host="127.0.0.1",
            port=9100,
            api_key_hash="",
            api_key_encrypted="",
            status=NodeStatus.online,
            is_local=True,
            node_metadata="{}",
        )
        admin = User(
            username="admin",
            password_hash="x",
            role=UserRole.admin,
            is_active=True,
            theme="dark",
            timezone="",
            last_client_timezone="",
            noc_daily_time="",
            noc_weekly_dow="",
            noc_weekly_time="",
            can_create_configs=True,
            can_manage_configs=True,
            panel_login_enabled=True,
            provision_state="unmanaged",
        )
        db.add_all([node, admin])
        db.commit()
        return admin.id, node.id


@pytest.fixture
def reboot_env(session_factory, monkeypatch):
    _ManualTimer.instances.clear()
    monkeypatch.setattr("app.database.SessionLocal", session_factory)
    monkeypatch.setattr(server_reboot, "SessionLocal", session_factory)
    monkeypatch.setattr(server_reboot, "DELAY_SECONDS", 0)
    monkeypatch.setattr(server_reboot, "threading", _ThreadingShim())
    yield
    server_reboot.clear_all_for_tests()


@pytest.fixture
def client(session_factory, seeded):
    admin_id, _ = seeded

    def _get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    def _admin(db: Session = Depends(get_db)) -> User:
        return db.get(User, admin_id)

    app = FastAPI()
    app.include_router(settings_reboot.router, prefix="/api")
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[require_admin] = _admin
    return TestClient(app)


@pytest.mark.parametrize("when", [None, "bad", "2027-01-02T09:00", "2027-01-01T00:00:14Z", "2027-01-09T00:00Z"])
def test_invalid_schedule_never_defaults_to_quick_reboot(client, seeded, reboot_env, monkeypatch, when):
    monkeypatch.setattr(server_reboot, "_utcnow", lambda: datetime(2027, 1, 1))
    monkeypatch.setattr(server_reboot, "DELAY_SECONDS", 15)
    result = client.post("/api/settings/reboot", json={"node_id": seeded[1], "confirm": "REBOOT", "execute_at": when})
    assert result.status_code in (400, 422)
    assert not _ManualTimer.instances


def test_schedule_offset_and_cancel_from_another_client(client, seeded, reboot_env, monkeypatch):
    adapter = _FakeAdapter()
    monkeypatch.setattr(settings_reboot, "get_adapter_for_node", lambda node: adapter)
    now = datetime(2027, 1, 1)
    monkeypatch.setattr(server_reboot, "_utcnow", lambda: now)
    data = {"node_id": seeded[1], "confirm": "REBOOT", "execute_at": "2027-01-01T03:01:00+03:00"}
    response = client.post("/api/settings/reboot", json=data)
    assert response.status_code == 200
    timer, = _ManualTimer.instances
    assert timer.interval == 60
    other = TestClient(client.app)
    job, = other.get("/api/settings/reboot/pending").json()["items"]
    assert datetime.fromisoformat(job["execute_at"]) == datetime(2027, 1, 1, 0, 1, tzinfo=timezone.utc)
    assert client.post("/api/settings/reboot", json=data).status_code == 409
    assert other.post(f"/api/settings/reboot/{job['reboot_id']}/cancel").status_code == 200
    now += timedelta(minutes=1)
    timer.run()
    assert not adapter.reboot_calls
    assert not client.get("/api/settings/reboot/pending").json()["items"]


@pytest.mark.parametrize("change", ["none", "host", "role"])
def test_scheduled_reboot_rechecks_target_and_admin(client, seeded, session_factory, reboot_env, monkeypatch, change):
    adapter = _FakeAdapter()
    monkeypatch.setattr(settings_reboot, "get_adapter_for_node", lambda node: adapter)
    now = datetime(2027, 1, 1)
    monkeypatch.setattr(server_reboot, "_utcnow", lambda: now)
    data = {"node_id": seeded[1], "confirm": "REBOOT", "execute_at": "2027-01-01T00:01:00Z"}
    assert client.post("/api/settings/reboot", json=data).status_code == 200
    with session_factory() as db:
        if change == "host":
            db.get(Node, seeded[1]).host = "other.example"
        elif change == "role":
            db.get(User, seeded[0]).is_active = False
        db.commit()
    now += timedelta(minutes=1)
    _ManualTimer.instances[0].run()
    assert adapter.reboot_calls == int(change == "none")


def _schedule_and_run(client, monkeypatch, node_id):
    adapter = _FakeAdapter()
    monkeypatch.setattr(settings_reboot, "get_adapter_for_node", lambda node: adapter)
    r = client.post("/api/settings/reboot", json={"node_id": node_id, "confirm": "REBOOT"})
    assert r.status_code == 200, r.text
    assert len(_ManualTimer.instances) == 1
    timer = _ManualTimer.instances[0]
    assert timer.started and not timer.cancelled
    # The POST has returned, so get_db closed and expired the admin instance.
    timer.run()
    return adapter


def test_execute_logs_and_notifies_after_request_session_closed(
    client, session_factory, reboot_env, seeded, monkeypatch
):
    admin_id, node_id = seeded

    adapter = _schedule_and_run(client, monkeypatch, node_id)

    assert adapter.reboot_calls == 1
    with session_factory() as db:
        record = db.query(ServerRebootRecord).one()
        assert record.status == "executed"

        actions = (
            db.query(UserActionLog)
            .filter(UserActionLog.action == "settings_reboot_execute")
            .all()
        )
        assert len(actions) == 1
        assert actions[0].user_id == admin_id
        assert actions[0].username == "admin"
        assert "status=success" in actions[0].details

        notifications = (
            db.query(AdminPanelNotification)
            .filter(AdminPanelNotification.message.contains("settings_reboot_execute"))
            .all()
        )
        assert len(notifications) == 1


def test_notification_failure_does_not_flip_executed_reboot_to_failed(
    client, session_factory, reboot_env, seeded, monkeypatch
):
    _, node_id = seeded
    send = admin_notify_service.send_settings_change

    def _send(db, **kwargs):
        if kwargs.get("settings_key") == "settings_reboot_execute":
            raise RuntimeError("telegram down")
        return send(db, **kwargs)

    monkeypatch.setattr(admin_notify_service, "send_settings_change", _send)

    adapter = _schedule_and_run(client, monkeypatch, node_id)

    assert adapter.reboot_calls == 1
    with session_factory() as db:
        assert db.query(ServerRebootRecord).one().status == "executed"
        assert (
            db.query(UserActionLog)
            .filter(UserActionLog.action == "settings_reboot_execute")
            .count()
            == 1
        )
