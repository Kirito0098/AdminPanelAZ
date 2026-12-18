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


@pytest.mark.parametrize(
    "status, error_text",
    [("skipped", "offline"), ("failed", "boom")],
)
def test_failed_replica_marks_group_failed(db, monkeypatch, status, error_text):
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
                    "status": status,
                    "transferred_files": [],
                    "failed": (
                        []
                        if status == "skipped"
                        else [{"file": "include-hosts.txt", "error": error_text}]
                    ),
                    "error": "Узел offline" if status == "skipped" else error_text,
                }
            ],
        },
    )

    result = config_sync.replicate_config_files(db, group, ["include_hosts"])

    assert result["success"] is False
    db.refresh(group)
    assert group.sync_status == SyncStatus.failed
    assert group.last_sync_error
    assert error_text in group.last_sync_error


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
