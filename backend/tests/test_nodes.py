"""Nodes router guards: active-node fallback, read-only replicas, feature toggle, transactions."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus, UserRole
from app.schemas import NodeRemoteHostsBody
from app.services import node_manager
from app.services.node_manager import get_active_node_id


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _node(db, name: str, *, local: bool = False, kind: str = "vpn") -> Node:
    node = Node(
        name=name,
        host="127.0.0.1" if local else f"10.0.0.{db.query(Node).count() + 2}",
        port=9100 if kind == "vpn" else 9101,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=local,
        node_kind=kind,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _ha_group(db):
    replica = _node(db, "replica")
    primary = _node(db, "primary")
    db.add(
        NodeSyncGroup(
            name="ha",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=json.dumps([replica.id]),
            sync_mode="auto",
            sync_status=SyncStatus.synced,
        )
    )
    db.commit()
    assert replica.id < primary.id
    return primary, replica


def test_delete_active_node_falls_back_to_primary_not_replica(db, monkeypatch):
    from app.routers import nodes as nodes_router

    primary, _replica = _ha_group(db)
    active = _node(db, "active")
    set_active = node_manager.set_active_node_id
    set_active(db, active.id)
    db.commit()
    monkeypatch.setattr(nodes_router, "find_group_for_node", lambda _db, _id: None)
    monkeypatch.setattr(nodes_router, "purge_node_related", lambda _db, _id: None)
    monkeypatch.setattr(nodes_router, "sync_local_node", lambda _db: None)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", False)

    nodes_router.delete_node(active.id, SimpleNamespace(), admin=SimpleNamespace(id=1, username="admin"), db=db)

    assert get_active_node_id(db) == primary.id


def test_delete_active_node_clears_when_only_replica_remains(db, monkeypatch):
    from app.routers import nodes as nodes_router

    primary, _replica = _ha_group(db)
    active = _node(db, "active")
    node_manager.set_active_node_id(db, active.id)
    db.commit()
    db.delete(primary)
    db.commit()
    monkeypatch.setattr(nodes_router, "find_group_for_node", lambda _db, _id: None)
    monkeypatch.setattr(nodes_router, "purge_node_related", lambda _db, _id: None)
    monkeypatch.setattr(nodes_router, "sync_local_node", lambda _db: None)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", False)

    nodes_router.delete_node(active.id, SimpleNamespace(), admin=SimpleNamespace(id=1, username="admin"), db=db)

    assert get_active_node_id(db) is None


def test_node_router_write_handlers_reject_replica(db, monkeypatch):
    from app.routers import nodes as nodes_router

    _primary, replica = _ha_group(db)
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    payload = NodeRemoteHostsBody(hosts=["1.2.3.4"])
    with pytest.raises(HTTPException) as exc:
        nodes_router.put_remote_hosts(
            replica.id,
            payload,
            SimpleNamespace(),
            admin=SimpleNamespace(id=1, username="admin"),
            db=db,
        )
    assert exc.value.status_code == 403

    replica.openvpn_remote_hosts = json.dumps(["1.2.3.4"])
    db.commit()
    with pytest.raises(HTTPException) as exc:
        nodes_router.allow_first_remote_host(
            replica.id,
            SimpleNamespace(),
            admin=SimpleNamespace(id=1, username="admin"),
            db=db,
        )
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc:
        nodes_router.put_openvpn_multihome(
            replica.id,
            SimpleNamespace(enabled=True),
            SimpleNamespace(),
            admin=SimpleNamespace(id=1, username="admin"),
            db=db,
        )
    assert exc.value.status_code == 403


def test_local_node_update_handlers_reject_with_400(db, monkeypatch):
    from app.routers import nodes as nodes_router

    node = _node(db, "panel-host", local=True)
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    with pytest.raises(HTTPException) as exc:
        nodes_router.check_node_updates(node.id, SimpleNamespace(id=1, username="admin"), db=db)
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        nodes_router.restart_node_agent_endpoint(
            node.id, SimpleNamespace(), admin=SimpleNamespace(id=1, username="admin"), db=db
        )
    assert exc.value.status_code == 400


def test_nodes_module_toggle_guards_health_and_updates(db, monkeypatch):
    from app.routers import nodes as nodes_router

    node = _node(db, "vpn")
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: False)
    with pytest.raises(HTTPException) as exc:
        nodes_router.health_check(node.id, SimpleNamespace(id=1, username="admin"), db=db)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        nodes_router.check_node_updates(node.id, SimpleNamespace(id=1, username="admin"), db=db)
    assert exc.value.status_code == 403


def test_force_check_active_requires_admin(db):
    from app.routers import nodes as nodes_router

    with pytest.raises(HTTPException) as exc:
        nodes_router.get_active(
            force_check=True,
            current_user=SimpleNamespace(role=UserRole.user),
            db=db,
        )
    assert exc.value.status_code == 403


def test_health_check_detaches_transaction_before_network(db, monkeypatch):
    from app.routers import nodes as nodes_router

    node = _node(db, "vpn")
    seen: list[bool] = []

    def fake_health(_node):
        seen.append(db.in_transaction())
        return {"status": "online"}

    def fake_update(target, _health, session):
        session.add(target)
        target.status = NodeStatus.online
        session.commit()

    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "check_node_health", fake_health)
    monkeypatch.setattr(nodes_router, "update_node_from_health", fake_update)
    nodes_router.health_check(node.id, SimpleNamespace(id=1, username="admin"), db=db)
    assert seen == [False]


def test_get_active_force_check_detaches_transaction_before_network(db, monkeypatch):
    from app.routers import nodes as nodes_router

    node = _node(db, "vpn")
    seen: list[bool] = []

    def fake_health(_node):
        seen.append(db.in_transaction())
        return {"status": "online"}

    def fake_update(target, _health, session):
        session.add(target)
        target.status = NodeStatus.online
        session.commit()

    monkeypatch.setattr(nodes_router, "sync_local_node", lambda _db: None)
    monkeypatch.setattr(nodes_router, "get_active_node", lambda _db: node)
    monkeypatch.setattr(nodes_router, "check_node_health", fake_health)
    monkeypatch.setattr(nodes_router, "update_node_from_health", fake_update)
    nodes_router.get_active(force_check=True, current_user=SimpleNamespace(role=UserRole.admin), db=db)
    assert seen == [False]
