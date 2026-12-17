"""Medium audit findings of LoginPage / public portal (L-02, L-03, L-04, L-06, L-07)."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.config import get_settings
from app.database import Base, get_db
from app.models import (
    Node,
    OpenVpnAccessPolicy,
    SharedState,
    User,
    UserRole,
    UserTrafficStatProtocol,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.routers import auth as auth_router
from app.routers import security as security_router
from app.routers import session as session_router
from app.services import client_portal as portal
from app.services import shared_state
from app.services import webauthn_service
from app.services.captcha import CaptchaService
from app.services.feature_guards import check_path_access
from app.services.feature_toggles import FeatureToggleService
from app.services.ip_restriction import IpRestrictionService
import app.services.ip_restriction as ip_restriction_module

settings = get_settings()


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.setattr(settings, "active_web_session_tracking_enabled", True)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _request(*, cookie: str | None = None, client_ip: str = "10.0.0.5") -> Request:
    headers = [(b"user-agent", b"pytest")]
    if cookie is not None:
        headers.append((b"cookie", f"{settings.refresh_token_cookie_name}={cookie}".encode()))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/login",
            "headers": headers,
            "client": (client_ip, 50000),
            "query_string": b"",
            "scheme": "http",
            "server": ("testserver", 80),
        }
    )


def _user(db, *, username="alice", totp_enabled=False) -> User:
    row = User(
        username=username,
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
        totp_enabled=totp_enabled,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _login(db, user: User):
    response = Response()
    token = auth_router._issue_token_pair(user, db, response, _request())
    cookie = response.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]
    return token, cookie


def test_refresh_returns_web_session_id(db):
    user = _user(db)
    token, cookie = _login(db, user)

    result = auth_router.refresh_token(_request(cookie=cookie), Response(), db)

    assert result.web_session_id == token.web_session_id


def test_heartbeat_reports_revoked_session_instead_of_401(db):
    user = _user(db)
    token, _cookie = _login(db, user)
    security_router.revoke_active_session(token.web_session_id, db=db, _=user)

    app = FastAPI()
    app.include_router(session_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    response = TestClient(app).get(
        "/api/session-heartbeat",
        headers={"Authorization": f"Bearer {token.access_token}"},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"success": False, "revoked": True}


def _shared_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)


def test_captcha_store_is_shared_across_workers(monkeypatch):
    engine, factory = _shared_factory()
    shared_state.configure_shared_state(factory)
    try:
        service = CaptchaService()
        monkeypatch.setattr(service, "generate_text", lambda: "ABCDEF")
        captcha_id, _image = service.create_captcha()
        with factory() as db:
            assert db.query(SharedState).filter(SharedState.namespace == "captcha").count() == 1
        assert CaptchaService().verify(captcha_id, "abcdef") is True
        assert CaptchaService().verify(captcha_id, "abcdef") is False
    finally:
        shared_state.configure_shared_state(None)
        engine.dispose()


def test_webauthn_challenge_store_is_shared_across_workers():
    engine, factory = _shared_factory()
    shared_state.configure_shared_state(factory)
    try:
        webauthn_service._store_challenge("key-1", challenge=b"\x01\x02", purpose="register", user_id=7)
        with factory() as db:
            assert db.query(SharedState).count() == 1
        assert webauthn_service.has_registration_challenge("key-1", user_id=7) is True
        assert webauthn_service._pop_challenge("key-1", purpose="register", user_id=7) == b"\x01\x02"
        with factory() as db:
            assert db.query(SharedState).count() == 0
    finally:
        shared_state.configure_shared_state(None)
        engine.dispose()


def test_login_attempt_threshold_is_shared_across_workers():
    engine, factory = _shared_factory()
    shared_state.configure_shared_state(factory)
    try:
        ip_restriction_module.LOGIN_ATTEMPTS.clear()
        service = IpRestrictionService()
        for suffix in ("1", "2", "3"):
            service.record_login_attempt(f"2001:db8:dead::{suffix}", False)
        with factory() as db:
            assert db.query(SharedState).count() >= 1
        ip_restriction_module.LOGIN_ATTEMPTS.clear()
        assert service.login_needs_captcha("2001:db8:dead::4") is True
    finally:
        shared_state.configure_shared_state(None)
        engine.dispose()


def test_telegram_login_config_is_served_when_module_disabled(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("FEATURE_TELEGRAM_ENABLED=false\n", encoding="utf-8")
    service = FeatureToggleService(env_file)

    assert check_path_access("/api/auth/telegram/config", service=service) is None

    import app.services.feature_guards as feature_guards

    monkeypatch.setattr(feature_guards, "get_feature_service", lambda: service)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/auth/telegram/config",
            "headers": [],
            "client": ("127.0.0.1", 0),
            "query_string": b"",
            "scheme": "https",
            "server": ("panel.example", 443),
        }
    )
    body = auth_router.telegram_login_config(request, Response(), db=MagicMock())
    assert body["module_enabled"] is False
    assert body["enabled"] is False


def test_login_2fa_required_reports_totp_available(db, monkeypatch):
    user = _user(db, username="passkey-only", totp_enabled=False)
    monkeypatch.setattr(auth_router, "auth_rate_limit_service", MagicMock())
    monkeypatch.setattr(auth_router, "authenticate_user", lambda _db, _username, _password: user)
    monkeypatch.setattr(auth_router, "_requires_2fa", lambda _db, _user: True)
    monkeypatch.setattr(auth_router, "user_has_passkeys", lambda _db, _user_id: True)

    result = auth_router._login_with_checks(db, _request(), "passkey-only", "pw")

    assert result.passkey_available is True
    assert result.totp_available is False

    totp_user = _user(db, username="totp-user", totp_enabled=True)
    monkeypatch.setattr(auth_router, "authenticate_user", lambda _db, _username, _password: totp_user)
    result = auth_router._login_with_checks(db, _request(), "totp-user", "pw")
    assert result.totp_available is True


def test_client_portal_status_and_traffic_are_per_protocol(db, monkeypatch):
    node = Node(name="node-1", host="10.0.0.1", node_kind="vpn", node_metadata="{}")
    user = User(username="alice", password_hash="x", role=UserRole.user, is_active=True)
    db.add_all([node, user])
    db.commit()
    db.refresh(node)
    db.refresh(user)
    future = datetime.utcnow() + timedelta(days=30)
    ovpn_cfg = VpnConfig(node_id=node.id, client_name="alice", vpn_type=VpnType.openvpn, owner_id=user.id)
    wg_cfg = VpnConfig(node_id=node.id, client_name="alice", vpn_type=VpnType.wireguard, owner_id=user.id)
    db.add_all([ovpn_cfg, wg_cfg])
    db.commit()
    db.refresh(ovpn_cfg)
    db.refresh(wg_cfg)
    limit = 5 * 1024**3
    db.add_all(
        [
            OpenVpnAccessPolicy(
                node_id=node.id,
                client_name="alice",
                is_permanent_blocked=True,
                access_until=future,
            ),
            WgAccessPolicy(node_id=node.id, client_name="alice", expires_at=future, traffic_limit_bytes=limit),
            UserTrafficStatProtocol(
                node_id=node.id, common_name="alice", protocol_type="openvpn", total_received=1024, total_sent=1024
            ),
            UserTrafficStatProtocol(
                node_id=node.id, common_name="alice", protocol_type="wireguard", total_received=2048, total_sent=2048
            ),
        ]
    )
    db.commit()

    files_meta = [
        {
            "path": "/tmp/alice.ovpn",
            "label": "alice",
            "filename": "alice.ovpn",
            "vpn_type": "openvpn",
            "config_id": ovpn_cfg.id,
            "client_name": "alice",
        },
        {
            "path": "/tmp/alice.conf",
            "label": "alice",
            "filename": "alice.conf",
            "vpn_type": "wireguard",
            "config_id": wg_cfg.id,
            "client_name": "alice",
        },
    ]
    monkeypatch.setattr(portal, "_list_files_for_configs", lambda _db, _configs: files_meta)

    entry = portal._build_node_portal_entries(
        db,
        token="tok",
        node_id=node.id,
        client_names=["alice"],
        base="https://portal.example",
        owner_id=user.id,
    )[0]

    assert entry["status_by_protocol"]["openvpn"]["status"] == "blocked"
    assert entry["status_by_protocol"]["openvpn"]["traffic_used_bytes"] == 2048
    assert entry["status_by_protocol"]["openvpn"]["traffic_limit_bytes"] is None
    assert entry["status_by_protocol"]["wireguard"]["status"] == "active"
    assert entry["status_by_protocol"]["wireguard"]["traffic_used_bytes"] == 4096
    assert entry["status_by_protocol"]["wireguard"]["traffic_limit_bytes"] == limit
    assert entry["status"]["status"] == "blocked"