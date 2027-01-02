"""Antizapret panel HTTP timeout budgets outlive the agent subprocess budgets."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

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


def test_parallel_client_deletes_do_not_restore_each_other(tmp_path):
    """client.sh переписывает общий конфиг целиком: параллельные запуски теряли бы чужое удаление."""
    names = [f"c{i}" for i in range(8)]
    conf = tmp_path / "vpn.conf"
    conf.write_text("".join(f"{name}\n" for name in names))
    script = tmp_path / "client.sh"
    script.write_text(
        f'#!/bin/sh\nrest=$(grep -vx "$2" {conf})\nsleep 0.05\nprintf "%s\\n" "$rest" > {conf}\n'
    )
    script.chmod(0o755)
    service = antizapret.AntiZapretService(base_path=tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(service.delete_wireguard_client, names))
    assert conf.read_text().split() == []


@pytest.mark.parametrize(
    ("method", "stream", "code"),
    [
        ("list_openvpn_clients", "stderr", 503),
        ("list_wireguard_clients", "stderr", 503),
        ("list_wireguard_clients", "stdout", 502),
    ],
)
def test_incomplete_client_list_is_not_imported(tmp_path, method, stream, code):
    script = tmp_path / "client.sh"
    redirect = " >&2" if stream == "stderr" else ""
    script.write_text(f"#!/bin/sh\necho ivan\necho 'grep: /missing: No such file or directory'{redirect}\n")
    script.chmod(0o700)
    service = antizapret.AntiZapretService(base_path=tmp_path)
    with pytest.raises(antizapret.HTTPException) as exc:
        getattr(service, method)()
    assert exc.value.status_code == code
