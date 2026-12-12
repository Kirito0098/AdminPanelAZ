"""HA config-file replication must not report ``synced`` when a replica was skipped.

A file edit that never reached an offline replica used to leave the group badge green
(``nodes-02-F1``): ``run_edit_files_transfer`` reports such targets as ``status="skipped"``
and the old converter ignored that status entirely.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus
from app.services.node_sync import config_sync


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _node(db, name: str, host: str, *, status: NodeStatus = NodeStatus.online) -> Node:
    node = Node(
        name=name,
        host=host,
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        status=status,
        is_local=False,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _group(db, primary: Node, replicas: list[Node], *, mode: str = "auto") -> NodeSyncGroup:
    group = NodeSyncGroup(
        name="g",
        shared_domain="vpn.example",
        primary_node_id=primary.id,
        replica_node_ids=json.dumps([node.id for node in replicas]),
        sync_mode=mode,
        sync_status=SyncStatus.synced,
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return group


def test_skipped_offline_replica_is_an_error_not_synced(db, monkeypatch):
    primary = _node(db, "primary", "127.0.0.1")
    replica = _node(db, "replica", "127.0.0.2", status=NodeStatus.offline)
    group = _group(db, primary, [replica])

    monkeypatch.setattr(
        config_sync,
        "run_edit_files_transfer",
        lambda *_a, **_k: {
            "success": False,
            "per_node": [
                {
                    "node_id": replica.id,
                    "node_name": replica.name,
                    "status": "skipped",
                    "transferred_files": [],
                    "failed": [],
                    "error": "Узел offline",
                }
            ],
        },
    )

    result = config_sync.replicate_config_files(db, group, ["include_hosts"])

    assert result["success"] is False
    db.refresh(group)
    assert group.sync_status != SyncStatus.synced
    assert group.sync_status == SyncStatus.failed
    assert group.last_sync_error
    assert "offline" in group.last_sync_error


def test_failed_replica_stays_failed(db, monkeypatch):
    primary = _node(db, "primary", "127.0.0.1")
    replica = _node(db, "replica", "127.0.0.2")
    group = _group(db, primary, [replica])

    monkeypatch.setattr(
        config_sync,
        "run_edit_files_transfer",
        lambda *_a, **_k: {
            "success": False,
            "per_node": [
                {
                    "node_id": replica.id,
                    "node_name": replica.name,
                    "status": "failed",
                    "transferred_files": [],
                    "failed": [{"file": "include-hosts.txt", "error": "boom"}],
                    "error": "boom",
                }
            ],
        },
    )

    result = config_sync.replicate_config_files(db, group, ["include_hosts"])

    assert result["success"] is False
    db.refresh(group)
    assert group.sync_status == SyncStatus.failed


def test_successful_replica_marks_group_synced(db, monkeypatch):
    primary = _node(db, "primary", "127.0.0.1")
    replica = _node(db, "replica", "127.0.0.2")
    group = _group(db, primary, [replica])
    group.last_sync_error = "старая ошибка"
    db.commit()

    monkeypatch.setattr(
        config_sync,
        "run_edit_files_transfer",
        lambda *_a, **_k: {
            "success": True,
            "per_node": [
                {
                    "node_id": replica.id,
                    "node_name": replica.name,
                    "status": "success",
                    "transferred_files": ["include-hosts.txt"],
                }
            ],
        },
    )

    result = config_sync.replicate_config_files(db, group, ["include_hosts"])

    assert result["success"] is True
    db.refresh(group)
    assert group.sync_status == SyncStatus.synced
    assert group.last_sync_error is None
