"""Фичегейт vpn_network один для всех эндпоинтов, сбой блока портала виден в логе и подсказке."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.routers import settings_vpn_network as router_module
from app.schemas import VpnNetworkPublishRequest


def _admin():
    return SimpleNamespace(id=1, username="admin")


def _disabled_features(monkeypatch):
    monkeypatch.setattr(
        router_module,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: False),
    )


@pytest.mark.parametrize(
    "call",
    [
        lambda: router_module.get_vpn_network_settings(request=SimpleNamespace(), _=_admin()),
        lambda: router_module.get_vpn_network_domain_ssl("example.com", _=_admin()),
        lambda: router_module.get_vpn_network_port_status(443, "backend", _=_admin()),
        lambda: router_module.publish_vpn_network(
            VpnNetworkPublishRequest(mode="http_direct"),
            request=SimpleNamespace(),
            db=MagicMock(),
            admin=_admin(),
        ),
    ],
)
def test_every_endpoint_uses_the_same_gate(monkeypatch, call):
    _disabled_features(monkeypatch)

    with pytest.raises(HTTPException) as exc_info:
        call()

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Раздел «Адрес сайта и HTTPS» отключён администратором."


def _stub_settings_dependencies(monkeypatch, session_factory):
    monkeypatch.setattr(
        router_module,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: True),
    )
    monkeypatch.setattr(
        router_module,
        "build_panel_publish_context",
        lambda **kwargs: {
            "mode_key": "nginx_le",
            "mode_title": "nginx + Let's Encrypt",
            "bullet_points": [],
            "internal_url": "http://127.0.0.1:8000",
            "primary_urls": [],
            "env_rows": [],
            "backend_port": "8000",
            "active_publish_mode": "nginx_le",
        },
    )
    monkeypatch.setattr(router_module, "build_vpn_network_publish_modes", lambda: [])
    monkeypatch.setattr(
        router_module,
        "resolve_vpn_network_request_url",
        lambda *args, **kwargs: "https://panel.example.com/",
    )
    monkeypatch.setattr(router_module, "discover_ssl_certificate_candidates", lambda **kwargs: [])
    monkeypatch.setattr(
        router_module, "build_uvicorn_publish_warnings", lambda **kwargs: []
    )
    monkeypatch.setattr(router_module, "build_subpath_publish_warnings", lambda **kwargs: [])
    monkeypatch.setattr(router_module, "read_az_vpn_hosts", lambda: [])
    import app.database as database_module

    monkeypatch.setattr(database_module, "SessionLocal", session_factory)


def test_portal_block_failure_is_logged_and_visible(monkeypatch, caplog):
    def _boom(db):
        raise RuntimeError("битая запись портала")

    import app.services.client_portal as client_portal

    monkeypatch.setattr(client_portal, "get_portal_domain", _boom)
    _stub_settings_dependencies(monkeypatch, lambda: MagicMock())

    with caplog.at_level(logging.WARNING, logger="app.routers.settings_vpn_network"):
        response = router_module.get_vpn_network_settings(request=SimpleNamespace(), _=_admin())

    assert response.portal_domain is None
    assert response.suggested_portal_domain is None
    assert "Не удалось проверить портал" in (response.portal_dns_hint or "")
    assert any("portal block failed" in record.message for record in caplog.records)
