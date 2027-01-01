"""Bulk user operations: guards + report."""

from datetime import datetime
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.models import User, UserRole
from app.routers import users as users_router
from app.routers.users import require_admin


class _FeatureService:
    def is_enabled(self, key: str) -> bool:
        return True


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine)()


@pytest.fixture(autouse=True)
def _patch(monkeypatch):
    monkeypatch.setattr("app.routers.users.get_feature_service", lambda: _FeatureService())
    adapter = MagicMock()
    for name in (
        "read_config_file",
        "read_profile_file",
        "write_config_file",
        "ensure_openvpn_ban_check",
        "add_openvpn_client",
        "delete_openvpn_client",
        "awg2_add_client",
        "awg2_delete_client",
        "add_wireguard_client",
        "delete_wireguard_client",
    ):
        getattr(adapter, name).return_value = None
    adapter.get_profile_files.return_value = []
    monkeypatch.setattr("app.services.user_blocks.get_adapter_for_node", lambda node: adapter)
    monkeypatch.setattr("app.services.config_provisioning.get_adapter_for_node", lambda node: adapter)


def _user(db, username, role=UserRole.user, telegram_id=None):
    u = User(
        username=username,
        password_hash="x",
        role=role,
        is_active=True,
        telegram_id=telegram_id,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


@pytest.fixture
def admin(db):
    return _user(db, "admin", UserRole.admin)


@pytest.fixture
def client(db, admin):
    app = FastAPI()
    app.include_router(users_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def test_bulk_requires_admin(db):
    app = FastAPI()
    app.include_router(users_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    r = TestClient(app).post(
        "/api/users/bulk", json={"action": "extend", "user_ids": [1], "days": 30}
    )
    assert r.status_code in (401, 403)


def test_bulk_extend_adds_days_and_keeps_unlimited(client, db):
    a = _user(db, "alice")
    b = _user(db, "bob")
    a.access_until = datetime(2020, 1, 1)
    db.commit()
    r = client.post(
        "/api/users/bulk", json={"action": "extend", "user_ids": [a.id, b.id], "days": 30}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 2
    assert body["succeeded"] == 1
    assert body["failed"] == []
    assert body["warnings"]
    db.refresh(a)
    db.refresh(b)
    assert a.access_until > datetime(2020, 1, 2)
    assert b.access_until is None


def test_bulk_suspend_reports_admin_failure(client, db, admin):
    u = _user(db, "carol")
    r = client.post("/api/users/bulk", json={"action": "suspend", "user_ids": [u.id, admin.id]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["succeeded"] == 1
    assert body["total"] == 2
    assert len(body["failed"]) == 1
    db.refresh(u)
    assert u.suspended_at is not None


def _notify_spy(monkeypatch):
    tasks = []
    sent = []
    monkeypatch.setattr(users_router, "_get_setting", lambda *_a, **_k: "bot-token")
    monkeypatch.setattr(
        users_router,
        "start_bulk_user_notify",
        lambda **kwargs: tasks.append(kwargs) or "notify-task-1",
    )
    monkeypatch.setattr(
        users_router, "send_tg_message", lambda *args, **_k: sent.append(args)
    )
    return tasks, sent


def test_bulk_suspend_sends_one_background_notification(client, db, monkeypatch):
    users = [_user(db, f"sus{i}", telegram_id=f"500{i}") for i in range(3)]
    tasks, sent = _notify_spy(monkeypatch)

    r = client.post(
        "/api/users/bulk",
        json={
            "action": "suspend",
            "user_ids": [u.id for u in users],
            "reason": "неоплата",
            "show_reason": True,
            "notify_telegram": True,
        },
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["succeeded"] == 3
    assert body["notified"] == 3
    assert body["notify_task_id"] == "notify-task-1"
    # Одна фоновая рассылка на всю операцию, ни одного синхронного send_tg_message.
    assert len(tasks) == 1
    assert tasks[0]["user_ids"] == [u.id for u in users]
    assert "неоплата" in tasks[0]["text"]
    assert tasks[0]["add_signature"] is False
    assert sent == []


def test_bulk_resume_sends_one_background_notification(client, db, monkeypatch):
    users = [_user(db, f"res{i}", telegram_id=f"600{i}") for i in range(2)]
    tasks, sent = _notify_spy(monkeypatch)

    r = client.post(
        "/api/users/bulk",
        json={
            "action": "resume",
            "user_ids": [u.id for u in users],
            "notify_telegram": True,
        },
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["notified"] == 2
    assert len(tasks) == 1
    assert sent == []


def test_bulk_notification_skips_users_without_telegram(client, db, monkeypatch):
    with_tg = _user(db, "withtg", telegram_id="700")
    without_tg = _user(db, "withouttg")
    tasks, _sent = _notify_spy(monkeypatch)

    r = client.post(
        "/api/users/bulk",
        json={
            "action": "suspend",
            "user_ids": [with_tg.id, without_tg.id],
            "notify_telegram": True,
        },
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["notified"] == 1
    assert len(tasks) == 1
    assert tasks[0]["user_ids"] == [with_tg.id]


def test_manual_broadcast_keeps_signature_and_action_notifications_do_not(monkeypatch):
    from app.services import bulk_user_notify

    sent: list[str] = []
    monkeypatch.setattr(
        bulk_user_notify,
        "send_bulk_user_notify",
        lambda **kwargs: sent.append(kwargs["text"]) or "sent",
    )
    users = [MagicMock(telegram_id="1", id=1, username="alice")]

    bulk_user_notify._run_bulk_notify(users, "Текст", "token", lambda *_a: None)
    bulk_user_notify._run_bulk_notify(
        users, "Текст", "token", lambda *_a: None, add_signature=False
    )

    assert sent[0] != "Текст" and sent[0].endswith("Текст")
    assert sent[1] == "Текст"


def test_bulk_notification_is_skipped_without_a_bot_token(client, db, monkeypatch):
    user = _user(db, "notoken", telegram_id="800")
    tasks = []
    monkeypatch.setattr(users_router, "_get_setting", lambda *_a, **_k: "")
    monkeypatch.setattr(
        users_router,
        "start_bulk_user_notify",
        lambda **kwargs: tasks.append(kwargs) or "notify-task",
    )

    r = client.post(
        "/api/users/bulk",
        json={"action": "suspend", "user_ids": [user.id], "notify_telegram": True},
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["succeeded"] == 1
    assert body["notified"] == 0
    assert body["notify_task_id"] is None
    assert tasks == []


def test_bulk_zero_traffic_limit_clears_instead_of_blocking(client, db):
    user = _user(db, "zero-bulk")
    user.traffic_limit_bytes = 1000
    db.commit()

    r = client.post(
        "/api/users/bulk",
        json={"action": "set_traffic_limit", "user_ids": [user.id], "traffic_limit_bytes": 0},
    )

    assert r.status_code == 200, r.text
    assert r.json()["succeeded"] == 1
    db.refresh(user)
    assert user.traffic_limit_bytes is None
    assert user.traffic_limit_blocked is False


@pytest.mark.parametrize(
    "confirmation",
    [{}, {"confirm_count": 1}, {"confirm_phrase": "УДАЛИТЬ"}, {"confirm_count": 2, "confirm_phrase": "УДАЛИТЬ"}],
)
def test_bulk_delete_without_matching_confirmation_deletes_nobody(client, db, confirmation):
    user = _user(db, "keepme")

    r = client.post("/api/users/bulk", json={"action": "delete", "user_ids": [user.id], **confirmation})

    assert r.status_code == 400, r.text
    assert db.query(User).filter(User.username == "keepme").count() == 1


def test_bulk_delete_with_confirmation_deletes(client, db):
    user = _user(db, "gone")

    r = client.post(
        "/api/users/bulk",
        json={"action": "delete", "user_ids": [user.id], "confirm_count": 1, "confirm_phrase": "УДАЛИТЬ"},
    )

    assert r.status_code == 200, r.text
    assert r.json()["succeeded"] == 1
    assert db.query(User).filter(User.username == "gone").count() == 0


def test_bulk_failure_leaves_no_half_done_changes(client, db, monkeypatch):
    first, second = _user(db, "first"), _user(db, "second")
    first_id, second_id = first.id, second.id

    def _delete(session, user, *_args, **_kwargs):
        user.is_active = False
        session.flush()
        if user.id == first_id:
            raise RuntimeError("boom")
        session.commit()

    monkeypatch.setattr(users_router, "_delete_user_core", _delete)

    r = client.post(
        "/api/users/bulk",
        json={
            "action": "delete",
            "user_ids": [first_id, second_id],
            "confirm_phrase": "УДАЛИТЬ",
            "confirm_count": 2,
        },
    )

    assert r.status_code == 200, r.text
    assert [item["username"] for item in r.json()["failed"]] == ["first"]
    db.expire_all()
    assert db.get(User, first_id).is_active is True
    assert db.get(User, second_id).is_active is False


def test_delete_preview_rejects_changed_plan(client, db):
    user = _user(db, "subscriber")
    ids = [user.id]
    preview = client.post("/api/users/bulk/delete-preview", json={"user_ids": ids})
    assert preview.status_code == 200
    revision = preview.json()["revision"]
    user.client_base_name = "newplan"
    db.commit()
    assert client.delete(f"/api/users/{user.id}", params={"delete_revision": revision}).status_code == 409
    response = client.post("/api/users/bulk", json={
        "action": "delete", "user_ids": ids, "confirm_count": 1,
        "confirm_phrase": "УДАЛИТЬ", "delete_revision": revision,
    })
    assert response.status_code == 409
    assert db.get(User, user.id) is not None
