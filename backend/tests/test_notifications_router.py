from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_current_user
from app.database import Base, get_db
from app.models import (
    AdminPanelNotification,
    AdminPanelNotificationState,
    User,
    UserActionLog,
    UserRole,
)
from app.routers import notifications
from app.services.admin_panel_notifications import list_notifications_for_admin


@pytest.fixture
def env(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    make_session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    setup = make_session()
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    target = User(username="target", password_hash="x", role=UserRole.admin, is_active=True)
    normal = User(username="normal", password_hash="x", role=UserRole.user, is_active=True)
    setup.add_all([admin, target, normal])
    setup.commit()
    ids = {
        "admin": admin.id,
        "target": target.id,
        "normal": normal.id,
    }
    setup.close()

    current = {"id": ids["admin"]}

    def _get_db():
        db = make_session()
        try:
            yield db
        finally:
            db.close()

    def _current_user(db: Session = Depends(get_db)):
        return db.get(User, current["id"])

    app = FastAPI()
    app.include_router(notifications.router, prefix="/api")
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = _current_user
    monkeypatch.setattr(
        notifications,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: False),
    )
    client = TestClient(app)
    yield SimpleNamespace(
        client=client,
        session_factory=make_session,
        ids=ids,
        current=current,
    )
    client.close()
    engine.dispose()


def test_put_preferences_merges_partial_and_logs_action(env):
    session = env.session_factory()
    admin = session.get(User, env.ids["admin"])
    admin.bell_notify_categories = json.dumps({"security": False, "nodes": False})
    session.commit()
    session.close()

    response = env.client.put(
        "/api/notifications/preferences", json={"categories": {"services": False}}
    )

    assert response.status_code == 200
    categories = response.json()["categories"]
    assert categories["requests"] is True
    assert categories["security"] is False
    assert categories["nodes"] is False
    assert categories["services"] is False
    assert categories["tasks"] is True

    session = env.session_factory()
    log = session.query(UserActionLog).filter(UserActionLog.action == "bell_prefs_update").one()
    assert log.username == "admin"
    assert "target=admin" in (log.details or "")
    assert '"services": false' in (log.details or "")
    session.close()


def test_put_preferences_rejects_unknown_category_without_log(env):
    response = env.client.put(
        "/api/notifications/preferences", json={"categories": {"bogus": False}}
    )

    assert response.status_code == 422
    assert "bogus" in response.json()["detail"]
    session = env.session_factory()
    assert session.query(UserActionLog).count() == 0
    session.close()


def test_put_admin_preferences_rejects_non_admin_target(env):
    response = env.client.put(
        f"/api/notifications/admins/{env.ids['normal']}",
        json={"categories": {"security": False}},
    )

    assert response.status_code == 404


def test_put_admin_preferences_merges_and_logs_target(env):
    session = env.session_factory()
    target = session.get(User, env.ids["target"])
    target.bell_notify_categories = json.dumps({"tasks": False})
    session.commit()
    session.close()

    response = env.client.put(
        f"/api/notifications/admins/{env.ids['target']}",
        json={"categories": {"security": False}},
    )

    assert response.status_code == 200
    categories = response.json()["categories"]
    assert categories["tasks"] is False
    assert categories["security"] is False
    assert categories["requests"] is True
    session = env.session_factory()
    log = session.query(UserActionLog).filter(UserActionLog.action == "bell_prefs_update").one()
    assert log.username == "admin"
    assert "target=target" in (log.details or "")
    session.close()


def test_get_admins_lists_all_admin_matrix(env):
    response = env.client.get("/api/notifications/admins")

    assert response.status_code == 200
    admins = {item["username"]: item for item in response.json()["admins"]}
    assert set(admins) == {"admin", "target"}
    assert admins["admin"]["categories"]["security"] is True


def test_router_endpoints_reject_non_admin(env):
    env.current["id"] = env.ids["normal"]
    endpoints = [
        ("get", "/api/notifications", None),
        ("get", "/api/notifications/policy", None),
        ("put", "/api/notifications/policy", {"revision": 0, "policy": {}}),
        ("post", "/api/notifications/policy/work", {"node_id": 1, "minutes": 10, "reason": "tests"}),
        ("delete", "/api/notifications/policy/work/1", None),
        ("get", "/api/notifications/preferences", None),
        ("put", "/api/notifications/preferences", {"categories": {}}),
        ("get", "/api/notifications/admins", None),
        ("put", f"/api/notifications/admins/{env.ids['admin']}", {"categories": {}}),
        ("post", "/api/notifications/read", {"up_to_id": 1}),
        ("post", "/api/notifications/1/state", {"read": True}),
    ]
    for method, path, body in endpoints:
        response = getattr(env.client, method)(path, json=body) if body is not None else getattr(
            env.client, method
        )(path)
        assert response.status_code == 403, (method, path, response.text)


def test_stream_rejects_invalid_ticket(env, monkeypatch):
    monkeypatch.setattr(
        notifications,
        "_db_session_factory",
        lambda: SimpleNamespace(close=lambda: None),
    )

    def reject_ticket(_db, _ticket, _name):
        raise HTTPException(status_code=401, detail="Not authenticated")

    monkeypatch.setattr(notifications, "admin_from_stream_ticket", reject_ticket)

    response = env.client.get("/api/notifications/stream?ticket=bad")

    assert response.status_code == 401


def test_read_endpoint_clamps_watermark(env):
    session = env.session_factory()
    session.add(AdminPanelNotification(category="security", level="info", event_type="x", title="t"))
    session.commit()
    session.close()

    response = env.client.post("/api/notifications/read", json={"up_to_id": 10**9})

    assert response.status_code == 200
    session = env.session_factory()
    admin = session.get(User, env.ids["admin"])
    assert admin.last_read_notification_id == 1
    session.close()


def test_state_endpoint_validates_snooze_and_unknown_notification(env):
    session = env.session_factory()
    row = AdminPanelNotification(
        category="security", level="info", event_type="x", title="t"
    )
    session.add(row)
    session.commit()
    notification_id = row.id
    session.close()

    past = env.client.post(
        f"/api/notifications/{notification_id}/state",
        json={"snoozed_until": "2000-01-01T00:00:00Z"},
    )
    assert past.status_code == 422

    missing = env.client.post("/api/notifications/999999/state", json={"read": True})
    assert missing.status_code == 404

    ok = env.client.post(f"/api/notifications/{notification_id}/state", json={"read": True})
    assert ok.status_code == 200
    assert ok.json()["state"]["read"] is True


def test_read_endpoint_with_filter_marks_only_selected_enabled_categories(env):
    session = env.session_factory()
    admin = session.get(User, env.ids["admin"])
    admin.bell_notify_categories = json.dumps({"tasks": False})
    rows = [
        AdminPanelNotification(
            category="security", level="info", event_type="x", title="security"
        ),
        AdminPanelNotification(category="tasks", level="info", event_type="x", title="tasks"),
        AdminPanelNotification(
            category="services", level="info", event_type="x", title="services"
        ),
    ]
    session.add_all(rows)
    session.commit()
    security_id, tasks_id, services_id = [row.id for row in rows]
    session.close()

    filtered = env.client.post("/api/notifications/read", json={"category": "security"})
    assert filtered.status_code == 200, filtered.text
    session = env.session_factory()
    read_ids = {
        row.notification_id
        for row in session.query(AdminPanelNotificationState).filter(
            AdminPanelNotificationState.read_at.isnot(None)
        )
    }
    assert read_ids == {security_id}
    assert tasks_id not in read_ids
    assert services_id not in read_ids
    session.close()

    all_enabled = env.client.post("/api/notifications/read", json={"all_enabled": True})
    assert all_enabled.status_code == 200, all_enabled.text
    session = env.session_factory()
    read_ids = {
        row.notification_id
        for row in session.query(AdminPanelNotificationState).filter(
            AdminPanelNotificationState.read_at.isnot(None)
        )
    }
    assert read_ids == {security_id, services_id}
    assert tasks_id not in read_ids
    admin = session.get(User, env.ids["admin"])
    assert admin.last_read_notification_id is None
    session.close()


def test_get_notifications_returns_hidden_only_items(env):
    session = env.session_factory()
    admin = session.get(User, env.ids["admin"])
    rows = [
        AdminPanelNotification(
            category="security", level="info", event_type="x", title=f"Событие {index}"
        )
        for index in range(3)
    ]
    session.add_all(rows)
    session.flush()
    session.add(
        AdminPanelNotificationState(
            user_id=admin.id, notification_id=rows[0].id, hidden_at=rows[0].created_at
        )
    )
    session.commit()
    hidden_id = rows[0].id
    session.close()

    response = env.client.get("/api/notifications", params={"hidden_only": True})

    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body["items"]] == [hidden_id]
    assert body["counts"]["hidden"] == 1


def test_list_hides_disabled_category(env):
    session = env.session_factory()
    admin = session.get(User, env.ids["admin"])
    admin.bell_notify_categories = json.dumps({"security": False})
    session.add(
        AdminPanelNotification(
            category="security", level="error", event_type="login_failed", title="t"
        )
    )
    session.commit()
    items, unread, _counts = list_notifications_for_admin(session, admin)
    assert items == []
    assert unread == 0
    session.close()


def test_read_endpoint_writes_action_log(env):
    session = env.session_factory()
    session.add(AdminPanelNotification(category="security", level="info", event_type="x", title="секрет"))
    session.commit()
    session.close()

    response = env.client.post("/api/notifications/read", json={"up_to_id": 1})

    assert response.status_code == 200
    session = env.session_factory()
    log = session.query(UserActionLog).filter(UserActionLog.action == "notification_read").one()
    assert log.username == "admin"
    assert "up_to_id=1" in (log.details or "")
    assert "секрет" not in (log.details or "")
    session.close()


def test_state_endpoint_writes_action_log_only_on_success(env):
    session = env.session_factory()
    row = AdminPanelNotification(category="security", level="info", event_type="x", title="секрет")
    session.add(row)
    session.commit()
    notification_id = row.id
    session.close()

    missing = env.client.post("/api/notifications/999999/state", json={"hidden": True})
    assert missing.status_code == 404
    ok = env.client.post(f"/api/notifications/{notification_id}/state", json={"hidden": True})
    assert ok.status_code == 200

    session = env.session_factory()
    logs = session.query(UserActionLog).filter(UserActionLog.action == "notification_state").all()
    assert len(logs) == 1
    assert f"notification_id={notification_id}" in (logs[0].details or "")
    assert "hidden=True" in (logs[0].details or "")
    assert "секрет" not in (logs[0].details or "")
    session.close()


def test_delivery_policy_revision_and_limits(env):
    url = "/api/notifications/policy"
    data = env.client.get(url).json()
    assert data["revision"] == 0 and not data["policy"]["enabled"]
    update = {"revision": 0, "policy": {**data["policy"], "enabled": True, "limit": 501}}
    assert env.client.put(url, json=update).status_code == 422
    update["policy"]["limit"] = 20
    assert env.client.put(url, json=update).status_code == 200
    assert env.client.put(url, json=update).status_code == 409
    assert env.client.get(url).json()["policy"] == update["policy"]
