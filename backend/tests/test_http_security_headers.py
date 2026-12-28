"""Crawl policy: portal pages and the panel API are noindexed regardless of ACCESS_PATH."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.middleware.http_security as http_security
from app.config import get_settings


def _settings_with_access_path(access_path: str):
    return get_settings().model_copy(update={"access_path": access_path})


@pytest.mark.parametrize(
    ("path", "access_path", "expected"),
    [
        ("/p/abc", "/panel", True),
        ("/p", "/panel", True),
        ("/panel/api/public/route-download/x", "/panel", True),
        ("/panel/login", "/panel", True),
        ("/panel/settings/security", "/panel", True),
        ("/login", "", True),
        ("/p/abc", "", True),
        ("/api/public/route-download/x", "", True),
        ("/favicon.svg", "/panel", False),
        ("/favicon.svg", "", False),
    ],
)
def test_should_noindex_path_covers_panel_and_portal_without_blanket_static(path: str, access_path: str, expected: bool):
    assert http_security.should_noindex_path(path, _settings_with_access_path(access_path)) is expected


@pytest.mark.parametrize("path", ["/p/abc", "/panel/api/public/route-download/x"])
def test_middleware_sets_noindex_on_portal_and_public_api(monkeypatch, path: str):
    patched = _settings_with_access_path("/panel")
    monkeypatch.setattr(http_security, "settings", patched)
    monkeypatch.setattr(http_security, "get_settings", lambda: patched)
    app = FastAPI()
    app.add_middleware(http_security.HttpSecurityMiddleware)

    @app.get("/p/{full_path:path}")
    async def portal(full_path: str):
        return {"ok": True}

    @app.get("/panel/api/public/{rest:path}")
    async def public_api(rest: str):
        return {"ok": True}

    response = TestClient(app).get(path)

    assert "noindex" in response.headers.get("x-robots-tag", "")


@pytest.mark.parametrize("publish_mode, sent", [("nginx_le", True), ("nginx_selfsigned", False)])
def test_hsts_covers_only_the_panel_host_and_only_a_trusted_certificate(monkeypatch, publish_mode: str, sent: bool):
    patched = _settings_with_access_path("").model_copy(update={"behind_nginx": True, "publish_mode": publish_mode})
    monkeypatch.setattr(http_security, "settings", patched)
    monkeypatch.setattr(http_security, "get_settings", lambda: patched)
    app = FastAPI()
    app.add_middleware(http_security.HttpSecurityMiddleware)

    header = TestClient(app).get("/").headers.get("strict-transport-security")

    assert (header is not None) is sent
    assert "includeSubDomains" not in (header or "")
