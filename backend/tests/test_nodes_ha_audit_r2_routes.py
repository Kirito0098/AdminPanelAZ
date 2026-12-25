"""Regression tests for nodes/HA audit r2: transactions and health worker state."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus
from app.services import node_compare_metrics, node_health_worker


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


def _node(db, name: str) -> Node:
    node = Node(
        name=name,
        host="10.0.0.2",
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
    return node


def test_offline_early_return_closes_transaction(db, monkeypatch):
    import app.services.node_status_notify as notify

    monkeypatch.setattr(notify, "admin_notify_service", MagicMock())
    node = _node(db, "vpn")
    node.status = NodeStatus.offline
    node.node_metadata = json.dumps({"tg_offline_alert_sent": True, "offline_since": "2026-01-01T00:00:00+00:00"})
    db.commit()

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline)

    assert not db.in_transaction()


def test_key_rotation_respects_gate_and_busy_skips_tick(monkeypatch):
    from app.services.node_http_gate import NodeHttpBusy

    node = SimpleNamespace(id=1, name="vpn", api_key_pending_encrypted="enc")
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
    node = SimpleNamespace(id=1, name="vpn", api_key_pending_encrypted="enc")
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
