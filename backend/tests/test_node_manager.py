"""Node manager adapter selection: mTLS node ids, proxy wiring, SSH link errors."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Node, NodeStatus
from app.services import node_manager
from app.services.node_manager import get_proxy_adapter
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


def test_get_proxy_adapter_passes_node_id(monkeypatch):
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


def test_ssh_tunnel_errors_from_adapters_are_link_errors(db, monkeypatch):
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
