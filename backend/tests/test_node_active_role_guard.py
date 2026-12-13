"""HA-3: реплику нельзя сделать активным узлом ни из панели, ни из Mini App, ни из бота.

Проверка роли живёт в ``node_manager.set_active_node_id`` — единственном входе для всех
трёх поверхностей, поэтому отказ одинаковый (403 с русским текстом). Fallback
``_resolve_active_node`` и ``_remove_local_node`` не выбирают реплику: иначе после удаления
активного узла панель уходит в состояние «все записи → 403», из которого нет выхода.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus, User, UserRole
from app.services import node_manager
from app.services.app_setting_store import _set_setting
from app.services.node_manager import (
    ACTIVE_NODE_KEY,
    _remove_local_node,
    get_active_node,
    get_active_node_id,
    repair_stale_active_node,
    set_active_node_id,
)
from app.services.telegram_bot_handlers import nodes as bot_nodes
from app.services.telegram_bot_handlers.base import (
    BotContext,
    TelegramBotSettingsSnapshot,
)


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _make_node(
    db: Session, name: str, host: str, *, is_local: bool = False, node_kind: str = "vpn"
) -> Node:
    node = Node(
        name=name,
        host=host,
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=is_local,
        node_kind=node_kind,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


@pytest.fixture()
def no_local_node(monkeypatch):
    """LOCAL_ANTIZAPRET_ENABLED=false: fallback выбирает только удалённые узлы."""
    monkeypatch.setattr(node_manager.settings, "local_antizapret_enabled", False)


@pytest.fixture()
def group_nodes(db, no_local_node):
    # Реплика создана первой — её id меньше, поэтому старый fallback выбирал именно её.
    replica = _make_node(db, "Реплика", "127.0.0.2")
    primary = _make_node(db, "Основной", "127.0.0.3")
    db.add(
        NodeSyncGroup(
            name="ha",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=json.dumps([replica.id]),
            sync_mode="auto",
            sync_status=SyncStatus.synced,
        )
    )
    db.commit()
    assert replica.id < primary.id
    return primary, replica


@pytest.fixture()
def admin(db):
    user = User(
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
        telegram_id="4242",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def bot_ctx(db, admin):
    return BotContext(
        db=db,
        bot_token="token",
        chat_id=10,
        telegram_user_id=admin.telegram_id or "",
        user=admin,
        settings=TelegramBotSettingsSnapshot(
            bot_token="token",
            interactive_enabled=True,
            bot_username="bot",
            webhook_set_at="",
            webhook_secret_set=False,
            token_set=True,
        ),
    )


@pytest.fixture()
def bot_calls(monkeypatch):
    sent: list[str] = []
    health: list[int] = []

    async def fake_send(_bot_token, _chat_id, text, **_kwargs):
        sent.append(text)

    async def fake_edit(_bot_token, _chat_id, _message_id, text, **_kwargs):
        sent.append(text)

    monkeypatch.setattr(bot_nodes, "send_message", fake_send)
    monkeypatch.setattr(bot_nodes, "edit_message_text", fake_edit)
    monkeypatch.setattr(bot_nodes, "check_node_health", lambda *_a, **_k: health.append(1) or {"ok": True})
    monkeypatch.setattr(bot_nodes, "update_node_from_health", lambda *_a, **_k: None)
    return sent, health


def test_set_active_node_id_refuses_ha_replica(db, group_nodes):
    primary, replica = group_nodes
    _set_setting(db, ACTIVE_NODE_KEY, str(primary.id), commit=True)

    with pytest.raises(HTTPException) as exc:
        set_active_node_id(db, replica.id)

    assert exc.value.status_code == 403
    assert "replica" in str(exc.value.detail)
    assert get_active_node_id(db) == primary.id


def test_set_active_node_id_accepts_primary(db, group_nodes):
    primary, _ = group_nodes

    set_active_node_id(db, primary.id)
    db.commit()

    assert get_active_node_id(db) == primary.id


def test_fallback_does_not_select_a_replica(db, group_nodes):
    primary, _ = group_nodes
    _set_setting(db, ACTIVE_NODE_KEY, "", commit=True)

    node = get_active_node(db)

    assert node.id == primary.id
    assert get_active_node_id(db) == primary.id


def test_stale_active_replica_is_replaced_with_primary(db, group_nodes):
    primary, replica = group_nodes
    _set_setting(db, ACTIVE_NODE_KEY, str(replica.id), commit=True)

    repair_stale_active_node(db)

    node = get_active_node(db)

    assert node.id == primary.id
    assert get_active_node_id(db) == primary.id


def test_only_replicas_left_gives_503_instead_of_activating_one(db, group_nodes):
    primary, _replica = group_nodes
    db.delete(primary)
    db.commit()
    _set_setting(db, ACTIVE_NODE_KEY, "", commit=True)

    with pytest.raises(HTTPException) as exc:
        get_active_node(db)

    assert exc.value.status_code == 503
    assert get_active_node_id(db) is None


def test_remove_local_node_falls_back_to_primary_not_replica(db, group_nodes):
    primary, _ = group_nodes
    local = _make_node(db, "Локальный", "127.0.0.1", is_local=True)
    _set_setting(db, ACTIVE_NODE_KEY, str(local.id), commit=True)

    _remove_local_node(db, local)

    assert db.query(Node).filter(Node.id == local.id).first() is None
    assert get_active_node_id(db) == primary.id


def test_node_detail_hides_activate_button_for_proxy_node(db):
    proxy = _make_node(db, "Прокси", "127.0.0.4", node_kind="proxy")

    callbacks = [
        button["callback_data"]
        for row in bot_nodes._detail_keyboard(proxy, active_id=None)["inline_keyboard"]
        for button in row
    ]

    assert f"ndh:{proxy.id}" in callbacks
    assert f"nda:{proxy.id}" not in callbacks


def test_node_detail_keeps_activate_button_for_vpn_node(db):
    vpn = _make_node(db, "VPN", "127.0.0.5")

    callbacks = [
        button["callback_data"]
        for row in bot_nodes._detail_keyboard(vpn, active_id=None)["inline_keyboard"]
        for button in row
    ]

    assert f"nda:{vpn.id}" in callbacks


def test_bot_activation_of_replica_is_refused_with_reason(db, group_nodes, bot_ctx, bot_calls):
    primary, replica = group_nodes
    sent, health = bot_calls
    _set_setting(db, ACTIVE_NODE_KEY, str(primary.id), commit=True)

    asyncio.run(bot_nodes.handle_node_activate(bot_ctx, replica.id))

    assert get_active_node_id(db) == primary.id
    assert health == []
    assert sent and "replica" in sent[0]


def test_bot_activation_of_primary_switches_active_node(db, group_nodes, bot_ctx, bot_calls):
    primary, _ = group_nodes
    sent, health = bot_calls

    asyncio.run(bot_nodes.handle_node_activate(bot_ctx, primary.id))

    assert get_active_node_id(db) == primary.id
    assert sent
