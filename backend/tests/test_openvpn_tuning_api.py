"""OpenVPN tuning: GET только читает; ответы мутаций несут intent-поля и restore_needed, как GET."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, User, UserRole
from app.routers import openvpn_tuning as tuning_router
from app.schemas import OpenVpnDcoUpdate, OpenVpnMtuUpdate, OpenVpnTuningUpdate
from app.services import openvpn_comparison as comparison, openvpn_install


def _node():
    return SimpleNamespace(id=1, openvpn_duplicate_cn=True, openvpn_detailed_logs=False)


def test_get_reports_drift_without_rewriting_the_config(monkeypatch):
    adapter = SimpleNamespace(
        get_openvpn_tuning=lambda: {
            "duplicate_cn": "off",
            "logs": "off",
            "warnings": [],
        },
        apply_openvpn_tuning=MagicMock(side_effect=AssertionError("GET must not apply tuning")),
    )
    monkeypatch.setattr(tuning_router, "get_adapter_for_node", lambda node: adapter)
    monkeypatch.setattr(tuning_router, "get_active_node", lambda db: _node())

    result = tuning_router.get_openvpn_tuning(db=MagicMock(), _=SimpleNamespace(id=1))

    adapter.apply_openvpn_tuning.assert_not_called()
    assert result.in_sync is False
    assert result.restore_needed is True
    assert result.warnings


def test_get_in_sync_needs_no_restore(monkeypatch):
    adapter = SimpleNamespace(
        get_openvpn_tuning=lambda: {
            "duplicate_cn": "on",
            "logs": "off",
            "warnings": [],
        }
    )
    monkeypatch.setattr(tuning_router, "get_adapter_for_node", lambda node: adapter)
    monkeypatch.setattr(tuning_router, "get_active_node", lambda db: _node())

    result = tuning_router.get_openvpn_tuning(db=MagicMock(), _=SimpleNamespace(id=1))

    assert result.in_sync is True
    assert result.restore_needed is False
    assert result.warnings == []


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)(), engine


def _setup(*, duplicate_desired: bool, logs_desired: bool):
    db, engine = _session()
    node = Node(
        name="primary",
        host="127.0.0.1",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
        openvpn_duplicate_cn=duplicate_desired,
        openvpn_detailed_logs=logs_desired,
    )
    db.add(node)
    admin = User(username="admin", password_hash="x", role=UserRole.admin)
    db.add(admin)
    db.commit()
    db.refresh(node)
    db.refresh(admin)
    return db, engine, node, SimpleNamespace(id=admin.id, username=admin.username)


def test_apply_mtu_keeps_restore_needed_and_drift_warning(monkeypatch):
    db, engine, _node, admin = _setup(duplicate_desired=True, logs_desired=False)
    try:
        adapter = SimpleNamespace(
            get_openvpn_tuning=lambda: {"mtu_openvpn": 1400, "mtu_wireguard": 1420},
            apply_mtu=lambda **kwargs: {
                "duplicate_cn": "off",
                "logs": "off",
                "mtu_openvpn": 1380,
                "mtu_wireguard": 1420,
                "warnings": [],
                "restarted": ["openvpn-server@antizapret-udp"],
            }
        )
        monkeypatch.setattr(tuning_router, "get_adapter_for_node", lambda node: adapter)
        monkeypatch.setattr(tuning_router, "enqueue_replica_apply", lambda *a, **k: None)
        monkeypatch.setattr(tuning_router, "log_action", lambda *a, **k: None)

        result = tuning_router.apply_mtu(
            payload=OpenVpnMtuUpdate(openvpn=1380),
            db=db,
            current_user=admin,
        )

        assert result.duplicate_cn_desired is True
        assert result.logs_desired is False
        assert result.in_sync is False
        assert result.restore_needed is True
        assert result.warnings
        assert db.get(comparison.OpenVpnBaseline, _node.id).values["mtu_openvpn"] == 1400
    finally:
        db.close()
        engine.dispose()


@pytest.mark.parametrize("operation", ["mtu", "dco"])
def test_direct_write_keeps_original_primary_after_switch(monkeypatch, operation):
    db, engine, original, admin = _setup(duplicate_desired=True, logs_desired=False)
    original_id = original.id
    active = original
    enqueue = MagicMock(return_value="ha-task")
    adapter = MagicMock()
    adapter.get_openvpn_tuning.return_value = {"mtu_openvpn": 1400, "dco": "off"}

    def apply(*args, **kwargs):
        nonlocal active
        active = SimpleNamespace(id=original_id + 1, openvpn_duplicate_cn=False, openvpn_detailed_logs=True)
        return {"duplicate_cn": "on", "logs": "off", "mtu_openvpn": 1380, "dco": "on"}

    adapter.apply_mtu.side_effect = adapter.apply_dco.side_effect = apply
    resolve = MagicMock(return_value=adapter)
    monkeypatch.setattr(tuning_router, "get_active_node", lambda _: active)
    monkeypatch.setattr(tuning_router, "get_adapter_for_node", resolve)
    monkeypatch.setattr(tuning_router, "enqueue_replica_apply", enqueue)
    monkeypatch.setattr(tuning_router, "log_action", lambda *a, **k: None)
    try:
        if operation == "mtu":
            result = tuning_router.apply_mtu(OpenVpnMtuUpdate(openvpn=1380), db, admin)
        else:
            result = tuning_router.apply_dco(OpenVpnDcoUpdate(enabled=True), db, admin)
        resolve.assert_called_once_with(original)
        assert enqueue.call_args.args[1:3] == (original_id, f"openvpn_{operation}")
        assert result.ha_task_id == "ha-task" and result.in_sync
        assert db.get(comparison.OpenVpnCheckpoint, original_id) is not None
        assert db.get(comparison.OpenVpnCheckpoint, active.id) is None
    finally:
        db.close()
        engine.dispose()


def test_apply_tuning_returns_in_sync_after_storing_intent(monkeypatch):
    db, engine, _node, admin = _setup(duplicate_desired=False, logs_desired=True)
    try:
        adapter = SimpleNamespace(
            apply_openvpn_tuning=lambda **kwargs: {
                "duplicate_cn": "on",
                "logs": "off",
                "warnings": [],
                "restarted": ["openvpn-server@antizapret-udp"],
            },
            update_antizapret_settings=lambda values: None,
        )
        monkeypatch.setattr(tuning_router, "get_adapter_for_node", lambda node: adapter)
        monkeypatch.setattr(tuning_router, "enqueue_replica_apply", lambda *a, **k: None)
        monkeypatch.setattr(tuning_router, "log_action", lambda *a, **k: None)

        result = tuning_router.apply_openvpn_tuning(
            payload=OpenVpnTuningUpdate(duplicate=True, logs=False),
            db=db,
            current_user=admin,
        )

        assert result.duplicate_cn_desired is True
        assert result.logs_desired is False
        assert result.in_sync is True
        assert result.restore_needed is False
        assert result.warnings == []
    finally:
        db.close()
        engine.dispose()


@pytest.mark.parametrize("fresh", [True, False])
def test_baseline_restore_keeps_manual_checkpoint_and_validates_preview(monkeypatch, tmp_path, fresh):
    db, engine, node, admin = _setup(duplicate_desired=False, logs_desired=False)
    state = {"mtu_openvpn": 1400, "mtu_wireguard": "mixed", "dco": "off", "confs": ["vpn-udp"]}
    monkeypatch.setattr(openvpn_install, "INSTALL_FILE", tmp_path / "install.json")
    adapter = SimpleNamespace(
        get_openvpn_tuning=lambda: dict(state, openvpn_install=openvpn_install.read_install()),
        apply_mtu=MagicMock(side_effect=lambda **kw: state.update(mtu_openvpn=kw["openvpn_mtu"])),
        apply_dco=MagicMock(side_effect=lambda enabled: state.update(dco="on" if enabled else "off")),
    )
    monkeypatch.setattr(comparison, "get_adapter_for_node", lambda _: adapter)
    monkeypatch.setattr(comparison, "log_action", lambda *a, **k: None)

    def request(view, source, target):
        return comparison.SnapshotAction(
            node_id=node.id, current=view["current"], target=target, source=source,
            replicas=[], captured_at=view["captured_at"],
        )

    try:
        if fresh:
            openvpn_install.capture_install(adapter)
        state["mtu_openvpn"] = 1360
        if fresh:
            openvpn_install.capture_install(adapter)
        first = comparison.comparison(db)
        assert first["baseline_source"] == ("install" if fresh else "observed")
        expected = {"mtu_openvpn": 1400 if fresh else 1360, "dco": "off"}
        assert first["baseline"] == expected
        state.update(mtu_openvpn=1320, dco="on")
        view = comparison.comparison(db)
        capture = request(view, "capture", view["current"])
        comparison.restore(db, admin, capture)
        with pytest.raises(HTTPException) as stale:
            comparison.restore(db, admin, capture)
        assert stale.value.status_code == 409
        view = comparison.comparison(db)
        with pytest.raises(HTTPException) as forged:
            comparison.restore(db, admin, request(view, "baseline", {"mtu_openvpn": 1410}))
        assert forged.value.status_code == 409
        adapter.apply_mtu.assert_not_called()
        comparison.restore(db, admin, request(view, "baseline", expected))
        after = comparison.comparison(db)
        assert after["snapshot"] == {"mtu_openvpn": 1320, "dco": "on"}
        assert after["desired"] == after["baseline"] == expected
        assert after["current"] == dict(expected, mtu_wireguard="mixed")
    finally:
        db.close()
        engine.dispose()
