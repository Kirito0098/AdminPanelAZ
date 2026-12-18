"""ActiveSessionMiddleware works when the panel is mounted under ACCESS_PATH."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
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


@pytest.mark.parametrize(("access_path", "request_path"), [("/panel", "/panel/api/ping"), ("", "/api/ping")])
def test_touch_runs_on_api_requests(monkeypatch, access_path, request_path):
    client, touch = _client(monkeypatch, access_path)

    response = client.get(
        request_path,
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
