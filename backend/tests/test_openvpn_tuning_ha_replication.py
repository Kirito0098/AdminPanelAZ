"""Настройки OpenVPN (протоколы, патч) применяются и на репликах HA-группы.

`PUT /openvpn-tuning/protocols` и `POST /openvpn-tuning/patch` меняют server conf
конкретного узла, поэтому без репликации группа расходилась: primary с новыми
протоколами, реплики — со старыми. Обход реплик идёт фоновой задачей
(`services/node_sync/replica_apply.py`), ответ несёт её `ha_task_id`, а ошибки
реплик собираются в задаче и помечают группу failed, не валя ответ панели.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, User, UserRole
from app.routers import openvpn_tuning as tuning_router
from app.schemas import OpenVpnPatchUpdate, OpenVpnProtocolsUpdate
from app.services.node_sync import replica_apply


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _node(db, name: str, *, is_local: bool) -> Node:
    node = Node(
        name=name,
        host="127.0.0.1" if is_local else "10.0.0.2",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=is_local,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


@pytest.fixture()
def topology(db):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica", is_local=False)
    db.add(
        NodeSyncGroup(
            name="main",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=f"[{replica.id}]",
            sync_mode="auto",
        )
    )
    admin = User(username="admin", password_hash="x", role=UserRole.admin)
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return primary, replica, SimpleNamespace(id=admin.id, username="admin")


def _fake_adapters(monkeypatch, replica_adapter):
    primary_adapter = SimpleNamespace()
    primary_adapter.apply_protocols = lambda units: {"protocols": [], "warnings": [], "restarted": []}
    primary_adapter.apply_openvpn_patch = lambda algorithm: {"patch_output": "ok", "warnings": []}
    monkeypatch.setattr(tuning_router, "get_active_adapter", lambda db: primary_adapter)
    monkeypatch.setattr(tuning_router, "log_action", lambda *args, **kwargs: None)
    return primary_adapter


def _run_replica_apply_inline(monkeypatch, replica_adapter) -> list[str]:
    labels: list[str] = []

    def _enqueue(db, primary_node_id, apply_to_replica, *, label, created_by_username=None):
        labels.append(label)
        apply_to_replica(replica_adapter)
        return "task-replica"

    monkeypatch.setattr(tuning_router, "enqueue_replica_apply", _enqueue)
    return labels


def test_protocols_are_applied_on_replicas(db, topology, monkeypatch):
    primary, replica, admin = topology
    replica_adapter = SimpleNamespace(calls=[])
    replica_adapter.apply_protocols = lambda units: replica_adapter.calls.append(dict(units)) or {
        "protocols": [],
        "warnings": [],
    }
    _fake_adapters(monkeypatch, replica_adapter)
    labels = _run_replica_apply_inline(monkeypatch, replica_adapter)

    result = tuning_router.apply_protocols(
        OpenVpnProtocolsUpdate(units={"udp": True, "tcp": False}),
        db=db,
        current_user=admin,
    )

    assert replica_adapter.calls == [{"udp": True, "tcp": False}]
    assert labels == ["OpenVPN: протоколы"]
    assert result.ha_task_id == "task-replica"


def test_replica_failure_is_collected_into_a_warning(db, topology, monkeypatch):
    primary, replica, admin = topology
    replica_adapter = SimpleNamespace()

    def _boom(_units):
        raise RuntimeError("узел занят")

    replica_adapter.apply_protocols = _boom
    monkeypatch.setattr(replica_apply, "get_adapter_for_node", lambda node: replica_adapter)

    warnings = replica_apply.apply_on_replicas(
        db, [replica.id], lambda adapter: adapter.apply_protocols({"udp": True}), label="тест"
    )

    assert warnings == ["Реплика «replica»: узел занят"]


def test_replica_link_error_keeps_russian_detail(db, topology, monkeypatch):
    primary, replica, admin = topology
    replica_adapter = SimpleNamespace()

    def _busy(_units):
        raise HTTPException(503, detail={"code": "node_busy", "message": "Агент узла занят", "hint": ""})

    replica_adapter.apply_protocols = _busy
    monkeypatch.setattr(replica_apply, "get_adapter_for_node", lambda node: replica_adapter)

    warnings = replica_apply.apply_on_replicas(
        db, [replica.id], lambda adapter: adapter.apply_protocols({"udp": True}), label="тест"
    )

    assert warnings == ["Реплика «replica»: Агент узла занят"]


def test_patch_is_applied_on_replicas(db, topology, monkeypatch):
    primary, replica, admin = topology
    replica_adapter = SimpleNamespace(calls=[])
    replica_adapter.apply_openvpn_patch = lambda algorithm: replica_adapter.calls.append(algorithm) or {}
    _fake_adapters(monkeypatch, replica_adapter)
    _run_replica_apply_inline(monkeypatch, replica_adapter)

    result = tuning_router.apply_openvpn_patch(OpenVpnPatchUpdate(algorithm=3), db=db, current_user=admin)

    assert replica_adapter.calls == [3]
    assert result.ha_task_id == "task-replica"


def test_manual_full_group_is_not_touched(db, topology, monkeypatch):
    primary, replica, admin = topology
    db.query(NodeSyncGroup).update({"sync_mode": "manual_full"})
    db.commit()
    replica_adapter = SimpleNamespace(calls=[])
    replica_adapter.apply_protocols = lambda units: replica_adapter.calls.append(units) or {}
    _fake_adapters(monkeypatch, replica_adapter)
    monkeypatch.setattr(replica_apply, "get_adapter_for_node", lambda node: replica_adapter)

    result = tuning_router.apply_protocols(
        OpenVpnProtocolsUpdate(units={"udp": True}), db=db, current_user=admin
    )

    assert replica_adapter.calls == []
    assert result.ha_task_id is None
