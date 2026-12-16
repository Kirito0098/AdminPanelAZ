from __future__ import annotations

import os

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.services.openvpn_pki import (
    ProfileCertStatus,
    collect_profile_cert_statuses,
    profile_cert_status_payload,
    profile_cert_statuses_from_payload,
    validate_all_openvpn_profiles,
    validate_client_profiles,
)

ALICE_PATH = "/root/antizapret/client/openvpn/antizapret/antizapret-alice-(198.51.100.7).ovpn"


class _ErrorAdapter:
    def __init__(self):
        self.calls = {"list": 0, "files": 0, "read": 0, "batch": 0, "status": 0}

    def read_easyrsa_index(self) -> str:
        return ""

    def list_openvpn_clients(self):
        self.calls["list"] += 1
        return ["alice", "bad"]

    def get_profile_files(self, client_name, vpn_type):
        self.calls["files"] += 1
        if client_name == "bad":
            raise OSError("permission denied")
        return [{"path": ALICE_PATH, "filename": "antizapret-alice-(198.51.100.7).ovpn"}]

    def read_profile_file(self, path):
        self.calls["read"] += 1
        raise OSError("unreadable")

    def get_profile_cert_statuses(self, client_names=None):
        self.calls["status"] += 1
        return profile_cert_status_payload(collect_profile_cert_statuses(self, client_names))

    def get_profile_files_batch(self, clients):
        self.calls["batch"] += 1
        return {}


class _StatusErrorAdapter(_ErrorAdapter):
    def __init__(self, exc):
        super().__init__()
        self.exc = exc

    def get_profile_cert_statuses(self, client_names=None):
        self.calls["status"] += 1
        raise self.exc

    def get_profile_files_batch(self, clients):
        self.calls["batch"] += 1
        return {}


class _OldStatusAdapter(_ErrorAdapter):
    def get_profile_cert_statuses(self, client_names=None):
        self.calls["status"] += 1
        raise HTTPException(status_code=404, detail="Not Found")

    def read_profile_file(self, path):
        self.calls["read"] += 1
        return "client\ndev tun\n"

    def get_profile_files_batch(self, clients):
        raise HTTPException(status_code=404, detail="Not Found")


def test_collect_reports_unreadable_profiles_and_clients():
    adapter = _ErrorAdapter()

    statuses = collect_profile_cert_statuses(adapter, ["alice", "bad"])
    payload = profile_cert_status_payload(statuses)
    restored = profile_cert_statuses_from_payload(payload)

    assert [item["client_name"] for item in payload] == ["alice", "bad"]
    assert all(item.get("error") for item in payload)
    assert [status.error is not None for status in restored] == [True, True]
    assert payload[0]["path"] == ALICE_PATH
    assert payload[1]["path"] == ""


def test_client_listing_failure_is_not_silently_ready():
    class _ListFailAdapter(_ErrorAdapter):
        def list_openvpn_clients(self):
            raise OSError("cannot list clients")

    with pytest.raises(OSError):
        validate_all_openvpn_profiles(_ListFailAdapter())


def test_status_payload_validation_flags_errors_and_missing_client():
    adapter = _ErrorAdapter()
    statuses = collect_profile_cert_statuses(adapter, ["alice", "bad"])
    adapter.get_profile_cert_statuses = lambda client_names=None: profile_cert_status_payload(statuses)

    result = validate_all_openvpn_profiles(adapter, ["alice", "bad", "ghost"])

    assert result.ready is False
    assert [(issue.client_name, issue.status) for issue in result.issues] == [
        ("alice", "unreadable"),
        ("bad", "unreadable"),
        ("ghost", "unknown"),
    ]


def test_direct_profile_validation_reports_read_error():
    adapter = _ErrorAdapter()

    result = validate_client_profiles(adapter, "alice")

    assert result.ready is False
    assert [(issue.client_name, issue.status) for issue in result.issues] == [
        ("alice", "unreadable")
    ]


@pytest.mark.parametrize(
    "exc",
    [
        HTTPException(status_code=504, detail="timeout"),
        HTTPException(status_code=503, detail="busy"),
        RuntimeError("agent down"),
    ],
    ids=["504", "503", "runtime"],
)
def test_status_route_failure_propagates_without_per_client_fallback(exc):
    adapter = _StatusErrorAdapter(exc)

    with pytest.raises(type(exc)):
        validate_all_openvpn_profiles(adapter, ["alice"])

    assert adapter.calls["status"] == 1
    assert adapter.calls["batch"] == 0
    assert adapter.calls["files"] == 0
    assert adapter.calls["read"] == 0


def test_status_route_404_falls_back_to_batched_reads():
    adapter = _OldStatusAdapter()

    result = validate_all_openvpn_profiles(adapter, ["alice"])

    assert result.ready is False
    assert [issue.status for issue in result.issues] == ["missing_cert"]
    assert adapter.calls["files"] == 1
    assert adapter.calls["read"] == 1


def test_payload_roundtrip_skips_entries_without_path_or_error():
    statuses = profile_cert_statuses_from_payload(
        [{"client_name": "x", "path": "", "has_cert": False}, {"client_name": "y"}]
    )
    assert statuses == []
    assert ProfileCertStatus("x", "p", "f", None, None, False).error is None


@pytest.fixture()
def agent_main(monkeypatch):
    monkeypatch.setenv("NODE_AGENT_MODE", "dev")
    monkeypatch.setenv("NODE_AGENT_API_KEY", "n" * 32)
    monkeypatch.delenv("NODE_AGENT_ALLOWED_IPS", raising=False)
    import node_agent.main as agent_main

    monkeypatch.setattr(agent_main, "NODE_AGENT_API_KEY", "n" * 32)
    monkeypatch.setattr(agent_main, "NODE_AGENT_ALLOWED_IPS", [])
    return agent_main


def test_agent_status_endpoint_returns_unreadable_entries(agent_main, monkeypatch):
    adapter = _ErrorAdapter()
    monkeypatch.setattr(agent_main, "service", adapter)
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.post(
        "/openvpn/certs/status",
        json={"clients": ["alice", "bad"]},
        headers={"X-Node-Key": agent_main.NODE_AGENT_API_KEY},
    )

    assert response.status_code == 200
    profiles = response.json()["profiles"]
    assert [item["client_name"] for item in profiles] == ["alice", "bad"]
    assert all(item.get("error") for item in profiles)
