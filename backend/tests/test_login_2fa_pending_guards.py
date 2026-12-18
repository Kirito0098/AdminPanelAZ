"""Security L-01: pending 2FA tokens must not survive panel-login disable or token_version bump."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import create_2fa_pending_token, get_password_hash
from app.config import get_settings
from app.database import Base, get_db
from app.models import User, UserRole
from app.routers import auth as auth_router

settings = get_settings()


@pytest.fixture
def db_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    db.add(
        User(
            username="alice",
            password_hash=get_password_hash("Alice-pass-123"),
            role=UserRole.user,
            is_active=True,
            totp_enabled=True,
            panel_login_enabled=True,
        )
    )
    db.commit()
    db.close()
    yield factory
    engine.dispose()


@pytest.fixture
def client(db_factory, monkeypatch):
    monkeypatch.setattr(auth_router, "verify_totp_code", lambda _user, _code: True)
    monkeypatch.setattr(auth_router.admin_notify_service, "send_login_success", lambda *_a, **_k: None)
    monkeypatch.setattr(auth_router.settings, "audit_log_enabled", False)
    app = FastAPI()
    app.include_router(auth_router.router, prefix="/api")

    def _get_db():
        db = db_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _get_db
    return TestClient(app)


def _pending_token(db_factory, username: str = "alice") -> str:
    with db_factory() as db:
        user = db.query(User).filter(User.username == username).one()
        return create_2fa_pending_token(
            user.username,
            user_id=user.id,
            token_version=user.token_version or 0,
        )


def _legacy_pending_token(db_factory) -> str:
    with db_factory() as db:
        user = db.query(User).filter(User.username == "alice").one()
        return jwt.encode(
            {
                "sub": user.username,
                "exp": datetime.utcnow() + timedelta(minutes=5),
                "type": "2fa_pending",
            },
            settings.secret_key,
            algorithm=settings.algorithm,
        )


@pytest.mark.parametrize(
    "change",
    ["current", "panel_login_disabled", "token_version_bumped", "legacy_without_tv"],
)
def test_pending_token_is_validated_against_current_user_state(client, db_factory, change):
    if change == "legacy_without_tv":
        temp_token = _legacy_pending_token(db_factory)
    else:
        temp_token = _pending_token(db_factory)
    if change in ("panel_login_disabled", "token_version_bumped"):
        with db_factory() as db:
            user = db.query(User).filter(User.username == "alice").one()
            if change == "panel_login_disabled":
                user.panel_login_enabled = False
            else:
                user.token_version = (user.token_version or 0) + 1
            db.commit()

    response = client.post("/api/auth/login/2fa", json={"temp_token": temp_token, "code": "123456"})

    if change == "current":
        assert response.status_code == 200
        assert response.json()["access_token"]
    else:
        assert response.status_code == 401
        assert "access_token" not in response.json()


@pytest.mark.parametrize("change", ["panel_login_disabled", "token_version_bumped"])
def test_pending_token_rejected_on_passkey_verify(client, db_factory, monkeypatch, change):
    temp_token = _pending_token(db_factory)
    monkeypatch.setattr(auth_router, "user_has_passkeys", lambda _db, _user: True)
    verify = MagicMock()
    monkeypatch.setattr(auth_router.webauthn_service, "authentication_verify", verify)
    with db_factory() as db:
        user = db.query(User).filter(User.username == "alice").one()
        if change == "panel_login_disabled":
            user.panel_login_enabled = False
        else:
            user.token_version = (user.token_version or 0) + 1
        db.commit()

    response = client.post(
        "/api/auth/login/passkey/verify",
        json={"temp_token": temp_token, "credential": {}, "session_key": "x"},
    )

    assert response.status_code == 401
    assert "access_token" not in response.json()
