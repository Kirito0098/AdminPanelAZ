"""OpenVPN management ``kill``: the client name must stay a single command argument."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

from app.services.openvpn_management import OpenVpnManagementService

INJECTIONS = [
    "bob\nsignal SIGTERM",
    "bob\r\nexit",
    "bob signal",
    "bob\tsignal",
    "bob\x00",
    "bob\x7f",
]


@pytest.fixture
def service(tmp_path, monkeypatch):
    socket_path = tmp_path / "antizapret-udp.sock"
    socket_path.touch()
    svc = OpenVpnManagementService()
    sent: list[str] = []

    def fake_query(_path, command, *args, **kwargs):
        sent.append(command)
        return "SUCCESS: common name 'bob' found, 1 client(s) killed"

    monkeypatch.setattr(svc, "openvpn_socket_path", lambda _profile: socket_path)
    monkeypatch.setattr(svc, "query_openvpn_management_socket", fake_query)
    return svc, sent


@pytest.mark.parametrize("client_name", INJECTIONS + [""])
def test_kill_rejects_names_that_break_the_command_line(service, client_name):
    svc, sent = service

    result = svc.kill_client("antizapret-udp", client_name)

    assert result["success"] is False
    assert sent == []


@pytest.mark.parametrize("client_name", ["bob", "user_1-a", "cn.with.dots@example"])
def test_kill_sends_valid_names(service, client_name):
    svc, sent = service

    result = svc.kill_client("antizapret-udp", client_name)

    assert result["success"] is True
    assert sent == [f"kill {client_name}"]


@pytest.mark.parametrize("client_id", ["", "1041\nkill all", "abc", "-1", "10 41", "0x10"])
def test_client_kill_by_id_rejects_bad_ids(service, client_id):
    svc, sent = service

    result = svc.kill_client_by_id("antizapret-udp", client_id)

    assert result["success"] is False
    assert sent == []


@pytest.mark.parametrize("client_id", ["1041", 1041])
def test_client_kill_by_id_sends_the_session_command(service, client_id):
    svc, sent = service

    result = svc.kill_client_by_id("antizapret-udp", client_id)

    assert result["success"] is True
    assert sent == [f"client-kill {client_id}"]


BANNER = ">INFO:OpenVPN Management Interface Version 5 -- type 'help' for more info\r\n"


@pytest.mark.parametrize(
    "raw",
    [
        BANNER + "ERROR: common name 'bob' not found\r\n",
        BANNER,
        "",
    ],
)
def test_kill_fails_without_success_reply(tmp_path, monkeypatch, raw):
    socket_path = tmp_path / "antizapret-udp.sock"
    socket_path.touch()
    svc = OpenVpnManagementService()
    monkeypatch.setattr(svc, "openvpn_socket_path", lambda _profile: socket_path)
    monkeypatch.setattr(svc, "query_openvpn_management_socket", lambda *_a, **_k: raw)

    result = svc.kill_client("antizapret-udp", "bob")

    assert result["success"] is False
    assert result["message"] != "Клиент отключён"
    if "ERROR:" in raw:
        assert result["message"] == "ERROR: common name 'bob' not found"


def test_kill_succeeds_on_success_reply_after_banner(tmp_path, monkeypatch):
    socket_path = tmp_path / "antizapret-udp.sock"
    socket_path.touch()
    svc = OpenVpnManagementService()
    monkeypatch.setattr(svc, "openvpn_socket_path", lambda _profile: socket_path)
    monkeypatch.setattr(
        svc,
        "query_openvpn_management_socket",
        lambda *_a, **_k: BANNER + "SUCCESS: common name 'bob' found, 1 client(s) killed\r\n",
    )

    result = svc.kill_client("antizapret-udp", "bob")

    assert result["success"] is True
    assert result["message"] == "Клиент отключён"


@pytest.fixture
def agent(monkeypatch):
    monkeypatch.setenv("NODE_AGENT_MODE", "dev")
    monkeypatch.setenv("NODE_AGENT_API_KEY", "n" * 32)
    os.environ.pop("NODE_AGENT_ALLOWED_IPS", None)
    from fastapi.testclient import TestClient

    import node_agent.main as agent_main

    kill = MagicMock(return_value={"success": True})
    kill_by_id = MagicMock(return_value={"success": True})
    monkeypatch.setattr(agent_main.openvpn_management_service, "kill_client", kill)
    monkeypatch.setattr(agent_main.openvpn_management_service, "kill_client_by_id", kill_by_id)
    client = TestClient(agent_main.app)
    headers = {"X-Node-Key": agent_main.NODE_AGENT_API_KEY}
    return client, headers, kill, kill_by_id


@pytest.mark.parametrize("client_name", INJECTIONS)
def test_agent_kill_endpoint_rejects_injected_names(agent, client_name):
    client, headers, kill, _kill_by_id = agent

    response = client.post(
        "/openvpn/management/kill",
        json={"unit": "antizapret-udp", "client_name": client_name},
        headers=headers,
    )

    assert response.status_code == 422
    kill.assert_not_called()


def test_agent_kill_endpoint_passes_valid_names(agent):
    client, headers, kill, _kill_by_id = agent

    response = client.post(
        "/openvpn/management/kill",
        json={"unit": "antizapret-udp", "client_name": "bob"},
        headers=headers,
    )

    assert response.status_code == 200
    kill.assert_called_once_with("antizapret-udp", "bob")


@pytest.mark.parametrize("client_id", ["abc", "-1", "1041;kill all", None])
def test_agent_client_kill_endpoint_rejects_bad_ids(agent, client_id):
    client, headers, _kill, kill_by_id = agent

    response = client.post(
        "/openvpn/management/client-kill",
        json={"unit": "antizapret-udp", "client_id": client_id},
        headers=headers,
    )

    assert response.status_code == 422
    kill_by_id.assert_not_called()


def test_agent_client_kill_endpoint_passes_the_session_id(agent):
    client, headers, _kill, kill_by_id = agent

    response = client.post(
        "/openvpn/management/client-kill",
        json={"unit": "antizapret-udp", "client_id": 1041},
        headers=headers,
    )

    assert response.status_code == 200
    kill_by_id.assert_called_once_with("antizapret-udp", 1041)


@pytest.mark.parametrize(
    ("answers", "success"),
    [
        ({"antizapret-udp": "SUCCESS: killed", "vpn-tcp": "SUCCESS: killed"}, True),
        # Файл статуса отстал: сессии уже нет.
        ({"antizapret-udp": "ERROR: common name 'bob' not found", "vpn-tcp": "SUCCESS: killed"}, True),
        ({"antizapret-udp": "SUCCESS: killed", "vpn-tcp": "ERROR: timeout"}, False),
    ],
)
def test_disconnect_kills_the_client_on_every_profile(service, monkeypatch, answers, success):
    svc, _sent = service
    asked: list[str] = []
    monkeypatch.setattr(svc, "openvpn_socket_path", lambda profile: MagicMock(profile=profile))
    monkeypatch.setattr(svc, "read_status_source", lambda profile: {"raw": "x" if profile in answers else ""})
    monkeypatch.setattr(svc, "parse_clients_from_status_raw", lambda _raw, _p: [MagicMock(common_name="bob")])

    def _query(path, _command, *args, **kwargs):
        asked.append(path.profile)
        return answers[path.profile]

    monkeypatch.setattr(svc, "query_openvpn_management_socket", _query)

    assert svc.disconnect_client("bob")["success"] is success
    assert sorted(asked) == sorted(answers)
