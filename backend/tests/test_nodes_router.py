"""N-14: whitespace-only node name must be rejected before it is saved empty."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import Node, NodeStatus, NodeSyncGroup, UserActionLog
from app.routers import nodes as nodes_router
from app.schemas import NodeCreate, NodeUpdate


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


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    monkeypatch.setattr(nodes_router, "_require_nodes_module", lambda _db: None)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "is_proxy_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", False)
    monkeypatch.setattr(
        nodes_router, "check_node_health", lambda *_a, **_k: SimpleNamespace(status="unknown")
    )
    monkeypatch.setattr(nodes_router, "update_node_from_health", lambda *_a, **_k: None)


@pytest.fixture()
def client(db):
    app = FastAPI()
    app.include_router(nodes_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")
    return TestClient(app)


def test_schema_rejects_whitespace_only_name():
    with pytest.raises(ValidationError):
        NodeCreate(name="   ", host="10.0.0.5", api_key="0123456789abcdef")
    with pytest.raises(ValidationError):
        NodeUpdate(name=" \t\n ")


def test_schema_strips_name_before_length_check():
    assert NodeCreate(name="  node-1  ", host="10.0.0.5", api_key="0123456789abcdef").name == "node-1"
    assert NodeUpdate(name="  node-1  ").name == "node-1"


def test_create_node_api_rejects_whitespace_name(client, db):
    response = client.post(
        "/api/nodes",
        json={
            "name": "   ",
            "host": "10.0.0.5",
            "port": 9100,
            "api_key": "0123456789abcdef",
        },
    )

    assert response.status_code == 422, response.text
    assert db.query(Node).count() == 0


def test_update_node_api_rejects_whitespace_name(client, db):
    node = Node(
        name="node-1",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)

    response = client.put(f"/api/nodes/{node.id}", json={"name": "   "})

    assert response.status_code == 422, response.text
    db.expire_all()
    assert db.get(Node, node.id).name == "node-1"


def test_remote_hosts_keep_order_only_on_selected_vpn_primary(client, db, monkeypatch):
    monkeypatch.setattr(nodes_router, "_require_openvpn_module", lambda: None)
    calls = []

    def sync(adapter, hosts, *, apply_to_wireguard):
        calls.append((adapter(), hosts, apply_to_wireguard))
        return []

    monkeypatch.setattr(nodes_router, "sync_openvpn_host_from_remotes", sync)
    monkeypatch.setattr(nodes_router, "get_adapter_for_node", lambda node: node.id)
    for i, kind in enumerate(("vpn", "vpn", "proxy"), 1):
        db.add(Node(id=i, name=f"node-{i}", host=f"192.0.2.{i}", port=9100, node_kind=kind,
                    api_key_hash="h", api_key_encrypted="e", is_local=False, node_metadata="{}"))
    db.flush()
    db.add(NodeSyncGroup(name="pair", primary_node_id=1, replica_node_ids="[2]", shared_domain="vpn.example.org"))
    db.commit()
    hosts = [f"192.0.2.{i}" for i in range(8, 0, -1)]
    data = {"hosts": hosts, "apply_to_wireguard": True}
    for i, code in ((2, 403), (3, 404), (1, 200)):
        url = f"/api/nodes/{i}/remote-hosts"
        assert client.put(url, json=data).status_code == code
        if i != 1:
            assert client.post(url + "/allow-first").status_code == code
            assert db.get(Node, i).openvpn_remote_hosts is None
    assert client.get(url).json()["hosts"] == hosts
    assert client.get(url).json()["apply_to_wireguard"] is True
    assert client.put(url, json={"hosts": [*hosts, "192.0.2.9"]}).status_code in (400, 422)
    assert calls == [(1, hosts, True)]


def test_multihome_reads_only_vpn_and_writes_only_primary(client, db, monkeypatch):
    monkeypatch.setattr(nodes_router, "is_openvpn_enabled", lambda: True)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", True)
    calls = []

    def adapter(node):
        calls.append(node.id)
        return SimpleNamespace(
            get_openvpn_multihome_status=lambda: {"on_disk": False},
            ensure_openvpn_multihome=lambda enabled: {"success": True, "on_disk": enabled},
        )

    monkeypatch.setattr(nodes_router, "get_adapter_for_node", adapter)
    for i, kind in enumerate(("vpn", "vpn", "proxy"), 1):
        db.add(Node(id=i, name=f"node-{i}", host=f"192.0.2.{i}", node_kind=kind, openvpn_multihome=False))
    db.flush()
    db.add(NodeSyncGroup(name="pair", primary_node_id=1, replica_node_ids="[2]", shared_domain="vpn.example.org"))
    db.commit()
    url = "/api/nodes/{}/openvpn-multihome"
    assert client.get(url.format(3)).status_code == 404
    for i, expected in ((3, 404), (2, 403)):
        assert client.put(url.format(i), json={"enabled": True}).status_code == expected
        db.expire_all()
        assert db.get(Node, i).openvpn_multihome is False
    assert calls == []
    assert db.query(UserActionLog).count() == 0
    assert client.get(url.format(2)).json()["on_disk"] is False
    assert client.put(url.format(1), json={"enabled": True}).json()["on_disk"] is True
    db.expire_all()
    assert db.get(Node, 1).openvpn_multihome is True
    assert calls == [2, 1]


@pytest.mark.parametrize(
    ("reported", "cached", "outcome"),
    [
        ({"destination_ip": None}, None, "error"),
        ({}, "192.0.2.1", "error"),
        ({"destination_ip": "192.0.2.3"}, "192.0.2.3", "error"),
        ({"destination_ip": "192.0.2.2"}, "192.0.2.2", "ok"),
    ],
)
def test_proxy_destination_requires_agent_confirmation(client, db, monkeypatch, reported, cached, outcome):
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", True)
    proxy = Node(id=1, name="proxy", host="192.0.2.10", node_kind="proxy", destination_ip="192.0.2.1")
    db.add(proxy)
    db.commit()
    adapter = SimpleNamespace(
        proxy_status=lambda: {"installed": bool(reported.get("destination_ip")), **reported},
        set_destination=lambda ip: {"installed": True, **reported},
    )
    monkeypatch.setattr(nodes_router, "get_proxy_adapter", lambda node: adapter)
    base = "/api/nodes/1/proxy"
    assert client.get(base + "/status").status_code == 200
    db.refresh(proxy)
    assert proxy.destination_ip == "192.0.2.1"
    assert client.put(base + "/status").status_code == 200
    db.refresh(proxy)
    assert proxy.destination_ip == cached
    proxy.destination_ip = "192.0.2.1"
    db.commit()
    result = client.put(base + "/destination", json={"destination_ip": "192.0.2.2"})
    assert result.status_code == 200
    assert result.json()["destination_ip"] == reported.get("destination_ip")
    db.refresh(proxy)
    assert proxy.destination_ip == cached
    audit = db.query(UserActionLog).filter_by(action="proxy_destination_update").one()
    assert audit.details.startswith(f"outcome={outcome}, ")
    if outcome == "error":
        assert "destination_ip=192.0.2.2" not in audit.details
