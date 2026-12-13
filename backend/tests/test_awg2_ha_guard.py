"""AZ-AWG2 restore и обфускация — только на primary HA-группы.

`/awg2/restore`, `/awg2/obfuscation/regenerate` и `/awg2/obfuscation/apply` меняют
состояние узла; на реплике они запрещены так же, как правки файлов и настроек
(`require_ha_primary_for_config_ops`, 403 с русским текстом).
"""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, User, UserRole
from app.routers import awg2 as awg2_router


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


def _active(monkeypatch, node):
    monkeypatch.setattr(awg2_router, "get_active_node", lambda db: node)
    monkeypatch.setattr("app.services.node_manager.get_active_node", lambda db: node)


def _adapter(monkeypatch):
    calls: list[str] = []
    adapter = SimpleNamespace(
        calls=calls,
        restore_awg2_backup=lambda data, name: calls.append("restore") or {},
        awg2_obfuscation_regenerate=lambda: calls.append("regenerate") or {},
        awg2_obfuscation_apply=lambda **kwargs: calls.append("apply") or {},
    )
    monkeypatch.setattr(awg2_router, "get_active_adapter", lambda db: adapter)
    return adapter


def _archive() -> UploadFile:
    return UploadFile(filename="az-awg2-backup.tar.gz", file=io.BytesIO(b"payload"))


def test_restore_on_replica_is_forbidden(db, topology, monkeypatch):
    _primary, replica, admin = topology
    _active(monkeypatch, replica)
    adapter = _adapter(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        awg2_router.awg2_restore(archive=_archive(), db=db, admin=admin)

    assert exc.value.status_code == 403
    assert "replica" in exc.value.detail
    assert adapter.calls == []


def test_obfuscation_regenerate_on_replica_is_forbidden(db, topology, monkeypatch):
    _primary, replica, admin = topology
    _active(monkeypatch, replica)
    adapter = _adapter(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        awg2_router.regenerate_obfuscation(db=db, admin=admin)

    assert exc.value.status_code == 403
    assert adapter.calls == []


def test_obfuscation_apply_on_replica_is_forbidden(db, topology, monkeypatch):
    _primary, replica, admin = topology
    _active(monkeypatch, replica)
    adapter = _adapter(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        awg2_router.apply_obfuscation(
            payload=SimpleNamespace(model_dump=lambda: {}),
            db=db,
            admin=admin,
        )

    assert exc.value.status_code == 403
    assert adapter.calls == []


def test_restore_on_primary_still_works(db, topology, monkeypatch):
    primary, _replica, admin = topology
    _active(monkeypatch, primary)
    adapter = _adapter(monkeypatch)
    monkeypatch.setattr(awg2_router, "enqueue_ha_awg2_sync", lambda **kwargs: None)

    result = awg2_router.awg2_restore(archive=_archive(), db=db, admin=admin)

    assert adapter.calls == ["restore"]
    assert result["node_id"] == primary.id
