"""Regression tests for nodes/HA audit r2: mTLS, link errors, streams, SSE."""

from __future__ import annotations

import json
import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Node, NodeStatus
from app.services import node_link_errors, node_mtls, node_mtls_certs, node_mtls_provision
from app.services.node_adapter import RemoteNodeAdapter, node_agent_request
from app.services.proxy_node_adapter import (
    PROXY_DESTINATION_TIMEOUT,
    PROXY_STATUS_TIMEOUT,
    ProxyNodeAdapter,
)
from app.services.ssh_tunnel_pool import SshTunnelError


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
    (root / "ca.key").write_bytes(
        ca_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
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


def test_panel_mtls_ready_requires_ca_key():
    paths = node_mtls_certs._panel_paths(Path("/nonexistent"))
    assert not node_mtls_certs.panel_mtls_ready(Path("/nonexistent"))
    assert paths.ca_key.name == "ca.key"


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

    def handshake(server_cert: Path, server_key: Path) -> str:
        server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ctx.load_cert_chain(str(server_cert), str(server_key))
        server_ctx.load_verify_locations(str(paths["ca"]))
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

    assert handshake(paths["a_cert"], paths["a_key"]) == "ok"
    assert handshake(paths["b_cert"], paths["b_key"]) != "ok"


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
    (paths["ca"].parent / "ca.crt").write_bytes((paths["ca"]).read_bytes())
    ctx2 = ssl.create_default_context()
    try:
        c1 = node_mtls_certs and __import__("app.services.node_adapter", fromlist=["shared_http_client"]).shared_http_client(
            "https://10.0.0.5:9100", True, ctx1, timeout=120.0
        )
        c2 = __import__("app.services.node_adapter", fromlist=["shared_http_client"]).shared_http_client(
            "https://10.0.0.5:9100", True, ctx2, timeout=120.0
        )
        assert c1 is not c2
    finally:
        from app.services.node_adapter import close_shared_http_clients

        close_shared_http_clients()


def test_proxy_enable_mtls_requires_ready_panel_materials(db, monkeypatch):
    node = Node(
        name="proxy",
        host="10.0.0.9",
        port=9101,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        node_kind="proxy",
        status=NodeStatus.unknown,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    monkeypatch.setattr(node_mtls_provision, "ensure_panel_mtls_materials", lambda: None)
    monkeypatch.setattr(node_mtls_provision, "panel_mtls_ready", lambda: False)
    with pytest.raises(RuntimeError):
        node_mtls_provision.enable_mtls(db, node, SimpleNamespace(id=1, username="admin"))
    db.refresh(node)
    assert node.mtls_enabled is False


def test_disable_mtls_calls_agent_before_switching_transport(db, monkeypatch):
    node = Node(
        name="vpn",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        transport="mtls",
        mtls_enabled=True,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    adapter = MagicMock()
    adapter_factory = MagicMock(return_value=adapter)
    monkeypatch.setattr(node_mtls_provision, "RemoteNodeAdapter", adapter_factory)
    monkeypatch.setattr(node_mtls_provision, "get_api_key_plain", lambda _node: "key")
    monkeypatch.setattr(node_mtls_provision, "_wait_for_http_health", lambda _node: {"status": "online"})
    monkeypatch.setattr(node_mtls_provision, "update_node_from_health", lambda *_a, **_k: None)
    monkeypatch.setattr(node_mtls_provision, "get_settings", lambda: SimpleNamespace(audit_log_enabled=False))

    result = node_mtls_provision.disable_mtls(db, node)

    adapter.disable_mtls.assert_called_once()
    assert result.transport == "http"
    assert result.mtls_enabled is False


def test_preflight_mtls_to_http_probes_over_mtls(db, monkeypatch):
    from app.services import node_transport_preflight as pf

    node = Node(
        name="vpn",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        transport="mtls",
        mtls_enabled=True,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    calls: list[bool] = []

    def fake_probe(_node, *, api_key, mtls):
        calls.append(mtls)
        return True, "online", None

    monkeypatch.setattr(pf, "get_api_key_plain", lambda _node: "key")
    monkeypatch.setattr(pf, "_probe_direct", fake_probe)
    result = pf.preflight_transport_switch(
        db, node, SimpleNamespace(transport="http", model_dump=lambda **_: {})
    )
    assert result.ok is True
    assert calls == [True]


def test_forbidden_operation_error_is_not_api_key_auth_error():
    code, message = node_link_errors.classify_http_status(
        403, "Нет прав на запись в setup", mtls_enabled=False, from_agent=True
    )
    assert code == node_link_errors.CODE_ERROR
    assert "Нет прав" in message
    assert node_link_errors.http_status_for_code(code, upstream_status=403) == 403

    auth_code, _ = node_link_errors.classify_http_status(
        403, "Доступ запрещён с вашего IP", mtls_enabled=False, from_agent=True
    )
    assert auth_code == node_link_errors.CODE_AUTH


def test_stream_to_rejects_oversized_chunked_body_and_removes_file(tmp_path, monkeypatch):
    from app.services import node_adapter
    from app.services.node_adapter import node_agent_request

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


def test_ssh_tunnel_errors_from_adapters_are_link_errors(db, monkeypatch):
    from app.services import node_manager

    vpn = Node(
        name="vpn-ssh",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        transport="ssh",
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(vpn)
    db.commit()
    db.refresh(vpn)

    class _Pool:
        def ensure(self, _node):
            raise SshTunnelError("node_ssh_unreachable", "ssh down")

    monkeypatch.setattr(node_manager, "get_api_key_plain", lambda _node: "key")
    monkeypatch.setattr("app.services.ssh_tunnel_pool.get_ssh_tunnel_pool", lambda: _Pool())
    with pytest.raises(HTTPException) as exc:
        node_manager.get_adapter_for_node(vpn)
    assert exc.value.status_code == 502
    assert exc.value.detail["code"] == "node_ssh_unreachable"


def test_sse_stream_has_overall_deadline(monkeypatch):
    from app.services import node_adapter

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


def test_proxy_adapter_uses_per_node_gate_and_long_timeouts(monkeypatch):
    from app.services import node_adapter

    adapter = ProxyNodeAdapter("10.0.0.9", 9101, "k" * 32)
    captured: list[dict] = []

    def fake_agent_request(method, url, **kwargs):
        captured.append({"method": method, "url": url, **kwargs})
        return {}

    monkeypatch.setattr(node_adapter, "node_agent_request", fake_agent_request)
    adapter.set_destination("1.2.3.4")
    adapter.proxy_status()

    assert captured[0]["force_slot"] is True
    assert captured[0]["gate_key"] == "10.0.0.9:9101"
    assert captured[0]["timeout"] == PROXY_DESTINATION_TIMEOUT
    assert captured[0]["timeout"] > 30 + 60
    assert captured[1]["timeout"] == PROXY_STATUS_TIMEOUT
    assert captured[1]["timeout"] > 30


def test_proxy_adapter_waits_on_node_http_gate(monkeypatch):
    from app.services import node_http_gate, node_adapter

    monkeypatch.setattr(node_http_gate, "WAIT_TIMEOUT_SECONDS", 0.05)
    adapter = ProxyNodeAdapter("10.0.0.9", 9101, "k" * 32)
    monkeypatch.setattr(node_adapter, "node_agent_request", node_adapter.node_agent_request.__globals__["node_agent_request"])
    held = threading.Event()
    release = threading.Event()

    def holder():
        with node_http_gate.hold_node_http(adapter._http_gate_key):
            held.set()
            release.wait(2.0)

    thread = threading.Thread(target=holder)
    thread.start()
    assert held.wait(1.0)
    client = httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})))
    monkeypatch.setattr(adapter, "_get_http_client", lambda: client)
    try:
        with pytest.raises(HTTPException) as exc:
            adapter.proxy_status()
        assert exc.value.detail["code"] == node_link_errors.CODE_BUSY
    finally:
        release.set()
        thread.join()
