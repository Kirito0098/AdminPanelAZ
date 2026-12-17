"""Low-severity auth review findings SEC-AUTH-01..04."""

from __future__ import annotations

import string
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.database import Base, get_db
from app.models import SharedState, User, UserActionLog, UserRole
from app.routers import tg_mini as tg_mini_root
from app.routers.tg_mini import auth as tg_mini_auth
from app.services import captcha as captcha_module
from app.services import ip_restriction as ip_restriction_module
from app.services import shared_state
from app.services.captcha import CaptchaService
from app.services.ip_restriction import IpRestrictionService, rate_limit_ip_key
from app.services.tg_mini_auth_rate_limit import TgMiniAuthRateLimitService


def _sqlite_factory(tmp_path=None):
    if tmp_path is None:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    else:
        engine = create_engine(
            f"sqlite:///{tmp_path / 'shared_state.db'}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)


def test_shared_login_attempt_increment_is_atomic_across_workers(tmp_path, monkeypatch):
    engine, factory = _sqlite_factory(tmp_path)
    shared_state.configure_shared_state(factory)
    ip = "203.0.113.10"
    key = rate_limit_ip_key(ip)
    barrier = threading.Barrier(2)
    real_get_state = ip_restriction_module.get_state

    def synchronized_get_state(namespace, state_key):
        value = real_get_state(namespace, state_key)
        if namespace == ip_restriction_module.LOGIN_ATTEMPTS_NAMESPACE and state_key == key:
            try:
                barrier.wait(timeout=2)
            except threading.BrokenBarrierError:
                pass
        return value

    monkeypatch.setattr(ip_restriction_module, "get_state", synchronized_get_state)
    service = IpRestrictionService()
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: service.record_login_attempt(ip, False), range(2)))

        entry = shared_state.get_state(ip_restriction_module.LOGIN_ATTEMPTS_NAMESPACE, key)
        assert entry is not None
        assert int(entry.get("count") or 0) == 2
    finally:
        shared_state.configure_shared_state(None)
        engine.dispose()


def test_captcha_text_uses_cryptographic_choice(monkeypatch):
    alphabet = string.ascii_uppercase + string.digits
    picked: list[str] = []

    def fake_choice(chars: str) -> str:
        picked.append(chars)
        return "A"

    monkeypatch.setattr(captcha_module.secrets, "choice", fake_choice)
    monkeypatch.setattr(
        captcha_module.random,
        "choices",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("random.choices must not generate captcha text")),
    )

    text = CaptchaService().generate_text()

    assert text == "AAAAAA"
    assert picked == [alphabet] * 6


def test_captcha_text_shape_is_unchanged():
    alphabet = set(string.ascii_uppercase + string.digits)
    for _ in range(50):
        text = CaptchaService().generate_text()
        assert len(text) == 6
        assert set(text) <= alphabet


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


def test_put_state_cleanup_is_bounded_and_namespace_scoped():
    engine, factory = _sqlite_factory()
    shared_state.configure_shared_state(factory)
    now = shared_state._now()
    total_expired = 150
    try:
        with factory() as db:
            for index in range(total_expired):
                db.add(
                    SharedState(
                        namespace="captcha",
                        key=f"old-{index}",
                        payload='{"text": "X"}',
                        expires_at=now - timedelta(seconds=1),
                    )
                )
            db.add(SharedState(namespace="other", key="old", payload="{}", expires_at=now - timedelta(seconds=1)))
            db.add(
                SharedState(
                    namespace="captcha",
                    key="live",
                    payload='{"text": "L"}',
                    expires_at=now + timedelta(seconds=60),
                )
            )
            db.commit()

        shared_state.put_state("captcha", "fresh", {"text": "F"}, ttl=timedelta(seconds=300))

        with factory() as db:
            expired_captcha = (
                db.query(SharedState)
                .filter(SharedState.namespace == "captcha", SharedState.expires_at <= now)
                .count()
            )
            assert expired_captcha == total_expired - shared_state._STATE_CLEANUP_BATCH
            assert db.query(SharedState).filter_by(namespace="other", key="old").count() == 1
            assert db.query(SharedState).filter_by(namespace="captcha", key="live").count() == 1
            assert db.query(SharedState).filter_by(namespace="captcha", key="fresh").count() == 1
    finally:
        shared_state.configure_shared_state(None)
        engine.dispose()
