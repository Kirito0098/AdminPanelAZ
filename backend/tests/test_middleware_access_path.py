"""ActiveSessionMiddleware works when the panel is mounted under ACCESS_PATH."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.middleware.active_session as active_session


def _client(monkeypatch, access_path: str) -> tuple[TestClient, MagicMock]:
    monkeypatch.setattr(active_session, "get_settings", lambda: SimpleNamespace(access_path=access_path))
    touch = MagicMock()
    monkeypatch.setattr(active_session, "_touch_session", touch)
    app = FastAPI()
    app.add_middleware(active_session.ActiveSessionMiddleware)
    prefix = f"{access_path}/api" if access_path else "/api"

    @app.get(f"{prefix}/ping")
    async def ping():
        return {"ok": True}

    @app.get(f"{prefix}/auth/refresh")
    async def refresh():
        return {"ok": True}

    return TestClient(app), touch


def test_touch_runs_on_access_path_api_requests(monkeypatch):
    client, touch = _client(monkeypatch, "/panel")

    response = client.get(
        "/panel/api/ping",
        headers={"Authorization": "Bearer token", "X-Client-Timezone": "Europe/Moscow"},
    )

    assert response.status_code == 200
    assert touch.call_count == 1


def test_skip_paths_are_matched_after_stripping_access_path(monkeypatch):
    client, touch = _client(monkeypatch, "/panel")

    response = client.get(
        "/panel/api/auth/refresh",
        headers={"Authorization": "Bearer token", "X-Client-Timezone": "Europe/Moscow"},
    )

    assert response.status_code == 200
    touch.assert_not_called()


def test_plain_api_paths_still_work_without_access_path(monkeypatch):
    client, touch = _client(monkeypatch, "")

    client.get("/api/ping", headers={"Authorization": "Bearer token", "X-Client-Timezone": "Europe/Moscow"})

    assert touch.call_count == 1
