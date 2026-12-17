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
from app.services import telegram_bot_i18n as i18n
from app.services.telegram_bot_handlers import menu, status as status_handler
from app.services.telegram_bot_handlers.base import BotContext, TelegramBotSettingsSnapshot
from app.services.telegram_widgets import hub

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


def _user(db, role: UserRole) -> User:
    user = User(
        username=f"u_{role.value}",
        password_hash="x",
        role=role,
        is_active=True,
        telegram_id="42" if role == UserRole.admin else "43",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _ctx(db, user: User) -> BotContext:
    return BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=42,
        telegram_user_id="42",
        user=user,
        settings=_SNAP,
        mini_app_url="https://panel.test/api/tg-mini",
    )


def _features(monkeypatch, enabled: set[str]):
    monkeypatch.setattr(
        menu,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda name: name in enabled),
    )


@pytest.mark.parametrize("action", ["warper", "awg2"])
def test_disabled_module_action_is_blocked_with_module_message(db, monkeypatch, action):
    _features(monkeypatch, set())
    sent: list[str] = []

    async def fake_send(_token, _chat_id, text, **_kwargs):
        sent.append(text)
        return True

    monkeypatch.setattr(menu, "send_message", fake_send)
    monkeypatch.setattr(menu, "module_disabled_message", lambda key: f"disabled:{key}")
    hub_open = AsyncMock(return_value=True)
    monkeypatch.setattr(menu, "_open_hub_view", hub_open)

    asyncio.run(menu._dispatch_action(_ctx(db, _user(db, UserRole.admin)), action))

    assert sent == [f"disabled:{action}"]
    hub_open.assert_not_awaited()


def test_more_action_prefers_hub_view_and_falls_back_when_unavailable(db, monkeypatch):
    _features(monkeypatch, set())
    open_hub = AsyncMock(return_value=True)
    fallback = AsyncMock()
    monkeypatch.setattr(menu, "_open_hub_view", open_hub)
    monkeypatch.setattr(menu, "handle_more_menu", fallback)
    ctx = _ctx(db, _user(db, UserRole.admin))

    asyncio.run(menu._dispatch_action(ctx, "more"))

    open_hub.assert_awaited_once_with(ctx, "more")
    fallback.assert_not_awaited()

    open_hub = AsyncMock(return_value=False)
    monkeypatch.setattr(menu, "_open_hub_view", open_hub)
    asyncio.run(menu._dispatch_action(ctx, "more"))
    fallback.assert_awaited_once()


def test_fallback_admin_menu_has_status_nodes_portal(db, monkeypatch):
    _features(monkeypatch, {"nodes", "client_portal", "unlock_codes", "routing", "warper", "awg2"})

    keyboard = menu.build_more_inline_menu(_ctx(db, _user(db, UserRole.admin)))
    callbacks = [
        button["callback_data"]
        for row in keyboard["inline_keyboard"]
        for button in row
        if "callback_data" in button
    ]

    assert {"nav:status", "nav:nodes", "nav:portal"} <= set(callbacks)


def test_fallback_hides_portal_when_client_portal_disabled(db, monkeypatch):
    _features(monkeypatch, set())

    user_kb = menu.build_more_inline_menu(_ctx(db, _user(db, UserRole.user)))
    admin_kb = menu.build_more_inline_menu(_ctx(db, _user(db, UserRole.admin)))
    for keyboard in (user_kb, admin_kb):
        callbacks = [
            button["callback_data"]
            for row in keyboard["inline_keyboard"]
            for button in row
            if "callback_data" in button
        ]
        assert "nav:portal" not in callbacks


def test_hub_menu_admin_has_portal_and_bound_help_has_no_link(monkeypatch):
    monkeypatch.setattr(hub, "_feature_on", lambda key: True)
    monkeypatch.setattr(hub, "_view_enabled", lambda view: True)
    admin = SimpleNamespace(role=UserRole.admin, username="admin", access_until=None)
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: admin)

    menu_items = hub._menu_items(SimpleNamespace(), "admin", 0)
    assert any(item[2] == "a:portal" for item in menu_items)

    help_items = hub._help_items(SimpleNamespace(), "admin")
    user_help = hub._help_items(SimpleNamespace(), "user")
    assert all(item[2] != "v:link" for item in help_items)
    assert all(item[2] != "v:link" for item in user_help)


def test_send_hub_refuses_disabled_feature_view(monkeypatch):
    monkeypatch.setattr(hub, "widgets_enabled", lambda: True)
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: SimpleNamespace(role=UserRole.admin, username="a"))
    monkeypatch.setattr(hub, "_feature_on", lambda key: key != "warper")

    requested: list[str] = []

    async def fake_build_state(db, **kwargs):
        requested.append(kwargs.get("view", "menu"))
        return {"v": kwargs.get("view", "menu"), "r": "admin"}

    monkeypatch.setattr(hub, "build_state", fake_build_state)
    monkeypatch.setattr(hub, "send_widget", AsyncMock(return_value={"message_id": 5}))
    monkeypatch.setattr(hub, "_latest_hub", lambda db, tid: None)
    monkeypatch.setattr("app.services.telegram_widgets.common.state_text", lambda state: "{}")

    class _Db:
        def commit(self):
            pass

        def add(self, obj):
            pass

        def get(self, model, pk):
            return None

        def rollback(self):
            pass

    asyncio.run(hub.send_hub(_Db(), bot_token="t", chat_id=1, telegram_id="42", view="warper"))

    assert requested == ["menu"]


def test_hub_home_returns_to_menu_without_dispatching_start(monkeypatch):
    class _Db:
        def in_transaction(self):
            return False

        def commit(self):
            pass

    user = SimpleNamespace(role=UserRole.admin, username="a", chat_mode_since=None)
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: user)
    monkeypatch.setattr(hub, "answer_widget_query", AsyncMock(return_value=True))
    dispatch = AsyncMock()
    monkeypatch.setattr("app.services.telegram_bot_handlers.menu._dispatch_action", dispatch)
    set_view = AsyncMock()
    monkeypatch.setattr(hub, "_set_view", set_view)
    row = SimpleNamespace(id=7, kind=hub.KIND_HUB, telegram_id="42", chat_id="42", message_id=100,
                          last_state='{"v":"help","r":"admin"}')
    query = {"id": "q1", "data": "a:home", "from": {"id": 42}, "chat": {"id": 42, "type": "private"}}

    asyncio.run(hub.handle_query(_Db(), row, query, bot_token="t"))

    dispatch.assert_not_awaited()
    set_view.assert_awaited_once()
    assert set_view.await_args.kwargs["view"] == "menu"


def test_user_status_shows_own_summary(db, monkeypatch):
    user = _user(db, UserRole.user)
    sent: list[str] = []

    async def fake_edit(_ctx, text, **_kwargs):
        sent.append(text)

    monkeypatch.setattr(status_handler, "send_or_edit", fake_edit)
    monkeypatch.setattr("app.services.telegram_bot_data.list_user_configs", lambda _db, _user: [])

    asyncio.run(status_handler.handle_status(_ctx(db, user)))

    assert len(sent) == 1
    assert i18n.ADMIN_ONLY not in sent
    assert i18n.STATUS_USER_TITLE in sent[0]
    assert i18n.STATUS_USER_UNTIL_FOREVER in sent[0]
