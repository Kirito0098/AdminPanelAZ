"""Nullable-поля PATCH /users и PUT /users/presets, самозапрет выключения админа,
лёгкий список привязанных к Telegram пользователей и task_id удаления.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.auth import get_current_user, require_admin
from app.database import Base, get_db
from app.models import User, UserRole
from app.routers import users as users_router


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _make_client(db, current_user: User, *, feature_enabled: bool = True, monkeypatch=None) -> TestClient:
    if monkeypatch is not None:
        monkeypatch.setattr(
            users_router,
            "get_feature_service",
            lambda: SimpleNamespace(is_enabled=lambda _key: feature_enabled),
        )
    app = FastAPI()
    app.include_router(users_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: current_user
    app.dependency_overrides[require_admin] = lambda: current_user
    return TestClient(app)


@pytest.fixture()
def admin(db):
    user = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def target(db):
    user = User(username="ivan", password_hash="x", role=UserRole.user, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_config_quota_can_be_cleared_with_explicit_null(db, admin, target, monkeypatch):
    client = _make_client(db, admin, monkeypatch=monkeypatch)
    assert client.patch(f"/api/users/{target.id}", json={"config_quota": 3}).status_code == 200

    cleared = client.patch(f"/api/users/{target.id}", json={"config_quota": None})

    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["config_quota"] is None


def test_absent_config_quota_field_does_not_clear_quota(db, admin, target, monkeypatch):
    client = _make_client(db, admin, monkeypatch=monkeypatch)
    client.patch(f"/api/users/{target.id}", json={"config_quota": 3})

    response = client.patch(f"/api/users/{target.id}", json={"theme": "light"})

    assert response.status_code == 200, response.text
    assert response.json()["config_quota"] == 3


def test_non_admin_cannot_clear_own_quota(db, target):
    client = _make_client(db, target)
    response = client.patch(f"/api/users/{target.id}", json={"config_quota": None})
    assert response.status_code == 403, response.text


def test_preset_nullable_fields_can_be_cleared(db, admin, monkeypatch):
    client = _make_client(db, admin, monkeypatch=monkeypatch)
    created = client.post(
        "/api/users/presets",
        json={
            "name": "Домашний",
            "config_quota": 5,
            "traffic_limit_bytes": 10**9,
            "access_days": 30,
        },
    )
    assert created.status_code == 201, created.text
    preset_id = created.json()["id"]

    cleared = client.put(
        f"/api/users/presets/{preset_id}",
        json={"access_days": None, "traffic_limit_bytes": None, "config_quota": None},
    )

    assert cleared.status_code == 200, cleared.text
    body = cleared.json()
    assert body["access_days"] is None
    assert body["traffic_limit_bytes"] is None
    assert body["config_quota"] is None


def test_preset_default_toggle_keeps_limits(db, admin, monkeypatch):
    client = _make_client(db, admin, monkeypatch=monkeypatch)
    created = client.post(
        "/api/users/presets",
        json={"name": "Домашний", "config_quota": 5, "access_days": 30},
    )
    preset_id = created.json()["id"]

    response = client.put(f"/api/users/presets/{preset_id}", json={"is_default": True})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_default"] is True
    assert body["config_quota"] == 5
    assert body["access_days"] == 30


def test_admin_cannot_disable_self(db, admin, monkeypatch):
    client = _make_client(db, admin, monkeypatch=monkeypatch)
    response = client.patch(f"/api/users/{admin.id}", json={"is_active": False})
    assert response.status_code == 400, response.text
    db.refresh(admin)
    assert admin.is_active is True


def test_admin_can_disable_another_user(db, admin, target, monkeypatch):
    client = _make_client(db, admin, monkeypatch=monkeypatch)
    response = client.patch(f"/api/users/{target.id}", json={"is_active": False})
    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False


def test_telegram_linked_list_returns_only_linked_minimal_rows(db, admin, target):
    target.telegram_id = "555"
    other = User(username="plain", password_hash="x", role=UserRole.user, is_active=True)
    db.add(other)
    db.commit()
    client = _make_client(db, admin)

    response = client.get("/api/users/telegram-linked")

    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["username"] for row in rows] == ["ivan"]
    assert set(rows[0]) == {"id", "username", "role", "telegram_id"}


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "DELETE",
            "path": "/api/users/1",
            "headers": [],
            "scheme": "https",
            "server": ("panel.example", 443),
            "client": ("127.0.0.1", 0),
        }
    )


def test_delete_with_plan_returns_cleanup_task_id(db, admin, target, monkeypatch):
    target.client_base_name = "ivan"
    target.plan_config_indexes = "[0]"
    db.commit()
    task = SimpleNamespace(id="task-del-1")
    monkeypatch.setattr(users_router, "enqueue_user_delete_cleanup", lambda **_kwargs: task)
    monkeypatch.setattr(users_router.background_task_service, "find_active_task", lambda *_args, **_kwargs: task)
    monkeypatch.setattr(users_router.admin_notify_service, "send_user_delete", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(users_router, "log_action", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(users_router, "invalidate_user_sessions", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        users_router.active_web_session_service, "revoke_user_sessions", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(users_router, "revoke_creator_portal_links", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(users_router, "delete_user_write_archive", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(users_router, "revoke_user_bound_unlock_codes", lambda *_args, **_kwargs: None)

    result = users_router.delete_user(target.id, _request(), db=db, current_user=admin)

    assert result.status_code == 202, result.body
    assert b'"task_id":"task-del-1"' in result.body.replace(b" ", b"")


@pytest.mark.parametrize(("role", "ended"), [("user", True), ("admin", False)])
def test_losing_the_admin_role_ends_sessions(db, admin, monkeypatch, role, ended):
    second = User(username="second", password_hash="x", role=UserRole.admin, is_active=True, token_version=3)
    db.add(second)
    db.commit()

    response = _make_client(db, admin, monkeypatch=monkeypatch).patch(f"/api/users/{second.id}", json={"role": role})

    assert response.status_code == 200, response.text
    db.refresh(second)
    assert (second.token_version != 3) is ended
