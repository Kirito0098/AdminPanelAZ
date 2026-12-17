"""Old (<=2.26) UI calls routes removed in 2.27.0: answer 410 with a Russian hint, not bare 'Not Found'."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.database import get_db

GONE_DETAIL = (
    "Интерфейс панели устарел: обновите страницу (Ctrl+F5). "
    "QR-коды убраны в версии 2.27.0, скачивайте профиль кнопкой «Скачать»."
)


def _app(prefix: str, *, authed: bool) -> TestClient:
    from app.routers import legacy_gone

    app = FastAPI()
    app.include_router(legacy_gone.configs_router, prefix=prefix)
    app.include_router(legacy_gone.public_router, prefix=prefix)
    app.dependency_overrides[get_db] = lambda: pytest.fail("legacy stubs must not touch the DB")
    if authed:
        app.dependency_overrides[get_current_user] = lambda: MagicMock()
    return TestClient(app)


@pytest.mark.parametrize("prefix", ["/api", "/panel/api"])
@pytest.mark.parametrize("path", ["/configs/5/download?path=a.ovpn", "/configs/5/qr?path=a.ovpn&mode=profile"])
def test_authenticated_legacy_config_routes_are_gone(prefix, path):
    resp = _app(prefix, authed=True).get(f"{prefix}{path}")
    assert resp.status_code == 410
    assert resp.json() == {"detail": GONE_DETAIL}


@pytest.mark.parametrize("path", ["/configs/5/download", "/configs/999999/qr"])
def test_legacy_config_routes_keep_auth_requirement(path):
    resp = _app("/api", authed=False).get(f"/api{path}")
    assert resp.status_code == 401


@pytest.mark.parametrize("prefix", ["/api", "/panel/api"])
@pytest.mark.parametrize("method", ["get", "post"])
def test_public_qr_download_is_gone_and_rate_limited(prefix, method):
    client = _app(prefix, authed=False)
    with (
        patch("app.routers.legacy_gone.ip_restriction_service") as ip_svc,
        patch("app.routers.legacy_gone.public_download_rate_limit_service") as rl,
    ):
        ip_svc.get_client_ip.return_value = "203.0.113.10"
        resp = getattr(client, method)(f"{prefix}/public/qr-download/sometoken")
    assert resp.status_code == 410
    assert resp.json() == {"detail": GONE_DETAIL}
    rl.consume.assert_called_once_with("203.0.113.10")


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/configs/5/download"),
        ("GET", "/configs/5/qr"),
        ("GET", "/public/qr-download/tok"),
        ("POST", "/public/qr-download/tok"),
    ],
)
def test_stubs_are_mounted_in_main_app_under_runtime_prefix(method, path):
    from starlette.routing import Match

    from app.main import _API_PREFIX, app

    scope = {"type": "http", "method": method, "path": f"{_API_PREFIX}{path}", "root_path": "", "headers": []}
    assert any(route.matches(scope)[0] == Match.FULL for route in app.router.routes)
