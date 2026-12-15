"""Security regression tests for p4-nodes findings.

SEC-auth-F12: GET /nodes/active must not expose HA topology (domains/names) to non-admins.
SEC-agents-F5: SSH transport must require an admin-confirmed host key fingerprint instead of
silently pinning whatever key is presented on first connect.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import asyncssh
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Node, NodeStatus, UserRole
from app.schemas import NodeCreate, NodeTransportUpdate
from app.services.crypto import encrypt_secret
from app.services.ssh_tunnel_pool import SshTunnelError, SshTunnelPool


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


def _node(secret_key: str, **overrides):
    return SimpleNamespace(
        id=overrides.pop("id", 7),
        port=overrides.pop("port", 9100),
        ssh_host=overrides.pop("ssh_host", "203.0.113.10"),
        ssh_port=overrides.pop("ssh_port", 22),
        ssh_username=overrides.pop("ssh_username", "root"),
        ssh_private_key_encrypted=overrides.pop(
            "ssh_private_key_encrypted",
            encrypt_secret("PRIVATE KEY", secret_key),
        ),
        ssh_passphrase_encrypted=overrides.pop("ssh_passphrase_encrypted", ""),
        ssh_remote_agent_host=overrides.pop("ssh_remote_agent_host", "127.0.0.1"),
        ssh_remote_agent_port=overrides.pop("ssh_remote_agent_port", None),
        ssh_host_key=overrides.pop("ssh_host_key", ""),
        node_metadata=overrides.pop("node_metadata", "{}"),
        **overrides,
    )


def _db_node(db, *, transport: str = "http", **overrides) -> Node:
    node = Node(
        name=overrides.pop("name", "n1"),
        host=overrides.pop("host", "203.0.113.10"),
        port=overrides.pop("port", 9100),
        api_key_hash="hash",
        api_key_encrypted="enc",
        is_local=False,
        transport=transport,
        mtls_enabled=(transport == "mtls"),
        node_kind=overrides.pop("node_kind", "vpn"),
        status=NodeStatus.unknown,
        node_metadata=overrides.pop("node_metadata", "{}"),
        **overrides,
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _public_key_text() -> tuple[str, str]:
    public = asyncssh.generate_private_key("ssh-ed25519").convert_to_public()
    text = public.export_public_key()
    if isinstance(text, bytes):
        text = text.decode("utf-8")
    return text.strip(), public.get_fingerprint("sha256")


def _ok_preflight(current: str = "http", wanted: str = "ssh"):
    return SimpleNamespace(
        ok=True,
        current=current,
        wanted=wanted,
        message="ok",
        hint=None,
        probe_status="online",
        probe_error=None,
        http_status=200,
    )


def _active_node_stat():
    now = datetime.utcnow()
    return Node(
        id=1,
        name="remote",
        host="10.0.0.2",
        port=9100,
        node_kind="vpn",
        status=NodeStatus.online,
        is_local=False,
        ssh_host="198.51.100.5",
        ssh_port=22,
        ssh_username="root",
        ssh_private_key_encrypted="enc",
        ssh_remote_agent_host="127.0.0.1",
        ssh_remote_agent_port=9100,
        ssh_host_key="ssh-ed25519 AAAApinned",
        node_metadata="{}",
        created_at=now,
        updated_at=now,
    )


def _ha_payload() -> dict:
    return {
        "sync_group_id": 42,
        "group_name": "secret-ha-group",
        "shared_domain": "vpn.secret.example",
        "shared_domain_wireguard": "wg.secret.example",
        "role": "replica",
        "primary_node_id": 9,
        "primary_node_name": "secret-primary-node",
        "sync_mode": "auto",
        "sync_status": "synced",
    }


def test_active_node_scrubs_ha_context_for_non_admin(monkeypatch):
    from app.routers import nodes as nodes_router

    monkeypatch.setattr(nodes_router, "build_ha_node_context", lambda *_a, **_k: _ha_payload())
    user = SimpleNamespace(role=UserRole.user)

    resp = nodes_router._active_node_response(MagicMock(), _active_node_stat(), user)

    assert resp.ha is not None
    assert resp.ha.role == "replica"
    assert str(resp.ha.sync_status) in ("SyncStatus.synced", "synced")
    payload = resp.model_dump()
    dumped = str(payload["ha"])
    for secret in (
        "secret-ha-group",
        "vpn.secret.example",
        "wg.secret.example",
        "secret-primary-node",
    ):
        assert secret not in dumped
    assert resp.ha.group_name in (None, "")
    assert resp.ha.shared_domain in (None, "")
    assert resp.ha.shared_domain_wireguard is None
    assert resp.ha.primary_node_name is None
    assert resp.ha.primary_node_id in (None, 0)
    assert resp.ha.sync_group_id in (None, 0)
    assert resp.node.ssh_host_key_fingerprint is None


def test_active_node_keeps_ha_context_for_admin(monkeypatch):
    from app.routers import nodes as nodes_router

    monkeypatch.setattr(nodes_router, "build_ha_node_context", lambda *_a, **_k: _ha_payload())
    admin = SimpleNamespace(role=UserRole.admin)

    resp = nodes_router._active_node_response(MagicMock(), _active_node_stat(), admin)

    assert resp.ha is not None
    assert resp.ha.group_name == "secret-ha-group"
    assert resp.ha.shared_domain == "vpn.secret.example"
    assert resp.ha.shared_domain_wireguard == "wg.secret.example"
    assert resp.ha.primary_node_name == "secret-primary-node"
    assert resp.ha.primary_node_id == 9
    assert resp.ha.sync_group_id == 42


def test_ssh_pool_refuses_unconfirmed_host_key(monkeypatch):
    secret_key = "test-secret-key"
    discovered: list[tuple[str, int]] = []
    key_text, _fp = _public_key_text()

    async def _fake_get_server_host_key(host, *, port):
        discovered.append((host, port))
        return asyncssh.import_public_key(key_text)

    async def _fake_connect(*args, **kwargs):
        raise AssertionError("SSH connect must not run without a confirmed host key")

    monkeypatch.setattr(
        "app.services.ssh_tunnel_pool.get_settings",
        lambda: SimpleNamespace(secret_key=secret_key),
    )
    monkeypatch.setattr(
        "app.services.ssh_tunnel_pool.asyncssh.import_private_key",
        lambda key, passphrase=None: "parsed-key",
    )
    monkeypatch.setattr(
        "app.services.ssh_tunnel_pool.asyncssh.get_server_host_key", _fake_get_server_host_key
    )
    monkeypatch.setattr("app.services.ssh_tunnel_pool.asyncssh.connect", _fake_connect)

    pool = SshTunnelPool(start_cleaner=False)
    try:
        with pytest.raises(SshTunnelError) as exc:
            pool.ensure(_node(secret_key))
    finally:
        pool.shutdown()

    assert exc.value.code == "node_ssh_auth"
    assert "host key" in str(exc.value).lower()
    assert discovered == []


def test_ssh_preflight_requires_confirmed_fingerprint(db, monkeypatch):
    from app.routers import nodes as nodes_router
    from app.services import node_transport_preflight as pf

    key_text, expected_fp = _public_key_text()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "is_node_ssh_transport_enabled", lambda _db: True)
    monkeypatch.setattr(pf, "is_node_ssh_transport_enabled", lambda _db=None: True)
    monkeypatch.setattr(pf, "validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host)
    monkeypatch.setattr(pf, "get_api_key_plain", lambda _n: "secret")
    monkeypatch.setattr(
        pf, "discover_ssh_host_key_text", lambda host, port: key_text, raising=False
    )
    probed = MagicMock(return_value=(True, "online", None))
    monkeypatch.setattr(pf, "_probe_via_ssh", probed)
    node = _db_node(db)

    resp = nodes_router.preflight_node_transport(
        node.id,
        NodeTransportUpdate(
            transport="ssh",
            ssh_host="203.0.113.10",
            ssh_username="root",
            ssh_private_key="PRIVATE KEY",
        ),
        SimpleNamespace(id=1, username="admin"),
        db=db,
    )

    assert resp.ok is False
    assert resp.requires_host_key_confirmation is True
    assert resp.ssh_host_key_fingerprint == expected_fp
    probed.assert_not_called()


def test_ssh_preflight_accepts_admin_confirmed_fingerprint(db, monkeypatch):
    from app.routers import nodes as nodes_router
    from app.services import node_transport_preflight as pf

    key_text, expected_fp = _public_key_text()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "is_node_ssh_transport_enabled", lambda _db: True)
    monkeypatch.setattr(pf, "is_node_ssh_transport_enabled", lambda _db=None: True)
    monkeypatch.setattr(pf, "validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host)
    monkeypatch.setattr(pf, "get_api_key_plain", lambda _n: "secret")
    monkeypatch.setattr(
        pf, "discover_ssh_host_key_text", lambda host, port: key_text, raising=False
    )
    captured: dict = {}

    def _probe(node, body, *, api_key, probe_node=None):
        captured["probe"] = probe_node
        return True, "online", None

    monkeypatch.setattr(pf, "_probe_via_ssh", _probe)
    node = _db_node(db)

    resp = nodes_router.preflight_node_transport(
        node.id,
        NodeTransportUpdate(
            transport="ssh",
            ssh_host="203.0.113.10",
            ssh_username="root",
            ssh_private_key="PRIVATE KEY",
            ssh_host_key_fingerprint=expected_fp,
        ),
        SimpleNamespace(id=1, username="admin"),
        db=db,
    )

    assert resp.ok is True
    assert captured["probe"].ssh_host_key == key_text


def test_ssh_preflight_rejects_mismatched_fingerprint(db, monkeypatch):
    from app.routers import nodes as nodes_router
    from app.services import node_transport_preflight as pf

    key_text, _expected_fp = _public_key_text()
    _other_text, other_fp = _public_key_text()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "is_node_ssh_transport_enabled", lambda _db: True)
    monkeypatch.setattr(pf, "is_node_ssh_transport_enabled", lambda _db=None: True)
    monkeypatch.setattr(pf, "validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host)
    monkeypatch.setattr(pf, "get_api_key_plain", lambda _n: "secret")
    monkeypatch.setattr(
        pf, "discover_ssh_host_key_text", lambda host, port: key_text, raising=False
    )
    probed = MagicMock(return_value=(True, "online", None))
    monkeypatch.setattr(pf, "_probe_via_ssh", probed)
    node = _db_node(db)

    resp = nodes_router.preflight_node_transport(
        node.id,
        NodeTransportUpdate(
            transport="ssh",
            ssh_host="203.0.113.10",
            ssh_username="root",
            ssh_private_key="PRIVATE KEY",
            ssh_host_key_fingerprint=other_fp,
        ),
        SimpleNamespace(id=1, username="admin"),
        db=db,
    )

    assert resp.ok is False
    assert resp.requires_host_key_confirmation is True
    probed.assert_not_called()


def test_patch_ssh_pins_admin_confirmed_host_key(db, monkeypatch):
    from app.routers import nodes as nodes_router
    from app.services import node_transport_preflight as pf

    key_text, expected_fp = _public_key_text()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "is_node_ssh_transport_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host)
    monkeypatch.setattr(pf, "validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "preflight_transport_switch", lambda _db, _n, body: _ok_preflight("http", "ssh"))
    monkeypatch.setattr(
        nodes_router, "discover_ssh_host_key_text", lambda host, port: key_text, raising=False
    )
    pool = MagicMock()
    monkeypatch.setattr(nodes_router, "get_ssh_tunnel_pool", lambda: pool)
    node = _db_node(db)

    resp = nodes_router.patch_node_transport(
        node.id,
        NodeTransportUpdate(
            transport="ssh",
            ssh_host="203.0.113.10",
            ssh_username="root",
            ssh_private_key="PRIVATE KEY",
            ssh_host_key_fingerprint=expected_fp,
        ),
        admin=SimpleNamespace(id=1, username="admin"),
        db=db,
    )

    assert resp.transport == "ssh"
    assert resp.ssh_host_key_fingerprint == expected_fp
    db.refresh(node)
    assert node.ssh_host_key == key_text


def test_patch_ssh_rejects_missing_or_wrong_fingerprint(db, monkeypatch):
    from app.routers import nodes as nodes_router
    from app.services import node_transport_preflight as pf

    key_text, _expected_fp = _public_key_text()
    _other_text, other_fp = _public_key_text()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "is_node_ssh_transport_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host)
    monkeypatch.setattr(pf, "validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "preflight_transport_switch", lambda _db, _n, body: _ok_preflight("http", "ssh"))
    monkeypatch.setattr(
        nodes_router, "discover_ssh_host_key_text", lambda host, port: key_text, raising=False
    )
    monkeypatch.setattr(nodes_router, "get_ssh_tunnel_pool", lambda: MagicMock())
    node = _db_node(db)
    admin = SimpleNamespace(id=1, username="admin")

    with pytest.raises(HTTPException) as missing:
        nodes_router.patch_node_transport(
            node.id,
            NodeTransportUpdate(
                transport="ssh",
                ssh_host="203.0.113.10",
                ssh_username="root",
                ssh_private_key="PRIVATE KEY",
            ),
            admin=admin,
            db=db,
        )
    assert missing.value.status_code == 400
    assert "отпечаток" in str(missing.value.detail).lower()

    with pytest.raises(HTTPException) as wrong:
        nodes_router.patch_node_transport(
            node.id,
            NodeTransportUpdate(
                transport="ssh",
                ssh_host="203.0.113.10",
                ssh_username="root",
                ssh_private_key="PRIVATE KEY",
                ssh_host_key_fingerprint=other_fp,
            ),
            admin=admin,
            db=db,
        )
    assert wrong.value.status_code == 400
    db.refresh(node)
    assert node.transport == "http"
    assert node.ssh_host_key == ""


def test_ssh_endpoint_change_requires_new_confirmation(db, monkeypatch):
    from app.routers import nodes as nodes_router
    from app.services import node_transport_preflight as pf

    key_text, expected_fp = _public_key_text()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "is_node_ssh_transport_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host)
    monkeypatch.setattr(pf, "validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "preflight_transport_switch", lambda _db, _n, body: _ok_preflight("ssh", "ssh"))
    monkeypatch.setattr(
        nodes_router, "discover_ssh_host_key_text", lambda host, port: key_text, raising=False
    )
    monkeypatch.setattr(nodes_router, "get_ssh_tunnel_pool", lambda: MagicMock())
    node = _db_node(
        db,
        transport="ssh",
        ssh_host="203.0.113.10",
        ssh_port=22,
        ssh_username="root",
        ssh_private_key_encrypted=encrypt_secret("PRIVATE KEY", "x"),
        ssh_host_key="ssh-ed25519 AAAAoldpinnedkey",
    )
    admin = SimpleNamespace(id=1, username="admin")

    with pytest.raises(HTTPException) as exc:
        nodes_router.patch_node_transport(
            node.id,
            NodeTransportUpdate(transport="ssh", ssh_host="203.0.113.99", ssh_port=2222),
            admin=admin,
            db=db,
        )
    assert exc.value.status_code == 400

    resp = nodes_router.patch_node_transport(
        node.id,
        NodeTransportUpdate(
            transport="ssh",
            ssh_host="203.0.113.99",
            ssh_port=2222,
            ssh_host_key_fingerprint=expected_fp,
        ),
        admin=admin,
        db=db,
    )
    assert resp.ssh_host_key_fingerprint == expected_fp
    db.refresh(node)
    assert node.ssh_host_key == key_text


def test_create_ssh_requires_confirmed_fingerprint(db, monkeypatch):
    from app.routers import nodes as nodes_router

    key_text, expected_fp = _public_key_text()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "is_node_ssh_transport_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host)
    monkeypatch.setattr("app.services.node_transport_preflight.validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "store_api_key", lambda key: ("hash", "enc"))
    monkeypatch.setattr(nodes_router, "check_node_health", lambda *a, **k: {"status": "online"})
    monkeypatch.setattr(nodes_router, "update_node_from_health", lambda *a, **k: None)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", False)
    monkeypatch.setattr(nodes_router, "get_active_node_id", lambda _db: 1)
    monkeypatch.setattr(nodes_router, "get_ssh_tunnel_pool", lambda: MagicMock())
    monkeypatch.setattr(
        nodes_router, "discover_ssh_host_key_text", lambda host, port: key_text, raising=False
    )
    admin = SimpleNamespace(id=1, username="admin")
    request = MagicMock()

    with pytest.raises(HTTPException) as exc:
        nodes_router.create_node(
            NodeCreate(
                name="vpn-ssh-unconfirmed",
                host="10.0.0.5",
                api_key="secret-key-1",
                transport="ssh",
                ssh_username="root",
                ssh_private_key="PRIVATE KEY MATERIAL",
            ),
            request,
            admin=admin,
            db=db,
        )
    assert exc.value.status_code == 400
    assert db.query(Node).filter(Node.name == "vpn-ssh-unconfirmed").count() == 0

    resp = nodes_router.create_node(
        NodeCreate(
            name="vpn-ssh-confirmed",
            host="10.0.0.5",
            api_key="secret-key-1",
            transport="ssh",
            ssh_username="root",
            ssh_private_key="PRIVATE KEY MATERIAL",
            ssh_host_key_fingerprint=expected_fp,
        ),
        request,
        admin=admin,
        db=db,
    )
    assert resp.ssh_host_key_fingerprint == expected_fp
    stored = db.query(Node).filter(Node.id == resp.id).one()
    assert stored.ssh_host_key == key_text


def test_discover_ssh_host_key_endpoint_returns_fingerprint(db, monkeypatch):
    from app.routers import nodes as nodes_router

    key_text, expected_fp = _public_key_text()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "is_node_ssh_transport_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host)
    monkeypatch.setattr(
        nodes_router, "discover_ssh_host_key_text", lambda host, port: key_text, raising=False
    )
    handler = getattr(nodes_router, "discover_node_ssh_host_key")
    payload_type = getattr(nodes_router, "NodeSshHostKeyProbe")
    resp = handler(
        payload_type(ssh_host="203.0.113.10", ssh_port=22),
        SimpleNamespace(id=1, username="admin"),
        db=db,
    )
    assert resp.fingerprint == expected_fp
