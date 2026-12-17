"""U-15: мутирующие ручки «Абонентов» оставляют запись в журнале действий / истории абонента."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_current_user, require_admin
from app.database import Base, get_db
from app.models import User, UserActionLog, UserRole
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


@pytest.fixture()
def admin(db):
    user = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def target(db):
    user = User(
        username="ivan",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        client_base_name="ivan",
        plan_config_indexes="[1, 2]",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def client(db, admin, monkeypatch):
    monkeypatch.setattr(
        users_router, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _key: True)
    )
    monkeypatch.setattr(users_router.settings, "audit_log_enabled", True)
    monkeypatch.setattr(
        users_router, "enqueue_user_provision", lambda *_a, **_k: SimpleNamespace(id="task-1")
    )
    app = FastAPI()
    app.include_router(users_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def _rows(db, action: str) -> list[UserActionLog]:
    return db.query(UserActionLog).filter(UserActionLog.action == action).all()


def test_preset_create_update_delete_are_logged(db, client):
    created = client.post(
        "/api/users/presets",
        json={"name": "Домашний", "node_ids": [1], "protocols": ["openvpn"], "config_count": 1},
    )
    assert created.status_code == 201, created.text
    preset_id = created.json()["id"]
    assert client.put(f"/api/users/presets/{preset_id}", json={"config_count": 2}).status_code == 200
    assert client.delete(f"/api/users/presets/{preset_id}").status_code == 200

    for action in ("provisioning_preset_create", "provisioning_preset_update", "provisioning_preset_delete"):
        rows = _rows(db, action)
        assert len(rows) == 1, action
        assert f"preset_id={preset_id}" in rows[0].details


def test_cooldown_put_is_logged(db, client):
    response = client.put("/api/users/requests/cooldown", json={"hours": 12})
    assert response.status_code == 200, response.text
    rows = _rows(db, "access_request_cooldown_update")
    assert len(rows) == 1
    assert "hours=12" in rows[0].details


def test_config_access_put_is_logged_in_user_history(db, client, target):
    response = client.put(f"/api/users/{target.id}/config-access", json={"config_groups": ["ivan", "petr"]})
    assert response.status_code == 200, response.text
    rows = _rows(db, "user_config_access_update")
    assert len(rows) == 1
    assert rows[0].target_user_id == target.id


def test_plan_name_add_and_remove_are_logged_in_user_history(db, client, target):
    added = client.post(f"/api/users/{target.id}/provisioning/configs")
    assert added.status_code == 200, added.text
    add_rows = _rows(db, "user_provision_config_add")
    assert len(add_rows) == 1
    assert add_rows[0].target_user_id == target.id
    assert f"index={added.json()['index']}" in add_rows[0].details

    removed = client.delete(f"/api/users/{target.id}/provisioning/configs/1?confirm_deletions=true")
    assert removed.status_code == 200, removed.text
    remove_rows = _rows(db, "user_provision_config_remove")
    assert len(remove_rows) == 1
    assert remove_rows[0].target_user_id == target.id
    assert "index=1" in remove_rows[0].details


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"traffic_limit_bytes": 1024}, "traffic_limit_bytes"),
        ({"config_quota": 5}, "config_quota"),
        ({"panel_login_enabled": False}, "panel_login_enabled"),
        ({"telegram_id": "12345"}, "telegram_id"),
        ({"can_create_configs": False}, "can_create_configs"),
        ({"can_manage_configs": True}, "can_manage_configs"),
        ({"visible_vpn_profiles": None}, "visible_vpn_profiles"),
    ],
)
def test_patch_admin_fields_are_written_to_user_history(db, client, target, payload, field):
    response = client.patch(f"/api/users/{target.id}", json=payload)
    assert response.status_code == 200, response.text
    rows = _rows(db, "user_update")
    assert len(rows) == 1
    assert rows[0].target_user_id == target.id
    assert field in rows[0].details


def test_patch_history_does_not_leak_password(db, client, target):
    response = client.patch(f"/api/users/{target.id}", json={"password": "Sup3r-Secret-Pass!x"})
    assert response.status_code == 200, response.text
    (row,) = _rows(db, "user_update")
    assert "Sup3r-Secret-Pass" not in row.details


def test_patch_without_tracked_fields_writes_no_history(db, client, target):
    response = client.patch(f"/api/users/{target.id}", json={"theme": "light"})
    assert response.status_code == 200, response.text
    assert _rows(db, "user_update") == []


def test_request_decision_audit_is_linked_to_target_user(db, admin, target, monkeypatch):
    from app import config
    from app.services import user_access_requests as uar

    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(audit_log_enabled=True))
    request = SimpleNamespace(id=7, request_type="extend_access", user_id=target.id)
    uar._log_decision_audit(db, request, admin=admin, approved=True, ban=False, remote_addr=None)
    (row,) = _rows(db, "access_request_approve")
    assert row.target_user_id == target.id
