"""PKI profile validation must cost one round-trip per node, not one per client and file.

The node agent answers ``POST /openvpn/certs/status`` with the serial and ``notAfter`` of
every profile it holds; the panel only needs ``index.txt`` on top of it. Agents that do not
know the route (older releases) still get checked through the batched profile listing, and
agents without that one through the per-client loop.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.services.openvpn_cert import cert_not_after_utc, extract_pem_from_ovpn
from app.services.openvpn_pki import (
    cert_serial_hex_from_pem,
    collect_profile_cert_statuses,
    profile_cert_status_payload,
    profile_cert_statuses_from_payload,
    validate_all_openvpn_profiles,
    validate_client_profiles,
)
from app.services.openvpn_profile_repair import validate_openvpn_profiles

PROFILE_DIR = "/root/antizapret/client/openvpn/antizapret"


def _cert_pem(*, common_name: str, serial: int, days_left: int = 365) -> str:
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
        .not_valid_after(now + timedelta(days=days_left))
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def _ovpn(pem: str) -> str:
    return f"client\ndev tun\n<cert>\n{pem}</cert>\n<key>\n</key>\n"


def _serial_hex(serial: int) -> str:
    value = format(serial, "X")
    return value if len(value) % 2 == 0 else "0" + value


def _index_line(cn: str, serial: int) -> str:
    return f"V\t360101000000Z\t\t{_serial_hex(serial)}\tunknown\t/CN={cn}\n"


def _profile_path(cn: str, suffix: str = "") -> str:
    return f"{PROFILE_DIR}/antizapret-{cn}-(198.51.100.7){suffix}.ovpn"


class _Adapter:
    """Fake node adapter with one counter per method the PKI check may call."""

    def __init__(self, profiles: dict[str, list[tuple[str, str]]], index_txt: str):
        self.profiles = profiles
        self.index_txt = index_txt
        self.calls: Counter[str] = Counter()

    def read_easyrsa_index(self) -> str:
        self.calls["read_easyrsa_index"] += 1
        return self.index_txt

    def list_openvpn_clients(self) -> list[str]:
        self.calls["list_openvpn_clients"] += 1
        return list(self.profiles)

    def get_profile_files(self, client_name: str, vpn_type) -> list[dict[str, str]]:
        self.calls["get_profile_files"] += 1
        return [
            {"path": path, "filename": path.rsplit("/", 1)[-1]}
            for path, _content in self.profiles.get(client_name, [])
        ]

    def read_profile_file(self, path: str) -> str:
        self.calls["read_profile_file"] += 1
        for files in self.profiles.values():
            for candidate, content in files:
                if candidate == path:
                    return content
        raise AssertionError(f"unknown profile path {path}")

    def get_profile_files_batch(self, clients) -> dict[str, list[dict[str, str]]]:
        from app.services.profile_files import profile_files_batch_key

        self.calls["get_profile_files_batch"] += 1
        return {
            profile_files_batch_key(name, vpn_type): [
                {"path": path, "filename": path.rsplit("/", 1)[-1]}
                for path, _content in self.profiles.get(name, [])
            ]
            for name, vpn_type in clients
        }


class _StatusAdapter(_Adapter):
    """Agent that knows ``/openvpn/certs/status``: no panel-side profile reads."""

    def get_profile_cert_statuses(self, client_names=None) -> list[dict[str, object]]:
        self.calls["get_profile_cert_statuses"] += 1
        names = client_names if client_names is not None else list(self.profiles)
        statuses: list[dict[str, object]] = []
        for name in names:
            for path, content in self.profiles.get(name, []):
                pem = extract_pem_from_ovpn(content)
                not_after = cert_not_after_utc(pem) if pem else None
                statuses.append(
                    {
                        "client_name": name,
                        "path": path,
                        "filename": path.rsplit("/", 1)[-1],
                        "serial_hex": cert_serial_hex_from_pem(pem) if pem else None,
                        "not_after": not_after.isoformat() if not_after else None,
                        "has_cert": pem is not None,
                    }
                )
        return statuses


class _OldAgentAdapter(_Adapter):
    """Agent from before ``/profiles/files/batch``: listing answers 404."""

    def get_profile_files_batch(self, clients):
        self.calls["get_profile_files_batch"] += 1
        raise HTTPException(status_code=404, detail="Not Found")


def _three_clients() -> tuple[dict[str, list[tuple[str, str]]], str]:
    profiles: dict[str, list[tuple[str, str]]] = {}
    index = ""
    for position, name in enumerate(("alice", "bob", "carol"), start=1):
        serial = 0xA0 + position
        profiles[name] = [
            (_profile_path(name), _ovpn(_cert_pem(common_name=name, serial=serial))),
            (_profile_path(name, "-udp"), _ovpn(_cert_pem(common_name=name, serial=serial))),
        ]
        index += _index_line(name, serial)
    return profiles, index


def test_validation_uses_one_status_request_per_node():
    profiles, index = _three_clients()
    adapter = _StatusAdapter(profiles, index)

    result = validate_all_openvpn_profiles(adapter)

    assert result.ready is True
    assert adapter.calls["get_profile_cert_statuses"] == 1
    assert adapter.calls["read_easyrsa_index"] == 1
    assert adapter.calls["get_profile_files"] == 0
    assert adapter.calls["read_profile_file"] == 0
    assert adapter.calls["get_profile_files_batch"] == 0


def test_validation_falls_back_to_one_batched_listing_without_status_route():
    profiles, index = _three_clients()
    adapter = _Adapter(profiles, index)

    result = validate_all_openvpn_profiles(adapter)

    assert result.ready is True
    assert adapter.calls["get_profile_files_batch"] == 1
    assert adapter.calls["get_profile_files"] == 0
    assert adapter.calls["read_profile_file"] == 6
    assert adapter.calls["read_easyrsa_index"] == 1


def test_validation_falls_back_to_per_client_calls_for_agents_without_batch():
    profiles, index = _three_clients()
    adapter = _OldAgentAdapter(profiles, index)

    result = validate_all_openvpn_profiles(adapter)

    assert result.ready is True
    assert adapter.calls["get_profile_files_batch"] == 1
    assert adapter.calls["get_profile_files"] == 3
    assert adapter.calls["read_profile_file"] == 6


def test_status_and_per_file_paths_report_the_same_issues():
    profiles = {
        "alice": [(_profile_path("alice"), _ovpn(_cert_pem(common_name="alice", serial=0xA1)))],
        "bob": [(_profile_path("bob"), _ovpn(_cert_pem(common_name="bob", serial=0xA2)))],
    }
    # alice's certificate was revoked on the node; bob's is not in index.txt at all.
    index = "R\t360101000000Z\t250101000000Z\tA1\tunknown\t/CN=alice\n"

    direct = validate_all_openvpn_profiles(_Adapter(profiles, index))
    batched = validate_all_openvpn_profiles(_StatusAdapter(profiles, index))

    assert direct.ready is False
    assert [(issue.client_name, issue.status) for issue in direct.issues] == [
        ("alice", "revoked"),
        ("bob", "not_in_index"),
    ]
    assert batched == direct


def test_status_path_reports_expired_certificate_by_not_after():
    profiles = {
        "alice": [(_profile_path("alice"), _ovpn(_cert_pem(common_name="alice", serial=0xA1, days_left=-1)))],
    }
    adapter = _StatusAdapter(profiles, _index_line("alice", 0xA1))

    result = validate_all_openvpn_profiles(adapter)

    assert [issue.status for issue in result.issues] == ["expired"]
    assert adapter.calls["read_profile_file"] == 0


def test_status_path_flags_a_profile_without_embedded_certificate():
    profiles = {"alice": [(_profile_path("alice"), "client\ndev tun\n")]}
    adapter = _StatusAdapter(profiles, _index_line("alice", 0xA1))

    result = validate_all_openvpn_profiles(adapter)

    assert [issue.status for issue in result.issues] == ["missing_cert"]


def test_incremental_validation_reads_index_once_for_the_whole_batch():
    profiles, index = _three_clients()
    adapter = _StatusAdapter(profiles, index)

    result = validate_openvpn_profiles(adapter, client_names=["alice", "bob", "carol"])

    assert result.ready is True
    assert adapter.calls["read_easyrsa_index"] == 1
    assert adapter.calls["get_profile_cert_statuses"] == 1
    assert adapter.calls["list_openvpn_clients"] == 0


def test_validate_client_profiles_accepts_a_prelisted_file_set():
    profiles, index = _three_clients()
    adapter = _StatusAdapter(profiles, index)
    entries = validate_client_profiles(adapter, "alice").issues
    before = dict(adapter.calls)

    result = validate_client_profiles(
        adapter,
        "alice",
        files=[{"path": path, "filename": path.rsplit("/", 1)[-1]} for path, _c in profiles["alice"]],
    )

    assert result.issues == entries
    assert adapter.calls["get_profile_files"] == before["get_profile_files"]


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
