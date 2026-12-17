"""IP allowlist validation: an enabled restriction requires a valid, non-empty list.

The runtime stays fail-open for a legacy stored state (restriction enabled with an
empty list) so an upgrade never locks an administrator out; that state is reported
back to the panel as ``ip_restriction_ineffective`` instead of failing silently.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_password_hash
from app.database import Base, get_db
from app.models import AppSetting, User, UserRole
from app.routers import security as security_router
from app.services import security as security_module
from app.services.security import SecurityService

INVALID_LIST_DETAIL = "Некорректные адреса: мусор, 10.0.0.0/33. Укажите IP или подсеть, например 192.168.1.0/24."
EMPTY_LIST_DETAIL = (
    "Список разрешённых адресов пуст: ограничение не действует, панель открыта всем. "
    "Добавьте хотя бы один IP или подсеть."
)


@pytest.fixture
def db_factory(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    monkeypatch.setattr(
        security_module,
        "cached_firewall_tools_status",
        lambda: SimpleNamespace(fully_ready=False, operational_detail=""),
    )
    monkeypatch.setattr(SecurityService, "is_whitelist_port_firewall_applicable", lambda self: False)

    db = factory()
    db.add(User(username="admin", password_hash=get_password_hash("x-admin-1"), role=UserRole.admin))
    db.commit()
    db.close()
    # Tests write AppSetting rows behind SecurityService, bypassing its write hook.
    security_module.clear_settings_cache()
    yield factory
    security_module.clear_settings_cache()
    engine.dispose()


def _service_db(factory):
    return factory()


def _store(db, key: str, value: str) -> None:
    db.add(AppSetting(key=key, value=value))
    db.commit()


def _stored(db, key: str) -> str | None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    return row.value if row else None


@pytest.fixture
def client(db_factory, monkeypatch):
    monkeypatch.setattr(SecurityService, "sync_whitelist_port_firewall", lambda self, db: False)
    app = FastAPI()
    app.include_router(security_router.router, prefix="/api")

    def _get_db():
        db = db_factory()
        try:
            yield db
        finally:
            db.close()

    def _admin():
        db = db_factory()
        try:
            return db.query(User).filter(User.username == "admin").one()
        finally:
            db.close()

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[security_router.require_admin] = _admin
    return TestClient(app)


def test_enabling_with_empty_list_is_rejected(client, db_factory):
    response = client.patch("/api/security", json={"ip_restriction_enabled": True, "allowed_ips": []})

    assert response.status_code == 400
    assert response.json()["detail"] == EMPTY_LIST_DETAIL
    db = db_factory()
    try:
        assert _stored(db, "security_ip_restriction") is None
    finally:
        db.close()


def test_invalid_entries_are_rejected_with_their_names(client, db_factory):
    response = client.patch(
        "/api/security",
        json={"ip_restriction_enabled": True, "allowed_ips": ["10.0.0.0/8", "мусор", "10.0.0.0/33"]},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == INVALID_LIST_DETAIL
    db = db_factory()
    try:
        assert _stored(db, "security_allowed_ips") is None
        assert _stored(db, "security_ip_restriction") is None
    finally:
        db.close()


def test_enabling_with_a_valid_list_saves_and_reports_active(client, db_factory):
    response = client.patch(
        "/api/security",
        json={"ip_restriction_enabled": True, "allowed_ips": ["10.0.0.0/8", "203.0.113.10"]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ip_restriction_enabled"] is True
    assert body["allowed_ips"] == ["10.0.0.0/8", "203.0.113.10"]
    assert body["ip_restriction_ineffective"] is False


def test_clearing_the_list_while_enabled_is_rejected(client, db_factory):
    db = db_factory()
    try:
        _store(db, "security_ip_restriction", "true")
        _store(db, "security_allowed_ips", "10.0.0.0/8")
    finally:
        db.close()

    response = client.patch("/api/security", json={"allowed_ips": []})

    assert response.status_code == 400
    assert response.json()["detail"] == EMPTY_LIST_DETAIL


def test_legacy_enabled_empty_list_is_reported_and_still_allows_everyone(db_factory):
    db = _service_db(db_factory)
    try:
        _store(db, "security_ip_restriction", "true")
        service = SecurityService()

        settings = service.get_settings(db)
        assert settings["ip_restriction_enabled"] is True
        assert settings["ip_restriction_ineffective"] is True
        # Апгрейд не должен запирать админа: поведение middleware остаётся прежним.
        assert service.is_ip_allowed(db, "203.0.113.9") is True
    finally:
        db.close()


def test_legacy_state_does_not_block_unrelated_settings(db_factory):
    db = _service_db(db_factory)
    try:
        _store(db, "security_ip_restriction", "true")
        service = SecurityService()

        updated = service.update_settings(db, {"block_scanners": True})

        assert updated["block_scanners"] is True
        assert updated["ip_restriction_ineffective"] is True
    finally:
        db.close()


def test_valid_list_still_filters_by_address_and_subnet(db_factory):
    db = _service_db(db_factory)
    try:
        service = SecurityService()
        service.update_settings(
            db,
            {"ip_restriction_enabled": True, "allowed_ips": ["10.0.0.0/8", "203.0.113.10"]},
        )

        assert service.is_ip_allowed(db, "10.5.6.7") is True
        assert service.is_ip_allowed(db, "203.0.113.10") is True
        assert service.is_ip_allowed(db, "198.51.100.4") is False
    finally:
        db.close()


def test_disabling_the_restriction_needs_no_list(db_factory):
    db = _service_db(db_factory)
    try:
        _store(db, "security_ip_restriction", "true")
        service = SecurityService()

        updated = service.update_settings(db, {"ip_restriction_enabled": False})

        assert updated["ip_restriction_enabled"] is False
        assert updated["ip_restriction_ineffective"] is False
    finally:
        db.close()


def test_ipv6_zone_entry_is_rejected_like_in_the_panel_form(client, db_factory):
    response = client.patch(
        "/api/security",
        json={"ip_restriction_enabled": True, "allowed_ips": ["fe80::1%eth0"]},
    )

    assert response.status_code == 400
    assert "fe80::1%eth0" in response.json()["detail"]
    assert security_module.parse_allowed_network("fe80::1%eth0") is None
