"""Telegram bot respects panel feature toggles of module sections (SEC-telegram-F3)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.services.feature_guards import module_disabled_message
from app.services.telegram_bot_handlers import cidr_status, menu, nodes, settings
from app.services.telegram_bot_handlers import settings_backups, settings_maintenance, settings_security
from app.services.telegram_bot_handlers.base import BotContext, TelegramBotSettingsSnapshot

_SNAP = TelegramBotSettingsSnapshot(
    bot_token="bot-token",
    interactive_enabled=True,
    bot_username="bot",
    webhook_set_at="",
    webhook_secret_set=True,
    token_set=True,
)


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


def _features(enabled: set[str]):
    return SimpleNamespace(is_enabled=lambda key: key in enabled)


def _admin(db) -> User:
    admin = User(
        id=1,
        username="root",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="42",
    )
    db.add(admin)
    db.commit()
    return admin


def _ctx(db) -> BotContext:
    return BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=42,
        telegram_user_id="42",
        user=_admin(db),
        settings=_SNAP,
    )


def _callbacks(keyboard: dict) -> list[str]:
    return [
        button["callback_data"]
        for row in keyboard["inline_keyboard"]
        for button in row
        if "callback_data" in button
    ]


def _fake_bot(monkeypatch, module) -> list[str]:
    sent: list[str] = []

    async def fake_send(_token, _chat_id, text, **_kwargs):
        sent.append(str(text))
        return True

    monkeypatch.setattr(module, "send_message", fake_send)
    return sent


def test_settings_root_hides_disabled_module_tabs(monkeypatch):
    monkeypatch.setattr(settings, "get_feature_service", lambda: _features({"backups"}))
    callbacks = _callbacks(settings._settings_root_keyboard())

    assert "st:bk" in callbacks
    assert "st:sec" not in callbacks
    assert "st:mnt" not in callbacks


def test_settings_root_shows_all_tabs_when_modules_enabled(monkeypatch):
    monkeypatch.setattr(
        settings, "get_feature_service", lambda: _features({"backups", "security", "maintenance"})
    )
    callbacks = _callbacks(settings._settings_root_keyboard())

    assert {"st:bk", "st:sec", "st:mnt"} <= set(callbacks)


def test_backups_section_is_blocked_when_disabled(db, monkeypatch):
    monkeypatch.setattr(settings, "get_feature_service", lambda: _features(set()))
    sent = _fake_bot(monkeypatch, settings)
    edit = AsyncMock()
    monkeypatch.setattr(settings_backups, "_send_or_edit", edit)
    monkeypatch.setattr(settings_backups, "_list_backups", lambda: [])

    asyncio.run(settings_backups.handle_backups_callback(_ctx(db), "st:bk", message_id=None))

    edit.assert_not_called()
    assert sent == [module_disabled_message("backups")]


def test_security_section_is_blocked_when_disabled(db, monkeypatch):
    monkeypatch.setattr(settings, "get_feature_service", lambda: _features(set()))
    sent = _fake_bot(monkeypatch, settings)
    edit = AsyncMock()
    monkeypatch.setattr(settings_security, "_send_or_edit", edit)
    monkeypatch.setattr(settings_security, "_get_security", lambda _ctx: {})

    asyncio.run(settings_security.handle_security_callback(_ctx(db), "st:sec", message_id=None))

    edit.assert_not_called()
    assert sent == [module_disabled_message("security")]


def test_maintenance_section_is_blocked_when_disabled(db, monkeypatch):
    monkeypatch.setattr(settings, "get_feature_service", lambda: _features(set()))
    sent = _fake_bot(monkeypatch, settings)
    edit = AsyncMock()
    monkeypatch.setattr(settings_maintenance, "_send_or_edit", edit)
    monkeypatch.setattr(settings_maintenance, "_antizapret_path", lambda _ctx: "/tmp/antizapret")

    asyncio.run(settings_maintenance.handle_maintenance_callback(_ctx(db), "st:mnt", message_id=None))

    edit.assert_not_called()
    assert sent == [module_disabled_message("maintenance")]


def test_nodes_bot_handlers_are_blocked_when_disabled(db, monkeypatch):
    monkeypatch.setattr(nodes, "get_feature_service", lambda: _features(set()))
    sent = _fake_bot(monkeypatch, nodes)
    list_nodes = AsyncMock(return_value=[])
    monkeypatch.setattr(nodes, "_list_nodes", list_nodes)
    monkeypatch.setattr(nodes, "_get_node", lambda _db, _node_id: None)

    ctx = _ctx(db)
    asyncio.run(nodes.handle_nodes_root(ctx))
    asyncio.run(nodes.handle_node_detail(ctx, 1))
    asyncio.run(nodes.handle_node_health(ctx, 1))
    asyncio.run(nodes.handle_node_activate(ctx, 1))

    list_nodes.assert_not_called()
    assert sent == [module_disabled_message("nodes")] * 4


def test_cidr_status_is_blocked_when_routing_disabled(db, monkeypatch):
    monkeypatch.setattr(cidr_status, "get_feature_service", lambda: _features(set()))
    api_send = AsyncMock()
    monkeypatch.setattr("app.services.telegram_api.send_message", api_send)
    edit = AsyncMock()
    monkeypatch.setattr(cidr_status, "send_or_edit", edit)
    monkeypatch.setattr(cidr_status, "build_cidr_status_payload", lambda _db: {})

    asyncio.run(cidr_status.handle_cidr_status(_ctx(db)))

    edit.assert_not_called()
    api_send.assert_awaited_once()
    assert api_send.await_args.args[2] == module_disabled_message("routing")


def test_menu_hides_nodes_and_blocks_dispatch_when_nodes_disabled(db, monkeypatch):
    monkeypatch.setattr(
        menu,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: key != "nodes"),
    )
    sent = _fake_bot(monkeypatch, menu)
    handler = AsyncMock()
    monkeypatch.setattr(
        "app.services.telegram_bot_handlers.nodes.handle_nodes_root", handler
    )
    ctx = _ctx(db)

    assert menu._action_visible(ctx, "nodes") is False
    assert menu._action_visible(ctx, "hub_nodes") is False

    asyncio.run(menu._dispatch_action(ctx, "nodes"))

    handler.assert_not_awaited()
    assert sent == [module_disabled_message("nodes")]
