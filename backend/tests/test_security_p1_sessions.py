"""Regression tests for p1-sessions security findings (2.27.2 security audit)."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import bcrypt
import pyotp
import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app import auth as app_auth
from app import database as database_module
from app.auth import (
    create_access_token,
    create_user_access_token,
    get_active_user_from_access_token,
    get_password_hash,
)
from app.config import get_settings
from app.database import Base, get_db
from app.models import ActiveWebSession, RefreshToken, User, UserActionLog, UserRole, WebAuthnCredential
from app.routers import auth as auth_router
from app.routers import me as me_router
from app.routers import session as session_router
from app.routers import settings_cloudflare
from app.routers import users as users_router
from app.routers.tg_mini import me_configs
from app.routers.tg_mini.helpers import SendConfigV2Request
from app.schemas import (
    Login2FARequired,
    UserProvisionedCreate,
    UserUpdate,
)
from app.services import ip_restriction as ip_restriction_module
from app.services import totp_service
from app.services import webauthn_service as webauthn_module
from app.services.active_web_session import active_web_session_service
from app.services.auth_rate_limit import AuthRateLimitService
from app.services.client_portal import sync_portal_domain_after_restore
from app.services.env_file import EnvFileService
from app.services.refresh_token import create_refresh_token
from app.services.stream_ticket import redeem_stream_ticket, issue_stream_ticket

settings = get_settings()


def _http_request(
    *,
    path: str = "/api/auth/login/json",
    method: str = "POST",
    client_ip: str = "10.0.0.9",
    headers: list[tuple[bytes, bytes]] | None = None,
) -> Request:
    hdrs = [(b"user-agent", b"pytest")]
    if headers:
        hdrs.extend(headers)
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": hdrs,
            "client": (client_ip, 50000),
            "query_string": b"",
            "scheme": "http",
            "server": ("testserver", 80),
        }
    )


@pytest.fixture
def mem_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _add_user(db, username: str, *, role: UserRole = UserRole.user, password_hash: str = "x", **kwargs) -> User:
    user = User(
        username=username,
        password_hash=password_hash,
        role=role,
        is_active=True,
        **kwargs,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# ---------------------------------------------------------------------------
# SEC-auth-F2: successful login of own account must not reset attacker counters
# ---------------------------------------------------------------------------


def test_successful_login_of_other_account_does_not_reset_ip_failures_and_captcha(mem_db, monkeypatch):
    current_settings = get_settings()
    monkeypatch.setattr(current_settings, "auth_rate_limit_enabled", True)
    monkeypatch.setattr(current_settings, "auth_rate_limit_backend", "memory")
    monkeypatch.setattr(current_settings, "auth_rate_limit_max_attempts", 5)
    monkeypatch.setattr(current_settings, "auth_rate_limit_window_seconds", 300)
    monkeypatch.setattr(auth_router, "auth_rate_limit_service", AuthRateLimitService())
    monkeypatch.setattr(auth_router.settings, "audit_log_enabled", False)
    monkeypatch.setattr(auth_router.admin_notify_service, "send_login_success", lambda *_a, **_k: None)
    monkeypatch.setattr(auth_router.admin_notify_service, "send_login_failed", lambda *_a, **_k: None)
    ip_restriction_module.LOGIN_ATTEMPTS.clear()

    _add_user(mem_db, "victim", role=UserRole.admin, password_hash="x")
    _add_user(mem_db, "attacker", role=UserRole.user, password_hash=get_password_hash("Attacker-pass-1"))

    ip = "10.1.2.3"
    req = _http_request(client_ip=ip)
    for _ in range(2):
        with pytest.raises(HTTPException) as exc:
            auth_router._login_with_checks(mem_db, req, "victim", "wrong", response=Response())
        assert exc.value.status_code == 401
    assert ip_restriction_module.ip_restriction_service.login_needs_captcha(ip) is False

    # The attacker logs into their own account from the same IP.
    result = auth_router._login_with_checks(mem_db, req, "attacker", "Attacker-pass-1", response=Response())
    assert not isinstance(result, Login2FARequired)

    # The victim's failure counter and captcha threshold must survive.
    with pytest.raises(HTTPException) as exc:
        auth_router._login_with_checks(mem_db, req, "victim", "wrong", response=Response())
    assert exc.value.status_code == 401
    assert ip_restriction_module.ip_restriction_service.login_needs_captcha(ip) is True

    with pytest.raises(HTTPException) as exc:
        auth_router._login_with_checks(mem_db, req, "victim", "wrong", response=Response())
    assert exc.value.status_code == 400

    monkeypatch.setattr(auth_router.captcha_service, "verify", lambda *_a, **_k: True)
    for _ in range(2):
        with pytest.raises(HTTPException) as exc:
            auth_router._login_with_checks(
                mem_db, req, "victim", "wrong", captcha_id="cid", captcha_text="code", response=Response()
            )
        assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc:
        auth_router._login_with_checks(
            mem_db, req, "victim", "wrong", captcha_id="cid", captcha_text="code", response=Response()
        )
    assert exc.value.status_code == 429


# ---------------------------------------------------------------------------
# SEC-auth-F3: deleted user's old tokens must not revive on same-username account
# ---------------------------------------------------------------------------


def test_deleted_user_tokens_rejected_after_same_username_recreation(mem_db, monkeypatch):
    from app.auth import _get_active_user_from_tg_mini_token, create_tg_mini_token

    monkeypatch.setattr(users_router.settings, "audit_log_enabled", False)
    monkeypatch.setattr(users_router.admin_notify_service, "send_user_delete", lambda *_a, **_k: None)
    admin = _add_user(mem_db, "admin", role=UserRole.admin)
    alice = _add_user(mem_db, "alice", role=UserRole.user)
    old_access = create_user_access_token(alice, session_id="sess-old")
    old_legacy = create_access_token({"sub": "alice", "role": "user", "tv": 0})
    mem_db.add(ActiveWebSession(session_id="sess-old", username="alice", last_seen_at=datetime.utcnow()))
    mem_db.commit()

    result = users_router._delete_user_core(
        mem_db,
        alice,
        admin,
        _http_request(path="/api/users/2"),
        delete_configs=False,
    )
    assert result[0] == "alice"

    new_alice = User(
        username="alice",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="999",
    )
    mem_db.add(new_alice)
    mem_db.commit()
    mem_db.refresh(new_alice)

    assert get_active_user_from_access_token(mem_db, old_access) is None
    assert get_active_user_from_access_token(mem_db, old_legacy) is None
    assert _get_active_user_from_tg_mini_token(mem_db, create_tg_mini_token("alice", "999")) is None
    # A fresh token for the new account still works.
    assert get_active_user_from_access_token(mem_db, create_user_access_token(new_alice)).id == new_alice.id


# ---------------------------------------------------------------------------
# SEC-auth-F4: revoked session invalidates stream tickets and live streams
# ---------------------------------------------------------------------------


def test_stream_ticket_of_revoked_session_is_rejected(mem_db):
    admin = _add_user(mem_db, "admin", role=UserRole.admin)
    mem_db.add(ActiveWebSession(session_id="sess-ticket", username="admin", last_seen_at=datetime.utcnow()))
    mem_db.commit()
    token = create_user_access_token(admin, session_id="sess-ticket")

    app = FastAPI()
    app.include_router(session_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: mem_db
    client = TestClient(app)
    ok = client.post(
        "/api/stream-ticket",
        json={"stream": "monitoring"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert ok.status_code == 200
    ticket = ok.json()["ticket"]

    active_web_session_service.revoke_session(mem_db, "sess-ticket")

    assert redeem_stream_ticket(mem_db, ticket, "monitoring") is None


def test_monitoring_stream_closes_after_session_revocation(tmp_path, monkeypatch):
    from app.routers import monitoring

    engine = create_engine(
        f"sqlite:///{tmp_path / 'stream.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as db:
        admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
        db.add(admin)
        db.commit()
        db.add(ActiveWebSession(session_id="sess-stream", username="admin", last_seen_at=datetime.utcnow()))
        db.commit()
        token = create_user_access_token(admin, session_id="sess-stream")

    app = FastAPI()
    app.include_router(session_router.router, prefix="/api")

    def _get_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = _get_db
    ok = TestClient(app).post(
        "/api/stream-ticket",
        json={"stream": "monitoring"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert ok.status_code == 200
    ticket = ok.json()["ticket"]

    class _Overview:
        def model_dump(self, mode: str = "json") -> dict:
            return {"ok": True}

    monkeypatch.setattr(monitoring, "SessionLocal", factory)
    monkeypatch.setattr(monitoring, "_build_monitoring_overview", lambda *_a, **_k: _Overview())
    monkeypatch.setattr(monitoring, "_stream_interval_seconds", lambda: 0)

    async def _fake_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(monitoring.asyncio, "sleep", _fake_sleep)

    class _Request:
        async def is_disconnected(self) -> bool:
            return False

    async def _run():
        response = monitoring.monitoring_stream(_Request(), ticket=ticket, scope="node", ha_mode="dedupe")
        generator = response.body_iterator
        first = await asyncio.wait_for(generator.__anext__(), 2)
        assert first.startswith("data:")
        with factory() as db:
            active_web_session_service.revoke_session(db, "sess-stream")
        try:
            second = await asyncio.wait_for(generator.__anext__(), 2)
        except StopAsyncIteration:
            second = None
        await generator.aclose()
        return second

    try:
        assert asyncio.run(_run()) is None
    finally:
        engine.dispose()


def test_stream_access_revalidation_checks_role_and_session(mem_db):
    from app.services.stream_ticket import stream_access_allowed, stream_ticket_context

    admin = _add_user(mem_db, "admin2", role=UserRole.admin)
    mem_db.add(ActiveWebSession(session_id="sess-reval", username="admin2", last_seen_at=datetime.utcnow()))
    mem_db.commit()
    ticket = issue_stream_ticket(admin, "monitoring", session_id="sess-reval")
    user = redeem_stream_ticket(mem_db, ticket, "monitoring")
    assert user is not None
    ctx = stream_ticket_context(user)
    assert stream_access_allowed(mem_db, ctx, require_admin=True) is True

    admin.role = UserRole.user
    mem_db.commit()
    assert stream_access_allowed(mem_db, ctx, require_admin=True) is False

    admin.role = UserRole.admin
    mem_db.commit()
    active_web_session_service.revoke_session(mem_db, "sess-reval")
    assert stream_access_allowed(mem_db, ctx, require_admin=True) is False


# ---------------------------------------------------------------------------
# SEC-auth-F5: active session cleanup must not delete revocable sessions early
# ---------------------------------------------------------------------------


def test_cleanup_keeps_unrevoked_sessions_with_live_access_token_or_refresh_family(mem_db):
    user = _add_user(mem_db, "admin", role=UserRole.admin)
    now = datetime.utcnow()
    mem_db.add_all(
        [
            ActiveWebSession(
                session_id="sess-idle",
                username="admin",
                created_at=now - timedelta(minutes=10),
                last_seen_at=now - timedelta(minutes=10),
                revoked_at=None,
            ),
            ActiveWebSession(
                session_id="sess-refresh",
                username="admin",
                created_at=now - timedelta(days=2),
                last_seen_at=now - timedelta(days=2),
                revoked_at=None,
            ),
        ]
    )
    mem_db.commit()
    raw, row = create_refresh_token(mem_db, user, family_id="sess-refresh")
    assert row.revoked is False and raw

    active_web_session_service.cleanup_stale_active_web_sessions(mem_db, now=now)
    active_web_session_service.cleanup_stale_for_nightly(mem_db)

    assert mem_db.query(ActiveWebSession).filter_by(session_id="sess-idle").count() == 1
    assert mem_db.query(ActiveWebSession).filter_by(session_id="sess-refresh").count() == 1


def test_touch_after_idle_keeps_its_own_session_row(mem_db, monkeypatch):
    now = datetime.utcnow()
    mem_db.add(
        ActiveWebSession(
            session_id="sess-touch",
            username="alice",
            created_at=now - timedelta(minutes=10),
            last_seen_at=now - timedelta(minutes=10),
            revoked_at=None,
        )
    )
    mem_db.commit()

    active_web_session_service.touch_active_web_session(
        mem_db,
        "alice",
        request=_http_request(path="/api/configs", method="GET"),
        session_id="sess-touch",
        force=True,
    )

    assert mem_db.query(ActiveWebSession).filter_by(session_id="sess-touch").count() == 1


def test_logout_revokes_access_token_when_session_tracking_is_disabled(mem_db, monkeypatch):
    monkeypatch.setattr(settings, "active_web_session_tracking_enabled", False)
    admin = _add_user(mem_db, "admin", role=UserRole.admin)
    token = create_user_access_token(admin, session_id="sess-untracked")
    assert get_active_user_from_access_token(mem_db, token).id == admin.id

    request = _http_request(
        path="/api/auth/logout",
        headers=[(b"authorization", f"Bearer {token}".encode())],
    )
    auth_router.logout(request, Response(), mem_db)

    assert get_active_user_from_access_token(mem_db, token) is None


# ---------------------------------------------------------------------------
# SEC-auth-F6: disabling panel_login_enabled revokes refresh tokens
# ---------------------------------------------------------------------------


def test_disable_panel_login_revokes_refresh_tokens_permanently(mem_db, monkeypatch):
    monkeypatch.setattr(users_router.settings, "audit_log_enabled", False)
    admin = _add_user(mem_db, "admin", role=UserRole.admin)
    ivan = _add_user(mem_db, "ivan", role=UserRole.user)
    raw, _ = create_refresh_token(mem_db, ivan, family_id="sess-ivan")

    users_router.update_user(
        ivan.id,
        UserUpdate(panel_login_enabled=False),
        _http_request(path=f"/api/users/{ivan.id}", method="PATCH"),
        db=mem_db,
        current_user=admin,
    )
    mem_db.expire_all()
    rows = mem_db.query(RefreshToken).filter_by(user_id=ivan.id).all()
    assert rows and all(row.revoked for row in rows)

    users_router.update_user(
        ivan.id,
        UserUpdate(panel_login_enabled=True),
        _http_request(path=f"/api/users/{ivan.id}", method="PATCH"),
        db=mem_db,
        current_user=admin,
    )
    request = _http_request(
        path="/api/auth/refresh",
        headers=[(b"cookie", f"{settings.refresh_token_cookie_name}={raw}".encode())],
    )
    result = auth_router.refresh_token(request, Response(), mem_db)
    assert getattr(result, "status_code", 200) == 401


# ---------------------------------------------------------------------------
# SEC-auth-F7: sensitive 2FA/passkey changes require fresh re-authentication
# ---------------------------------------------------------------------------


def _auth_test_client(db) -> TestClient:
    app = FastAPI()
    app.include_router(auth_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def test_twofa_setup_denied_for_old_session_without_password_or_fresh_login(mem_db, monkeypatch):
    monkeypatch.setattr(auth_router.settings, "audit_log_enabled", False)
    user = _add_user(mem_db, "alice", role=UserRole.admin, password_hash=get_password_hash("Secret-123"))
    old_token = create_access_token({"sub": user.username, "role": "admin", "tv": 0})
    client = _auth_test_client(mem_db)

    response = client.post("/api/auth/2fa/setup", headers={"Authorization": f"Bearer {old_token}"})

    assert response.status_code == 400
    assert response.json().get("secret") is None


def test_twofa_setup_accepts_current_password_and_fresh_login(mem_db, monkeypatch):
    monkeypatch.setattr(auth_router.settings, "audit_log_enabled", False)
    user = _add_user(mem_db, "alice", role=UserRole.admin, password_hash=get_password_hash("Secret-123"))
    old_token = create_access_token({"sub": user.username, "role": "admin", "tv": 0})
    client = _auth_test_client(mem_db)

    with_password = client.post(
        "/api/auth/2fa/setup",
        json={"current_password": "Secret-123"},
        headers={"Authorization": f"Bearer {old_token}"},
    )
    assert with_password.status_code == 200
    assert with_password.json()["secret"]

    # A passwordless account (unknown random hash) can use a fresh login token.
    unknown = _add_user(
        mem_db,
        "telegram_only",
        role=UserRole.admin,
        password_hash=get_password_hash("unrelated-random-secret"),
    )
    fresh = auth_router._issue_token_pair(unknown, mem_db)
    fresh_setup = client.post(
        "/api/auth/2fa/setup",
        headers={"Authorization": f"Bearer {fresh.access_token}"},
    )
    assert fresh_setup.status_code == 200
    assert fresh_setup.json()["secret"]


def test_twofa_disable_with_current_totp_works_for_old_session(mem_db, monkeypatch):
    monkeypatch.setattr(auth_router.settings, "audit_log_enabled", False)
    secret = pyotp.random_base32()
    user = _add_user(
        mem_db,
        "totp_user",
        role=UserRole.admin,
        password_hash="x",
        totp_enabled=True,
        totp_secret_encrypted=totp_service.encrypt_totp_secret(secret),
        totp_backup_codes_encrypted=totp_service.encrypt_backup_codes(["AAAAAAAA"]),
    )
    old_token = create_access_token({"sub": user.username, "role": "admin", "tv": 0})
    code = pyotp.TOTP(secret).now()
    client = _auth_test_client(mem_db)

    response = client.post(
        "/api/auth/2fa/disable",
        json={"code": code},
        headers={"Authorization": f"Bearer {old_token}"},
    )

    assert response.status_code == 200


def test_passkey_registration_denied_for_old_session_without_reauth(mem_db, monkeypatch):
    monkeypatch.setattr(auth_router.settings, "audit_log_enabled", False)
    user = _add_user(mem_db, "alice", role=UserRole.admin, password_hash="x")
    old_token = create_access_token({"sub": user.username, "role": "admin", "tv": 0})
    monkeypatch.setattr(
        auth_router.webauthn_service,
        "registration_options",
        lambda *_a, **_k: {"challenge": "x"},
    )
    monkeypatch.setattr(
        auth_router.webauthn_service,
        "registration_verify",
        lambda *_a, **_k: SimpleNamespace(
            id=1,
            nickname="key",
            created_at=datetime.utcnow(),
            last_used_at=None,
        ),
    )
    client = _auth_test_client(mem_db)
    headers = {"Authorization": f"Bearer {old_token}"}

    options = client.post("/api/auth/passkeys/register/options", headers=headers)
    verify = client.post(
        "/api/auth/passkeys/register/verify",
        json={"credential": {}, "session_key": "sk", "nickname": "key"},
        headers=headers,
    )

    assert options.status_code == 400
    assert verify.status_code == 400


def _totp_user(db, secret: str, **kwargs) -> User:
    return _add_user(
        db,
        "totp_user",
        role=UserRole.admin,
        totp_enabled=True,
        totp_secret_encrypted=totp_service.encrypt_totp_secret(secret),
        **kwargs,
    )


def _old_token_headers(user: User) -> dict[str, str]:
    token = create_access_token({"sub": user.username, "uid": user.id, "role": "admin", "tv": 0})
    return {"Authorization": f"Bearer {token}"}


def _add_passkey(db, user: User) -> WebAuthnCredential:
    row = WebAuthnCredential(user_id=user.id, credential_id="AAAA", public_key="AAAA", sign_count=0, nickname="key")
    db.add(row)
    db.commit()
    return row


def test_passkey_delete_requires_reauth(mem_db, monkeypatch):
    monkeypatch.setattr(auth_router.settings, "audit_log_enabled", False)
    user = _add_user(mem_db, "alice", role=UserRole.admin, password_hash=get_password_hash("Secret-123"))
    url = f"/api/auth/passkeys/{_add_passkey(mem_db, user).id}"
    client = _auth_test_client(mem_db)
    headers = _old_token_headers(user)

    assert client.delete(url, headers=headers).status_code == 400
    assert client.request("DELETE", url, headers=headers, json={"current_password": "nope"}).status_code == 400
    assert mem_db.query(WebAuthnCredential).count() == 1
    assert client.request("DELETE", url, headers=headers, json={"current_password": "Secret-123"}).status_code == 200
    assert mem_db.query(WebAuthnCredential).count() == 0


def test_totp_guesses_in_profile_are_limited(mem_db, monkeypatch):
    monkeypatch.setattr(auth_router.settings, "audit_log_enabled", False)
    monkeypatch.setattr(totp_service, "auth_rate_limit_service", AuthRateLimitService())
    secret = pyotp.random_base32()
    user = _totp_user(mem_db, secret)
    client = _auth_test_client(mem_db)

    def disable(code: str) -> int:
        return client.post("/api/auth/2fa/disable", json={"code": code}, headers=_old_token_headers(user)).status_code

    assert [disable("not-a-code") for _ in range(settings.auth_rate_limit_max_attempts)] == [
        400
    ] * settings.auth_rate_limit_max_attempts
    assert disable(pyotp.TOTP(secret).now()) == 429
    mem_db.refresh(user)
    assert user.totp_enabled is True


def test_passkey_options_release_the_database_before_storing_the_challenge(mem_db, monkeypatch):
    """The challenge goes through another connection: an open write transaction here would block it."""
    secret = pyotp.random_base32()
    user = _totp_user(mem_db, secret)
    in_transaction: list[bool] = []

    def options(db, *_a):
        in_transaction.append(db.connection().connection.in_transaction)
        return {"challenge": "x"}

    monkeypatch.setattr(auth_router.webauthn_service, "registration_options", options)

    response = _auth_test_client(mem_db).post(
        "/api/auth/passkeys/register/options",
        json={"totp_code": pyotp.TOTP(secret).now()},
        headers=_old_token_headers(user),
    )

    assert response.status_code == 200
    assert in_transaction == [False]


def test_bad_passkey_answer_is_refused_counted_and_logged(mem_db, monkeypatch):
    monkeypatch.setattr(auth_router.settings, "audit_log_enabled", True)
    limiter = AuthRateLimitService()
    failures: list[str] = []
    monkeypatch.setattr(limiter, "record_failure", failures.append)
    monkeypatch.setattr(auth_router, "auth_rate_limit_service", limiter)
    monkeypatch.setattr(webauthn_module, "_pop_challenge", lambda *_a, **_k: b"challenge")
    user = _add_user(mem_db, "alice", role=UserRole.admin)
    _add_passkey(mem_db, user)
    monkeypatch.setattr(auth_router, "_user_from_2fa_token", lambda *_a: user)

    response = _auth_test_client(mem_db).post(
        "/api/auth/login/passkey/verify",
        json={"temp_token": "t", "session_key": "s", "credential": {"id": "AAAA", "rawId": "AAAA"}},
    )

    assert response.status_code == 401
    assert len(failures) == 1
    assert mem_db.query(UserActionLog).filter_by(action="passkey_login_failed").count() == 1


# ---------------------------------------------------------------------------
# SEC-auth-F8: TOTP replay and atomic backup-code consumption
# ---------------------------------------------------------------------------


def test_totp_code_cannot_be_replayed_within_valid_window(monkeypatch):
    secret = pyotp.random_base32()
    encrypted = totp_service.encrypt_totp_secret(secret)
    user = User(
        id=1,
        username="totp",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        totp_enabled=True,
        totp_secret_encrypted=encrypted,
    )
    fixed = datetime.now()
    monkeypatch.setattr(totp_service, "_now", lambda: fixed, raising=False)
    code = pyotp.TOTP(secret).at(int(fixed.timestamp()))

    assert totp_service.verify_totp_code(user, code) is True
    assert totp_service.verify_totp_code(user, code) is False

    next_time = fixed + timedelta(seconds=30)
    monkeypatch.setattr(totp_service, "_now", lambda: next_time, raising=False)
    next_code = pyotp.TOTP(secret).at(int(next_time.timestamp()))
    assert totp_service.verify_totp_code(user, next_code) is True


def test_backup_code_consumed_atomically_across_sessions(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'totp.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    secret = pyotp.random_base32()
    with factory() as s1:
        row = User(
            username="u",
            password_hash="x",
            role=UserRole.admin,
            is_active=True,
            totp_enabled=True,
            totp_secret_encrypted=totp_service.encrypt_totp_secret(secret),
            totp_backup_codes_encrypted=totp_service.encrypt_backup_codes(["AAAA1111", "BBBB2222"]),
        )
        s1.add(row)
        s1.commit()
        s1.refresh(row)
        user_id = row.id

    s1 = factory()
    s2 = factory()
    try:
        u1 = s1.get(User, user_id)
        u2 = s2.get(User, user_id)
        s2.commit()  # end read transaction; keep the pre-consume attribute snapshot
        assert totp_service.verify_totp_code(u1, "AAAA1111") is True
        s1.commit()
        assert totp_service.verify_totp_code(u2, "AAAA1111") is False
    finally:
        s1.close()
        s2.close()
        engine.dispose()


def test_totp_last_used_step_migration_is_idempotent(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'migrate.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(64))"))
    monkeypatch.setattr(database_module, "engine", engine)
    try:
        database_module._migrate_user_totp_last_used_step()
        database_module._migrate_user_totp_last_used_step()
        cols = {c["name"] for c in inspect(engine).get_columns("users")}
        assert "totp_last_used_step" in cols
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# SEC-auth-F9: unknown username still costs bcrypt work
# ---------------------------------------------------------------------------


def test_authenticate_unknown_user_runs_bcrypt(mem_db, monkeypatch):
    calls: list[tuple[bytes, bytes]] = []

    def fake_checkpw(password: bytes, hashed: bytes) -> bool:
        calls.append((password, hashed))
        return False

    monkeypatch.setattr(bcrypt, "checkpw", fake_checkpw)

    assert app_auth.authenticate_user(mem_db, "no-such-user", "whatever") is None
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# SEC-auth-F13: provisioned user follows require_password_change policy
# ---------------------------------------------------------------------------


def test_provisioned_user_gets_must_change_password_when_policy_enabled(mem_db, monkeypatch):
    from app.services.self_service import set_self_service_limits

    admin = _add_user(mem_db, "admin", role=UserRole.admin)
    set_self_service_limits(mem_db, require_password_change=True)
    monkeypatch.setattr(users_router.settings, "audit_log_enabled", False)
    monkeypatch.setattr(users_router, "assert_client_base_name_valid", lambda base: base)
    monkeypatch.setattr(users_router, "assert_name_not_reserved_by_other_user", lambda *_a, **_k: None)
    monkeypatch.setattr(
        users_router, "validate_plan_nodes", lambda _db, ids: [SimpleNamespace(id=i) for i in ids]
    )
    monkeypatch.setattr(users_router, "_validate_protocols", lambda protocols: protocols)
    monkeypatch.setattr(users_router, "recompute_provision_state", lambda _db, _user: "pending")
    monkeypatch.setattr(
        users_router, "enqueue_user_provision", lambda *_a, **_k: SimpleNamespace(id="task-1")
    )
    payload = UserProvisionedCreate(
        username="petr",
        client_base_name="petr",
        node_ids=[1],
        protocols=["wireguard"],
        config_count=1,
        panel_login_enabled=True,
        password="Given-by-admin-1",
    )

    users_router.create_provisioned_user(payload, _http_request(path="/api/users/provisioned"), db=mem_db, admin=admin)

    created = mem_db.query(User).filter(User.username == "petr").one()
    assert created.must_change_password is True


# ---------------------------------------------------------------------------
# SEC-authz-F3: qr_downloads gates panel download and Mini App send
# ---------------------------------------------------------------------------


def test_qr_downloads_gate_closes_panel_download_and_tg_mini_send(mem_db, monkeypatch):
    owner = _add_user(mem_db, "owner", role=UserRole.user, telegram_id="777")
    def disabled():
        return SimpleNamespace(is_enabled=lambda key: key != "qr_downloads")

    monkeypatch.setattr(users_router, "get_feature_service", disabled, raising=False)
    monkeypatch.setattr(me_configs, "get_feature_service", disabled, raising=False)

    with pytest.raises(HTTPException) as download_exc:
        users_router.config_download(
            user_id=owner.id,
            config_id=1,
            path="alice.ovpn",
            db=mem_db,
            current_user=owner,
        )
    assert download_exc.value.status_code == 403

    with pytest.raises(HTTPException) as send_exc:
        me_configs.me_send_config(
            config_id=1,
            payload=SendConfigV2Request(path="alice.ovpn"),
            current_user=owner,
            db=mem_db,
        )
    assert send_exc.value.status_code == 403


# ---------------------------------------------------------------------------
# SEC-authz-F4: admin cannot disable own panel login
# ---------------------------------------------------------------------------


def test_admin_cannot_disable_own_panel_login(mem_db):
    admin = _add_user(mem_db, "admin", role=UserRole.admin, panel_login_enabled=True)

    with pytest.raises(HTTPException) as exc:
        users_router.update_user(
            admin.id,
            UserUpdate(panel_login_enabled=False),
            _http_request(path=f"/api/users/{admin.id}", method="PATCH"),
            db=mem_db,
            current_user=admin,
        )

    assert exc.value.status_code == 400
    mem_db.refresh(admin)
    assert admin.panel_login_enabled is True


# ---------------------------------------------------------------------------
# SEC-authz-F5: cloudflare proxy endpoints respect vpn_network module
# ---------------------------------------------------------------------------


def test_cloudflare_proxy_endpoints_require_vpn_network(mem_db, monkeypatch):
    from app.services import cloudflare_proxy_settings as cf_service

    state = {
        "enabled": False,
        "origin_lock_enabled": False,
        "auto_update": True,
        "interval_days": 7,
        "last_success_at": None,
        "last_hash": None,
        "last_error": None,
    }
    admin = _add_user(mem_db, "admin", role=UserRole.admin)
    monkeypatch.setattr(
        settings_cloudflare,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: key != "vpn_network"),
        raising=False,
    )
    monkeypatch.setattr(cf_service, "get_cloudflare_proxy_state", lambda _db: dict(state))
    monkeypatch.setattr(cf_service, "set_cloudflare_proxy_flags", lambda _db, **_kw: dict(state))
    monkeypatch.setattr(cf_service, "regenerate_panel_nginx_for_cloudflare_proxy", lambda: None)
    monkeypatch.setattr(
        cf_service,
        "refresh_cloudflare_ips",
        lambda _db, force=False: {
            "success": True,
            "applied": False,
            "forced": force,
            "changed": False,
            "hash": None,
            "message": "ok",
            "error": None,
            "state": dict(state),
        },
    )

    with pytest.raises(HTTPException) as get_exc:
        settings_cloudflare.get_cloudflare_proxy_settings(db=mem_db, _=admin)
    assert get_exc.value.status_code == 403

    with pytest.raises(HTTPException) as patch_exc:
        settings_cloudflare.update_cloudflare_proxy_settings(
            settings_cloudflare.CloudflareProxySettingsUpdate(auto_update=True),
            request=None,
            db=mem_db,
            _=admin,
        )
    assert patch_exc.value.status_code == 403

    with pytest.raises(HTTPException) as refresh_exc:
        settings_cloudflare.refresh_cloudflare_proxy(
            settings_cloudflare.CloudflareProxyRefreshRequest(force=False),
            db=mem_db,
            _=admin,
        )
    assert refresh_exc.value.status_code == 403


# ---------------------------------------------------------------------------
# SEC-authz-F7: /api/me/plan-configs respects user_provisioning module
# ---------------------------------------------------------------------------


def test_me_plan_configs_require_user_provisioning(mem_db, monkeypatch):
    owner = _add_user(
        mem_db,
        "owner",
        role=UserRole.user,
        client_base_name="owner",
        plan_config_indexes="[1]",
        desired_protocols='["wireguard"]',
        can_create_configs=True,
        can_manage_configs=True,
    )
    monkeypatch.setattr(
        me_router,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: key != "user_provisioning"),
        raising=False,
    )
    monkeypatch.setattr(me_router, "enforce_user_can_create_config", lambda *_a, **_k: None, raising=False)
    monkeypatch.setattr(me_router, "plan_add_index", lambda _db, _user: 2, raising=False)
    monkeypatch.setattr(me_router, "plan_remove_index", lambda *_a, **_k: None, raising=False)
    monkeypatch.setattr(
        me_router,
        "enqueue_user_provision",
        lambda *_a, **_k: SimpleNamespace(id="task-1"),
        raising=False,
    )

    with pytest.raises(HTTPException) as add_exc:
        me_router.add_me_plan_config(db=mem_db, current_user=owner)
    assert add_exc.value.status_code == 403

    with pytest.raises(HTTPException) as remove_exc:
        me_router.remove_me_plan_config(index=1, confirm_deletions=False, db=mem_db, current_user=owner)
    assert remove_exc.value.status_code == 403


# ---------------------------------------------------------------------------
# SEC-OPS-F1 / SEC-OPS-F7: env file validation and last-wins reads
# ---------------------------------------------------------------------------


def test_env_file_rejects_newlines_in_values(tmp_path: Path):
    path = tmp_path / ".env"
    path.write_text("A=1\nB=2\n", encoding="utf-8")
    service = EnvFileService(path)

    with pytest.raises(ValueError):
        service.set_env_value("PORTAL_DOMAIN", "x\nSECRET_KEY=injected")
    with pytest.raises(ValueError):
        service.set_env_value("PORTAL_DOMAIN", "x\rSECRET_KEY=injected")
    assert path.read_text(encoding="utf-8") == "A=1\nB=2\n"


def test_restore_portal_domain_does_not_inject_env_keys(tmp_path: Path):
    db_path = tmp_path / "adminpanel.db"
    env_path = tmp_path / ".env"
    env_path.write_text("PORTAL_DOMAIN=old.example.com\nSECRET_KEY=orig\n", encoding="utf-8")
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE app_settings (id INTEGER PRIMARY KEY, key TEXT UNIQUE, value TEXT)"
        )
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?)",
            ("portal_domain", "portal.example.com\nSECRET_KEY=injected\nAPP_ENV=development"),
        )
        conn.commit()
    finally:
        conn.close()

    meta = sync_portal_domain_after_restore(db_path=db_path, env_path=env_path)

    content = env_path.read_text(encoding="utf-8")
    assert "SECRET_KEY=injected" not in content
    assert "SECRET_KEY=orig" in content
    assert meta["portal_domain"] is None


def test_env_file_get_env_value_last_assignment_wins(tmp_path: Path):
    path = tmp_path / ".env"
    path.write_text("MY_KEY=first\n# comment\nMY_KEY=second\n", encoding="utf-8")

    assert EnvFileService(path).get_env_value("MY_KEY") == "second"


def test_cloudflare_lock_is_refused_from_outside_cloudflare(mem_db, monkeypatch):
    from app.services import cloudflare_proxy_settings as cf_service

    state = {"enabled": True, "origin_lock_enabled": False}
    monkeypatch.setattr(settings_cloudflare, "_require_vpn_network_feature", lambda: None)
    monkeypatch.setattr(cf_service, "get_cloudflare_proxy_state", lambda _db: dict(state))
    monkeypatch.setattr(cf_service, "has_valid_origin_allow_snippet", lambda: True)

    with pytest.raises(HTTPException) as exc:
        settings_cloudflare.update_cloudflare_proxy_settings(
            settings_cloudflare.CloudflareProxySettingsUpdate(origin_lock_enabled=True),
            request=SimpleNamespace(headers={}),
            db=mem_db,
            _=None,
        )
    assert exc.value.status_code == 409
