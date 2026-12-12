"""Per-request middleware DB checks run in the threadpool, not on the event loop thread."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.database as database
import app.main as main_module
from app.database import Base
from app.middleware import active_session
from app.models import AppSetting
from app.services import security as security_module
from app.services.security import SecurityService


def _app_with(middleware_setup) -> tuple[FastAPI, list[int]]:
    loop_threads: list[int] = []
    app = FastAPI()
    middleware_setup(app)

    @app.get(f"{main_module._API_PREFIX}/ping")
    async def ping():
        loop_threads.append(threading.get_ident())
        return {"ok": True}

    @app.get("/page")
    async def page():
        loop_threads.append(threading.get_ident())
        return {"ok": True}

    @app.get(f"{main_module._API_PREFIX}/tg-mini/auth")
    async def tg_mini_auth():
        loop_threads.append(threading.get_ident())
        return {"ok": True}

    @app.get(f"{main_module._API_PREFIX}/tg-mini/assets/app.js")
    async def tg_mini_asset():
        loop_threads.append(threading.get_ident())
        return {"ok": True}

    return app, loop_threads


def _recording_session(threads: list[int]):
    def factory():
        threads.append(threading.get_ident())
        return MagicMock()

    return factory


def test_active_session_touch_runs_off_the_event_loop(monkeypatch):
    db_threads: list[int] = []
    touch = MagicMock()
    monkeypatch.setattr(active_session, "SessionLocal", _recording_session(db_threads))
    monkeypatch.setattr(active_session, "get_active_user_from_access_token", lambda _db, _t: SimpleNamespace(username="admin"))
    monkeypatch.setattr(active_session, "access_token_session_id", lambda _t: "sess-1")
    monkeypatch.setattr(active_session.active_web_session_service, "touch_active_web_session", touch)
    app, loop_threads = _app_with(lambda a: a.add_middleware(active_session.ActiveSessionMiddleware))

    response = TestClient(app).get(
        f"{main_module._API_PREFIX}/ping",
        headers={"Authorization": "Bearer token", "X-Web-Session-Id": "sess-1"},
    )

    assert response.status_code == 200
    assert touch.call_count == 1
    assert db_threads and loop_threads
    assert db_threads[0] != loop_threads[0]


@pytest.fixture()
def ip_service(monkeypatch):
    """ip_restriction_service with scripted answers; records the thread of each DB check."""
    state = SimpleNamespace(hard_deny=False, enabled=False, allowed=True, db_threads=[], recorded=[])
    svc = main_module.ip_restriction_service

    def on_db(result):
        def check(*_args, **_kwargs):
            state.db_threads.append(threading.get_ident())
            return result() if callable(result) else result

        return check

    monkeypatch.setattr(database, "SessionLocal", _recording_session(state.db_threads))
    monkeypatch.setattr(svc, "get_client_ip", lambda _request: "203.0.113.9")
    monkeypatch.setattr(svc, "should_hard_deny", on_db(lambda: state.hard_deny))
    monkeypatch.setattr(svc, "get_settings", on_db(lambda: {"ip_restriction_enabled": state.enabled}))
    monkeypatch.setattr(svc, "is_ip_allowed", on_db(lambda: state.allowed))
    monkeypatch.setattr(svc, "should_count_denied_access", lambda _path: True)
    monkeypatch.setattr(svc, "record_denied_access", lambda _db, ip: state.recorded.append((ip, threading.get_ident())))
    app, loop_threads = _app_with(lambda a: a.middleware("http")(main_module.ip_restriction_middleware))
    state.client = TestClient(app, follow_redirects=False)
    state.loop_threads = loop_threads
    return state


def test_ip_restriction_checks_run_off_the_event_loop(ip_service):
    response = ip_service.client.get(f"{main_module._API_PREFIX}/ping")

    assert response.status_code == 200
    assert ip_service.db_threads and ip_service.loop_threads
    assert ip_service.loop_threads[0] not in ip_service.db_threads


def test_ip_restriction_hard_deny(ip_service):
    ip_service.hard_deny = True

    response = ip_service.client.get(f"{main_module._API_PREFIX}/ping")

    assert response.status_code == 403
    assert response.json() == {"detail": "Доступ заблокирован на уровне сервера"}


def test_ip_restriction_denied_api_request_is_recorded(ip_service):
    ip_service.enabled = True
    ip_service.allowed = False

    response = ip_service.client.get(f"{main_module._API_PREFIX}/ping")

    assert response.status_code == 403
    assert response.json() == {"detail": "Доступ запрещён с вашего IP"}
    assert [ip for ip, _ in ip_service.recorded] == ["203.0.113.9"]


def test_ip_restriction_denied_page_redirects(ip_service):
    ip_service.enabled = True
    ip_service.allowed = False

    response = ip_service.client.get("/page", headers={"accept": "text/html"})

    assert response.status_code == 302
    assert response.headers["location"].endswith("/ip-blocked")
    assert not ip_service.loop_threads


def test_ip_restriction_allowed_ip_passes(ip_service):
    ip_service.enabled = True

    response = ip_service.client.get("/page")

    assert response.status_code == 200
    assert ip_service.recorded == []


def test_tg_mini_hard_deny_applies_to_banned_ip(ip_service):
    ip_service.hard_deny = True

    response = ip_service.client.get(f"{main_module._API_PREFIX}/tg-mini/auth")

    assert response.status_code == 403
    assert response.json() == {"detail": "Доступ заблокирован на уровне сервера"}


def test_tg_mini_ignores_panel_allowlist(ip_service):
    ip_service.enabled = True
    ip_service.allowed = False

    response = ip_service.client.get(f"{main_module._API_PREFIX}/tg-mini/auth")

    assert response.status_code == 200
    assert ip_service.recorded == []


def test_tg_mini_assets_skip_ip_checks(ip_service):
    ip_service.hard_deny = True

    response = ip_service.client.get(f"{main_module._API_PREFIX}/tg-mini/assets/app.js")

    assert response.status_code == 200
    assert ip_service.db_threads == []


# --- core-01-F1: the IP gate reads security settings once and caches them (TTL) ---


def _security_settings_gate(monkeypatch):
    """Real DB + real SecurityService behind ``_ip_restriction_verdict``; counts reads."""
    security_module.clear_settings_cache()
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    db.add_all(
        [
            AppSetting(key="security_ip_restriction", value="true"),
            AppSetting(key="security_allowed_ips", value="203.0.113.9"),
        ]
    )
    db.commit()
    db.close()

    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(main_module.ip_restriction_service, "get_client_ip", lambda _r: "203.0.113.9")
    monkeypatch.setattr(security_module, "cached_firewall_tools_status", lambda: SimpleNamespace(
        fully_ready=False, operational_detail=""
    ))
    monkeypatch.setattr(SecurityService, "is_whitelist_port_firewall_applicable", lambda self: False)

    state = SimpleNamespace(get_settings_calls=0, app_settings_selects=0)
    real_get_settings = SecurityService.get_settings

    def counting_get_settings(self, session):
        state.get_settings_calls += 1
        return real_get_settings(self, session)

    monkeypatch.setattr(SecurityService, "get_settings", counting_get_settings)

    def count_selects(_conn, _cursor, statement, _params, _context, _executemany):
        if "FROM app_settings" in statement:
            state.app_settings_selects += 1

    event.listen(engine, "before_cursor_execute", count_selects)

    app, _ = _app_with(lambda a: a.middleware("http")(main_module.ip_restriction_middleware))
    state.client = TestClient(app, follow_redirects=False)
    state.reset = lambda: (setattr(state, "get_settings_calls", 0), setattr(state, "app_settings_selects", 0))
    state.factory = factory
    state.dispose = engine.dispose
    return state


@pytest.fixture()
def security_gate(monkeypatch):
    try:
        yield _security_settings_gate(monkeypatch)
    finally:
        security_module.clear_settings_cache()


def test_ip_gate_reads_security_settings_once_per_request(security_gate):
    response = security_gate.client.get(f"{main_module._API_PREFIX}/ping")

    assert response.status_code == 200
    # Прежде: should_hard_deny + is_scanner_banned + is_ip_allowed + middleware читали
    # настройки независимо (4 полных чтения app_settings на один запрос).
    assert security_gate.get_settings_calls == 1


def test_warm_security_settings_cache_skips_app_settings_selects(security_gate):
    assert security_gate.client.get(f"{main_module._API_PREFIX}/ping").status_code == 200

    security_gate.reset()
    response = security_gate.client.get(f"{main_module._API_PREFIX}/ping")

    assert response.status_code == 200
    assert security_gate.app_settings_selects == 0


def test_update_settings_invalidates_gate_cache(security_gate):
    assert security_gate.client.get(f"{main_module._API_PREFIX}/ping").status_code == 200

    db = security_gate.factory()
    try:
        SecurityService().update_settings(db, {"allowed_ips": ["198.51.100.7"]})
    finally:
        db.close()

    response = security_gate.client.get(f"{main_module._API_PREFIX}/ping")

    assert response.status_code == 403
    assert response.json() == {"detail": "Доступ запрещён с вашего IP"}
