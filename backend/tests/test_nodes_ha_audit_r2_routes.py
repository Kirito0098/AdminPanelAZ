"""Regression tests for nodes/HA audit r2: router guards, transactions, notifications."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus, User, UserRole
from app.services import node_compare_metrics, node_health_worker, node_manager, node_status_notify
from app.services.app_setting_store import _set_setting
from app.services.node_manager import ACTIVE_NODE_KEY, get_active_node_id
from app.schemas import NodeRemoteHostsBody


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
    from app.services.node_adapter import LocalNodeAdapter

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


def test_local_adapter_restart_is_honest_when_unit_missing(monkeypatch):
    from app.services import node_update
    from app.services.node_adapter import LocalNodeAdapter

    monkeypatch.setattr(node_update, "systemd_unit_installed", lambda _unit: False)
    result = LocalNodeAdapter(MagicMock()).restart_agent()
    assert result["success"] is False
    assert result["restarting"] is False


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


def test_offline_early_return_closes_transaction(db, monkeypatch):
    import app.services.node_status_notify as notify

    monkeypatch.setattr(notify, "admin_notify_service", MagicMock())
    node = _node(db, "vpn")
    node.status = NodeStatus.offline
    node.node_metadata = json.dumps({"tg_offline_alert_sent": True, "offline_since": "2026-01-01T00:00:00+00:00"})
    db.commit()

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline)

    assert not db.in_transaction()


def test_online_without_alert_keys_skips_metadata_update(db, monkeypatch):
    import app.services.node_status_notify as notify

    update_meta = MagicMock()
    monkeypatch.setattr(notify, "_update_meta", update_meta)
    node = _node(db, "vpn")
    node.node_metadata = "{}"
    db.commit()

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.online)

    update_meta.assert_not_called()


def test_key_rotation_respects_gate_and_busy_skips_tick(monkeypatch):
    from app.services.node_http_gate import NodeHttpBusy

    node = SimpleNamespace(name="vpn", api_key_pending_encrypted="enc")
    db = MagicMock()
    db.query.return_value.all.return_value = [node]
    monkeypatch.setattr(node_health_worker, "SessionLocal", lambda: db)
    monkeypatch.setattr(node_health_worker, "check_node_health", lambda _node: {"status": "online"})
    monkeypatch.setattr(
        node_health_worker,
        "complete_pending_key_rotation",
        MagicMock(side_effect=NodeHttpBusy("vpn:9100")),
    )
    updates: list[dict] = []
    monkeypatch.setattr(
        node_health_worker, "update_node_from_health", lambda _node, health, _db: updates.append(health)
    )
    monkeypatch.setattr(node_health_worker, "_replay_user_blocks", lambda _db, _node: None)

    node_health_worker._poll_all_nodes()

    assert updates == []


def test_post_rotation_health_error_is_not_rotation_failure(monkeypatch):
    node = SimpleNamespace(name="vpn", api_key_pending_encrypted="enc")
    db = MagicMock()
    db.query.return_value.all.return_value = [node]
    monkeypatch.setattr(node_health_worker, "SessionLocal", lambda: db)
    calls = {"count": 0}

    def flaky_health(_node):
        calls["count"] += 1
        if calls["count"] == 1:
            return {"status": "online"}
        raise RuntimeError("health probe failed")

    monkeypatch.setattr(node_health_worker, "check_node_health", flaky_health)
    monkeypatch.setattr(node_health_worker, "complete_pending_key_rotation", lambda _db, _node: True)
    updates: list[dict] = []
    monkeypatch.setattr(
        node_health_worker, "update_node_from_health", lambda _node, health, _db: updates.append(health)
    )
    monkeypatch.setattr(node_health_worker, "_replay_user_blocks", lambda _db, _node: None)

    node_health_worker._poll_all_nodes()

    assert updates == [{"status": "online"}]
    db.rollback.assert_not_called()


def test_cidr_cache_ttl_starts_after_probe(monkeypatch):
    with node_compare_metrics._cidr_routes_lock:
        node_compare_metrics._cidr_routes_cache.clear()
    clock = [1000.0]
    monkeypatch.setattr(node_compare_metrics.time, "monotonic", lambda: clock[0])

    class _SlowAdapter:
        calls = 0

        def get_routing_overview(self):
            self.calls += 1
            clock[0] = 1100.0
            return {"route_stats": {"result_route_ips_count": 7}}

    adapter = _SlowAdapter()
    assert node_compare_metrics.extract_cidr_routes_count(adapter, node_id=5) == 7
    clock[0] = 1399.0
    assert node_compare_metrics.extract_cidr_routes_count(adapter, node_id=5) == 7
    assert adapter.calls == 1
    clock[0] = 1401.0
    assert node_compare_metrics.extract_cidr_routes_count(adapter, node_id=5) == 7
    assert adapter.calls == 2
    with node_compare_metrics._cidr_routes_lock:
        node_compare_metrics._cidr_routes_cache.clear()
