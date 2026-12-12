"""Agent routes for batch certificate status and on-node remote-host patching.

Both exist so the panel stops downloading every .ovpn: the status route extracts the
certificate where the profiles live, the patch route rewrites ``remote`` lines in place.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

PROFILE_DIR = "/root/antizapret/client/openvpn/antizapret"


def _cert_pem(common_name: str, serial: int) -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(serial)
        .not_valid_before(now - timedelta(days=2))
        .not_valid_after(now + timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode()


ALICE_PATH = f"{PROFILE_DIR}/antizapret-alice-(198.51.100.7).ovpn"
BOB_PATH = f"{PROFILE_DIR}/antizapret-bob-(198.51.100.7).ovpn"


class _Service:
    def __init__(self) -> None:
        self.files = {
            ALICE_PATH: f"client\nremote 203.0.113.9 1194\n<cert>\n{_cert_pem('alice', 0xA1)}</cert>\n",
            BOB_PATH: f"client\nremote 203.0.113.9 1194\n<cert>\n{_cert_pem('bob', 0xA2)}</cert>\n",
        }
        self.listed: list[str] = []

    def list_openvpn_clients(self) -> list[str]:
        return ["alice", "bob"]

    def get_profile_files(self, client_name: str, vpn_type) -> list[dict[str, str]]:
        self.listed.append(client_name)
        path = ALICE_PATH if client_name == "alice" else BOB_PATH
        return [{"path": path, "filename": path.rsplit("/", 1)[-1]}]

    def read_profile_file(self, path: str) -> str:
        return self.files[path]

    def write_profile_file(self, path: str, content: str) -> None:
        self.files[path] = content


@pytest.fixture()
def agent(monkeypatch):
    monkeypatch.setenv("NODE_AGENT_MODE", "dev")
    monkeypatch.setenv("NODE_AGENT_API_KEY", "n" * 32)
    os.environ.pop("NODE_AGENT_ALLOWED_IPS", None)
    import node_agent.main as agent_main

    service = _Service()
    monkeypatch.setattr(agent_main, "service", service)
    return agent_main, service


def _headers(agent_main) -> dict[str, str]:
    return {"X-Node-Key": agent_main.NODE_AGENT_API_KEY}


def test_status_route_returns_serial_and_not_after_for_every_profile(agent):
    agent_main, _service = agent
    client = TestClient(agent_main.app)

    response = client.post("/openvpn/certs/status", json={}, headers=_headers(agent_main))

    assert response.status_code == 200
    profiles = response.json()["profiles"]
    assert [profile["client_name"] for profile in profiles] == ["alice", "bob"]
    assert [profile["serial_hex"] for profile in profiles] == ["A1", "A2"]
    assert profiles[0]["path"] == ALICE_PATH
    assert profiles[0]["has_cert"] is True
    assert datetime.fromisoformat(profiles[0]["not_after"]) > datetime.now(timezone.utc)


def test_status_route_asks_only_for_the_named_clients(agent):
    agent_main, service = agent
    client = TestClient(agent_main.app)

    response = client.post("/openvpn/certs/status", json={"clients": ["bob"]}, headers=_headers(agent_main))

    assert [profile["client_name"] for profile in response.json()["profiles"]] == ["bob"]
    assert service.listed == ["bob"]


def test_status_route_requires_the_node_key(agent):
    agent_main, _service = agent

    response = TestClient(agent_main.app).post("/openvpn/certs/status", json={})

    assert response.status_code == 422


def test_patch_remote_hosts_route_rewrites_files_on_the_node(agent):
    agent_main, service = agent
    client = TestClient(agent_main.app)

    response = client.post(
        "/profiles/openvpn/patch-remote-hosts",
        json={"hosts": ["198.51.100.7"], "paths": [ALICE_PATH, BOB_PATH]},
        headers=_headers(agent_main),
    )

    assert response.status_code == 200
    assert response.json() == {"patched": 2, "warnings": []}
    assert "remote 198.51.100.7 1194\n" in service.files[ALICE_PATH]
    assert "203.0.113.9" not in service.files[ALICE_PATH]


def test_patch_remote_hosts_route_reports_unreadable_files(agent):
    agent_main, _service = agent
    client = TestClient(agent_main.app)

    response = client.post(
        "/profiles/openvpn/patch-remote-hosts",
        json={"hosts": ["198.51.100.7"], "paths": ["/root/antizapret/does-not-exist.ovpn"]},
        headers=_headers(agent_main),
    )

    assert response.json()["patched"] == 0
    assert response.json()["warnings"]
