"""GET /ip-blocked отвечает 302 с заголовком Location, а не пустым HTML-телом."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import get_settings
from app.database import get_db
from app.routers import ip_blocked
from app.services.panel_paths import with_access_path

LOGIN_PATH = with_access_path(get_settings(), "/login")


def _client(monkeypatch, *, enabled: bool, allowed: bool, banned: bool = False) -> TestClient:
    settings_payload = {"ip_restriction_enabled": enabled}
    monkeypatch.setattr(ip_blocked.ip_restriction_service, "get_settings", lambda db: settings_payload)
    monkeypatch.setattr(ip_blocked.ip_restriction_service, "get_client_ip", lambda request: "203.0.113.9")
    monkeypatch.setattr(
        ip_blocked.ip_restriction_service, "is_ip_allowed", lambda db, ip: allowed
    )
    monkeypatch.setattr(
        ip_blocked.ip_restriction_service,
        "touch_ip_blocked_presence",
        lambda db, ip: {"banned": banned},
    )
    monkeypatch.setattr(
        ip_blocked.ip_restriction_service,
        "_scanner_runtime_settings",
        lambda db: {"block_ip_blocked_dwell": False, "ip_blocked_dwell_seconds": 0},
    )
    app = FastAPI()
    app.include_router(ip_blocked.router)
    app.dependency_overrides[get_db] = lambda: SimpleNamespace()
    return TestClient(app)


def test_restriction_off_redirects_to_login(monkeypatch):
    response = _client(monkeypatch, enabled=False, allowed=False).get(
        "/ip-blocked", follow_redirects=False
    )

    assert response.status_code == 302
    assert response.headers["location"] == LOGIN_PATH


def test_allowed_ip_redirects_to_login(monkeypatch):
    response = _client(monkeypatch, enabled=True, allowed=True).get(
        "/ip-blocked", follow_redirects=False
    )

    assert response.status_code == 302
    assert response.headers["location"] == LOGIN_PATH


def test_banned_ip_gets_json_403(monkeypatch):
    response = _client(monkeypatch, enabled=True, allowed=False, banned=True).get("/ip-blocked")

    assert response.status_code == 403
    assert response.json()["detail"] == "Доступ заблокирован"
