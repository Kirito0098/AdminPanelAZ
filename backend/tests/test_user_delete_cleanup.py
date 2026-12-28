"""User deletion cleanup must finish or fail loudly — never wedge the row in pending_deletion."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    BackgroundTask,
    Node,
    NodeStatus,
    NodeSyncGroup,
    User,
    UserActionLog,
    UserRole,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.routers import users as users_router
from app.services import user_provisioning as provisioning
from app.services.access_policy import AccessPolicyService
from app.services.user_blocks import reconcile_user_blocks_for_node


@pytest.fixture()
def factory(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _fk_on(conn, _record):  # noqa: ANN001 — сигнатура события SQLAlchemy
        # Как в проде (database.py): без этого тесты не видят FK-конфликтов удаления.
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine)
    monkeypatch.setattr(provisioning, "SessionLocal", make)
    monkeypatch.setattr("app.services.client_portal.revoke_creator_portal_links", lambda *_a, **_k: None)
    monkeypatch.setattr("app.services.refresh_token.invalidate_user_sessions", lambda *_a, **_k: None)

    class _Sessions:
        def revoke_user_sessions(self, *_args, **_kwargs):
            return None

    monkeypatch.setattr("app.services.active_web_session.active_web_session_service", _Sessions())
    monkeypatch.setattr(provisioning, "is_in_plan_config", lambda *_a, **_k: True)
    try:
        yield make
    finally:
        engine.dispose()


def _seed(
    make,
    *,
    telegram_id: str | None = "777",
    node_status: NodeStatus = NodeStatus.online,
) -> int:
    with make() as db:
        admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
        user = User(
            username="test",
            password_hash="x",
            role=UserRole.user,
            is_active=True,
            telegram_id=telegram_id,
            provision_state="pending_deletion",
        )
        db.add_all([admin, user])
        node = Node(name="nl-1", host="10.0.0.1", node_kind="vpn", status=node_status)
        db.add(node)
        db.commit()
        db.add(
            VpnConfig(
                node_id=node.id,
                client_name="test-wg",
                vpn_type=VpnType.wireguard,
                owner_id=user.id,
            )
        )
        db.commit()
        return user.id


def _capture_updates(monkeypatch) -> list[dict]:
    updates: list[dict] = []

    def _update(_task_id, **kwargs):
        updates.append(kwargs)

    monkeypatch.setattr(provisioning.background_task_service, "update_background_task", _update)
    return updates


def test_cleanup_marks_the_task_failed_and_keeps_the_user_pending(factory, monkeypatch):
    user_id = _seed(factory)
    updates = _capture_updates(monkeypatch)

    def _boom(*_args, **_kwargs):
        raise HTTPException(status_code=500, detail="Please check if client exists")

    monkeypatch.setattr(provisioning, "deprovision_config", _boom)

    result = provisioning.run_user_delete_cleanup("task-1", user_id, "admin")

    assert result["success"] is False
    assert updates and updates[-1]["status"] == "failed"
    with factory() as db:
        user = db.get(User, user_id)
        assert user is not None
        assert user.provision_state == "pending_deletion"
        assert user.is_active is False
        assert user.telegram_id is None


def test_cleanup_deletes_the_user_when_every_config_is_gone(factory, monkeypatch):
    user_id = _seed(factory)
    updates = _capture_updates(monkeypatch)
    monkeypatch.setattr(provisioning, "deprovision_config", lambda *_a, **_k: None)

    result = provisioning.run_user_delete_cleanup("task-2", user_id, "admin")

    assert result["success"] is True
    assert updates and updates[-1]["status"] == "completed"
    with factory() as db:
        assert db.get(User, user_id) is None


def test_cleanup_deletes_user_referenced_by_action_log_as_target(factory, monkeypatch):
    """Аудит с target_user_id не должен блокировать удаление (FK без ON DELETE)."""
    user_id = _seed(factory)
    updates = _capture_updates(monkeypatch)
    monkeypatch.setattr(provisioning, "deprovision_config", lambda *_a, **_k: None)
    with factory() as db:
        admin = db.query(User).filter(User.role == UserRole.admin).one()
        db.add(
            UserActionLog(
                user_id=admin.id,
                username=admin.username,
                action="user_suspend",
                details="target=test",
                target_user_id=user_id,
            )
        )
        db.add(
            UserActionLog(
                user_id=user_id,
                username="test",
                action="telegram_link",
                details="telegram_id=777",
            )
        )
        db.commit()

    result = provisioning.run_user_delete_cleanup("task-3", user_id, "admin")

    assert result["success"] is True
    assert updates and updates[-1]["status"] == "completed"
    with factory() as db:
        assert db.get(User, user_id) is None
        suspend_log = db.query(UserActionLog).filter(UserActionLog.action == "user_suspend").one()
        assert suspend_log.target_user_id is None
        assert suspend_log.user_id is not None
        link_log = db.query(UserActionLog).filter(UserActionLog.action == "telegram_link").one()
        assert link_log.user_id is None
        assert link_log.username == "test"


def test_delete_user_without_plan_logs_history_without_dangling_target(factory, monkeypatch):
    """Fider #48: журнал удаления не должен ссылаться на уже удалённого абонента.

    Раньше запись в журнал шла после ``commit()`` удаления → FK без ON DELETE
    отбивал вставку, и клиент получал 500 при фактически выполненном удалении.
    """
    user_id = _seed(factory)
    monkeypatch.setattr(users_router, "revoke_creator_portal_links", lambda *_a, **_k: None)
    monkeypatch.setattr(users_router, "delete_user_write_archive", lambda *_a, **_k: None)
    monkeypatch.setattr(users_router.admin_notify_service, "send_user_delete", lambda *_a, **_k: None)

    with factory() as db:
        admin = db.query(User).filter(User.role == UserRole.admin).one()
        user = db.get(User, user_id)
        db.add(
            UserActionLog(
                user_id=admin.id,
                username=admin.username,
                action="user_suspend",
                details="target=test",
                target_user_id=user_id,
            )
        )
        db.commit()

        name, pending, removed = users_router._delete_user_core(
            db, user, admin, MagicMock(), delete_configs=False
        )

    assert (name, pending, removed) == ("test", False, 0)
    with factory() as db:
        assert db.get(User, user_id) is None
        delete_log = db.query(UserActionLog).filter(UserActionLog.action == "user_delete").one()
        assert delete_log.target_user_id is None
        assert delete_log.details == "deleted=test"
        suspend_log = db.query(UserActionLog).filter(UserActionLog.action == "user_suspend").one()
        assert suspend_log.target_user_id is None


def _wireguard_adapter(calls: list[str]) -> SimpleNamespace:
    return SimpleNamespace(delete_wireguard_client=lambda name: calls.append(name))


def _stub_delete_side_effects(monkeypatch) -> None:
    monkeypatch.setattr(users_router, "revoke_creator_portal_links", lambda *_a, **_k: None)
    monkeypatch.setattr(users_router, "delete_user_write_archive", lambda *_a, **_k: None)
    monkeypatch.setattr(users_router.admin_notify_service, "send_user_delete", lambda *_a, **_k: None)


@pytest.mark.parametrize(
    ("node_status", "is_local"),
    [(NodeStatus.online, False), (NodeStatus.unknown, True)],
    ids=["online_node", "local_node_without_status"],
)
def test_delete_user_without_plan_deprovisions_configs_on_their_nodes(factory, monkeypatch, node_status, is_local):
    """core-05-F2: удаление абонента без плана отзывает доступ, а не передаёт конфиги админу.

    Локальный узел — сам хост панели: stale status=unknown не должен блокировать удаление.
    """
    user_id = _seed(factory, node_status=node_status)
    if is_local:
        with factory() as db:
            db.query(Node).filter(Node.name == "nl-1").one().is_local = True
            db.commit()
    calls: list[str] = []
    monkeypatch.setattr(
        "app.services.config_provisioning.get_adapter_for_node",
        lambda _node: _wireguard_adapter(calls),
    )
    _stub_delete_side_effects(monkeypatch)

    with factory() as db:
        admin = db.query(User).filter(User.role == UserRole.admin).one()
        user = db.get(User, user_id)
        name, pending, removed = users_router._delete_user_core(db, user, admin, MagicMock())

    assert (name, pending, removed) == ("test", False, 1)
    assert calls == ["test-wg"]
    with factory() as db:
        assert db.get(User, user_id) is None
        assert db.query(VpnConfig).count() == 0


def _policy_blocks(db) -> dict[str, str]:
    return {row.client_name: row.block_reason for row in db.query(WgAccessPolicy).filter_by(is_permanent_blocked=True)}


def _stub_node_calls(monkeypatch) -> list[str]:
    deleted: list[str] = []
    monkeypatch.setattr(
        "app.services.config_provisioning.get_adapter_for_node", lambda _node: _wireguard_adapter(deleted)
    )
    monkeypatch.setattr("app.services.user_blocks.get_adapter_for_node", lambda _node: MagicMock())
    monkeypatch.setattr("app.services.config_provisioning.reapply_wireguard_blocks", lambda *_a, **_k: None)
    monkeypatch.setattr(AccessPolicyService, "reconcile_wg", lambda *_a, **_k: None)
    return deleted


def test_deletion_waits_for_an_offline_node_with_access_closed_and_finishes_itself(factory, monkeypatch):
    user_id = _seed(factory, node_status=NodeStatus.offline)
    _stub_delete_side_effects(monkeypatch)
    deleted = _stub_node_calls(monkeypatch)
    updates = _capture_updates(monkeypatch)
    queued: list[int] = []

    def _enqueue(*, user_id, actor_username):
        queued.append(user_id)

    monkeypatch.setattr(users_router, "enqueue_user_delete_cleanup", _enqueue)
    monkeypatch.setattr(provisioning, "enqueue_user_delete_cleanup", _enqueue)
    with factory() as db:
        admin = db.query(User).filter(User.role == UserRole.admin).one()
        _name, pending, _removed = users_router._delete_user_core(db, db.get(User, user_id), admin, MagicMock())
    assert pending is True
    assert queued == [user_id]

    assert provisioning.run_user_delete_cleanup("task", user_id, "admin")["success"] is False
    assert updates[-1]["status"] == "failed"
    with factory() as db:
        assert db.get(User, user_id).suspended_at is not None
        provisioning.resume_user_deletions(db)
        assert queued == [user_id]
        node = db.query(Node).one()
        node.status = NodeStatus.online
        db.commit()
        reconcile_user_blocks_for_node(db, node)
        assert _policy_blocks(db) == {"test-wg": "user_suspended"}
        provisioning.resume_user_deletions(db)
    assert queued == [user_id, user_id]

    assert provisioning.run_user_delete_cleanup("task", user_id, "admin")["success"] is True
    assert deleted == ["test-wg"]
    with factory() as db:
        assert db.get(User, user_id) is None


def test_failed_deletion_is_not_retried_every_minute(factory, monkeypatch):
    user_id = _seed(factory)
    queued: list[int] = []
    monkeypatch.setattr(
        provisioning, "enqueue_user_delete_cleanup", lambda *, user_id, actor_username: queued.append(user_id)
    )
    with factory() as db:
        task = BackgroundTask(
            id="t1", task_type="user_delete_cleanup", status="failed", subject_key=f"user:{user_id}"
        )
        db.add(task)
        db.commit()
        provisioning.resume_user_deletions(db)
        assert queued == []
        task.created_at -= timedelta(hours=1)
        db.commit()
        provisioning.resume_user_deletions(db)
        assert queued == [user_id]


@pytest.mark.parametrize("path", ["cleanup_off_plan", "transfer_of_suspended"])
def test_configs_left_to_the_admin_stay_blocked(factory, monkeypatch, path):
    user_id = _seed(factory)
    _stub_delete_side_effects(monkeypatch)
    _stub_node_calls(monkeypatch)
    _capture_updates(monkeypatch)
    if path == "cleanup_off_plan":
        monkeypatch.setattr(provisioning, "user_has_plan", lambda _user: True)
        monkeypatch.setattr(provisioning, "is_in_plan_config", lambda *_a, **_k: False)
        assert provisioning.run_user_delete_cleanup("task", user_id, "admin")["success"] is True
    else:
        with factory() as db:
            admin = db.query(User).filter(User.role == UserRole.admin).one()
            user = db.get(User, user_id)
            user.suspended_at = datetime(2026, 1, 1)
            db.commit()
            users_router._delete_user_core(db, user, admin, MagicMock(), delete_configs=False)
    with factory() as db:
        assert db.get(User, user_id) is None
        assert _policy_blocks(db) == {"test-wg": "manual_permanent"}


def test_delete_user_without_plan_transfers_configs_when_asked(factory, monkeypatch):
    """delete_configs=false: прежнее поведение — конфиги переходят удаляющему админу."""
    user_id = _seed(factory)
    calls: list[str] = []
    monkeypatch.setattr(
        "app.services.config_provisioning.get_adapter_for_node",
        lambda _node: _wireguard_adapter(calls),
    )
    _stub_delete_side_effects(monkeypatch)

    with factory() as db:
        admin = db.query(User).filter(User.role == UserRole.admin).one()
        admin_id = admin.id
        user = db.get(User, user_id)
        name, pending, removed = users_router._delete_user_core(
            db, user, admin, MagicMock(), delete_configs=False
        )

    assert (name, pending, removed) == ("test", False, 0)
    assert calls == []
    with factory() as db:
        assert db.get(User, user_id) is None
        assert db.query(VpnConfig).one().owner_id == admin_id


def test_delete_user_refuses_configs_on_ha_replica(factory, monkeypatch):
    """Реплика HA-группы не удаляет клиентов: отказ до изменений (как config_delete)."""
    user_id = _seed(factory)
    with factory() as db:
        primary = Node(name="primary", host="10.0.0.2", node_kind="vpn", status=NodeStatus.online)
        db.add(primary)
        db.commit()
        replica = db.query(Node).filter(Node.name == "nl-1").one()
        db.add(
            NodeSyncGroup(
                name="ha",
                shared_domain="example.org",
                primary_node_id=primary.id,
                replica_node_ids=f"[{replica.id}]",
            )
        )
        db.commit()
    _stub_delete_side_effects(monkeypatch)

    with factory() as db:
        admin = db.query(User).filter(User.role == UserRole.admin).one()
        user = db.get(User, user_id)
        with pytest.raises(HTTPException) as exc:
            users_router._delete_user_core(db, user, admin, MagicMock())

    assert exc.value.status_code == 403
    with factory() as db:
        assert db.get(User, user_id) is not None
        assert db.query(VpnConfig).one().owner_id == user_id
