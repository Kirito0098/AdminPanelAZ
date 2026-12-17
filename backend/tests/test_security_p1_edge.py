"""Regression tests for p1-edge security findings (2.27.2 security audit)."""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app import database as database_module
from app import main as main_module
from app.auth import create_user_access_token, get_password_hash
from app.config import Settings, get_settings
from app.database import Base, get_db
from app.middleware import api_rate_limit as api_rate_limit_middleware
from app.middleware.api_rate_limit import ApiRateLimitMiddleware, is_api_rate_limit_exempt
from app.middleware.http_security import HttpSecurityMiddleware
from app.models import Node, NodeStatus, User, UserRole
from app.routers import auth as auth_router
from app.routers import awg2 as awg2_router
from app.routers import client_portal as client_portal_router
from app.routers import ip_blocked as ip_blocked_router
from app.routers import public_portal as public_portal_router
from app.services import ip_restriction as ip_restriction_module
from app.services import openapi_docs_gate
from app.services import security_bootstrap
from app.services import shared_state
from app.services import telegram_bot as bot_module
from app.services import webauthn_service
from app.services.access_log_privacy import mask_token_paths
from app.services.api_rate_limit import ApiRateLimitService
from app.services.ip_restriction import IpRestrictionService
from app.services.portal_redeem_lockout import PortalRedeemLockoutService
from app.services.rate_limit.backends import (
    MemoryRateLimitBackend,
    RedisRateLimitBackend,
    create_rate_limit_backend,
)
from app.services.rate_limit.sliding_window import RateLimitExceeded
from app.services.telegram_bot_handlers.base import BotContext, TelegramBotSettingsSnapshot

settings = get_settings()


def _http_request(
    *,
    path: str = "/api/ping",
    method: str = "GET",
    client_ip: str = "203.0.113.9",
    headers: list[tuple[bytes, bytes]] | None = None,
    query: bytes = b"",
    scheme: str = "http",
    host: str = "panel.example.com",
) -> Request:
    hdrs = [(b"host", host.encode())]
    if headers:
        hdrs.extend(headers)
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": hdrs,
            "client": (client_ip, 50000),
            "query_string": query,
            "scheme": scheme,
            "server": (host, 80),
        }
    )


# ---------------------------------------------------------------------------
# SEC-edge-F1: IP allowlist must gate login/refresh/telegram/captcha/deep health
# ---------------------------------------------------------------------------


def _ip_gate_app(monkeypatch, *, client_ip="203.0.113.9", enabled=True, allowed=False):
    recorded: list[str] = []
    svc = main_module.ip_restriction_service
    monkeypatch.setattr(svc, "get_client_ip", lambda _request: client_ip)
    monkeypatch.setattr(svc, "should_hard_deny", lambda _db, _ip, settings=None: False)
    monkeypatch.setattr(svc, "get_settings", lambda _db: {"ip_restriction_enabled": enabled})
    monkeypatch.setattr(svc, "is_ip_allowed", lambda _db, _ip, settings=None: allowed)
    monkeypatch.setattr(svc, "should_count_denied_access", lambda _path: True)
    monkeypatch.setattr(svc, "record_denied_access", lambda _db, ip: recorded.append(ip) or False)
    monkeypatch.setattr(database_module, "SessionLocal", lambda: MagicMock())
    app = FastAPI()
    app.middleware("http")(main_module.ip_restriction_middleware)

    @app.api_route("/{full_path:path}", methods=["GET", "POST"])
    async def catch(full_path: str):
        return {"ok": True, "path": full_path}

    return TestClient(app, follow_redirects=False), recorded


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/auth/login/json"),
        ("POST", "/api/auth/login"),
        ("POST", "/api/auth/refresh"),
        ("GET", "/api/auth/telegram"),
        ("GET", "/api/auth/captcha"),
        ("GET", "/api/health/deep"),
    ],
)
def test_ip_allowlist_gates_auth_and_deep_health(monkeypatch, method, path):
    client, recorded = _ip_gate_app(monkeypatch)
    response = client.request(method, path, headers={"accept": "application/json"})

    assert response.status_code == 403
    assert response.json()["detail"] == "Доступ запрещён с вашего IP"
    assert recorded == ["203.0.113.9"]


def test_ip_allowlist_gates_auth_with_access_path(monkeypatch):
    patched = settings.model_copy(update={"access_path": "/panel"})
    monkeypatch.setattr(main_module, "settings", patched)
    client, _ = _ip_gate_app(monkeypatch)
    response = client.post("/panel/api/auth/login/json", headers={"accept": "application/json"})

    assert response.status_code == 403


def test_loopback_deep_health_stays_available_for_install_checks(monkeypatch):
    client, _ = _ip_gate_app(monkeypatch, client_ip="127.0.0.1")
    response = client.get("/api/health/deep")

    assert response.status_code == 200


# ---------------------------------------------------------------------------
# SEC-edge-F2: IPv6 buckets are aggregated to /64 and memory stores are bounded
# ---------------------------------------------------------------------------


def test_api_rate_limit_aggregates_ipv6_by_64(monkeypatch):
    current = get_settings()
    monkeypatch.setattr(current, "api_rate_limit_enabled", True)
    monkeypatch.setattr(current, "api_rate_limit_backend", "memory")
    monkeypatch.setattr(current, "api_rate_limit_max_requests", 1)
    monkeypatch.setattr(current, "api_rate_limit_window_seconds", 60)
    service = ApiRateLimitService()
    service.consume("2001:db8:abcd::1")

    with pytest.raises(RateLimitExceeded):
        service.consume("2001:db8:abcd::2")


def test_login_attempts_and_captcha_aggregate_ipv6_by_64():
    ip_restriction_module.LOGIN_ATTEMPTS.clear()
    svc = IpRestrictionService()
    svc.record_login_attempt("2001:db8:dead::1", False)
    svc.record_login_attempt("2001:db8:dead::2", False)
    svc.record_login_attempt("2001:db8:dead::3", False)

    assert svc.login_needs_captcha("2001:db8:dead::4") is True
    ip_restriction_module.LOGIN_ATTEMPTS.clear()


def test_memory_rate_limit_backend_bounds_keys_and_count_does_not_insert():
    backend = MemoryRateLimitBackend()
    assert backend.count("never-seen", 60.0) == 0
    assert backend._events == {}

    for index in range(10050):
        backend.add(f"key-{index}", 60.0)

    assert len(backend._events) <= 10000


def test_login_attempts_registry_is_bounded():
    ip_restriction_module.LOGIN_ATTEMPTS.clear()
    svc = IpRestrictionService()
    for index in range(10500):
        ip = f"10.{index // 65536 % 256}.{index // 256 % 256}.{index % 256}"
        svc.record_login_attempt(ip, False)

    assert len(ip_restriction_module.LOGIN_ATTEMPTS) <= 10000
    ip_restriction_module.LOGIN_ATTEMPTS.clear()


def test_ipv6_scanner_attempts_and_ban_aggregate_by_64():
    class _FakeFirewall:
        def __init__(self) -> None:
            self.attempts: dict[str, int] = {}
            self.banned: set[str] = set()

        def is_in_unban_grace(self, _key, now=None):
            return False

        def is_banned(self, key, now=None):
            return key in self.banned

        def record_attempt(self, key, _window, now=None):
            self.attempts[key] = self.attempts.get(key, 0) + 1
            return self.attempts[key]

        def register_ban(self, key, *, reason, short_ban_seconds, now=None):
            self.banned.add(key)
            return {"ip": key, "long_term": False}

        def get_ban_until(self, key):
            return time.time() + 600 if key in self.banned else 0.0

        def unban_ip(self, key, clear_strikes=True):
            self.banned.discard(key)
            return True

    svc = IpRestrictionService()
    firewall = _FakeFirewall()
    svc._firewall = firewall
    svc.get_settings = lambda _db: {
        "ip_restriction_enabled": True,
        "block_scanners": True,
        "scanner_max_attempts": 5,
        "scanner_ban_seconds": 600,
    }
    svc._scanner_runtime_settings = lambda _db: {
        "scanner_window_seconds": 60,
        "block_ip_blocked_dwell": True,
        "ip_blocked_dwell_seconds": 120,
    }
    svc.is_ip_allowed = lambda _db, _ip, settings=None: False

    for index in range(5):
        svc.record_denied_access(None, f"2001:db8:1::{index + 1}")

    assert "2001:db8:1::/64" in firewall.attempts
    assert "2001:db8:1::/64" in firewall.banned
    assert svc.is_scanner_banned(None, "2001:db8:1::99") is True


# ---------------------------------------------------------------------------
# SEC-edge-F3: API limit is outermost and exemptions are narrow
# ---------------------------------------------------------------------------


def test_api_rate_limit_exemptions_are_narrow():
    assert is_api_rate_limit_exempt("/api/health") is True
    assert is_api_rate_limit_exempt("/api/health/deep") is False
    assert is_api_rate_limit_exempt("/api/ip-blocked/ping") is False
    assert is_api_rate_limit_exempt("/api/routing/overview") is False
    assert is_api_rate_limit_exempt("/api/tasks/1") is True
    assert is_api_rate_limit_exempt("/api/telegram/webhook/secret") is True


def test_api_rate_limit_middleware_is_outermost():
    assert main_module.app.user_middleware[0].cls is ApiRateLimitMiddleware


def test_ip_blocked_ping_has_its_own_rate_limit(monkeypatch):
    monkeypatch.setattr(get_settings(), "api_rate_limit_backend", "memory")
    limiter = ip_blocked_router._IpBlockedPingRateLimiter()
    for _ in range(30):
        limiter.consume("198.51.100.77")

    with pytest.raises(RateLimitExceeded) as exc:
        limiter.consume("198.51.100.77")
    assert exc.value.status_code == 429


def test_api_rate_limit_answers_before_ip_gate_denial(monkeypatch):
    svc = main_module.ip_restriction_service
    monkeypatch.setattr(svc, "get_client_ip", lambda _request: "203.0.113.9")
    monkeypatch.setattr(svc, "should_hard_deny", lambda _db, _ip, settings=None: False)
    monkeypatch.setattr(svc, "get_settings", lambda _db: {"ip_restriction_enabled": True})
    monkeypatch.setattr(svc, "is_ip_allowed", lambda _db, _ip, settings=None: False)
    monkeypatch.setattr(database_module, "SessionLocal", lambda: MagicMock())

    def _limit(_ip):
        raise RateLimitExceeded(detail="too many", window=60)

    monkeypatch.setattr(api_rate_limit_middleware.api_rate_limit_service, "consume", _limit)
    app = FastAPI()
    app.middleware("http")(main_module.ip_restriction_middleware)
    app.add_middleware(ApiRateLimitMiddleware)

    @app.get("/api/ping")
    async def ping():
        return {"ok": True}

    response = TestClient(app).get("/api/ping")

    assert response.status_code == 429


# ---------------------------------------------------------------------------
# SEC-edge-F4: query secrets are masked and legacy Telegram login is one-shot
# ---------------------------------------------------------------------------


def test_access_log_masks_sensitive_query_values():
    line = (
        'GET /api/monitoring/stream?ticket=TICKET_SECRET&code=CODE_SECRET'
        "&state=STATE_SECRET&hash=HASH_SECRET&token=TOKEN_SECRET&key=KEY_SECRET"
        "&secret=VALUE_SECRET&page=2 HTTP/1.1"
    )
    masked = mask_token_paths(line)
    for secret in (
        "TICKET_SECRET",
        "CODE_SECRET",
        "STATE_SECRET",
        "HASH_SECRET",
        "TOKEN_SECRET",
        "KEY_SECRET",
        "VALUE_SECRET",
    ):
        assert secret not in masked
    assert "page=2" in masked
    assert "/p/***" in mask_token_paths("/p/secret-token")


def test_legacy_telegram_login_requires_browser_nonce_cookie(monkeypatch):
    class _Features:
        def is_enabled(self, _name):
            return True

    monkeypatch.setattr("app.services.feature_guards.get_feature_service", lambda: _Features())
    monkeypatch.setattr(auth_router, "_get_telegram_auth_settings", lambda _db: ("bot-token", "bot_name", 300))
    monkeypatch.setattr(auth_router, "_legacy_login_enabled", lambda _db: True)
    monkeypatch.setattr(auth_router, "_verify_telegram_login", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(
        auth_router,
        "_telegram_login_redirect",
        lambda _u, _db, _req: Response(status_code=302, headers={"location": "/login"}),
    )
    monkeypatch.setattr(auth_router, "_complete_telegram_login", lambda *_a, **_k: SimpleNamespace(id=1))
    shared_state.clear_states("tg_legacy_login_nonce")

    request = _http_request(path="/api/auth/telegram", query=b"id=777&auth_date=1&hash=x")
    response = auth_router.telegram_login_callback(request, MagicMock())
    assert response.status_code == 302
    assert "tg_error=" in response.headers["location"]
    assert "token" not in response.headers["location"]


def test_legacy_telegram_login_nonce_is_single_use(monkeypatch):
    class _Features:
        def is_enabled(self, _name):
            return True

    monkeypatch.setattr("app.services.feature_guards.get_feature_service", lambda: _Features())
    monkeypatch.setattr(auth_router, "_get_telegram_auth_settings", lambda _db: ("bot-token", "bot_name", 300))
    monkeypatch.setattr(auth_router, "_legacy_login_enabled", lambda _db: True)
    monkeypatch.setattr(auth_router, "_verify_telegram_login", lambda *_a, **_k: (True, ""))
    redirect = Response(status_code=302, headers={"location": "/login"})
    monkeypatch.setattr(auth_router, "_telegram_login_redirect", lambda *_a, **_k: redirect)
    monkeypatch.setattr(auth_router, "_complete_telegram_login", lambda *_a, **_k: SimpleNamespace(id=1))
    monkeypatch.setattr(auth_router, "resolve_request_url_root", lambda *_a, **_k: "https://panel.example")
    shared_state.clear_states("tg_legacy_login_nonce")

    config_request = _http_request(path="/api/auth/telegram/config")
    config_response = Response()
    auth_router.telegram_login_config(config_request, config_response, MagicMock())
    cookies = config_response.headers.getlist("set-cookie")
    nonce_cookie = next(c for c in cookies if c.startswith("tg_login_nonce="))
    nonce = nonce_cookie.split(";", 1)[0].split("=", 1)[1]
    request = _http_request(
        path="/api/auth/telegram",
        query=b"id=777&auth_date=1&hash=x",
        headers=[(b"cookie", f"tg_login_nonce={nonce}".encode())],
    )

    first = auth_router.telegram_login_callback(request, MagicMock())
    assert first.status_code == 302
    second = auth_router.telegram_login_callback(request, MagicMock())
    assert second.status_code == 302
    assert "tg_error=" in second.headers["location"]
    assert "token" not in second.headers["location"]
    shared_state.clear_states("tg_legacy_login_nonce")


# ---------------------------------------------------------------------------
# SEC-edge-F6: /ip-blocked inline script/style carry the CSP nonce
# ---------------------------------------------------------------------------


def test_ip_blocked_page_uses_same_nonce_as_csp_header(monkeypatch):
    import re

    svc = ip_blocked_router.ip_restriction_service
    monkeypatch.setattr(svc, "get_settings", lambda _db: {"ip_restriction_enabled": True})
    monkeypatch.setattr(svc, "get_client_ip", lambda _request: "203.0.113.9")
    monkeypatch.setattr(svc, "is_ip_allowed", lambda _db, _ip: False)
    monkeypatch.setattr(svc, "touch_ip_blocked_presence", lambda _db, _ip: {"banned": False})
    monkeypatch.setattr(
        svc,
        "_scanner_runtime_settings",
        lambda _db: {"block_ip_blocked_dwell": True, "ip_blocked_dwell_seconds": 120},
    )
    app = FastAPI()
    app.add_middleware(HttpSecurityMiddleware)
    app.include_router(ip_blocked_router.router)
    app.dependency_overrides[get_db] = lambda: MagicMock()

    response = TestClient(app).get("/ip-blocked")

    assert response.status_code == 200
    csp = response.headers["content-security-policy"]
    match = re.search(r"'nonce-([^']+)'", csp)
    assert match is not None
    nonce = match.group(1)
    assert f'<style nonce="{nonce}">' in response.text
    assert f'<script nonce="{nonce}">' in response.text


# ---------------------------------------------------------------------------
# SEC-edge-F7: CORS rejects wildcard/invalid origins
# ---------------------------------------------------------------------------


def test_cors_origin_list_drops_wildcard_and_invalid_entries():
    patched = Settings(
        cors_origins="*, https://panel.example.com/, javascript:alert(1), http://localhost:5173, null"
    )

    assert patched.cors_origin_list == ["https://panel.example.com", "http://localhost:5173"]


def test_cors_wildcard_does_not_reflect_arbitrary_origin_with_credentials():
    patched = Settings(cors_origins="*")
    app = FastAPI()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=patched.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET"],
        allow_headers=["Authorization"],
    )

    @app.get("/x")
    async def x():
        return {"ok": True}

    response = TestClient(app).get("/x", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers


# ---------------------------------------------------------------------------
# SEC-edge-F8: X-Forwarded-Proto is trusted only from a trusted proxy peer
# ---------------------------------------------------------------------------


def test_x_forwarded_proto_ignored_from_untrusted_peer(monkeypatch):
    from app.services.auth_cookies import client_request_is_https

    untrusted = _http_request(scheme="http", client_ip="203.0.113.5", headers=[(b"x-forwarded-proto", b"https")])
    trusted = _http_request(scheme="http", client_ip="127.0.0.1", headers=[(b"x-forwarded-proto", b"https")])
    direct_https = _http_request(
        scheme="https", client_ip="203.0.113.5", headers=[(b"x-forwarded-proto", b"http")]
    )

    assert client_request_is_https(untrusted) is False
    assert client_request_is_https(trusted) is True
    assert client_request_is_https(direct_https) is True
    assert HttpSecurityMiddleware._is_secure(untrusted) is False
    assert HttpSecurityMiddleware._is_secure(trusted) is True


def test_panel_publish_info_ignores_spoofed_forwarded_proto(monkeypatch):
    from app.services import panel_publish_info

    patched = Settings(domain="", https_public_port=443, access_path="")
    monkeypatch.setattr("app.config.get_settings", lambda: patched)
    untrusted = _http_request(
        scheme="http", client_ip="203.0.113.5", headers=[(b"x-forwarded-proto", b"https")]
    )
    trusted = _http_request(
        scheme="http", client_ip="127.0.0.1", headers=[(b"x-forwarded-proto", b"https")]
    )

    assert panel_publish_info.resolve_request_url_root(untrusted, behind_nginx=True) == "http://panel.example.com/"
    assert panel_publish_info.resolve_request_url_root(trusted, behind_nginx=True) == "https://panel.example.com/"


def test_panel_publish_info_ignores_spoofed_forwarded_host(monkeypatch):
    from app.services import panel_publish_info

    patched = Settings(domain="", https_public_port=443, access_path="")
    monkeypatch.setattr("app.config.get_settings", lambda: patched)
    untrusted = _http_request(
        scheme="http",
        client_ip="203.0.113.5",
        headers=[(b"x-forwarded-host", b"attacker.example")],
    )
    trusted = _http_request(
        scheme="https",
        client_ip="127.0.0.1",
        headers=[(b"x-forwarded-host", b"attacker.example")],
    )

    assert panel_publish_info.resolve_request_url_root(untrusted, behind_nginx=True) == "http://panel.example.com/"
    assert panel_publish_info.resolve_request_url_root(trusted, behind_nginx=True) == "https://panel.example.com/"


def test_panel_publish_info_rejects_host_outside_configured_domain(monkeypatch):
    from app.services import panel_publish_info

    patched = Settings(domain="panel.example.com", https_public_port=443, access_path="/panel")
    monkeypatch.setattr("app.config.get_settings", lambda: patched)
    spoofed_proxy = _http_request(host="attacker.example", scheme="https", client_ip="127.0.0.1")
    spoofed_direct = _http_request(host="attacker.example", scheme="https", client_ip="203.0.113.5")

    assert (
        panel_publish_info.resolve_request_url_root(spoofed_proxy, behind_nginx=True)
        == "https://panel.example.com/panel/"
    )
    assert (
        panel_publish_info.resolve_request_url_root(spoofed_direct, behind_nginx=False)
        == "https://panel.example.com/panel/"
    )


def test_panel_publish_info_keeps_matching_domain_and_subpath(monkeypatch):
    from app.services import panel_publish_info

    patched = Settings(domain="panel.example.com", https_public_port=8443, access_path="/panel")
    monkeypatch.setattr("app.config.get_settings", lambda: patched)
    proxied = _http_request(
        host="panel.example.com",
        scheme="http",
        client_ip="127.0.0.1",
        headers=[(b"x-forwarded-proto", b"https")],
    )
    direct = _http_request(host="panel.example.com:8443", scheme="https", client_ip="203.0.113.5")

    assert (
        panel_publish_info.resolve_request_url_root(proxied, behind_nginx=True)
        == "https://panel.example.com:8443/panel/"
    )
    assert (
        panel_publish_info.resolve_request_url_root(direct, behind_nginx=False)
        == "https://panel.example.com:8443/panel/"
    )


def test_webauthn_origin_ignores_spoofed_forwarded_proto(monkeypatch):
    patched = Settings(
        app_env="development",
        enforce_https=False,
        behind_nginx=False,
        webauthn_origin="",
        webauthn_rp_id="",
    )
    monkeypatch.setattr(webauthn_service, "get_settings", lambda: patched)

    untrusted = _http_request(
        scheme="http", client_ip="203.0.113.5", headers=[(b"x-forwarded-proto", b"https")]
    )
    trusted = _http_request(
        scheme="http", client_ip="127.0.0.1", headers=[(b"x-forwarded-proto", b"https")]
    )

    assert webauthn_service.get_webauthn_rp_config(untrusted)[1] == "http://panel.example.com"
    assert webauthn_service.get_webauthn_rp_config(trusted)[1] == "https://panel.example.com"


# ---------------------------------------------------------------------------
# SEC-edge-F10: portal host gate DB lookup runs off the event loop
# ---------------------------------------------------------------------------


def test_portal_host_gate_db_lookup_runs_in_threadpool(monkeypatch):
    from app.services import portal_host_gate

    db_threads: list[int] = []
    loop_threads: list[int] = []

    def _cached():
        db_threads.append(threading.get_ident())
        return "portal.example.com"

    monkeypatch.setattr(portal_host_gate, "get_cached_portal_domain", _cached)
    app = FastAPI()
    app.middleware("http")(main_module.portal_host_path_gate_middleware)

    @app.get("/other")
    async def other():
        loop_threads.append(threading.get_ident())
        return {"ok": True}

    response = TestClient(app).get("/other", headers={"Host": "panel.example.com"})

    assert response.status_code == 200
    assert db_threads and loop_threads
    assert db_threads[0] != loop_threads[0]


# ---------------------------------------------------------------------------
# SEC-edge-F11 / SEC-portal-F4: root public portal is feature guarded with ACCESS_PATH
# ---------------------------------------------------------------------------


def test_feature_guard_checks_root_public_portal_under_access_path(monkeypatch):
    patched = settings.model_copy(update={"access_path": "/panel"})
    monkeypatch.setattr(main_module, "settings", patched)
    monkeypatch.setattr(main_module, "_ACCESS_PREFIX", "/panel")

    class _Features:
        def is_enabled(self, key):
            return key != "client_portal"

    monkeypatch.setattr("app.services.feature_guards.get_feature_service", lambda: _Features())
    app = FastAPI()
    app.middleware("http")(main_module.feature_guard_middleware)

    @app.post("/api/public/portal/{token}/banner/dismiss")
    async def dismiss(token: str):
        return {"ok": True}

    response = TestClient(app).post("/api/public/portal/u_token/banner/dismiss")

    assert response.status_code == 403
    assert response.json()["feature_disabled"] == "client_portal"


def test_portal_banner_dismiss_requires_client_portal_enabled(monkeypatch):
    class _Features:
        def is_enabled(self, key):
            return False

    monkeypatch.setattr(public_portal_router, "get_feature_service", lambda: _Features(), raising=False)
    monkeypatch.setattr(public_portal_router, "assert_portal_host", lambda *_a, **_k: None)
    monkeypatch.setattr(public_portal_router, "assert_portal_action_origin", lambda *_a, **_k: None)
    monkeypatch.setattr(public_portal_router, "ip_restriction_service", MagicMock())

    with pytest.raises(HTTPException) as exc:
        public_portal_router.portal_banner_dismiss("u_tok", MagicMock(), MagicMock())
    assert exc.value.status_code == 403


# ---------------------------------------------------------------------------
# SEC-auth-F10: must_change_password blocks admin bearer on docs/deep health
# ---------------------------------------------------------------------------


def test_admin_bearer_with_must_change_password_is_rejected(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    admin = User(
        username="admin",
        password_hash=get_password_hash("x"),
        role=UserRole.admin,
        is_active=True,
        must_change_password=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    token = create_user_access_token(admin)
    db.close()

    monkeypatch.setattr(openapi_docs_gate, "SessionLocal", factory)
    monkeypatch.setattr(
        openapi_docs_gate,
        "get_settings",
        lambda: settings.model_copy(update={"openapi_docs_enabled": True}),
    )
    request = _http_request(headers=[(b"authorization", f"Bearer {token}".encode())])

    assert openapi_docs_gate.has_admin_bearer(request) is False
    with pytest.raises(HTTPException) as exc:
        openapi_docs_gate.assert_openapi_docs_access(request)
    assert exc.value.status_code == 401

    db = factory()
    db.query(User).filter(User.id == admin.id).update({"must_change_password": False})
    db.commit()
    db.close()
    assert openapi_docs_gate.has_admin_bearer(request) is True
    engine.dispose()


def test_deep_health_rejects_must_change_admin_bearer(monkeypatch):
    from app.services import health_checks

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    admin = User(
        username="admin",
        password_hash=get_password_hash("x"),
        role=UserRole.admin,
        is_active=True,
        must_change_password=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    token = create_user_access_token(admin)
    db.close()
    monkeypatch.setattr(openapi_docs_gate, "SessionLocal", factory)
    request = _http_request(
        client_ip="203.0.113.9", headers=[(b"authorization", f"Bearer {token}".encode())]
    )

    with pytest.raises(HTTPException) as exc:
        health_checks.assert_health_deep_access(request)
    assert exc.value.status_code == 403
    engine.dispose()


# ---------------------------------------------------------------------------
# SEC-auth-F14 / SEC-portal-F7: multi-worker forces Redis and does not silently fall back
# ---------------------------------------------------------------------------


def test_multiworker_forces_redis_backends(monkeypatch):
    monkeypatch.setenv("UVICORN_WORKERS", "2")
    monkeypatch.setattr(security_bootstrap, "_redis_reachable", lambda _url: True, raising=False)
    patched = Settings(
        app_env="production",
        secret_key="s" * 48,
        default_admin_password="Strong-pass-123",
        redis_url="redis://127.0.0.1:6379/0",
        auth_rate_limit_backend="memory",
        api_rate_limit_backend="memory",
        default_admin_password_hash="",
    )
    security_bootstrap.validate_panel_settings(patched)

    assert patched.auth_rate_limit_backend == "redis"
    assert patched.api_rate_limit_backend == "redis"


def test_multiworker_fails_when_redis_is_unreachable(monkeypatch):
    monkeypatch.setenv("UVICORN_WORKERS", "2")
    monkeypatch.setattr(security_bootstrap, "_redis_reachable", lambda _url: False, raising=False)
    patched = Settings(
        app_env="production",
        secret_key="s" * 48,
        default_admin_password="Strong-pass-123",
        redis_url="redis://127.0.0.1:6379/0",
        auth_rate_limit_backend="redis",
        api_rate_limit_backend="redis",
    )
    with pytest.raises(SystemExit):
        security_bootstrap.validate_panel_settings(patched)


def test_redis_backend_does_not_silently_fall_back_in_multiworker(monkeypatch):
    monkeypatch.setenv("UVICORN_WORKERS", "2")

    def _broken(self, *_args, **_kwargs):
        raise RuntimeError("redis down")

    monkeypatch.setattr(RedisRateLimitBackend, "__init__", _broken)
    monkeypatch.setattr(RedisRateLimitBackend, "ping", lambda self: True, raising=False)
    with pytest.raises(RuntimeError):
        create_rate_limit_backend(backend="redis", redis_url="redis://x", prefix="p:", label="Test")


# ---------------------------------------------------------------------------
# SEC-portal-F2: portal download skips unavailable nodes and per-client fallback errors
# ---------------------------------------------------------------------------


def test_read_portal_profile_skips_unavailable_first_node(monkeypatch):
    from app.services import client_portal as portal

    resolution = SimpleNamespace(kind="user", user_row=SimpleNamespace(user_id=7))
    monkeypatch.setattr(portal, "_owned_portal_targets", lambda _db, user_id: [(1, "alice"), (2, "bob")])
    monkeypatch.setattr(
        portal,
        "_portal_node_info",
        lambda _db, _ids: {1: portal.PortalNodeInfo("one", False), 2: portal.PortalNodeInfo("two", False)},
    )
    calls: list[tuple[int, str]] = []

    def _read(_db, *, node_id, client_name, **_kwargs):
        calls.append((node_id, client_name))
        if node_id == 1:
            raise httpx.ConnectError("node down")
        return ("bob.ovpn", "PROFILE")

    monkeypatch.setattr(portal, "_read_client_portal_profile", _read)

    filename, content = portal.read_portal_profile(
        MagicMock(), resolution, file_id="f1", client_name="alice"
    )

    assert filename == "bob.ovpn"
    assert content == "PROFILE"
    assert calls == [(1, "alice"), (2, "bob")]


def test_list_files_falls_back_and_survives_per_client_error(monkeypatch):
    from app.services import client_portal as portal

    config = SimpleNamespace(node_id=1, client_name="alice", vpn_type=SimpleNamespace(value="openvpn"), id=1, owner_id=7)
    adapter = SimpleNamespace(
        get_profile_files_batch=lambda _items: (_ for _ in ()).throw(httpx.ConnectError("batch down")),
        get_profile_files=lambda *_a: (_ for _ in ()).throw(httpx.ConnectError("client down")),
    )
    monkeypatch.setattr(portal, "_adapter_for_node_id", lambda _db, _node_id: adapter)
    monkeypatch.setattr(portal, "_owner_for_config", lambda _db, _config: None)
    monkeypatch.setattr(portal, "_portal_visibility_policy", lambda _db, _owner: {})

    assert portal._list_files_for_configs(MagicMock(), [config]) == []


# ---------------------------------------------------------------------------
# SEC-portal-F3: portal link operations and public download/redeem are audited
# ---------------------------------------------------------------------------


def test_client_portal_link_create_is_audited_without_token(monkeypatch):
    row = SimpleNamespace(token="c_SUPER_SECRET_TOKEN")
    monkeypatch.setattr(client_portal_router, "_require_portal_enabled", lambda: None)
    monkeypatch.setattr(client_portal_router, "_require_portal_domain", lambda _db: "https://portal.example.com")
    monkeypatch.setattr(client_portal_router, "_assert_can_manage_client", lambda *_a, **_k: None)
    monkeypatch.setattr(client_portal_router, "get_or_create_portal_token", lambda *_a, **_k: row)
    monkeypatch.setattr(client_portal_router, "link_response", lambda _db, _row: {"url": "x"})
    monkeypatch.setattr(client_portal_router.settings, "audit_log_enabled", True)
    captured: list[dict] = []
    monkeypatch.setattr(
        client_portal_router,
        "log_action",
        lambda _db, **kwargs: captured.append(kwargs),
        raising=False,
    )
    admin = SimpleNamespace(id=1, username="admin", role=UserRole.admin)
    request = _http_request(client_ip="198.51.100.4")

    client_portal_router.create_portal_link("alice", request, MagicMock(), admin)

    assert captured, "create_portal_link must write an audit event"
    assert "c_SUPER_SECRET_TOKEN" not in str(captured[0].get("details") or "")
    assert captured[0]["action"] == "portal_link_create"


def test_client_portal_rotate_and_revoke_are_audited_without_token(monkeypatch):
    row = SimpleNamespace(token="c_ROTATED_SECRET")
    monkeypatch.setattr(client_portal_router, "_require_portal_enabled", lambda: None)
    monkeypatch.setattr(client_portal_router, "_require_portal_domain", lambda _db: "https://portal.example.com")
    monkeypatch.setattr(client_portal_router, "_assert_can_manage_client", lambda *_a, **_k: None)
    monkeypatch.setattr(client_portal_router, "rotate_portal_token", lambda *_a, **_k: row)
    monkeypatch.setattr(client_portal_router, "revoke_portal_token", lambda *_a, **_k: None)
    monkeypatch.setattr(client_portal_router, "link_response", lambda _db, _row: {"url": "x"})
    monkeypatch.setattr(client_portal_router.settings, "audit_log_enabled", True)
    captured: list[dict] = []
    monkeypatch.setattr(
        client_portal_router,
        "log_action",
        lambda _db, **kwargs: captured.append(kwargs),
        raising=False,
    )
    admin = SimpleNamespace(id=1, username="admin", role=UserRole.admin)
    request = _http_request(client_ip="198.51.100.4")

    client_portal_router.rotate_portal_link("alice", request, MagicMock(), admin)
    client_portal_router.revoke_portal_link("alice", request, MagicMock(), admin)

    assert [call["action"] for call in captured] == ["portal_link_rotate", "portal_link_revoke"]
    assert all("ROTATED_SECRET" not in str(call) for call in captured)


def test_public_portal_redeem_is_audited_without_code(monkeypatch):
    row = SimpleNamespace(
        kind="client", token="c_SECRET_TOKEN", client_row=SimpleNamespace(node_id=1, client_name="alice")
    )
    monkeypatch.setattr(
        public_portal_router,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _k: True),
    )
    monkeypatch.setattr(public_portal_router, "assert_portal_host", lambda *_a, **_k: None)
    monkeypatch.setattr(public_portal_router, "assert_portal_action_origin", lambda *_a, **_k: None)
    monkeypatch.setattr(public_portal_router.ip_restriction_service, "get_client_ip", lambda _r: "198.51.100.4")
    monkeypatch.setattr(public_portal_router.public_download_rate_limit_service, "consume", lambda _ip: None)
    monkeypatch.setattr(public_portal_router, "get_valid_portal_token", lambda _db, _token: row)
    monkeypatch.setattr(public_portal_router.portal_redeem_lockout_service, "check", lambda _t: None)
    monkeypatch.setattr(public_portal_router.portal_redeem_lockout_service, "record_success", lambda _t: None)
    monkeypatch.setattr(
        public_portal_router,
        "redeem_public_portal_code",
        lambda *_a, **_k: {"grant_days": 30, "protocols_applied": ["openvpn"]},
    )
    monkeypatch.setattr(public_portal_router.settings, "audit_log_enabled", True)
    captured: list[dict] = []
    monkeypatch.setattr(
        public_portal_router,
        "log_action",
        lambda _db, **kwargs: captured.append(kwargs),
        raising=False,
    )

    public_portal_router.portal_redeem(
        "c_SECRET_TOKEN",
        SimpleNamespace(code="CODE_SECRET"),
        _http_request(),
        MagicMock(),
    )

    assert captured and captured[0]["action"] == "portal_unlock_redeem"
    assert "CODE_SECRET" not in str(captured[0])
    assert "SECRET_TOKEN" not in str(captured[0])


def test_public_portal_download_is_audited_without_token(monkeypatch):
    row = SimpleNamespace(kind="client", token="c_SECRET_TOKEN", client_row=SimpleNamespace(node_id=1, client_name="alice"))
    monkeypatch.setattr(public_portal_router, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _k: True))
    monkeypatch.setattr(public_portal_router, "assert_portal_host", lambda *_a, **_k: None)
    monkeypatch.setattr(public_portal_router.ip_restriction_service, "get_client_ip", lambda _r: "198.51.100.4")
    monkeypatch.setattr(public_portal_router.public_download_rate_limit_service, "consume", lambda _ip: None)
    monkeypatch.setattr(public_portal_router, "get_valid_portal_token", lambda _db, _token: row)
    monkeypatch.setattr(
        public_portal_router, "read_portal_profile", lambda *_a, **_k: ("alice.ovpn", b"data")
    )
    monkeypatch.setattr(
        public_portal_router.settings, "audit_log_enabled", True, raising=False
    )
    captured: list[dict] = []
    monkeypatch.setattr(
        public_portal_router,
        "log_action",
        lambda _db, **kwargs: captured.append(kwargs),
        raising=False,
    )

    public_portal_router.portal_download("c_SECRET_TOKEN", _http_request(), MagicMock(), file_id="f1")

    assert captured, "portal_download must write an audit event"
    assert captured[0]["action"] == "config_download"
    assert "SECRET_TOKEN" not in str(captured[0])


# ---------------------------------------------------------------------------
# SEC-portal-F6: redeem lockout key hashes the portal token
# ---------------------------------------------------------------------------


def test_portal_redeem_lockout_does_not_store_raw_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "api_rate_limit_backend", "memory")
    service = PortalRedeemLockoutService()
    token = "c_RAW_SECRET_PORTAL_TOKEN"
    service.record_failure(token)
    for _ in range(4):
        service.record_failure(token)
    with pytest.raises(RateLimitExceeded):
        service.check(token)
    backend = service._limiter._backend
    assert backend._events
    assert all(token not in key for key in backend._events)
    digest = hashlib.sha256(token.encode()).hexdigest()
    assert any(digest in key for key in backend._events)


# ---------------------------------------------------------------------------
# SEC-telegram-F4: bot limits cover /admin, callbacks, widgets and inline
# ---------------------------------------------------------------------------


_SNAP = TelegramBotSettingsSnapshot(
    bot_token="bot-token",
    interactive_enabled=True,
    bot_username="bot",
    webhook_set_at="",
    webhook_secret_set=True,
    token_set=True,
)


def _bot_context(db, *, user=None) -> BotContext:
    return BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=42,
        telegram_user_id="42",
        user=user,
        settings=_SNAP,
    )


def test_admin_command_obeys_command_rate_limit(monkeypatch):
    handler = AsyncMock()
    monkeypatch.setattr(
        "app.services.telegram_bot_handlers.chat.handle_admin_chat",
        handler,
    )
    consumed: list[str] = []
    monkeypatch.setattr(
        bot_module.telegram_bot_command_rate_limit_service,
        "consume",
        lambda _db, tg_id: consumed.append(tg_id) or "Слишком много команд",
    )
    from app.services import telegram_bot as bot_mod

    asyncio.run(bot_mod._dispatch_command(_bot_context(MagicMock(), user=None), "/admin", ""))

    assert consumed == ["42"]
    handler.assert_not_awaited()


def test_guest_command_obeys_command_rate_limit(monkeypatch):
    guest = AsyncMock()
    monkeypatch.setattr(bot_module, "send_guest_unlinked", guest)
    consumed: list[str] = []
    monkeypatch.setattr(
        bot_module.telegram_bot_command_rate_limit_service,
        "consume",
        lambda _db, tg_id: consumed.append(tg_id) or "Слишком много команд",
    )

    asyncio.run(bot_module._dispatch_command(_bot_context(MagicMock(), user=None), "/status", ""))

    assert consumed == ["42"]
    guest.assert_not_awaited()


def test_callback_obeys_command_rate_limit(monkeypatch):
    dispatch = AsyncMock()
    monkeypatch.setattr(bot_module, "answer_callback_query", AsyncMock())
    monkeypatch.setattr(bot_module, "_dispatch_callback", dispatch)
    consumed: list[str] = []
    monkeypatch.setattr(
        bot_module.telegram_bot_command_rate_limit_service,
        "consume",
        lambda _db, tg_id: consumed.append(tg_id) or "Слишком много команд",
    )
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        callback = {
            "id": "cb-1",
            "data": "help",
            "from": {"id": 42},
            "message": {"message_id": 1, "chat": {"id": 42, "type": "private"}},
        }
        asyncio.run(
            bot_module.TelegramBotService()._handle_callback(
                db, callback, mini_app_url="https://panel/api/tg-mini", settings=_SNAP
            )
        )
    finally:
        db.close()
        engine.dispose()

    assert consumed == ["42"]
    dispatch.assert_not_awaited()


def test_widget_and_inline_queries_obey_command_rate_limit(monkeypatch):
    from app.services import telegram_widgets as widgets

    monkeypatch.setattr(
        bot_module, "load_telegram_bot_settings_snapshot", lambda _db: _SNAP
    )
    widget_handler = AsyncMock()
    monkeypatch.setattr(widgets, "handle_widget_query", widget_handler)
    inline_handler = AsyncMock()
    monkeypatch.setattr(bot_module.TelegramBotService, "_handle_inline_query", inline_handler)
    consumed: list[str] = []
    monkeypatch.setattr(
        bot_module.telegram_bot_command_rate_limit_service,
        "consume",
        lambda _db, tg_id: consumed.append(tg_id) or "Слишком много команд",
    )

    query = {
        "id": "wq-1",
        "from": {"id": 42},
        "chat": {"id": 42, "type": "private"},
        "message_id": 1,
        "data": "x",
    }
    service = bot_module.TelegramBotService()
    asyncio.run(service.handle_update(MagicMock(), {"widget_query": query}, mini_app_url="https://panel/api/tg-mini"))
    asyncio.run(
        service.handle_update(
            MagicMock(),
            {"inline_query": {"id": "iq-1", "from": {"id": 42}, "query": "cfg"}},
            mini_app_url="https://panel/api/tg-mini",
        )
    )

    assert consumed == ["42", "42"]
    widget_handler.assert_not_awaited()
    inline_handler.assert_not_awaited()


# ---------------------------------------------------------------------------
# SEC-frontend-F3 backend half: direct /index.html still gets nonce and no-store
# ---------------------------------------------------------------------------


def test_spa_index_html_direct_request_gets_nonce_and_no_store(tmp_path):
    from app.services.html_csp import CSP_NONCE_PLACEHOLDER

    index_file = tmp_path / "index.html"
    index_file.write_text(
        f'<!doctype html><meta name="csp-nonce" content="{CSP_NONCE_PLACEHOLDER}" />'
        f'<script type="module" src="./assets/app.js" nonce="{CSP_NONCE_PLACEHOLDER}"></script>',
        encoding="utf-8",
    )
    request = _http_request(path="/index.html")
    request.scope["state"] = {"csp_nonce": "nonce-123"}
    request.state.csp_nonce = "nonce-123"
    helper = getattr(main_module, "_spa_file_response", None)
    assert helper is not None

    response = helper(
        request,
        "index.html",
        dist_root=tmp_path.resolve(),
        index_file=index_file,
        portal_root=False,
    )

    body = response.body.decode("utf-8")
    assert CSP_NONCE_PLACEHOLDER not in body
    assert "nonce-123" in body
    assert "no-store" in response.headers.get("cache-control", "")


# ---------------------------------------------------------------------------
# SEC-injection-F3: /awg2/restore enforces an upload size limit
# ---------------------------------------------------------------------------


def test_awg2_restore_rejects_oversized_archive(monkeypatch):
    import io

    from fastapi import UploadFile

    monkeypatch.setattr(awg2_router, "MAX_AWG2_RESTORE_BYTES", 10, raising=False)
    monkeypatch.setattr(awg2_router, "get_active_node", lambda _db: SimpleNamespace(id=1, name="n", host="h"))
    monkeypatch.setattr(awg2_router, "require_ha_primary_for_config_ops", lambda *_a, **_k: None)
    adapter = SimpleNamespace(restore_awg2_backup=lambda content, name: {"success": True, "size": len(content)})
    monkeypatch.setattr(awg2_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(awg2_router, "_enqueue_ha_awg2_from_active", lambda *_a, **_k: None)
    archive = UploadFile(filename="backup.tar.gz", file=io.BytesIO(b"x" * 50))

    with pytest.raises(HTTPException) as exc:
        awg2_router.awg2_restore(
            archive=archive, db=MagicMock(), admin=SimpleNamespace(id=1, username="admin")
        )

    assert exc.value.status_code == 413
