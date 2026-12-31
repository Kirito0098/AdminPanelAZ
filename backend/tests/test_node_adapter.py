"""Node adapter request boundaries: timeout budgets, streamed downloads, SSE, local restart."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import HTTPException

from app.services import antizapret, awg2, node_adapter, node_link_errors, node_update
from app.services.node_adapter import LocalNodeAdapter, RemoteNodeAdapter, node_agent_request
from app.services.proxy_node_adapter import ProxyNodeAdapter


def test_node_adapter_uses_panel_timeout_budgets(monkeypatch):
    adapter = RemoteNodeAdapter("10.0.0.5", 9100, "k" * 32)
    timeouts: dict[str, float] = {}

    def fake_request(method, path, **kwargs):
        timeouts[path] = kwargs.get("timeout", 0.0)
        return {}

    monkeypatch.setattr(adapter, "_request", fake_request)
    monkeypatch.setattr(adapter, "_request_bytes", lambda method, path, **kw: timeouts.setdefault(path, kw.get("timeout", 0.0)) or b"")

    adapter.recreate_profiles()
    adapter.apply_dns_servers(antizapret=1, vpn=1)
    adapter.apply_client_subnets(alternative_client_ip=False, alternative_fake_ip=False)
    adapter.apply_openvpn_tuning(duplicate=True, logs=True)
    adapter.apply_protocols({"openvpn-server@antizapret-udp": True})
    adapter.apply_openvpn_patch(2)
    adapter.ensure_openvpn_multihome(True)
    adapter.check_updates()
    adapter.apply_update()
    adapter.awg2_add_client("ivan")
    adapter.awg2_obfuscation_regenerate()
    adapter.apply_awg2_runtime()

    assert timeouts["/configs/recreate-profiles"] == antizapret.recreate_profiles_agent_timeout_seconds()
    assert timeouts["/configs/dns-servers"] == antizapret.dns_servers_agent_timeout_seconds()
    assert timeouts["/configs/client-subnets"] == antizapret.client_subnets_agent_timeout_seconds()
    assert timeouts["/openvpn/tuning"] == antizapret.openvpn_conf_patch_agent_timeout_seconds(units=4)
    assert timeouts["/openvpn/protocols"] == antizapret.openvpn_protocols_agent_timeout_seconds()
    assert timeouts["/openvpn/patch"] == antizapret.openvpn_patch_build_agent_timeout_seconds()
    assert timeouts["/openvpn/multihome"] == antizapret.openvpn_multihome_agent_timeout_seconds()
    assert timeouts["/system/updates"] == node_update.check_updates_agent_timeout_seconds()
    assert timeouts["/system/update"] == node_update.node_update_agent_timeout_seconds()
    assert timeouts["/clients/amneziawg2"] == awg2.awg2_client_agent_timeout_seconds()
    assert timeouts["/awg2/obfuscation/regenerate"] == awg2.awg2_obfuscation_agent_timeout_seconds()
    assert timeouts["/awg2/runtime/apply"] == awg2.awg2_runtime_agent_timeout_seconds()


def test_stream_to_rejects_oversized_chunked_body_and_removes_file(tmp_path):
    payload = b"x" * 200

    class _Stream(httpx.SyncByteStream):
        def __iter__(self):
            yield payload[:100]
            yield payload[100:]

    response = httpx.Response(200, stream=_Stream())
    client = httpx.Client(transport=httpx.MockTransport(lambda _request: response))
    target = tmp_path / "archive.tar.gz"
    with pytest.raises(HTTPException) as exc:
        node_agent_request(
            "GET",
            "http://10.0.0.5:9100/backups/antizapret/download",
            client=client,
            headers={"X-Node-Key": "k"},
            timeout=5.0,
            mtls_enabled=False,
            stream_to=target,
            max_response_bytes=64,
        )
    assert exc.value.status_code == 502
    assert exc.value.detail["code"] == node_link_errors.CODE_ERROR
    assert not target.exists()


def test_sse_stream_has_overall_deadline(monkeypatch):
    adapter = RemoteNodeAdapter("10.0.0.5", 9100, "k" * 32)
    clock = {"now": 0.0}

    class _Response:
        status_code = 200

        def iter_lines(self):
            while True:
                clock["now"] += 6.0
                yield 'data: {"event": "log", "line": "x"}'

    class _StreamCtx:
        def __enter__(self):
            return _Response()

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(node_adapter.httpx, "stream", lambda *_a, **_k: _StreamCtx())
    monkeypatch.setattr(node_adapter.time, "monotonic", lambda: clock["now"])

    events = list(adapter._iter_agent_sse("/awg2/install/stream", timeout=10.0))

    assert events[-1]["event"] == "error"
    assert events[-1]["code"] == node_link_errors.CODE_TIMEOUT
    assert len(events) <= 3


def test_local_adapter_restart_is_honest_when_unit_missing(monkeypatch):
    monkeypatch.setattr(node_update, "systemd_unit_installed", lambda _unit: False)
    result = LocalNodeAdapter(MagicMock()).restart_agent()
    assert result["success"] is False
    assert result["restarting"] is False


@pytest.mark.parametrize("adapter_cls", [RemoteNodeAdapter, ProxyNodeAdapter])
def test_dead_node_fails_on_connect_but_long_reads_survive(monkeypatch, adapter_cls):
    seen: list[httpx.Timeout] = []
    monkeypatch.setattr(node_adapter, "node_agent_request", lambda *_a, timeout, **_kw: seen.append(timeout))
    adapter = adapter_cls("10.0.0.9", 9100, "k" * 32)

    adapter._request("POST", "/apply", timeout=720.0)
    with node_adapter.node_quick_read():
        adapter._request("GET", "/status", timeout=720.0)

    assert [(t.connect, t.read) for t in seen] == [(10.0, 720.0), (5.0, 20.0)]


def test_handshakes_follow_the_panel_clock_when_the_node_clock_is_off():
    now = datetime.utcnow()
    ahead = timedelta(minutes=10)
    overview = node_adapter._handshakes_in_panel_time(
        {
            "timestamp": (now + ahead).isoformat(),
            "wireguard_peers": [
                {"latest_handshake": (now + ahead - timedelta(seconds=30)).isoformat()},
                {"latest_handshake": None},
            ],
        }
    )

    age = datetime.utcnow() - datetime.fromisoformat(overview["wireguard_peers"][0]["latest_handshake"])
    assert 29 <= age.total_seconds() < 35
    assert overview["wireguard_peers"][1]["latest_handshake"] is None


@pytest.mark.parametrize("reply", [{}, {"clients": ["ivan", "ls: cannot access '/missing'"]}])
def test_remote_client_inventory_must_be_complete(monkeypatch, reply):
    adapter = RemoteNodeAdapter("10.0.0.5", 9100, "k" * 32)
    monkeypatch.setattr(adapter, "_request", lambda *args: reply)
    with pytest.raises(HTTPException) as exc:
        adapter.list_openvpn_clients()
    assert exc.value.status_code == 502


@pytest.mark.parametrize("transport", ["http", "ssh", "mtls"])
def test_warper_credentials_require_secure_node_transport(monkeypatch, transport):
    from app.services import node_manager, ssh_tunnel_pool

    node = SimpleNamespace(id=1, node_kind="vpn", is_local=False, transport=transport, host="127.0.0.1", port=9100)
    monkeypatch.setattr(node_manager, "get_api_key_plain", lambda _: "k" * 32)
    monkeypatch.setattr(node_adapter, "build_node_agent_ssl_context", lambda **kw: True)
    pool = MagicMock()
    pool.ensure.return_value = SimpleNamespace(local_port=51999)
    monkeypatch.setattr(ssh_tunnel_pool, "get_ssh_tunnel_pool", lambda: pool)
    adapter = node_manager.get_adapter_for_node(node)
    request = MagicMock(return_value={})
    monkeypatch.setattr(adapter, "_request", request)
    for send in (
        lambda: adapter.warper_exits_action("add_exit", {"protocol": "hy2", "source": "hy2://test@host.invalid"}),
        lambda: adapter.warper_exits_action("update_exit", {"source": "/tmp/test.ovpn", "password": "test"}),
        lambda: adapter.set_warper_mode_vless("vless://test@host.invalid"),
        lambda: adapter.set_warper_mode_hy2("hy2://test@host.invalid"),
        lambda: adapter.set_warper_mode_slave("host.invalid", 8444, "test"),
        lambda: adapter.set_warper_mode_openvpn("/tmp/test.ovpn", "name", "test"),
    ):
        if transport == "http":
            with pytest.raises(HTTPException) as exc:
                send()
            assert exc.value.status_code == 409
            request.assert_not_called()
        else:
            send()
            request.assert_called_once()
            request.reset_mock()
    adapter.warper_exits_action("list_exits", {})
    adapter.warper_exits_action("add_exit", {"protocol": "warp", "source": "wgcf"})
    adapter.warper_exits_action("update_exit", {"name": "new"})
    adapter.set_warper_mode_openvpn("/tmp/test.ovpn")
    assert request.call_count == 4
