"""Shared state across workers: atomic login counters, bounded cleanup, captcha, WebAuthn and lockout."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import SharedState
from app.services import captcha as captcha_module
from app.services import ip_restriction as ip_restriction_module
from app.services import shared_state
from app.services import webauthn_service
from app.services.captcha import CaptchaService
from app.services.ip_restriction import IpRestrictionService, rate_limit_ip_key


def _memory_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)


def _file_factory(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'shared_state.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)


def test_shared_login_attempt_increment_is_atomic_across_workers(tmp_path, monkeypatch):
    engine, factory = _file_factory(tmp_path)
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


def test_put_state_cleanup_is_bounded_and_namespace_scoped():
    engine, factory = _memory_factory()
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


def test_captcha_store_is_shared_across_workers(monkeypatch):
    engine, factory = _memory_factory()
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
    engine, factory = _memory_factory()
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
    engine, factory = _memory_factory()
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
