"""ACCESS_PATH из формы публикации не принимает protocol-relative и пустые сегменты."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.services.panel_paths import AccessPathError, normalize_access_path_input


@pytest.mark.parametrize(
    "raw",
    [
        "//evil",
        "//evil.example",
        "https://evil.example",
        "/panel//sub",
        "/panel/../sub",
        "/a.b",
        "/a?b",
        "/a#b",
        "/api",
        "/assets",
        "/p",
        "/p/token",
    ],
)
def test_access_path_input_rejects_unsafe_values(raw):
    with pytest.raises(AccessPathError):
        normalize_access_path_input(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ""),
        ("/", ""),
        ("panel", "/panel"),
        ("/panel/", "/panel"),
        ("/panel/sub_1", "/panel/sub_1"),
    ],
)
def test_access_path_input_accepts_valid_values(raw, expected):
    assert normalize_access_path_input(raw) == expected


def test_publish_endpoint_rejects_protocol_relative_access_path(monkeypatch):
    from app.routers import settings_vpn_network as router_module
    from app.schemas import VpnNetworkPublishRequest

    monkeypatch.setattr(
        router_module,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: True),
    )
    monkeypatch.setattr(router_module, "format_az_panel_domain_conflict_message", lambda domain: None)

    with pytest.raises(HTTPException) as exc_info:
        router_module.publish_vpn_network(
            VpnNetworkPublishRequest(mode="nginx_le", domain="panel.example.com", access_path="//evil"),
            request=SimpleNamespace(),
            db=MagicMock(),
            admin=SimpleNamespace(id=1, username="admin"),
        )

    assert exc_info.value.status_code == 400


def test_settings_env_rows_show_effective_normalized_access_path():
    from app.routers.settings_vpn_network import _vpn_network_env_rows

    rows = _vpn_network_env_rows(
        [{"label": "ACCESS_PATH (подпуть на домене)", "value": "//evil", "mono": True}]
    )

    assert rows[0].value == "/evil"


@pytest.mark.parametrize("stored", ["/p", "/p/panel"])
def test_panel_already_living_under_the_portal_path_still_starts(stored):
    from app.config import Settings

    assert Settings(access_path=stored).access_path == stored
