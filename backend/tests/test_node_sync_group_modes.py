"""HA sync-group sync_mode is `Literal["auto", "manual_full"]` in Create/Update (HA-13).

A typo (`auto_full`, Cyrillic `autо`, `AUTO `) silently made the group manual:
`is_auto_sync_enabled` only matches `auto`, so replica mutations were never gated
by auto-replication even though the admin believed they were. Values already stored
in the DB are normalized at startup (``_migrate_node_sync_groups_sync_mode``).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import NodeSyncGroup
from app.routers import node_sync as node_sync_router
from app.schemas import NodeSyncGroupCreate, NodeSyncGroupUpdate
from app.services.node_sync.groups import is_auto_sync_enabled


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    monkeypatch.setattr(node_sync_router, "validate_sync_group_payload", lambda *_a, **_k: [])
    monkeypatch.setattr(node_sync_router, "raise_if_preflight_errors", lambda _errors: None)
    monkeypatch.setattr(node_sync_router, "replica_sync_in_progress", lambda _group_id: False)
    monkeypatch.setattr(node_sync_router, "_reject_shared_domains_panel_conflict", lambda *_a: None)
    monkeypatch.setattr(node_sync_router, "link_primary_configs_to_group", lambda *_a, **_k: None)
    monkeypatch.setattr(node_sync_router, "link_shadow_configs_for_group", lambda *_a, **_k: None)


def _create_payload(sync_mode: str) -> NodeSyncGroupCreate:
    return NodeSyncGroupCreate(
        name="ha",
        shared_domain="vpn.example.com",
        primary_node_id=1,
        replica_node_ids=[2],
        sync_mode=sync_mode,
    )


@pytest.mark.parametrize("sync_mode", ["autо", "auto_full", "manual", " AUTO ", "Auto"])
def test_create_schema_rejects_unknown_sync_mode(sync_mode):
    with pytest.raises(ValidationError):
        _create_payload(sync_mode)


def test_create_accepts_both_real_modes(db):
    response = node_sync_router.create_sync_group(_create_payload("auto"), None, db=db)

    assert response.sync_mode == "auto"
    db.expire_all()
    group = db.query(NodeSyncGroup).one()
    assert group.sync_mode == "auto"
    # The replica keeps its own keys until the first full sync.
    assert response.awaiting_first_sync is True
    assert is_auto_sync_enabled(group) is False
    group.awaiting_first_sync = False
    assert is_auto_sync_enabled(group) is True


def test_create_defaults_to_manual_full(db):
    payload = NodeSyncGroupCreate(
        name="ha",
        shared_domain="vpn.example.com",
        primary_node_id=1,
        replica_node_ids=[2],
    )

    response = node_sync_router.create_sync_group(payload, None, db=db)

    assert response.sync_mode == "manual_full"


def test_update_schema_rejects_unknown_sync_mode(db):
    group = NodeSyncGroup(
        name="ha",
        shared_domain="vpn.example.com",
        shared_domain_wireguard="vpn.example.com",
        primary_node_id=1,
        replica_node_ids="[2]",
        sync_mode="manual_full",
        sync_status="unknown",
    )
    db.add(group)
    db.commit()
    db.refresh(group)

    with pytest.raises(ValidationError):
        NodeSyncGroupUpdate(sync_mode="Auto!")

    db.expire_all()
    assert db.get(NodeSyncGroup, group.id).sync_mode == "manual_full"


def test_update_accepts_auto(db, monkeypatch):
    monkeypatch.setattr(node_sync_router, "_reject_if_pending", lambda _group: None)
    monkeypatch.setattr(node_sync_router, "parse_replica_node_ids", lambda _raw: [2])
    group = NodeSyncGroup(
        name="ha",
        shared_domain="vpn.example.com",
        shared_domain_wireguard="vpn.example.com",
        primary_node_id=1,
        replica_node_ids="[2]",
        sync_mode="manual_full",
        sync_status="unknown",
    )
    db.add(group)
    db.commit()
    db.refresh(group)

    response = node_sync_router.update_sync_group(
        group.id, NodeSyncGroupUpdate(sync_mode="auto"), SimpleNamespace(), db=db
    )

    assert response.sync_mode == "auto"
