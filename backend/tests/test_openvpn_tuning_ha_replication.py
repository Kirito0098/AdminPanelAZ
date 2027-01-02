"""Настройки OpenVPN (протоколы, патч) применяются и на репликах HA-группы.

`PUT /openvpn-tuning/protocols` и `POST /openvpn-tuning/patch` меняют server conf
конкретного узла, поэтому без репликации группа расходилась: primary с новыми
протоколами, реплики — со старыми. Обход реплик идёт фоновой задачей
(`services/node_sync/replica_apply.py`), ответ несёт её `ha_task_id`, а ошибки
реплик собираются в задаче и помечают группу failed, не валя ответ панели.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, User, UserRole
from app.routers import openvpn_tuning as tuning_router
from app.schemas import OpenVpnPatchUpdate, OpenVpnProtocolsUpdate, OpenVpnTuningUpdate
from app.services import node_manager
from app.services.node_sync import client_sync, replica_apply
from app.services import openvpn_comparison as comparison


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
    monkeypatch.setattr(tuning_router, "get_adapter_for_node", lambda node: primary_adapter)
    monkeypatch.setattr(tuning_router, "log_action", lambda *args, **kwargs: None)
    return primary_adapter


def _run_replica_apply_inline(monkeypatch, replica_adapter) -> None:
    def _enqueue(db, primary_node_id, operation, params, *, created_by_username=None):
        replica_apply.REPLICA_OPERATIONS[operation].apply(replica_adapter, params)
        return "task-replica"

    monkeypatch.setattr(tuning_router, "enqueue_replica_apply", _enqueue)


@pytest.mark.parametrize("operation", ["get", "tuning", "protocols", "patch"])
def test_switch_during_request_keeps_setup_intent_replication_and_response_on_original_node(
    db, topology, monkeypatch, operation
):
    primary, replica, admin = topology
    other = _node(db, "other", is_local=False)
    primary_id, other_id = primary.id, other.id
    node_manager.set_active_node_id(db, primary_id)
    primary.openvpn_duplicate_cn = operation != "tuning"
    other.openvpn_duplicate_cn = False
    db.commit()
    original, switched = MagicMock(), MagicMock()
    enqueue = MagicMock(return_value="ha-task")

    def switch(*args, **kwargs):
        node_manager.set_active_node_id(db, other_id)
        db.commit()
        return {"duplicate_cn": "on", "logs": "off", "mtu_openvpn": 1380}

    original.get_openvpn_tuning.side_effect = original.apply_openvpn_tuning.side_effect = switch
    original.apply_protocols.side_effect = original.apply_openvpn_patch.side_effect = switch

    def adapter(node):
        return original if node.id == primary_id else switched

    monkeypatch.setattr(node_manager, "get_adapter_for_node", adapter)
    monkeypatch.setattr(tuning_router, "get_adapter_for_node", adapter)
    monkeypatch.setattr(tuning_router, "enqueue_replica_apply", enqueue)
    monkeypatch.setattr(tuning_router, "log_action", lambda *a, **k: None)
    if operation == "get":
        result = tuning_router.get_openvpn_tuning(db, admin)
        enqueue.assert_not_called()
        assert db.get(comparison.OpenVpnBaseline, primary_id).values == {"mtu_openvpn": 1380}
        assert db.get(comparison.OpenVpnBaseline, other_id) is None
    elif operation == "tuning":
        result = tuning_router.apply_openvpn_tuning(OpenVpnTuningUpdate(duplicate=True, logs=False), db, admin)
        original.update_antizapret_settings.assert_called_once_with({"OPENVPN_DUPLICATE": "y", "OPENVPN_LOG": "n"})
        assert primary.openvpn_duplicate_cn and replica.openvpn_duplicate_cn
    elif operation == "protocols":
        result = tuning_router.apply_protocols(OpenVpnProtocolsUpdate(units={"udp": True}), db, admin)
    else:
        result = tuning_router.apply_openvpn_patch(OpenVpnPatchUpdate(algorithm=3), db, admin)
    if operation != "get":
        assert enqueue.call_args.args[1:3] == (primary_id, f"openvpn_{operation}")
        assert result.ha_task_id == "ha-task"
    assert node_manager.get_active_node_id(db) == other_id
    assert result.in_sync and not other.openvpn_duplicate_cn
    assert not switched.mock_calls


def test_alignment_checks_replica_and_preserves_primary_intent(db, topology, monkeypatch):
    primary, replica, admin = topology
    main = MagicMock()
    peer = MagicMock()
    main.get_openvpn_tuning.return_value = {"mtu_openvpn": 1420}
    peer.get_openvpn_tuning.return_value = {"mtu_openvpn": 1380}
    enqueue = MagicMock(return_value="ha-task")
    monkeypatch.setattr(comparison, "get_adapter_for_node", lambda n: main if n.is_local else peer)
    monkeypatch.setattr(comparison, "enqueue_replica_apply", enqueue)
    monkeypatch.setattr(comparison, "log_action", lambda *a, **k: None)
    comparison.remember(db, primary.id, {"mtu_openvpn": 1360})
    view = comparison.comparison(db)
    payload = comparison.SnapshotAction(
        node_id=primary.id, current=view["current"], target=view["current"], source="align", auto=True,
        replicas=[replica.id], replica_values={replica.id: view["replicas"][0]["values"]},
    )
    peer.get_openvpn_tuning.side_effect = [OSError(), {"mtu_openvpn": 1300}, {"mtu_openvpn": 1380}]
    for _ in range(2):
        with pytest.raises(HTTPException) as refusal:
            comparison.restore(db, admin, payload)
        assert refusal.value.status_code == 409
        enqueue.assert_not_called()
    assert comparison.restore(db, admin, payload) == {"tasks": ["ha-task"]}
    main.apply_mtu.assert_not_called()
    assert db.get(comparison.OpenVpnCheckpoint, primary.id).desired == {"mtu_openvpn": 1360}
    assert db.get(comparison.OpenVpnBaseline, replica.id).values == {"mtu_openvpn": 1380}


def test_protocols_are_applied_on_replicas(db, topology, monkeypatch):
    primary, replica, admin = topology
    replica_adapter = SimpleNamespace(calls=[])
    replica_adapter.apply_protocols = lambda units: replica_adapter.calls.append(dict(units)) or {
        "protocols": [],
        "warnings": [],
    }
    _fake_adapters(monkeypatch, replica_adapter)
    _run_replica_apply_inline(monkeypatch, replica_adapter)

    result = tuning_router.apply_protocols(
        OpenVpnProtocolsUpdate(units={"udp": True, "tcp": False}),
        db=db,
        current_user=admin,
    )

    assert replica_adapter.calls == [{"udp": True, "tcp": False}]
    assert result.ha_task_id == "task-replica"


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (RuntimeError("узел занят"), "узел занят"),
        (HTTPException(503, detail={"code": "node_busy", "message": "Агент узла занят", "hint": ""}), "Агент узла занят"),
    ],
    ids=["plain", "link-error"],
)
def test_replica_failure_is_collected_into_a_warning(db, topology, monkeypatch, tmp_path, error, text):
    primary, replica, admin = topology
    replica_adapter = MagicMock()
    replica_adapter.apply_protocols.side_effect = error
    monkeypatch.setattr(replica_apply, "get_adapter_for_node", lambda node: replica_adapter)
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    group = db.query(NodeSyncGroup).one()
    replica_apply._remember_change(db, group.id, [replica.id], "openvpn_protocols", {"units": {"udp": True}})

    warnings = replica_apply.apply_pending_changes(db, group)

    assert len(warnings) == 1
    assert "replica" in warnings[0]
    assert warnings[0].endswith(text)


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
