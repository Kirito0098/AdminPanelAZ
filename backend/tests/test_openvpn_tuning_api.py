"""OpenVPN tuning: GET только читает; ответы мутаций несут intent-поля и restore_needed, как GET."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, User, UserRole
from app.routers import openvpn_tuning as tuning_router
from app.schemas import OpenVpnMtuUpdate, OpenVpnTuningUpdate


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
    monkeypatch.setattr(tuning_router, "get_active_adapter", lambda db: adapter)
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
    monkeypatch.setattr(tuning_router, "get_active_adapter", lambda db: adapter)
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
            apply_mtu=lambda **kwargs: {
                "duplicate_cn": "off",
                "logs": "off",
                "mtu_openvpn": 1380,
                "mtu_wireguard": 1420,
                "warnings": [],
                "restarted": ["openvpn-server@antizapret-udp"],
            }
        )
        monkeypatch.setattr(tuning_router, "get_active_adapter", lambda db: adapter)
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
        monkeypatch.setattr(tuning_router, "get_active_adapter", lambda db: adapter)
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
