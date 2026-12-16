"""Regression tests for nodes/HA audit r2 remaining findings 29 and 42."""

from __future__ import annotations

import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app import database
from app.database import Base
from app.models import (
    Node,
    NodeStatus,
    UnlockCode,
    UnlockCodeRedemption,
    User,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.services import node_mtls, proxy_node_adapter
from app.services.node_manager import get_proxy_adapter, purge_node_related
from app.services.proxy_node_adapter import ProxyNodeAdapter


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _write_cert_pair(directory: Path, ca_key, ca_name, name: str, *, client: bool = False):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
        .issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
    )
    if client:
        builder = builder.add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False
        )
    cert = builder.sign(ca_key, hashes.SHA256())
    cert_path = directory / f"{name}.crt"
    key_path = directory / f"{name}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


def _make_mtls_dir(root: Path):
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test-CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    (root / "ca.crt").write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    panel_cert, panel_key = _write_cert_pair(root, ca_key, ca_name, "panel", client=True)
    node_a_cert, node_a_key = _write_cert_pair(root, ca_key, ca_name, "node-a")
    node_b_cert, node_b_key = _write_cert_pair(root, ca_key, ca_name, "node-b")
    return {
        "ca": root / "ca.crt",
        "panel_cert": panel_cert,
        "panel_key": panel_key,
        "a_cert": node_a_cert,
        "a_key": node_a_key,
        "b_cert": node_b_cert,
        "b_key": node_b_key,
    }


def _tls_settings(paths: dict) -> SimpleNamespace:
    return SimpleNamespace(
        node_agent_mtls_ca_cert=str(paths["ca"]),
        node_agent_mtls_client_cert=str(paths["panel_cert"]),
        node_agent_mtls_client_key=str(paths["panel_key"]),
    )


def _handshake(ctx: ssl.SSLContext, ca: Path, server_cert: Path, server_key: Path) -> str:
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(str(server_cert), str(server_key))
    server_ctx.load_verify_locations(str(ca))
    server_ctx.verify_mode = ssl.CERT_REQUIRED
    client_sock, server_sock = socket.socketpair()
    result: dict[str, str] = {}

    def serve() -> None:
        try:
            with server_ctx.wrap_socket(server_sock, server_side=True) as conn:
                conn.recv(1)
                conn.sendall(b"ok")
        except Exception as exc:  # noqa: BLE001 - test records handshake error
            result["server"] = repr(exc)

    thread = threading.Thread(target=serve)
    thread.start()
    try:
        with ctx.wrap_socket(client_sock, server_hostname="node") as conn:
            conn.sendall(b"x")
            result["client"] = conn.recv(2).decode()
    except Exception as exc:  # noqa: BLE001 - test records handshake error
        result["client"] = repr(exc)
    thread.join()
    return result.get("client", "error")


def test_proxy_adapter_pins_node_certificate_when_provisioned(tmp_path, monkeypatch):
    paths = _make_mtls_dir(tmp_path)
    monkeypatch.setattr(node_mtls, "get_settings", lambda: _tls_settings(paths))
    monkeypatch.setattr(
        node_mtls,
        "agent_cert_path_for_node",
        lambda node_id: paths["a_cert"] if node_id == 1 else paths["b_cert"],
    )
    monkeypatch.setattr(proxy_node_adapter, "agent_cert_path_for_node", lambda node_id: paths["a_cert"])

    adapter = ProxyNodeAdapter("10.0.0.9", 9101, "k" * 32, mtls_enabled=True, node_id=1)

    assert adapter.node_id == 1
    assert _handshake(adapter._verify, paths["ca"], paths["a_cert"], paths["a_key"]) == "ok"
    assert _handshake(adapter._verify, paths["ca"], paths["b_cert"], paths["b_key"]) != "ok"


def test_proxy_adapter_flag_only_mtls_without_panel_cert_trusts_ca(tmp_path, monkeypatch):
    paths = _make_mtls_dir(tmp_path)
    monkeypatch.setattr(node_mtls, "get_settings", lambda: _tls_settings(paths))
    monkeypatch.setattr(
        node_mtls,
        "agent_cert_path_for_node",
        lambda node_id: tmp_path / "nodes" / str(node_id) / "missing.crt",
    )
    monkeypatch.setattr(proxy_node_adapter, "agent_cert_path_for_node", lambda _node_id: tmp_path / "missing.crt")

    adapter = ProxyNodeAdapter("10.0.0.9", 9101, "k" * 32, mtls_enabled=True, node_id=7)

    assert _handshake(adapter._verify, paths["ca"], paths["a_cert"], paths["a_key"]) == "ok"


def test_get_proxy_adapter_passes_node_id(monkeypatch):
    from app.services import node_manager

    captured: dict = {}

    class _FakeProxyAdapter:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    node = SimpleNamespace(id=17, name="proxy-17", node_kind="proxy", is_local=False)
    monkeypatch.setattr(node_manager, "ProxyNodeAdapter", _FakeProxyAdapter)
    monkeypatch.setattr(node_manager, "get_api_key_plain", lambda _node: "key")
    monkeypatch.setattr(node_manager, "_remote_http_endpoint", lambda _node: ("10.0.0.9", 9101, True))

    get_proxy_adapter(node)

    assert captured["node_id"] == 17
    assert captured["mtls_enabled"] is True


def test_database_client_scanner_passes_node_id(db, monkeypatch):
    from app.services import node_adapter

    node = Node(
        name="remote-mtls",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        transport="mtls",
        mtls_enabled=True,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    captured: list[dict] = []

    class _FakeRemote:
        def __init__(self, **kwargs):
            captured.append(kwargs)

        def list_openvpn_clients(self):
            return []

        def list_wireguard_clients(self):
            return []

    monkeypatch.setattr(node_adapter, "RemoteNodeAdapter", _FakeRemote)
    monkeypatch.setattr("app.services.node_manager.get_api_key_plain", lambda _node: "key")

    database._scan_node_clients(db)

    assert captured and captured[0]["node_id"] == node.id


def test_vpn_configs_migration_scanner_passes_node_id(tmp_path, monkeypatch):
    from app.services import node_adapter

    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE vpn_configs"))
        conn.execute(
            text(
                """
                CREATE TABLE vpn_configs (
                    id INTEGER NOT NULL PRIMARY KEY,
                    client_name VARCHAR(32) NOT NULL,
                    vpn_type VARCHAR(16) NOT NULL,
                    owner_id INTEGER NOT NULL,
                    cert_expire_days INTEGER,
                    description VARCHAR(255),
                    created_at DATETIME,
                    updated_at DATETIME
                )
                """
            )
        )
    Session = sessionmaker(bind=engine)
    session = Session()
    local = Node(
        name="local",
        host="127.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        is_local=True,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    remote = Node(
        name="remote",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        transport="mtls",
        mtls_enabled=True,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    session.add_all([local, remote])
    session.commit()
    remote_id = remote.id
    session.close()

    captured: list[dict] = []

    class _FakeLocal:
        def list_openvpn_clients(self):
            return []

        def list_wireguard_clients(self):
            return []

    class _FakeRemote:
        def __init__(self, **kwargs):
            captured.append(kwargs)

        def list_openvpn_clients(self):
            return []

        def list_wireguard_clients(self):
            return []

    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", Session)
    monkeypatch.setattr(node_adapter, "LocalNodeAdapter", _FakeLocal)
    monkeypatch.setattr(node_adapter, "RemoteNodeAdapter", _FakeRemote)
    monkeypatch.setattr("app.services.node_manager.get_api_key_plain", lambda _node: "key")

    try:
        database._migrate_vpn_configs_node_scope()
    finally:
        engine.dispose()

    assert captured and captured[0]["node_id"] == remote_id


def _seed_owner_and_orphan_redemptions(db) -> tuple[Node, User, UnlockCode]:
    node = Node(
        name="only-node",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    owner = User(username="owner", password_hash="hash", role=UserRole.user, is_active=True)
    db.add_all([node, owner])
    db.commit()
    db.refresh(node)
    db.refresh(owner)
    code = UnlockCode(
        code="OWNER-LAST-01",
        grant_days=7,
        protocols='["openvpn"]',
        mode="multi",
        max_redemptions=5,
        redemption_count=1,
        allowed_client_names="[]",
    )
    db.add(code)
    db.commit()
    db.refresh(code)
    db.add_all(
        [
            UnlockCodeRedemption(
                code_id=code.id,
                user_id=owner.id,
                client_name="alice",
                node_id=node.id,
            ),
            UnlockCodeRedemption(
                code_id=code.id,
                user_id=None,
                client_name="bob",
                node_id=node.id,
            ),
        ]
    )
    db.commit()
    return node, owner, code


def test_purge_last_node_keeps_owner_redemption_and_drops_orphan(db):
    node, owner, code = _seed_owner_and_orphan_redemptions(db)

    purge_node_related(db, node.id)
    db.commit()

    rows = db.query(UnlockCodeRedemption).all()
    assert len(rows) == 1
    assert rows[0].user_id == owner.id
    assert rows[0].code_id == code.id
    assert rows[0].node_id is None


def test_owner_cannot_redeem_same_code_again_after_last_node_deleted(db):
    from app.services import unlock_codes

    node, owner, code = _seed_owner_and_orphan_redemptions(db)
    purge_node_related(db, node.id)
    db.delete(node)
    db.commit()

    new_node = Node(
        name="new-node",
        host="10.0.0.6",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(new_node)
    db.commit()
    db.refresh(new_node)
    db.add(
        VpnConfig(
            node_id=new_node.id,
            client_name="alice",
            vpn_type=VpnType.openvpn,
            owner_id=owner.id,
        )
    )
    db.commit()

    with (
        patch.object(unlock_codes, "_require_unlock_codes_enabled", lambda: None),
        patch.object(unlock_codes, "_now", lambda: datetime(2030, 1, 1, tzinfo=timezone.utc)),
        patch.object(unlock_codes, "_policy_service_for_node", lambda _db, _node: MagicMock()),
    ):
        with pytest.raises(ValueError, match="уже активировали"):
            unlock_codes.redeem_unlock_code(
                db,
                code=code.code,
                client_name="alice",
                node_id=new_node.id,
                user_id=owner.id,
            )


def test_serialize_unlock_code_handles_redemption_without_node(db):
    from app.services import unlock_codes

    node, _owner, code = _seed_owner_and_orphan_redemptions(db)
    purge_node_related(db, node.id)
    db.commit()
    db.expire_all()

    listed = unlock_codes.list_unlock_codes(db)
    assert len(listed) == 1
    redemptions = listed[0]["redemptions"]
    assert len(redemptions) == 1
    assert redemptions[0]["node_id"] is None
    assert redemptions[0]["node_name"] is None

    refreshed_code = db.get(UnlockCode, code.id)
    serialized = unlock_codes.serialize_unlock_code(refreshed_code)
    assert serialized["redemptions"][0]["node_name"] is None


def test_migration_makes_unlock_redemption_node_id_nullable(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}", connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE unlock_code_redemptions (
                    id INTEGER NOT NULL PRIMARY KEY,
                    code_id INTEGER NOT NULL,
                    user_id INTEGER,
                    client_name VARCHAR(64) NOT NULL,
                    node_id INTEGER NOT NULL,
                    redeemed_at DATETIME
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO unlock_code_redemptions
                    (id, code_id, user_id, client_name, node_id, redeemed_at)
                VALUES (1, 10, 20, 'alice', 30, '2026-01-01 00:00:00')
                """
            )
        )
    monkeypatch.setattr(database, "engine", engine)

    try:
        database._migrate_unlock_redemptions_nullable_node()
        database._migrate_unlock_redemptions_nullable_node()
        inspector = inspect(engine)
        cols = {col["name"]: col for col in inspector.get_columns("unlock_code_redemptions")}
        assert cols["node_id"]["nullable"] is True
        indexes = {index["name"] for index in inspector.get_indexes("unlock_code_redemptions")}
        assert {
            "uq_unlock_code_redemptions_code_user",
            "uq_unlock_code_redemptions_code_client_node_orphan",
        }.issubset(indexes)
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT code_id, user_id, client_name, node_id "
                    "FROM unlock_code_redemptions WHERE id = 1"
                )
            ).one()
        assert tuple(row) == (10, 20, "alice", 30)
    finally:
        engine.dispose()
