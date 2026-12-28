"""Verify must not read every OpenVPN profile over HTTP on each node.

On 500 clients the old path did one call per client plus one per profile file on the
primary and on every replica, inside one reconcile tick. The batch status route and the
batched file listing are counted here through a fake adapter.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.models import SyncStatus
from app.services.node_sync import verify
from app.services.openvpn_cert import cert_not_after_utc, extract_pem_from_ovpn
from app.services.openvpn_pki import cert_serial_hex_from_pem

PROFILE_DIR = "/root/antizapret/client/openvpn/antizapret"
CLIENTS = ("alice", "bob", "carol")


def _cert_pem(*, common_name: str, serial: int) -> str:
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


def _serial_hex(serial: int) -> str:
    value = format(serial, "X")
    return value if len(value) % 2 == 0 else "0" + value


class _Peer:
    interface = "antizapret"
    public_key = "peer"
    client_name = None


class _NodeAdapter:
    def __init__(self) -> None:
        self.calls: Counter[str] = Counter()
        self.profiles = {
            name: [
                (
                    f"{PROFILE_DIR}/antizapret-{name}-(198.51.100.7).ovpn",
                    f"client\n<cert>\n{_cert_pem(common_name=name, serial=0xB0 + index)}</cert>\n",
                )
            ]
            for index, name in enumerate(CLIENTS, start=1)
        }
        self.index_txt = "".join(
            f"V\t360101000000Z\t\t{_serial_hex(0xB0 + index)}\tunknown\t/CN={name}\n"
            for index, name in enumerate(CLIENTS, start=1)
        )

    def list_openvpn_clients(self) -> list[str]:
        self.calls["list_openvpn_clients"] += 1
        return list(self.profiles)

    def list_wireguard_clients(self) -> list[str]:
        self.calls["list_wireguard_clients"] += 1
        return []

    def parse_wireguard_status(self):
        return [_Peer()]

    def get_awg2_health(self):
        return {"installed": False}

    def get_antizapret_settings(self) -> dict[str, str]:
        return {"openvpn_host": "vpn.example.com", "wireguard_host": "vpn.example.com"}

    def get_antizapret_fingerprints(self) -> dict[str, str]:
        return {}

    def get_config_file_fingerprints(self) -> dict[str, str]:
        return {}

    def read_easyrsa_index(self) -> str:
        self.calls["read_easyrsa_index"] += 1
        return self.index_txt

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

    def get_profile_cert_statuses(self, client_names=None) -> list[dict[str, object]]:
        self.calls["get_profile_cert_statuses"] += 1
        statuses: list[dict[str, object]] = []
        for name in (client_names if client_names is not None else list(self.profiles)):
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


def _group() -> MagicMock:
    group = MagicMock()
    group.id = 10
    group.primary_node_id = 1
    group.replica_node_ids = []
    group.shared_domain = "vpn.example.com"
    group.shared_domain_wireguard = None
    group.last_verify_result = None
    group.sync_status = SyncStatus.synced
    return group


def _verify_with(monkeypatch, adapter) -> tuple[dict, _NodeAdapter]:
    db = MagicMock()
    node = MagicMock()
    node.id = 1
    node.name = "primary"
    node.status = "online"
    db.get.return_value = node
    monkeypatch.setattr(verify, "_refresh_node_online", lambda _db, _node: True)
    monkeypatch.setattr(verify, "get_adapter_for_node", lambda _node: adapter)

    return verify.verify_sync_group(db, _group()), adapter


def test_verify_reads_each_profile_once_through_the_status_route(monkeypatch):
    result, adapter = _verify_with(monkeypatch, _NodeAdapter())

    assert result["ready"] is True
    assert adapter.calls["get_profile_cert_statuses"] == 1
    assert adapter.calls["read_easyrsa_index"] == 1
    assert adapter.calls["get_profile_files"] == 0
    assert adapter.calls["read_profile_file"] == 0
    # Один листинг клиентов на узел: профили валидируются по уже полученному списку.
    assert adapter.calls["list_openvpn_clients"] == 1


def test_verify_lists_clients_once_on_the_primary_and_each_replica(monkeypatch):
    primary_adapter = _NodeAdapter()
    replica_adapter = _NodeAdapter()
    primary = MagicMock()
    primary.id = 1
    primary.name = "primary"
    primary.status = "online"
    primary.openvpn_restart_pending = False
    replica = MagicMock()
    replica.id = 2
    replica.name = "replica"
    replica.status = "online"
    replica.openvpn_restart_pending = False
    db = MagicMock()
    db.get.side_effect = lambda _model, node_id: primary if node_id == 1 else replica
    group = _group()
    group.replica_node_ids = json.dumps([2])
    monkeypatch.setattr(verify, "_refresh_node_online", lambda _db, _node: True)
    monkeypatch.setattr(
        verify,
        "get_adapter_for_node",
        lambda node: primary_adapter if node is primary else replica_adapter,
    )

    result = verify.verify_sync_group(db, group)

    assert result["ready"] is True
    assert primary_adapter.calls["list_openvpn_clients"] == 1
    assert replica_adapter.calls["list_openvpn_clients"] == 1


def test_verify_lists_profiles_in_one_batch_for_agents_without_status_route(monkeypatch):
    adapter = _NodeAdapter()
    adapter.get_profile_cert_statuses = None  # type: ignore[method-assign]  # agent predating /openvpn/certs/status
    result, adapter = _verify_with(monkeypatch, adapter)

    assert result["ready"] is True
    assert adapter.calls["get_profile_files_batch"] == 1
    assert adapter.calls["get_profile_files"] == 0
    assert adapter.calls["read_profile_file"] == len(CLIENTS)
