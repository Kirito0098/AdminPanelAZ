"""User deletion cleanup must finish or fail loudly — never wedge the row in pending_deletion."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, User, UserActionLog, UserRole, VpnConfig, VpnType
from app.routers import users as users_router
from app.services import user_provisioning as provisioning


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


def test_delete_user_without_plan_deprovisions_configs_on_their_nodes(factory, monkeypatch):
    """core-05-F2: удаление абонента без плана отзывает доступ, а не передаёт конфиги админу."""
    user_id = _seed(factory)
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


def test_delete_user_without_plan_refuses_when_a_node_is_offline(factory, monkeypatch):
    """Офлайн-узел: отказ до любых изменений, ни пользователь, ни конфиг не тронуты."""
    user_id = _seed(factory, node_status=NodeStatus.offline)
    calls: list[str] = []
    monkeypatch.setattr(
        "app.services.config_provisioning.get_adapter_for_node",
        lambda _node: _wireguard_adapter(calls),
    )
    _stub_delete_side_effects(monkeypatch)

    with factory() as db:
        admin = db.query(User).filter(User.role == UserRole.admin).one()
        user = db.get(User, user_id)
        with pytest.raises(HTTPException) as exc:
            users_router._delete_user_core(db, user, admin, MagicMock())

    assert exc.value.status_code == 409
    detail = exc.value.detail
    assert detail["code"] == "user_delete_nodes_offline"
    assert "nl-1" in detail["message"]
    assert calls == []
    with factory() as db:
        assert db.get(User, user_id) is not None
        config = db.query(VpnConfig).one()
        assert config.owner_id == user_id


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


def test_delete_user_deprovisions_configs_on_the_local_node_without_a_status(factory, monkeypatch):
    """Локальный узел — сам хост панели: stale status=unknown не должен блокировать удаление."""
    user_id = _seed(factory, node_status=NodeStatus.unknown)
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


def test_delete_user_handler_reports_transferred_configs(factory, monkeypatch):
    """Ответ DELETE говорит, что конфиги переданы, когда их не удаляли."""
    user_id = _seed(factory)
    _stub_delete_side_effects(monkeypatch)

    with factory() as db:
        admin = db.query(User).filter(User.role == UserRole.admin).one()
        result = users_router.delete_user(
            user_id, MagicMock(), delete_configs=False, db=db, current_user=admin
        )

    assert "передан" in result.message.lower()
