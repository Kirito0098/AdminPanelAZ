"""Обход реплик HA идёт фоновой задачей, а не в HTTP-запросе."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.database as database_module
from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus
from app.services.background_tasks import background_task_service
from app.services.node_sync import replica_apply


@pytest.fixture()
def topology(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    primary = Node(
        name="primary",
        host="127.0.0.1",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    replica = Node(
        name="replica",
        host="10.0.0.2",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=False,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add_all([primary, replica])
    db.commit()
    db.add(
        NodeSyncGroup(
            name="main",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=f"[{replica.id}]",
            sync_mode="auto",
        )
    )
    db.commit()
    monkeypatch.setattr(database_module, "SessionLocal", factory)
    try:
        yield SimpleNamespace(db=db, factory=factory, primary=primary, replica=replica)
    finally:
        db.close()
        engine.dispose()


def _capture_task(monkeypatch):
    captured: dict = {}

    def _enqueue(task_type, task_callable, *, created_by_username=None, queued_message=None, subject_key=None):
        captured["task_type"] = task_type
        captured["callable"] = task_callable
        captured["queued_message"] = queued_message
        return SimpleNamespace(id="task-replica")

    monkeypatch.setattr(background_task_service, "enqueue_background_task", _enqueue)
    return captured


def test_enqueue_returns_before_the_slow_replica_is_touched(topology, monkeypatch):
    captured = _capture_task(monkeypatch)
    calls: list[float] = []

    def _slow(_adapter):
        calls.append(time.monotonic())
        time.sleep(0.3)

    started = time.monotonic()
    task_id = replica_apply.enqueue_replica_apply(
        topology.db,
        topology.primary.id,
        _slow,
        label="DNS-серверы",
        created_by_username="admin",
    )
    elapsed = time.monotonic() - started

    assert task_id == "task-replica"
    assert captured["task_type"] == "replica_apply"
    assert elapsed < 0.2
    assert calls == []


def test_background_runner_applies_and_marks_group_failed_on_error(topology, monkeypatch):
    captured = _capture_task(monkeypatch)
    replica_adapter = SimpleNamespace(calls=[])

    def _boom(adapter):
        raise RuntimeError("узел занят")

    monkeypatch.setattr(replica_apply, "get_adapter_for_node", lambda node: replica_adapter)

    replica_apply.enqueue_replica_apply(
        topology.db, topology.primary.id, _boom, label="DNS-серверы"
    )
    result = captured["callable"]()

    assert result["success"] is False
    assert "узел занят" in result["warnings"][0]
    with topology.factory() as fresh:
        group = fresh.query(NodeSyncGroup).one()
        assert group.sync_status == SyncStatus.failed
        assert "узел занят" in (group.last_sync_error or "")


def test_background_runner_reports_success(topology, monkeypatch):
    captured = _capture_task(monkeypatch)
    replica_adapter = SimpleNamespace(calls=[])
    replica_adapter.apply_dns_servers = lambda **kwargs: replica_adapter.calls.append(kwargs) or {}
    monkeypatch.setattr(replica_apply, "get_adapter_for_node", lambda node: replica_adapter)

    replica_apply.enqueue_replica_apply(
        topology.db,
        topology.primary.id,
        lambda adapter: adapter.apply_dns_servers(antizapret="1.1.1.1", vpn="9.9.9.9"),
        label="DNS-серверы",
    )
    result = captured["callable"]()

    assert result["success"] is True
    assert result["message"] == "DNS-серверы: изменение применено на репликах"
    assert replica_adapter.calls == [{"antizapret": "1.1.1.1", "vpn": "9.9.9.9"}]


def test_manual_full_group_is_not_scheduled(topology, monkeypatch):
    captured = _capture_task(monkeypatch)
    topology.db.query(NodeSyncGroup).update({"sync_mode": "manual_full"})
    topology.db.commit()

    task_id = replica_apply.enqueue_replica_apply(
        topology.db, topology.primary.id, lambda adapter: None, label="DNS-серверы"
    )

    assert task_id is None
    assert "callable" not in captured
