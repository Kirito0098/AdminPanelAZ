"""HA sync-group sync_mode is an enum, not free text (core-06-F5).

A typo (`auto_full`, Cyrillic `autо`, `AUTO `) silently made the group manual:
`is_auto_sync_enabled` only matches `auto`, so replica mutations were never gated
by auto-replication even though the admin believed they were.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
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


@pytest.mark.parametrize("sync_mode", ["autо", "auto_full", "manual"])
def test_create_rejects_unknown_sync_mode(db, sync_mode):
    with pytest.raises(HTTPException) as exc:
        node_sync_router.create_sync_group(_create_payload(sync_mode), None, db=db)

    assert exc.value.status_code == 400
    assert "режим" in exc.value.detail.lower()
    assert db.query(NodeSyncGroup).count() == 0


def test_create_normalizes_case_and_spaces(db):
    response = node_sync_router.create_sync_group(_create_payload(" AUTO "), None, db=db)

    assert response.sync_mode == "auto"
    db.expire_all()
    group = db.query(NodeSyncGroup).one()
    assert group.sync_mode == "auto"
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


def test_update_rejects_unknown_sync_mode(db):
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

    with pytest.raises(HTTPException) as exc:
        node_sync_router.update_sync_group(
            group.id, NodeSyncGroupUpdate(sync_mode="Auto!"), None, db=db
        )

    assert exc.value.status_code == 400
    db.expire_all()
    assert db.get(NodeSyncGroup, group.id).sync_mode == "manual_full"


def test_update_normalizes_alias(db, monkeypatch):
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
        group.id, NodeSyncGroupUpdate(sync_mode="AUTO"), SimpleNamespace(), db=db
    )

    assert response.sync_mode == "auto"
