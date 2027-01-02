"""Дефолтное меню команд Telegram видят и гости — в нём только публичные команды."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.services import telegram_bot_commands as commands_module
from app.services import telegram_bot_i18n as i18n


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


def test_default_scope_gets_only_public_commands(db, monkeypatch):
    recorded: list[tuple[object, list[dict[str, str]]]] = []

    def fake_set(_token, commands, scope=None):
        recorded.append((scope, commands))
        return True, None

    monkeypatch.setattr(commands_module, "set_my_commands_sync", fake_set)

    result = commands_module.sync_bot_commands(db, "token")

    assert result["default"] is True
    scope, commands = recorded[0]
    assert scope is None
    assert [item["command"] for item in commands] == ["start", "link", "help"]


@pytest.mark.parametrize(
    ("role", "entries", "required", "forbidden"),
    [
        (None, i18n.BOT_COMMANDS_PUBLIC, {"start", "link", "help"}, {"config", "myconfigs", "traffic", "status"}),
        ("user", i18n.BOT_COMMANDS_USER, {"status", "myconfigs", "traffic", "admin", "portal"}, {"configs"}),
        ("admin", i18n.BOT_COMMANDS_ADMIN, {"status", "requests", "inbox", "configs", "unlock"}, {"myconfigs", "admin"}),
    ],
)
def test_role_commands_and_text_help_agree(monkeypatch, role, entries, required, forbidden):
    import re
    from types import SimpleNamespace

    from app.models import UserRole
    from app.services.telegram_bot_handlers.help import _help_text

    features = _Features(set(commands_module.FEATURE_BY_COMMAND.values()))
    monkeypatch.setattr(commands_module, "get_feature_service", lambda: features)
    user = SimpleNamespace(role=UserRole(role)) if role else None
    menu = [item["command"] for item in commands_module.build_commands(entries)]
    help_commands = re.findall(r"^/([a-z0-9_]+)", _help_text(SimpleNamespace(user=user)), re.MULTILINE)
    assert menu == help_commands
    assert required <= set(menu)
    assert forbidden.isdisjoint(menu)
    if role != "admin":
        assert {"requests", "inbox", "configs", "settings", "unlock", "nodes", "warper", "cidr", "awg2"}.isdisjoint(menu)


def test_sync_bot_commands_closes_read_transaction_before_network_calls(db, monkeypatch):
    from app.models import User, UserRole

    for name, role, active, tid in (
        ("cmd_admin", UserRole.admin, True, "424242"),
        ("inactive", UserRole.admin, False, "777"),
        ("pending", UserRole.admin, True, "888"),
        ("group", UserRole.admin, True, "-10000000"),
        ("subscriber", UserRole.user, True, "999"),
    ):
        user = User(username=name, password_hash="x", role=role, is_active=active, telegram_id=tid)
        if name == "pending":
            user.provision_state = "pending_deletion"
        db.add(user)
    db.commit()
    tx_states: list[bool] = []

    def fake_set(_token, commands, scope=None):
        tx_states.append(db.in_transaction())
        return True, None

    monkeypatch.setattr(commands_module, "set_my_commands_sync", fake_set)

    result = commands_module.sync_bot_commands(db, "token")

    assert result["default"] is True
    assert result["admins"] == {"cmd_admin": True}
    assert tx_states == [False, False], "setMyCommands must not run inside an open SQLite transaction"


class _Features:
    def __init__(self, enabled: set[str]) -> None:
        self.enabled = enabled

    def is_enabled(self, key: str) -> bool:
        return key in self.enabled


def test_nodes_and_module_commands_are_filtered_by_feature(monkeypatch):
    monkeypatch.setattr(
        commands_module,
        "get_feature_service",
        lambda: _Features({"unlock_codes", "routing", "warper", "awg2"}),
    )
    commands = {item["command"] for item in commands_module.build_commands(i18n.BOT_COMMANDS_ADMIN)}

    assert {"nodes", "requests", "inbox", "portal"}.isdisjoint(commands)
    assert "admin" not in {item["command"] for item in commands_module.build_commands(i18n.BOT_COMMANDS_USER)}
    assert {"cidr", "warper", "awg2", "unlock"} <= commands


def test_regular_user_link_publishes_personal_chat_commands(monkeypatch):
    from types import SimpleNamespace

    from app.models import UserRole
    from app.services.telegram_bot_handlers import link as link_handler

    user = SimpleNamespace(id=5, username="ivan", role=UserRole.user)
    ctx = SimpleNamespace(db=object(), bot_token="token", chat_id=1, telegram_user_id="777", user=user)
    sent: list[str] = []

    async def fake_send(_token, _chat_id, text, **_kwargs):
        sent.append(text)

    user_sync = __import__("unittest.mock").mock.AsyncMock(return_value=True)
    admin_sync = __import__("unittest.mock").mock.AsyncMock(return_value=True)
    start = __import__("unittest.mock").mock.AsyncMock()
    monkeypatch.setattr(link_handler, "send_message", fake_send)
    monkeypatch.setattr(link_handler, "sync_user_chat_commands", user_sync)
    monkeypatch.setattr(link_handler, "sync_admin_chat_commands", admin_sync)
    monkeypatch.setattr(link_handler, "redeem_link_code", lambda *_a, **_k: (True, "ok", user))
    monkeypatch.setattr(link_handler.auth_rate_limit_service, "check", lambda *_a, **_k: None)
    monkeypatch.setattr(link_handler.auth_rate_limit_service, "record_success", lambda *_a, **_k: None)
    monkeypatch.setattr(link_handler, "log_action", lambda *_a, **_k: None)
    monkeypatch.setattr("app.services.telegram_bot_handlers.start.handle_start", start)

    asyncio.run(link_handler.handle_link(ctx, "CODE"))

    user_sync.assert_awaited_once_with("token", "777")
    admin_sync.assert_not_awaited()


def test_unlink_clears_chat_commands_for_old_telegram(db, monkeypatch):
    from app.services import telegram_link
    from app.services.app_setting_store import _set_setting

    _set_setting(db, "telegram_bot_token", "token")
    db.commit()
    cleared: list[tuple[str, str]] = []
    monkeypatch.setattr("app.services.telegram.send_tg_message", lambda *_a, **_k: True)
    monkeypatch.setattr(
        "app.services.telegram_bot_commands.clear_chat_commands_sync",
        lambda token, tid: cleared.append((token, tid)) or True,
    )

    telegram_link.notify_telegram_unlinked(
        db, old_telegram_id="777", new_telegram_id=None, username="ivan"
    )

    assert cleared == [("token", "777")]


def test_role_change_resyncs_personal_commands(db, monkeypatch):
    from app.models import User, UserRole
    from app.services.app_setting_store import _set_setting

    _set_setting(db, "telegram_bot_token", "token")
    user = User(username="u", password_hash="x", role=UserRole.admin, is_active=True, telegram_id="888")
    db.add(user)
    db.commit()
    called: list[tuple[str, str]] = []
    monkeypatch.setattr(
        commands_module,
        "sync_user_chat_commands_sync",
        lambda token, tid: called.append(("user", tid)) or True,
    )
    monkeypatch.setattr(
        commands_module,
        "sync_admin_chat_commands_sync",
        lambda token, tid: called.append(("admin", tid)) or True,
    )
    monkeypatch.setattr(
        commands_module,
        "clear_chat_commands_sync",
        lambda token, tid: called.append(("clear", tid)) or True,
    )

    user.role = UserRole.user
    db.commit()
    commands_module.resync_user_chat_commands_sync(db, user)
    user.is_active = False
    db.commit()
    commands_module.resync_user_chat_commands_sync(db, user)

    assert called == [("user", "888"), ("clear", "888")]


def test_start_refreshes_only_active_private_chat_on_menu_change(db, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.models import User, UserRole
    from app.services import shared_state
    from app.services.telegram_bot_handlers import start

    user = User(username="subscriber", password_hash="x", role=UserRole.user, is_active=True, telegram_id="8899")
    db.add(user)
    db.commit()
    ctx = SimpleNamespace(db=db, user=user, chat_id=8899, telegram_user_id="8899", bot_token="123456:example")
    features = _Features(set())
    calls = []

    async def record(_token, commands, *, scope):
        assert not db.in_transaction()
        assert scope == {"type": "chat", "chat_id": 8899}
        calls.append({entry["command"] for entry in commands})
        return True, ""

    monkeypatch.setattr(commands_module, "get_feature_service", lambda: features)
    monkeypatch.setattr(commands_module, "set_my_commands", record)
    monkeypatch.setattr(start, "_show_start", AsyncMock())
    shared_state.delete_state("tg_start_commands", "123456:8899")
    try:
        asyncio.run(start.handle_start(ctx))
        assert not calls
        asyncio.run(start.handle_start(ctx, refresh_commands=True))
        asyncio.run(start.handle_start(ctx, refresh_commands=True))
        assert len(calls) == 1 and "admin" not in calls[0]
        features.enabled.add("user_messaging")
        asyncio.run(start.handle_start(ctx, refresh_commands=True))
        assert len(calls) == 2 and "admin" in calls[1]
        user.role = UserRole.admin
        db.commit()
        ctx.chat_id = 777
        asyncio.run(start.handle_start(ctx, refresh_commands=True))
        assert len(calls) == 2
        ctx.chat_id = 8899
        asyncio.run(start.handle_start(ctx, refresh_commands=True))
        assert len(calls) == 3 and "inbox" in calls[2]
        user.is_active = False
        db.commit()
        features.enabled.clear()
        asyncio.run(start.handle_start(ctx, refresh_commands=True))
        assert len(calls) == 3
    finally:
        shared_state.delete_state("tg_start_commands", "123456:8899")
