from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus
from app.routers import node_sync as node_sync_router
from app.schemas import NodeSyncGroupCreate, NodeSyncGroupUpdate, NodeSyncPushFullResponse
from app.services import feature_guards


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
    monkeypatch.setattr(node_sync_router, "is_nodes_enabled", lambda _db: True, raising=False)


def _node(db, name: str, *, status: NodeStatus = NodeStatus.online, kind: str = "vpn") -> Node:
    node = Node(
        name=name,
        host=f"10.0.0.{abs(hash(name)) % 200 + 1}",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=status,
        node_kind=kind,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _verified_payload(primary: Node) -> str:
    return json.dumps(
        {
            "ready": True,
            "shared_domain": "vpn.example.com",
            "shared_domain_wireguard": "vpn.example.com",
            "primary_node_id": primary.id,
            "replicas": [],
            "summary": "ok",
        }
    )


def _group(db, primary: Node, replicas: list[Node], *, sync_mode: str = "manual_full") -> NodeSyncGroup:
    group = NodeSyncGroup(
        name="ha",
        shared_domain="vpn.example.com",
        shared_domain_wireguard="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids=json.dumps([node.id for node in replicas]),
        sync_mode=sync_mode,
        sync_status=SyncStatus.synced,
        last_verify_at=datetime(2026, 12, 1, 10, 0, 0),
        last_verify_result=_verified_payload(primary),
        last_sync_error="old replication error",
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return group


def _assert_verify_state_reset(group_id: int, db) -> None:
    db.expire_all()
    stored = db.get(NodeSyncGroup, group_id)
    assert stored.last_verify_result is None
    assert stored.last_verify_at is None
    assert stored.last_sync_error is None
    assert stored.sync_status == SyncStatus.unknown


def test_update_group_name_keeps_verify_state(db):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])

    response = node_sync_router.update_sync_group(
        group.id, NodeSyncGroupUpdate(name="renamed"), SimpleNamespace(), db=db
    )

    assert response.name == "renamed"
    assert response.ready is True
    assert response.last_verify_result is not None
    assert response.last_verify_at is not None


def test_update_group_domain_resets_verify_state(db):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])

    response = node_sync_router.update_sync_group(
        group.id,
        NodeSyncGroupUpdate(shared_domain="new.example.com"),
        SimpleNamespace(),
        db=db,
    )

    assert response.shared_domain == "new.example.com"
    assert response.ready is None
    assert response.last_verify_result is None
    assert response.last_verify_at is None
    _assert_verify_state_reset(group.id, db)


def test_update_group_mode_resets_verify_state(db):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])

    response = node_sync_router.update_sync_group(
        group.id, NodeSyncGroupUpdate(sync_mode="auto"), SimpleNamespace(), db=db
    )

    assert response.sync_mode == "auto"
    assert response.ready is None
    assert response.last_verify_result is None
    _assert_verify_state_reset(group.id, db)


def test_update_group_membership_resets_verify_state(db):
    primary = _node(db, "primary")
    replica_a = _node(db, "replica-a")
    replica_b = _node(db, "replica-b")
    group = _group(db, primary, [replica_a])

    response = node_sync_router.update_sync_group(
        group.id,
        NodeSyncGroupUpdate(replica_node_ids=[replica_a.id, replica_b.id]),
        SimpleNamespace(),
        db=db,
    )

    assert response.replica_node_ids == sorted([replica_a.id, replica_b.id])
    assert response.ready is None
    assert response.last_verify_result is None
    _assert_verify_state_reset(group.id, db)


def _use_real_validation(monkeypatch):
    from app.services.node_sync import groups as groups_module

    monkeypatch.setattr(
        node_sync_router, "validate_sync_group_payload", groups_module.validate_sync_group_payload
    )
    monkeypatch.setattr(
        node_sync_router, "raise_if_preflight_errors", groups_module.raise_if_preflight_errors
    )


def test_update_group_allows_unchanged_offline_replica(db, monkeypatch):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    offline_replica = _node(db, "offline-replica", status=NodeStatus.offline)
    group = _group(db, primary, [replica, offline_replica])
    _use_real_validation(monkeypatch)

    response = node_sync_router.update_sync_group(
        group.id, NodeSyncGroupUpdate(name="renamed"), None, db=db
    )

    assert response.name == "renamed"


def test_update_group_rejects_new_offline_replica(db, monkeypatch):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    offline_replica = _node(db, "offline-replica", status=NodeStatus.offline)
    group = _group(db, primary, [replica])
    _use_real_validation(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        node_sync_router.update_sync_group(
            group.id,
            NodeSyncGroupUpdate(replica_node_ids=[replica.id, offline_replica.id]),
            None,
            db=db,
        )

    assert exc.value.status_code == 422
    assert "не online" in str(exc.value.detail)


def test_update_group_allows_unchanged_offline_primary(db, monkeypatch):
    primary = _node(db, "primary", status=NodeStatus.offline)
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])
    _use_real_validation(monkeypatch)

    response = node_sync_router.update_sync_group(
        group.id, NodeSyncGroupUpdate(name="renamed"), None, db=db
    )

    assert response.name == "renamed"


def _capture_logs(monkeypatch):
    logs: list[dict] = []

    def recorder(*_args, **kwargs):
        logs.append(kwargs)
        return None

    monkeypatch.setattr(node_sync_router, "log_action", recorder, raising=False)
    monkeypatch.setattr(
        node_sync_router,
        "settings",
        SimpleNamespace(audit_log_enabled=True),
        raising=False,
    )
    return logs


def _create_group_via_router(db, name: str = "ha") -> NodeSyncGroup:
    primary = _node(db, f"primary-{name}")
    replica = _node(db, f"replica-{name}")
    payload = NodeSyncGroupCreate(
        name=name,
        shared_domain="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids=[replica.id],
    )
    node_sync_router.create_sync_group(payload, SimpleNamespace(id=1, username="admin"), db=db)
    return db.query(NodeSyncGroup).filter(NodeSyncGroup.name == name).one()


def test_create_sync_group_writes_action_log(db, monkeypatch):
    logs = _capture_logs(monkeypatch)
    primary = _node(db, "primary")
    replica = _node(db, "replica")

    node_sync_router.create_sync_group(
        NodeSyncGroupCreate(
            name="ha",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=[replica.id],
        ),
        SimpleNamespace(id=7, username="audit-admin"),
        db=db,
    )

    assert [entry["action"] for entry in logs] == ["node_sync_group_create"]
    assert logs[0]["user_id"] == 7
    assert logs[0]["username"] == "audit-admin"


def test_update_and_delete_sync_group_write_action_log(db, monkeypatch):
    logs = _capture_logs(monkeypatch)
    group = _create_group_via_router(db)
    monkeypatch.setattr(node_sync_router, "is_nodes_enabled", lambda _db: True)

    node_sync_router.update_sync_group(
        group.id,
        NodeSyncGroupUpdate(name="renamed"),
        SimpleNamespace(id=7, username="audit-admin"),
        db=db,
    )
    node_sync_router.delete_sync_group(
        group.id, SimpleNamespace(id=7, username="audit-admin"), db=db
    )

    assert [entry["action"] for entry in logs] == [
        "node_sync_group_create",
        "node_sync_group_update",
        "node_sync_group_delete",
    ]


def test_setup_and_apply_shared_domain_write_action_log(db, monkeypatch):
    logs = _capture_logs(monkeypatch)
    group = _create_group_via_router(db)
    monkeypatch.setattr(node_sync_router, "try_claim_pending", lambda _db, _gid: True)
    stub = NodeSyncPushFullResponse(task_id="task-1", group_id=group.id, message="queued")
    monkeypatch.setattr(node_sync_router, "_enqueue_pending_group_task", lambda *_a, **_k: stub)

    node_sync_router.setup_sync_group(group.id, SimpleNamespace(id=7, username="audit-admin"), db=db)
    node_sync_router.apply_shared_domain_endpoint(
        group.id, SimpleNamespace(id=7, username="audit-admin"), db=db
    )

    assert [entry["action"] for entry in logs] == [
        "node_sync_group_create",
        "node_sync_group_setup",
        "node_sync_group_apply_shared_domain",
    ]


def test_node_sync_mutations_reject_when_nodes_module_disabled(db, monkeypatch):
    group = _create_group_via_router(db)
    monkeypatch.setattr(node_sync_router, "try_claim_pending", lambda _db, _gid: True)
    stub = NodeSyncPushFullResponse(task_id="task-1", group_id=group.id, message="queued")
    monkeypatch.setattr(node_sync_router, "_enqueue_pending_group_task", lambda *_a, **_k: stub)
    monkeypatch.setattr(
        feature_guards,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: key != "nodes"),
    )
    from app.services.feature_toggles import is_nodes_enabled

    monkeypatch.setattr(node_sync_router, "is_nodes_enabled", is_nodes_enabled)
    admin = SimpleNamespace(id=7, username="audit-admin")

    calls = [
        lambda: node_sync_router.create_sync_group(
            NodeSyncGroupCreate(
                name="new",
                shared_domain="vpn.example.com",
                primary_node_id=group.primary_node_id,
                replica_node_ids=json.loads(group.replica_node_ids),
            ),
            admin,
            db=db,
        ),
        lambda: node_sync_router.update_sync_group(
            group.id, NodeSyncGroupUpdate(name="renamed"), admin, db=db
        ),
        lambda: node_sync_router.delete_sync_group(group.id, admin, db=db),
        lambda: node_sync_router.setup_sync_group(group.id, admin, db=db),
        lambda: node_sync_router.apply_shared_domain_endpoint(group.id, admin, db=db),
    ]

    for call in calls:
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 403
        assert "Узлы" in str(exc.value.detail)

    db.expire_all()
    assert db.get(NodeSyncGroup, group.id) is not None


def test_node_sync_reads_reject_when_nodes_module_disabled(db, monkeypatch):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])
    monkeypatch.setattr(node_sync_router, "is_nodes_enabled", lambda _db: False)
    admin = SimpleNamespace(id=7, username="admin")

    calls = [
        lambda: node_sync_router.list_sync_groups(_=admin, db=db),
        lambda: node_sync_router.get_sync_group(group.id, _=admin, db=db),
        lambda: node_sync_router.sync_group_status(group.id, _=admin, db=db),
    ]

    for call in calls:
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 403
        assert "Узлы" in str(exc.value.detail)


def test_node_sync_reads_work_when_nodes_module_enabled(db, monkeypatch):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])
    monkeypatch.setattr(node_sync_router, "is_nodes_enabled", lambda _db: True)
    admin = SimpleNamespace(id=7, username="admin")

    listed = node_sync_router.list_sync_groups(_=admin, db=db)
    fetched = node_sync_router.get_sync_group(group.id, _=admin, db=db)
    status = node_sync_router.sync_group_status(group.id, _=admin, db=db)

    assert [item.id for item in listed] == [group.id]
    assert fetched.id == group.id
    assert status.group_id == group.id
