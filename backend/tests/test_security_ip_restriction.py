"""IP allowlist validation: an enabled restriction requires a valid, non-empty list.

The runtime stays fail-open for a legacy stored state (restriction enabled with an
empty list) so an upgrade never locks an administrator out; that state is reported
back to the panel as ``ip_restriction_ineffective`` instead of failing silently.
"""

from __future__ import annotations

import subprocess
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
from app.services import firewall_tools_check
from app.services import security as security_module
from app.services import security_operations
from app.services.ip_restriction import ip_restriction_service
from app.services.scanner_firewall_store import ScannerFirewallStore
from app.services.security import SecurityService

@pytest.fixture
def db_factory(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    monkeypatch.setattr(
        security_operations,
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


@pytest.mark.parametrize(
    ("initial", "payload", "expected"),
    [
        (
            {},
            {"ip_restriction_enabled": True, "allowed_ips": []},
            {"security_ip_restriction": None, "security_allowed_ips": None},
        ),
        (
            {},
            {"ip_restriction_enabled": True, "allowed_ips": ["10.0.0.0/8", "мусор", "10.0.0.0/33"]},
            {"security_ip_restriction": None, "security_allowed_ips": None},
        ),
        (
            {"security_ip_restriction": "true", "security_allowed_ips": "10.0.0.0/8"},
            {"allowed_ips": []},
            {"security_ip_restriction": "true", "security_allowed_ips": "10.0.0.0/8"},
        ),
    ],
)
def test_invalid_ip_restriction_update_is_rejected_without_changes(client, db_factory, initial, payload, expected):
    if initial:
        db = db_factory()
        try:
            for key, value in initial.items():
                _store(db, key, value)
        finally:
            db.close()

    response = client.patch("/api/security", json=payload)

    assert response.status_code == 400
    db = db_factory()
    try:
        assert {key: _stored(db, key) for key in expected} == expected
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
    assert security_module.parse_allowed_network("fe80::1%eth0") is None


@pytest.fixture
def ban_store(tmp_path, monkeypatch):
    commands: list[list[str]] = []

    def _run(args, _timeout):
        commands.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    store = ScannerFirewallStore(
        tmp_path / "bans.json", firewall_enabled=True, dry_run=False, runner=_run, excluded_networks=list
    )
    monkeypatch.setattr(ip_restriction_service, "_firewall", store)
    store.commands = commands
    return store


@pytest.mark.parametrize(
    ("banned", "path", "payload"),
    [
        ("203.0.113.7", "/api/security", {"allowed_ips": ["203.0.113.0/24"]}),
        ("2001:db8:1::/64", "/api/security", {"allowed_ips": ["2001:db8:1::5"]}),
        ("203.0.113.7", "/api/security/temp-whitelist", {"ip": "203.0.113.7", "hours": 1}),
    ],
)
def test_allowing_an_address_lifts_its_server_ban(client, ban_store, banned, path, payload):
    for ip in (banned, "198.51.100.9"):
        ban_store.register_ban(ip, reason="rate_limit", short_ban_seconds=600)
    ban_store.commands.clear()

    method = client.post if path.endswith("whitelist") else client.patch
    assert method(path, json=payload).status_code == 200

    assert [row["ip"] for row in ban_store.get_active_bans()] == ["198.51.100.9"]
    assert any(cmd[:2] == ["ipset", "del"] and banned in cmd for cmd in ban_store.commands)


def test_short_daily_visits_to_the_denied_page_do_not_add_up_to_a_ban(ban_store, db_factory, monkeypatch):
    clock = SimpleNamespace(now=1_800_000_000.0)
    monkeypatch.setattr("app.services.ip_restriction.time.time", lambda: clock.now)
    db = _service_db(db_factory)
    _store(db, "security_ip_restriction", "true")
    _store(db, "security_allowed_ips", "10.0.0.0/8")

    for _day in range(3):
        assert ip_restriction_service.touch_ip_blocked_presence(db, "203.0.113.7")["banned"] is False
        clock.now += 86400

    # Кто не уходит со страницы, банится как раньше.
    banned = False
    for _ping in range(30):
        banned = ip_restriction_service.touch_ip_blocked_presence(db, "203.0.113.7")["banned"]
        clock.now += 5
    db.close()
    assert banned is True


def test_hung_firewall_probe_does_not_break_requests(monkeypatch):
    def _hang(args, **kwargs):
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(firewall_tools_check.shutil, "which", lambda name: f"/usr/sbin/{name}")
    monkeypatch.setattr(firewall_tools_check.subprocess, "run", _hang)

    assert firewall_tools_check.check_firewall_tools().fully_ready is False


def test_admin_is_warned_before_locking_themselves_out(client, db_factory):
    from app.services.ip_restriction import ip_restriction_service as service

    original = service.get_client_ip
    service.get_client_ip = lambda _request: "198.51.100.7"
    try:
        payload = {"ip_restriction_enabled": True, "allowed_ips": ["203.0.113.0/24"]}
        refused = client.patch("/api/security", json=payload)
        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "own_ip_not_allowed"
        assert _stored(_service_db(db_factory), "security_ip_restriction") != "true"

        assert client.patch("/api/security", json={**payload, "confirm_own_lockout": True}).status_code == 200
        # Settings that do not touch the list are saved as before, and switching off always works.
        assert client.patch("/api/security", json={"scanner_max_attempts": 7}).status_code == 200
        assert client.patch("/api/security", json={"ip_restriction_enabled": False}).status_code == 200
    finally:
        service.get_client_ip = original


def test_allowlist_notes_follow_existing_addresses_only(client):
    ip = "203.0.113.10"
    response = client.patch("/api/security", json={"allowed_ips": [ip], "allowed_ip_notes": {ip: "work", "x": "bad"}})
    assert response.status_code == 200
    assert client.get("/api/security").json()["allowed_ip_notes"] == {ip: "work"}
    assert client.patch("/api/security", json={"allowed_ips": []}).status_code == 200
    assert client.patch("/api/security", json={"allowed_ips": [ip]}).json()["allowed_ip_notes"] == {}
