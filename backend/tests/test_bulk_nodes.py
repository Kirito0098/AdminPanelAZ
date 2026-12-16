"""Bulk server operations (bulk_user_nodes): preview → task → notification contracts.

Covers the Stage 4 gaps of the 2.27.2 audit: no tests at all (nodes-01-F9), offline
servers allowed for add/replace (nodes-01-F2), preview promising configs that apply
cannot create because the name belongs to another user (nodes-01-F5), N+1 queries and
a new DB session per user in the preview (nodes-01-F4), and "server disabled" messages
sent when nothing was deleted (nodes-01-F10).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, User, UserNodeAssignment, UserRole, VpnConfig, VpnType
from app.services import bulk_user_nodes, bulk_user_nodes_notify
from app.services.bulk_user_nodes import (
    BulkNodesScope,
    apply_bulk_user_node,
    build_bulk_nodes_preview,
    enqueue_bulk_user_nodes,
    run_bulk_user_nodes_task,
)


class _FeatureService:
    def is_enabled(self, key: str) -> bool:
        return True


class _TaskService:
    """In-memory stand-in for BackgroundTaskService: no threads, no live DB."""

    def __init__(self, active_subjects: tuple[str, ...] = ()) -> None:
        self.active_subjects = set(active_subjects)
        self.created: list[tuple[tuple, dict]] = []

    def find_active_task(self, task_type: str, subject_key: str | None = None):
        return SimpleNamespace(id="busy-1") if subject_key in self.active_subjects else None

    def find_active_subject_keys(self, task_type: str, subject_keys: list[str]) -> set[str]:
        return {key for key in subject_keys if key in self.active_subjects}

    def create_queued_task(self, *args, **kwargs) -> str:
        self.created.append((args, kwargs))
        return "task-1"

    def update_background_task(self, task_id: str, **fields) -> None:
        return None

    def get_task(self, task_id: str):
        return SimpleNamespace(id=task_id)

    def run_background_task(self, task_id: str, task_callable) -> None:
        raise AssertionError("фоновая задача не должна запускаться в тесте")


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture(autouse=True)
def _patch(monkeypatch):
    monkeypatch.setattr(bulk_user_nodes, "forget_confirmed_node", lambda: None)
    monkeypatch.setattr(bulk_user_nodes, "get_feature_service", lambda: _FeatureService())
    monkeypatch.setattr(bulk_user_nodes_notify, "get_feature_service", lambda: _FeatureService())
    monkeypatch.setattr(bulk_user_nodes, "background_task_service", _TaskService())
    monkeypatch.setattr(
        "app.services.user_provisioning.get_feature_service", lambda: _FeatureService()
    )
    monkeypatch.setattr(bulk_user_nodes, "_notify_admin", lambda **_kwargs: None)
    monkeypatch.setattr(
        bulk_user_nodes, "_submit_in_current_context", lambda *_args, **_kwargs: None
    )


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


def _user(
    db,
    username: str,
    *,
    base: str | None = None,
    protocols: tuple[str, ...] = ("wireguard",),
    telegram_id: str | None = None,
) -> User:
    user = User(
        username=username,
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        client_base_name=base or username,
        plan_config_indexes=json.dumps([1]),
        desired_protocols=json.dumps(list(protocols)),
        telegram_id=telegram_id,
        provision_state="ok",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _assign(db, user: User, node: Node) -> None:
    db.add(UserNodeAssignment(user_id=user.id, node_id=node.id))
    db.commit()


def _config(
    db, node: Node, user: User, name: str, vpn_type: VpnType = VpnType.wireguard
) -> VpnConfig:
    config = VpnConfig(
        node_id=node.id,
        client_name=name,
        vpn_type=vpn_type,
        owner_id=user.id,
        cert_expire_days=3650,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


def _preview(db, *, action: str, node: Node, to_node: Node | None = None, scope=None):
    return build_bulk_nodes_preview(
        db,
        action=action,
        node_id=node.id,
        to_node_id=to_node.id if to_node else None,
        scope=scope or BulkNodesScope(mode="all"),
    )


def test_add_rejects_offline_node(db):
    offline = _node(db, "offline", "127.0.0.9", status=NodeStatus.offline)

    with pytest.raises(HTTPException) as exc:
        _preview(db, action="add", node=offline)

    assert exc.value.status_code == 400
    assert exc.value.detail == bulk_user_nodes.OFFLINE_CREATE_MSG


def test_replace_rejects_offline_target(db):
    old = _node(db, "old", "127.0.0.1")
    offline = _node(db, "new", "127.0.0.9", status=NodeStatus.offline)
    user = _user(db, "alice")
    _assign(db, user, old)

    with pytest.raises(HTTPException) as exc:
        _preview(db, action="replace", node=old, to_node=offline)

    assert exc.value.status_code == 400
    assert exc.value.detail == bulk_user_nodes.OFFLINE_CREATE_MSG


def test_remove_still_rejects_offline_node_with_delete_message(db):
    offline = _node(db, "offline", "127.0.0.9", status=NodeStatus.offline)

    with pytest.raises(HTTPException) as exc:
        _preview(db, action="remove", node=offline)

    assert exc.value.detail == bulk_user_nodes.OFFLINE_MSG


def test_preview_marks_conflicting_name_as_skipped(db):
    old = _node(db, "old", "127.0.0.1")
    new = _node(db, "new", "127.0.0.2")
    alice = _user(db, "alice", base="ivan")
    bob = _user(db, "bob", base="bob")
    _assign(db, alice, old)
    _config(db, new, bob, "ivan")

    preview = _preview(db, action="add", node=new)

    affected_ids = [row["user_id"] for row in preview.affected]
    assert alice.id not in affected_ids
    assert affected_ids == [bob.id]
    assert preview.configs_to_create == 1
    assert [row["user_id"] for row in preview.skipped["conflict"]] == [alice.id]


def test_preview_counts_only_configs_on_the_target_node(db):
    old = _node(db, "old", "127.0.0.1")
    new = _node(db, "new", "127.0.0.2")
    alice = _user(db, "alice", base="ivan")
    _assign(db, alice, old)
    _config(db, old, alice, "ivan")

    preview = _preview(db, action="add", node=new)

    assert preview.affected[0]["configs_create"] == 1
    assert preview.configs_to_create == 1


def test_apply_add_skips_conflict_and_keeps_no_assignment(db, monkeypatch):
    old = _node(db, "old", "127.0.0.1")
    new = _node(db, "new", "127.0.0.2")
    alice = _user(db, "alice", base="ivan")
    bob = _user(db, "bob", base="bob")
    _assign(db, alice, old)
    _config(db, new, bob, "ivan")
    provision = MagicMock()
    monkeypatch.setattr(bulk_user_nodes, "provision_config", provision)

    result = apply_bulk_user_node(
        db, user=alice, action="add", node=new, to_node=None, actor=alice
    )

    assert result.status == "skipped"
    assert result.skip_reason == "conflict"
    provision.assert_not_called()
    assert db.query(UserNodeAssignment).filter_by(user_id=alice.id, node_id=new.id).first() is None


def test_apply_replace_keeps_old_server_on_conflict(db, monkeypatch):
    old = _node(db, "old", "127.0.0.1")
    new = _node(db, "new", "127.0.0.2")
    alice = _user(db, "alice", base="ivan")
    bob = _user(db, "bob", base="bob")
    _assign(db, alice, old)
    _config(db, old, alice, "ivan")
    _config(db, new, bob, "ivan")
    deprovision = MagicMock()
    monkeypatch.setattr(bulk_user_nodes, "deprovision_config", deprovision)

    result = apply_bulk_user_node(
        db, user=alice, action="replace", node=old, to_node=new, actor=alice
    )

    assert result.status == "skipped"
    assert result.skip_reason == "conflict"
    deprovision.assert_not_called()
    assert db.query(UserNodeAssignment).filter_by(user_id=alice.id, node_id=old.id).first()


def test_apply_replace_moves_user_and_removes_old_config(db, monkeypatch):
    old = _node(db, "old", "127.0.0.1")
    new = _node(db, "new", "127.0.0.2")
    alice = _user(db, "alice", base="ivan")
    _assign(db, alice, old)
    _config(db, old, alice, "ivan")
    monkeypatch.setattr(bulk_user_nodes, "provision_config", MagicMock())
    deprovision = MagicMock()
    monkeypatch.setattr(bulk_user_nodes, "deprovision_config", deprovision)

    result = apply_bulk_user_node(
        db, user=alice, action="replace", node=old, to_node=new, actor=alice
    )

    assert result.status == "ok"
    assert result.replaced is True
    assert result.deleted == 1
    deprovision.assert_called_once()
    assert db.query(UserNodeAssignment).filter_by(user_id=alice.id, node_id=old.id).first() is None
    assert db.query(UserNodeAssignment).filter_by(user_id=alice.id, node_id=new.id).first()


def test_preview_does_not_open_a_session_per_user(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'bulk-preview.db'}")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    db = session_factory()
    old = _node(db, "old", "127.0.0.1")
    new = _node(db, "new", "127.0.0.2")
    for index in range(50):
        user = _user(db, f"user{index}")
        _assign(db, user, old)

    monkeypatch.setattr(bulk_user_nodes, "SessionLocal", session_factory)
    monkeypatch.setattr("app.services.background_tasks.SessionLocal", session_factory)
    statements = {"count": 0}

    def _count(*_args, **_kwargs) -> None:
        statements["count"] += 1

    event.listen(engine, "before_cursor_execute", _count)
    try:
        preview = _preview(db, action="add", node=new)
    finally:
        event.remove(engine, "before_cursor_execute", _count)
        db.close()

    assert preview.configs_to_create == 50
    assert preview.affected
    assert statements["count"] <= 8, statements["count"]


def _run_task(db, monkeypatch, *, action: str, node: Node, users: list[User], to_node=None):
    session_factory = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(bulk_user_nodes, "SessionLocal", session_factory)
    task_service = _TaskService()
    monkeypatch.setattr(bulk_user_nodes, "background_task_service", task_service)
    return run_bulk_user_nodes_task(
        "task-1",
        {
            "action": action,
            "node_id": node.id,
            "to_node_id": to_node.id if to_node else None,
            "user_ids": [user.id for user in users],
            "actor_username": None,
            "notify_telegram": False,
            "note": None,
        },
    )


def test_task_stops_before_any_adapter_call_when_node_offline(db, monkeypatch):
    old = _node(db, "old", "127.0.0.1")
    alice = _user(db, "alice")
    _assign(db, alice, old)
    provision = MagicMock()
    monkeypatch.setattr(bulk_user_nodes, "provision_config", provision)
    db.refresh(old)
    old.status = NodeStatus.offline
    db.commit()

    with pytest.raises(RuntimeError) as exc:
        _run_task(db, monkeypatch, action="add", node=old, users=[alice])

    assert "недоступен" in str(exc.value)
    provision.assert_not_called()


def test_task_continues_after_one_user_failure(db, monkeypatch):
    old = _node(db, "old", "127.0.0.1")
    new = _node(db, "new", "127.0.0.2")
    alice = _user(db, "alice", base="ivan")
    bob = _user(db, "bob", base="petr")
    _assign(db, alice, old)
    _assign(db, bob, old)

    def fake_provision(_db, *, client_name, **_kwargs):
        if client_name == "ivan":
            raise RuntimeError("узел занят")
        return MagicMock()

    monkeypatch.setattr(bulk_user_nodes, "provision_config", fake_provision)

    result = _run_task(db, monkeypatch, action="add", node=new, users=[alice, bob])

    assert result["failed_count"] == 1
    assert result["ok_count"] == 1
    statuses = {row["username"]: row["status"] for row in result["results"]}
    assert statuses == {"alice": "failed", "bob": "ok"}
    output = json.loads(result["output"])
    assert output["failed_count"] == 1


def test_remove_without_deletions_does_not_notify(db, monkeypatch):
    old = _node(db, "old", "127.0.0.1")
    other = _node(db, "other", "127.0.0.3")
    alice = _user(db, "alice", base="ivan", telegram_id="123")
    _assign(db, alice, old)
    _assign(db, alice, other)
    _config(db, old, alice, "legacy")
    monkeypatch.setattr(bulk_user_nodes, "deprovision_config", MagicMock())
    send = MagicMock(return_value="sent")
    monkeypatch.setattr(bulk_user_nodes_notify, "send_bulk_user_notify", send)

    result = apply_bulk_user_node(
        db, user=alice, action="remove", node=old, to_node=None, actor=alice
    )
    status = bulk_user_nodes_notify.maybe_notify_after_user(
        enabled=True,
        user=alice,
        result=result,
        action="remove",
        node_label="old",
        bot_token="token",
        db=db,
    )

    assert result.status == "ok"
    assert result.deleted == 0
    assert status == "skipped_no_create"
    send.assert_not_called()


def test_remove_with_deletions_notifies(db, monkeypatch):
    old = _node(db, "old", "127.0.0.1")
    other = _node(db, "other", "127.0.0.3")
    alice = _user(db, "alice", base="ivan", telegram_id="123")
    _assign(db, alice, old)
    _assign(db, alice, other)
    _config(db, old, alice, "ivan")
    monkeypatch.setattr(bulk_user_nodes, "deprovision_config", MagicMock())
    send = MagicMock(return_value="sent")
    monkeypatch.setattr(bulk_user_nodes_notify, "send_bulk_user_notify", send)

    result = apply_bulk_user_node(
        db, user=alice, action="remove", node=old, to_node=None, actor=alice
    )
    status = bulk_user_nodes_notify.maybe_notify_after_user(
        enabled=True,
        user=alice,
        result=result,
        action="remove",
        node_label="old",
        bot_token="token",
        db=db,
    )

    assert result.deleted == 1
    assert status == "sent"
    send.assert_called_once()


def test_second_bulk_task_is_rejected_with_409(db, monkeypatch):
    node = _node(db, "node", "127.0.0.1")
    monkeypatch.setattr(
        bulk_user_nodes, "background_task_service", _TaskService(active_subjects=("bulk_nodes",))
    )

    with pytest.raises(HTTPException) as exc:
        enqueue_bulk_user_nodes(
            db,
            body=bulk_user_nodes.BulkNodesRequest(action="add", node_id=node.id),
            actor=_user(db, "admin"),
        )

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "bulk_nodes_running"
