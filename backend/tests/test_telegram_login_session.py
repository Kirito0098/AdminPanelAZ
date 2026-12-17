"""Website Telegram login opens a full, revocable web session like password login does."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from fastapi import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.auth import get_active_user_from_access_token
from app.config import get_settings
from app.database import Base
from app.models import ActiveWebSession, RefreshToken, User, UserRole
from app.routers import auth as auth_router
from app.routers import security as security_router
from app.schemas import TelegramOidcTokenRequest
from app.services import refresh_token as rt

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


@pytest.fixture()
def user(db):
    row = User(username="tg-alice", password_hash="x", role=UserRole.admin, is_active=True, telegram_id="777")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/auth/telegram",
            "headers": [(b"user-agent", b"pytest")],
            "client": ("10.0.0.7", 50000),
            "query_string": b"",
        }
    )


def _cookie(response: Response) -> str:
    header = response.headers["set-cookie"]
    name, value = header.split(";", 1)[0].split("=", 1)
    assert name == settings.refresh_token_cookie_name
    return value


def _assert_full_session(db, access: str, session_id: str, cookie: str, username: str) -> None:
    claims = jwt.decode(access, settings.secret_key, algorithms=[settings.algorithm])
    assert claims["sid"] == session_id
    assert db.query(ActiveWebSession).filter_by(session_id=session_id).one().username == username
    row = db.query(RefreshToken).filter(RefreshToken.token_hash == rt._hash_token(cookie)).one()
    assert row.family_id == session_id


def test_telegram_redirect_sets_refresh_cookie_and_passes_the_session_id(db, user):
    response = auth_router._telegram_login_redirect(user, db, _request())

    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert location.path.endswith("/login")
    params = parse_qs(location.fragment)
    access, session_id = params["token"][0], params["session"][0]
    assert list(params) == ["token", "session"]
    _assert_full_session(db, access, session_id, _cookie(response), "tg-alice")


def test_telegram_redirect_session_can_be_revoked(db, user):
    response = auth_router._telegram_login_redirect(user, db, _request())
    params = parse_qs(urlsplit(response.headers["location"]).fragment)

    security_router.revoke_active_session(params["session"][0], db=db, _=user)

    assert get_active_user_from_access_token(db, params["token"][0]) is None
    with pytest.raises(Exception):
        rt.rotate_refresh_token(db, _cookie(response))


@pytest.mark.parametrize("endpoint", ["widget", "oidc_callback"])
def test_both_redirect_endpoints_open_a_session(db, user, monkeypatch, endpoint):
    class _Features:
        def is_enabled(self, _name):
            return True

    monkeypatch.setattr("app.services.feature_guards.get_feature_service", lambda: _Features())
    monkeypatch.setattr(auth_router, "_complete_telegram_login", lambda _db, _req, _tg, mini=False: user)
    if endpoint == "widget":
        monkeypatch.setattr(auth_router, "_get_telegram_auth_settings", lambda _db: ("bot", "name", 86400))
        monkeypatch.setattr(auth_router, "_legacy_login_enabled", lambda _db: True)
        monkeypatch.setattr(auth_router, "_verify_telegram_login", lambda *_a: (True, ""))
        monkeypatch.setattr(auth_router, "pop_state", lambda *_a, **_k: {})
        request = _request()
        request.scope["headers"] = [*request.scope["headers"], (b"cookie", b"tg_login_nonce=test-nonce")]
        response = auth_router.telegram_login_callback(request, db)
    else:
        monkeypatch.setattr(auth_router, "_get_telegram_oidc_settings", lambda _db: (True, "cid", "secret"))
        monkeypatch.setattr(auth_router, "pop_oidc_state", lambda _s: {"redirect_uri": "x", "code_verifier": "v"})
        monkeypatch.setattr(auth_router, "exchange_authorization_code", lambda **_k: {"id_token": "idt"})
        monkeypatch.setattr(auth_router, "verify_id_token", lambda *_a, **_k: {"sub": "777"})
        monkeypatch.setattr(auth_router, "telegram_id_from_claims", lambda _c: "777")
        request = _request()
        request.scope["query_string"] = b"code=c&state=s"
        request.scope["headers"] = [*request.scope["headers"], (b"cookie", b"tg_oidc_state=s")]
        response = auth_router.telegram_oidc_callback(request, db)

    params = parse_qs(urlsplit(response.headers["location"]).fragment)
    _assert_full_session(db, params["token"][0], params["session"][0], _cookie(response), "tg-alice")


def test_oidc_token_endpoint_returns_a_session_and_sets_the_cookie(db, user, monkeypatch):
    class _Features:
        def is_enabled(self, _name):
            return True

    monkeypatch.setattr("app.services.feature_guards.get_feature_service", lambda: _Features())
    monkeypatch.setattr(auth_router, "_get_telegram_oidc_settings", lambda _db: (True, "cid", "secret"))
    monkeypatch.setattr(auth_router, "verify_id_token", lambda *_a, **_k: {"sub": "777"})
    monkeypatch.setattr(auth_router, "telegram_id_from_claims", lambda _c: "777")
    monkeypatch.setattr(auth_router, "_complete_telegram_login", lambda _db, _req, _tg, mini=False: user)
    response = Response()

    result = auth_router.telegram_oidc_token(TelegramOidcTokenRequest(id_token="i" * 32), _request(), response, db)

    assert result.token_type == "bearer"
    _assert_full_session(db, result.access_token, result.web_session_id, _cookie(response), "tg-alice")


def test_complete_telegram_login_writes_login_success_audit(db, user, monkeypatch):
    from app.models import UserActionLog

    monkeypatch.setattr(settings, "audit_log_enabled", True)
    monkeypatch.setattr(auth_router.admin_notify_service, "send_login_success", lambda *_a, **_k: None)

    auth_router._complete_telegram_login(db, _request(), "777")

    row = db.query(UserActionLog).filter_by(action="login_success").one()
    assert row.user_id == user.id
    assert row.details == "telegram"


def test_legacy_widget_failures_redirect_to_login_with_reason(db, monkeypatch):
    class _Features:
        def is_enabled(self, _name):
            return True

    monkeypatch.setattr("app.services.feature_guards.get_feature_service", lambda: _Features())
    monkeypatch.setattr(auth_router, "_get_telegram_auth_settings", lambda _db: ("bot", "name", 300))
    monkeypatch.setattr(auth_router, "_legacy_login_enabled", lambda _db: True)
    monkeypatch.setattr(auth_router, "_verify_telegram_login", lambda *_a: (False, "Время Telegram авторизации истекло"))

    response = auth_router.telegram_login_callback(_request(), db)

    assert response.status_code == 302
    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["tg_error"] == ["Время Telegram авторизации истекло"]
    assert "#" not in response.headers["location"]


def test_legacy_widget_missing_nonce_redirects_without_session(db, monkeypatch):
    class _Features:
        def is_enabled(self, _name):
            return True

    monkeypatch.setattr("app.services.feature_guards.get_feature_service", lambda: _Features())
    monkeypatch.setattr(auth_router, "_get_telegram_auth_settings", lambda _db: ("bot", "name", 300))
    monkeypatch.setattr(auth_router, "_legacy_login_enabled", lambda _db: True)
    monkeypatch.setattr(auth_router, "_verify_telegram_login", lambda *_a: (True, ""))

    response = auth_router.telegram_login_callback(_request(), db)

    assert response.status_code == 302
    assert "tg_error" in parse_qs(urlsplit(response.headers["location"]).query)
    assert "token" not in response.headers["location"]
    assert db.query(ActiveWebSession).count() == 0


def test_passkey_rename_and_backup_regeneration_are_audited(db, user, monkeypatch):
    from types import SimpleNamespace

    from app.models import UserActionLog
    from app.schemas import PasskeyRenameRequest, TwoFADisableRequest

    monkeypatch.setattr(settings, "audit_log_enabled", True)
    monkeypatch.setattr(auth_router.webauthn_service, "rename_passkey", lambda *_a: SimpleNamespace(id=5))
    monkeypatch.setattr(auth_router, "require_sensitive_reauth", lambda *_a, **_k: None)
    monkeypatch.setattr(auth_router, "require_valid_totp", lambda *_a, **_k: None)
    user.totp_enabled = True

    auth_router.passkey_rename(5, PasskeyRenameRequest(nickname="phone"), _request(), user, db)
    auth_router.twofa_regenerate_backup(
        TwoFADisableRequest(code="123456"), _request(), user, db, "token"
    )

    actions = {row.action for row in db.query(UserActionLog).all()}
    assert {"passkey_rename", "twofa_regenerate_backup"} <= actions
