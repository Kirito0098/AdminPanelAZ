"""Auth router contracts: refresh keeps the web session id, Telegram config gate, 2FA availability flags."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.config import get_settings
from app.database import Base
from app.models import User, UserRole
from app.routers import auth as auth_router
from app.services.feature_guards import check_path_access
from app.services.feature_toggles import FeatureToggleService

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


def test_refresh_returns_web_session_id(db):
    user = _user(db)
    response = Response()
    token = auth_router._issue_token_pair(user, db, response, _request())
    cookie = response.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]

    result = auth_router.refresh_token(_request(cookie=cookie), Response(), db)

    assert result.web_session_id == token.web_session_id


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
