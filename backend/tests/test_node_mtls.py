"""Panel mTLS materials: CA/panel/agent certificates and pinned node/proxy contexts."""

from __future__ import annotations

import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi import HTTPException

from app.services import node_adapter, node_link_errors, node_mtls, node_mtls_certs, proxy_node_adapter
from app.services.node_adapter import RemoteNodeAdapter
from app.services.proxy_node_adapter import ProxyNodeAdapter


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


def test_panel_mtls_ready_requires_ca_key(tmp_path):
    assert not node_mtls_certs.panel_mtls_ready(tmp_path)
    for name in ("ca.crt", "panel.crt", "panel.key"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    assert not node_mtls_certs.panel_mtls_ready(tmp_path)
    (tmp_path / "ca.key").write_text("x", encoding="utf-8")
    assert node_mtls_certs.panel_mtls_ready(tmp_path)


def test_ensure_panel_mtls_materials_repairs_partial_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(node_mtls_certs, "_mtls_root", lambda: tmp_path)
    (tmp_path / "panel.crt").write_text("partial", encoding="utf-8")

    result = node_mtls_certs.ensure_panel_mtls_materials()

    assert node_mtls_certs.panel_mtls_ready(tmp_path)
    for path in (result.ca_cert, result.ca_key, result.panel_cert, result.panel_key):
        assert path.is_file() and path.stat().st_size > 64


def test_mtls_certs_have_subject_and_authority_key_identifiers(tmp_path, monkeypatch):
    monkeypatch.setattr(node_mtls_certs, "_mtls_root", lambda: tmp_path)
    result = node_mtls_certs.ensure_panel_mtls_materials()
    agent = node_mtls_certs.generate_agent_cert_for_node(1, "node-1")
    ca_cert = x509.load_pem_x509_certificate(result.ca_cert.read_bytes())
    ca_ski = ca_cert.extensions.get_extension_for_class(x509.SubjectKeyIdentifier).value.digest
    for path in (result.panel_cert, agent.agent_cert):
        cert = x509.load_pem_x509_certificate(path.read_bytes())
        aki = cert.extensions.get_extension_for_class(x509.AuthorityKeyIdentifier).value.key_identifier
        assert aki == ca_ski


def test_ensure_panel_mtls_materials_write_failure_leaves_not_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(node_mtls_certs, "_mtls_root", lambda: tmp_path)
    real_write = node_mtls_certs.atomic_write_bytes
    calls = {"count": 0}

    def failing_write(path, data):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("disk full")
        return real_write(path, data)

    monkeypatch.setattr(node_mtls_certs, "atomic_write_bytes", failing_write)
    with pytest.raises(OSError):
        node_mtls_certs.ensure_panel_mtls_materials()
    assert not node_mtls_certs.panel_mtls_ready(tmp_path)


def test_generate_agent_cert_regenerates_half_written_pair(tmp_path, monkeypatch):
    monkeypatch.setattr(node_mtls_certs, "_mtls_root", lambda: tmp_path)
    node_mtls_certs.ensure_panel_mtls_materials()
    paths = node_mtls_certs._agent_paths(1, tmp_path)
    paths.agent_cert.parent.mkdir(parents=True, exist_ok=True)
    paths.agent_cert.write_text("stale cert", encoding="utf-8")

    result = node_mtls_certs.generate_agent_cert_for_node(1, "node-1")

    assert result.agent_cert.is_file() and result.agent_key.is_file()
    assert "BEGIN CERTIFICATE" in result.agent_cert.read_text(encoding="utf-8")
    assert "PRIVATE KEY" in result.agent_key.read_text(encoding="utf-8")
    assert node_mtls_certs.agent_cert_sha256_for_node(1, tmp_path)


def test_certificates_are_backdated_for_clock_skew(tmp_path, monkeypatch):
    monkeypatch.setattr(node_mtls_certs, "_mtls_root", lambda: tmp_path)
    node_mtls_certs.ensure_panel_mtls_materials()
    node_mtls_certs.generate_agent_cert_for_node(7, "node-7")
    now = datetime.now(timezone.utc)
    paths = node_mtls_certs._agent_paths(7, tmp_path)
    for path in (tmp_path / "ca.crt", node_mtls_certs._panel_paths(tmp_path).panel_cert, paths.agent_cert):
        cert = x509.load_pem_x509_certificate(path.read_bytes())
        assert cert.not_valid_before_utc <= now - timedelta(minutes=55)


def test_agent_ssl_context_pins_this_nodes_certificate(tmp_path, monkeypatch):
    paths = _make_mtls_dir(tmp_path)
    monkeypatch.setattr(node_mtls, "get_settings", lambda: _tls_settings(paths))
    monkeypatch.setattr(
        node_mtls, "agent_cert_path_for_node", lambda node_id: paths["a_cert"] if node_id == 1 else paths["b_cert"]
    )
    ctx = node_mtls.build_node_agent_ssl_context(mtls_enabled=True, node_id=1)

    assert _handshake(ctx, paths["ca"], paths["a_cert"], paths["a_key"]) == "ok"
    assert _handshake(ctx, paths["ca"], paths["b_cert"], paths["b_key"]) != "ok"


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


def test_missing_mtls_materials_returns_link_error(tmp_path, monkeypatch):
    monkeypatch.setattr(
        node_mtls,
        "get_settings",
        lambda: SimpleNamespace(
            node_agent_mtls_ca_cert=str(tmp_path / "missing-ca.crt"),
            node_agent_mtls_client_cert=str(tmp_path / "missing.crt"),
            node_agent_mtls_client_key=str(tmp_path / "missing.key"),
        ),
    )
    with pytest.raises(HTTPException) as exc:
        RemoteNodeAdapter("10.0.0.5", 9100, "k" * 32, mtls_enabled=True, node_id=1)
    assert exc.value.detail["code"] == node_link_errors.CODE_TLS_MISMATCH


def test_shared_http_client_key_includes_tls_context(tmp_path, monkeypatch):
    paths = _make_mtls_dir(tmp_path)
    monkeypatch.setattr(node_mtls, "get_settings", lambda: _tls_settings(paths))
    ctx1 = node_mtls.build_node_agent_ssl_context(mtls_enabled=True)
    ctx2 = ssl.create_default_context()
    try:
        c1 = node_adapter.shared_http_client("https://10.0.0.5:9100", True, ctx1, timeout=120.0)
        c2 = node_adapter.shared_http_client("https://10.0.0.5:9100", True, ctx2, timeout=120.0)
        assert c1 is not c2
    finally:
        node_adapter.close_shared_http_clients()
