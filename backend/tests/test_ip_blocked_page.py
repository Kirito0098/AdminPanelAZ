"""GET /ip-blocked redirects to login unless the source is banned, then returns a JSON 403."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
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


@pytest.mark.parametrize(
    ("enabled", "allowed", "banned", "expected_status", "expected_location"),
    [
        (False, False, False, 302, LOGIN_PATH),
        (True, True, False, 302, LOGIN_PATH),
        (True, False, True, 403, None),
    ],
)
def test_ip_blocked_page_redirects_or_returns_json_403(
    monkeypatch, enabled, allowed, banned, expected_status, expected_location
):
    response = _client(monkeypatch, enabled=enabled, allowed=allowed, banned=banned).get(
        "/ip-blocked", follow_redirects=False
    )

    assert response.status_code == expected_status
    if expected_location is not None:
        assert response.headers["location"] == expected_location
    else:
        assert "detail" in response.json()
