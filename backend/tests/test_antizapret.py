"""Antizapret panel HTTP timeout budgets outlive the agent subprocess budgets."""

from __future__ import annotations

import pytest

from app.services import antizapret


def test_antizapret_panel_timeouts_outlive_agent_budgets():
    assert antizapret.recreate_profiles_agent_timeout_seconds() > antizapret.RECREATE_PROFILES_TIMEOUT_SECONDS
    assert antizapret.dns_servers_agent_timeout_seconds() > 240
    assert antizapret.client_subnets_agent_timeout_seconds() > 600
    assert antizapret.openvpn_conf_patch_agent_timeout_seconds(units=6) > 6 * 60 * 2
    assert antizapret.openvpn_protocols_agent_timeout_seconds() > 6 * 120
    assert antizapret.openvpn_multihome_agent_timeout_seconds() > 4 * 60
    assert antizapret.openvpn_patch_build_agent_timeout_seconds() > 1800


@pytest.mark.parametrize(
    ("method", "output"),
    [
        ("list_openvpn_clients", "\nOpenVPN client names:\nOpenVPN-petr\nivan\n"),
        ("list_wireguard_clients", "\nWireGuard/AmneziaWG client names:\nWireGuard-home\nivan\n"),
    ],
)
def test_client_named_like_the_header_stays_in_the_list(monkeypatch, tmp_path, method, output):
    service = antizapret.AntiZapretService(base_path=tmp_path)
    monkeypatch.setattr(service, "_run_client_script", lambda *_args, **_kwargs: output)

    assert getattr(service, method)() == [output.split("\n")[2], "ivan"]
