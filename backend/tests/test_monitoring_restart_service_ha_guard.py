from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup
from app.schemas import ServiceRestartRequest
from app.services import admin_maintenance_operations as ops
from app.services.admin_action_context import AdminActor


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
    db.commit()
    return primary, replica


def _actor() -> AdminActor:
    return AdminActor(user_id=1, username="admin", source="web")


def _adapter(monkeypatch):
    calls: list[str] = []
    adapter = SimpleNamespace(
        calls=calls,
        restart_service=lambda name: calls.append(name) or "ok",
    )
    monkeypatch.setattr(ops, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(ops, "audit_admin_action", lambda *_a, **_k: None)
    monkeypatch.setattr(ops, "notify_admin_settings_change", lambda *_a, **_k: None)
    return adapter


def test_restart_service_on_ha_replica_is_forbidden(db, topology, monkeypatch):
    _primary, replica = topology
    monkeypatch.setattr(ops, "get_active_node", lambda _db: replica)
    adapter = _adapter(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        ops.restart_service(
            db,
            ServiceRestartRequest(service_name="wg-quick@antizapret"),
            _actor(),
        )

    assert exc.value.status_code == 403
    assert "replica" in exc.value.detail
    assert adapter.calls == []


def test_restart_service_on_ha_primary_is_allowed(db, topology, monkeypatch):
    primary, _replica = topology
    monkeypatch.setattr(ops, "get_active_node", lambda _db: primary)
    adapter = _adapter(monkeypatch)

    result = ops.restart_service(
        db,
        ServiceRestartRequest(service_name="wg-quick@antizapret"),
        _actor(),
    )

    assert result.message == "Служба wg-quick@antizapret перезапущена"
    assert adapter.calls == ["wg-quick@antizapret"]
