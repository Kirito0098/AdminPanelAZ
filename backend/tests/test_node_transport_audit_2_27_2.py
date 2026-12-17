from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.database import Base
from app.models import Node, NodeStatus, UserActionLog
from app.schemas import NodeTransportUpdate
from app.services import node_mtls_provision
from app.services.crypto import encrypt_secret


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _node(db, *, transport: str = "http", kind: str = "vpn") -> Node:
    node = Node(
        name="n1",
        host="10.0.0.1",
        port=9100 if kind == "vpn" else 9101,
        api_key_hash="hash",
        api_key_encrypted="enc",
        is_local=False,
        transport=transport,
        mtls_enabled=(transport == "mtls"),
        node_kind=kind,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _actions(db) -> list[str]:
    db.expire_all()
    return [row.action for row in db.query(UserActionLog).order_by(UserActionLog.id).all()]


def _ssh_key_and_fp() -> tuple[str, str]:
    import asyncssh

    public = asyncssh.generate_private_key("ssh-ed25519").convert_to_public()
    text = public.export_public_key()
    if isinstance(text, bytes):
        text = text.decode("utf-8")
    return text.strip(), public.get_fingerprint("sha256")


def _allow_preflight(monkeypatch, nodes_router, *, current: str, wanted: str) -> None:
    monkeypatch.setattr(
        nodes_router,
        "preflight_transport_switch",
        lambda _db, _node, _body: SimpleNamespace(
            ok=True,
            current=current,
            wanted=wanted,
            message="ok",
            hint=None,
            probe_status="online",
            probe_error=None,
            http_status=200,
        ),
    )


def test_disable_mtls_from_ssh_does_not_log_mtls_disable(db, monkeypatch):
    node = _node(db, transport="ssh")
    monkeypatch.setattr(
        node_mtls_provision, "get_settings", lambda: SimpleNamespace(audit_log_enabled=True)
    )

    node_mtls_provision.disable_mtls(db, node, SimpleNamespace(id=1, username="admin"))

    assert "node_mtls_disable" not in _actions(db)
    db.refresh(node)
    assert node.transport == "http"


def test_disable_mtls_from_mtls_still_logs_mtls_disable(db, monkeypatch):
    node = _node(db, transport="mtls")
    adapter = MagicMock()
    adapter.disable_mtls.return_value = {"success": True}
    monkeypatch.setattr(node_mtls_provision, "RemoteNodeAdapter", lambda *_a, **_k: adapter)
    monkeypatch.setattr(node_mtls_provision, "get_api_key_plain", lambda _node: "key")
    monkeypatch.setattr(
        node_mtls_provision, "_wait_for_http_health", lambda _node: {"status": "online"}
    )
    monkeypatch.setattr(node_mtls_provision, "update_node_from_health", lambda *_a, **_k: None)
    monkeypatch.setattr(
        node_mtls_provision, "get_settings", lambda: SimpleNamespace(audit_log_enabled=True)
    )

    node_mtls_provision.disable_mtls(db, node, SimpleNamespace(id=1, username="admin"))

    adapter.disable_mtls.assert_called_once()
    assert _actions(db) == ["node_mtls_disable"]


def test_patch_http_to_ssh_logs_transport_and_no_secrets(db, monkeypatch):
    from app.routers import nodes as nodes_router
    from app.services import node_transport_preflight as pf

    key_text, fingerprint = _ssh_key_and_fp()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "is_node_ssh_transport_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", True)
    _allow_preflight(monkeypatch, nodes_router, current="http", wanted="ssh")
    monkeypatch.setattr(pf, "validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "discover_ssh_host_key_text", lambda host, port: key_text)
    pool = MagicMock()
    monkeypatch.setattr(nodes_router, "get_ssh_tunnel_pool", lambda: pool)
    node = _node(db, transport="http")
    private_key = "-----BEGIN OPENSSH PRIVATE KEY-----\nsecret-body\n-----END OPENSSH PRIVATE KEY-----"
    passphrase = "super-secret-passphrase"

    resp = nodes_router.patch_node_transport(
        node.id,
        NodeTransportUpdate(
            transport="ssh",
            ssh_host="203.0.113.10",
            ssh_port=2222,
            ssh_username="root",
            ssh_private_key=private_key,
            ssh_passphrase=passphrase,
            ssh_host_key_fingerprint=fingerprint,
        ),
        admin=SimpleNamespace(id=7, username="audit-admin"),
        db=db,
    )

    assert resp.transport == "ssh"
    rows = db.query(UserActionLog).filter_by(action="node_transport_ssh").all()
    assert len(rows) == 1
    row = rows[0]
    assert row.username == "audit-admin"
    assert "203.0.113.10" in (row.details or "")
    assert "secret-body" not in (row.details or "")
    assert passphrase not in (row.details or "")


def test_patch_ssh_fields_update_logs_transport_update(db, monkeypatch):
    from app.routers import nodes as nodes_router
    from app.services import node_transport_preflight as pf

    key_text, fingerprint = _ssh_key_and_fp()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "is_node_ssh_transport_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", True)
    _allow_preflight(monkeypatch, nodes_router, current="ssh", wanted="ssh")
    monkeypatch.setattr(pf, "validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "discover_ssh_host_key_text", lambda host, port: key_text)
    monkeypatch.setattr(nodes_router, "get_ssh_tunnel_pool", lambda: MagicMock())
    node = _node(db, transport="ssh")
    node.ssh_host = "203.0.113.10"
    node.ssh_username = "root"
    node.ssh_private_key_encrypted = encrypt_secret("key", get_settings().secret_key)
    db.add(node)
    db.commit()
    db.refresh(node)

    resp = nodes_router.patch_node_transport(
        node.id,
        NodeTransportUpdate(
            transport="ssh",
            ssh_host="203.0.113.10",
            ssh_port=2222,
            ssh_username="deploy",
            ssh_host_key_fingerprint=fingerprint,
        ),
        admin=SimpleNamespace(id=7, username="audit-admin"),
        db=db,
    )

    assert resp.transport == "ssh"
    rows = db.query(UserActionLog).filter_by(action="node_transport_update").all()
    assert len(rows) == 1
    assert "2222" in (rows[0].details or "")


def test_patch_ssh_to_http_logs_transport_http_not_mtls_disable(db, monkeypatch):
    from app.routers import nodes as nodes_router

    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", True)
    _allow_preflight(monkeypatch, nodes_router, current="ssh", wanted="http")
    monkeypatch.setattr(nodes_router, "get_ssh_tunnel_pool", lambda: MagicMock())
    node = _node(db, transport="ssh")

    def fake_disable(db_session, target, actor):
        target.transport = "http"
        target.mtls_enabled = False
        db_session.add(target)
        db_session.commit()
        db_session.refresh(target)
        return target

    monkeypatch.setattr(nodes_router, "disable_mtls", fake_disable)

    resp = nodes_router.patch_node_transport(
        node.id,
        NodeTransportUpdate(transport="http"),
        admin=SimpleNamespace(id=7, username="audit-admin"),
        db=db,
    )

    assert resp.transport == "http"
    actions = _actions(db)
    assert "node_transport_http" in actions
    assert "node_mtls_disable" not in actions
