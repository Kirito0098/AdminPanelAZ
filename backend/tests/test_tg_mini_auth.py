"""Mini App login: audit event carries actor, IP and source and follows the audit toggle."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.database import Base, get_db
from app.models import User, UserActionLog, UserRole
from app.routers import tg_mini as tg_mini_root
from app.routers.tg_mini import auth as tg_mini_auth
from app.services.tg_mini_auth_rate_limit import TgMiniAuthRateLimitService


def _sqlite_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)


def _mini_app_client(monkeypatch, db):
    monkeypatch.setattr(tg_mini_auth, "tg_mini_auth_rate_limit_service", TgMiniAuthRateLimitService())
    monkeypatch.setattr(tg_mini_root, "_get_bot_token", lambda _db: "123:token")
    monkeypatch.setattr(tg_mini_root, "_verify_telegram_init_data", lambda *a, **k: {"id": "12345"})
    monkeypatch.setattr(tg_mini_root.ip_restriction_service, "get_client_ip", lambda _request: "203.0.113.7")
    app = FastAPI()
    app.include_router(tg_mini_auth.router, prefix="/api/tg-mini")
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def _mini_app_user(db) -> User:
    user = User(
        username="alice",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="12345",
        token_version=0,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_mini_app_login_writes_login_success_audit(monkeypatch):
    engine, factory = _sqlite_factory()
    db = factory()
    user = _mini_app_user(db)
    monkeypatch.setattr(get_settings(), "audit_log_enabled", True)
    try:
        response = _mini_app_client(monkeypatch, db).post("/api/tg-mini/auth", json={"init_data": "signed"})

        assert response.status_code == 200, response.text
        row = db.query(UserActionLog).filter_by(action="login_success").one()
        assert row.user_id == user.id
        assert row.username == "alice"
        assert row.remote_addr == "203.0.113.7"
        assert row.details == "telegram_mini"
    finally:
        db.close()
        engine.dispose()


def test_mini_app_login_respects_disabled_audit_log(monkeypatch):
    engine, factory = _sqlite_factory()
    db = factory()
    _mini_app_user(db)
    monkeypatch.setattr(get_settings(), "audit_log_enabled", False)
    try:
        response = _mini_app_client(monkeypatch, db).post("/api/tg-mini/auth", json={"init_data": "signed"})

        assert response.status_code == 200, response.text
        assert db.query(UserActionLog).count() == 0
    finally:
        db.close()
        engine.dispose()


@pytest.mark.parametrize("code", ["tg_expired", "tg_invalid", "tg_disabled", "tg_unlinked"])
def test_failed_mini_app_auth_has_distinct_reason_and_no_session(monkeypatch, code):
    engine, factory = _sqlite_factory()
    try:
        with factory() as db:
            client = _mini_app_client(monkeypatch, db)
            monkeypatch.setattr(tg_mini_root.admin_notify_service, "send_tg_login_unlinked", lambda *a, **k: None)
            if code == "tg_disabled":
                user = _mini_app_user(db)
                user.is_active = False
                db.commit()
            if code in {"tg_expired", "tg_invalid"}:
                def reject(*args, **kwargs):
                    if code == "tg_expired":
                        raise tg_mini_auth.TelegramInitDataExpired()
                    raise ValueError()

                monkeypatch.setattr(tg_mini_root, "_verify_telegram_init_data", reject)
            response = client.post("/api/tg-mini/auth", json={"init_data": "signed"})
            assert response.status_code == 401
            assert response.json()["detail"]["code"] == code
            assert "access_token" not in response.json()
            assert not response.cookies
    finally:
        engine.dispose()
