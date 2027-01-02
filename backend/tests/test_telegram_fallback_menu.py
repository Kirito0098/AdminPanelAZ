"""Меню бота при недоступных виджетах: Портал/чат/чек и inline-запасной ход."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.services import telegram_bot_i18n as i18n
from app.services import telegram_widgets
from app.services.telegram_bot_handlers import menu, start
from app.services.telegram_bot_handlers.base import BotContext, TelegramBotSettingsSnapshot
from app.services.user_access_requests import (
    SETTING_ACCEPT_REQUESTS,
    _set_setting,
)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine)
    session = make()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _features(monkeypatch, *, enabled: set[str]) -> None:
    monkeypatch.setattr(
        menu, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda name: name in enabled)
    )


def _context(db, *, mini_app_url: str = "") -> BotContext:
    user = User(
        username="subscriber",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        telegram_id="4242",
    )
    db.add(user)
    db.commit()
    return BotContext(
        db=db,
        bot_token="token",
        chat_id=1,
        telegram_user_id=user.telegram_id,
        user=user,
        settings=TelegramBotSettingsSnapshot(
            bot_token="token",
            interactive_enabled=True,
            bot_username="bot",
            webhook_set_at="",
            webhook_secret_set=True,
            token_set=True,
        ),
        mini_app_url=mini_app_url,
    )


def _callbacks(keyboard: dict) -> list[str]:
    return [
        button["callback_data"]
        for row in keyboard["inline_keyboard"]
        for button in row
        if "callback_data" in button
    ]


def test_subscriber_more_menu_lists_moved_actions(db, monkeypatch):
    _features(monkeypatch, enabled={"qr_downloads", "unlock_codes", "user_messaging", "client_portal"})
    _set_setting(db, SETTING_ACCEPT_REQUESTS, "true")

    keyboard = menu.build_more_inline_menu(_context(db))

    assert set(_callbacks(keyboard)) == {
        "nav:connect", "nav:devices", "nav:renew", "nav:traffic", "nav:portal", "nav:support_history", "nav:help",
    }


def test_subscriber_more_menu_hides_actions_behind_toggles(db, monkeypatch):
    _features(monkeypatch, enabled=set())
    _set_setting(db, SETTING_ACCEPT_REQUESTS, "false")

    keyboard = menu.build_more_inline_menu(_context(db))

    assert set(_callbacks(keyboard)) == {"nav:devices", "nav:renew", "nav:traffic", "nav:help"}


def test_start_fallback_menu_adds_mini_app_button(db, monkeypatch):
    _features(monkeypatch, enabled={"qr_downloads", "unlock_codes", "user_messaging", "client_portal"})
    sent: list[dict] = []

    async def fake_send(_token, _chat_id, text, **kwargs):
        sent.append({"text": text, "markup": kwargs.get("reply_markup")})

    async def no_hub(*_args, **_kwargs) -> bool:
        return False

    monkeypatch.setattr(start, "send_message", fake_send)
    monkeypatch.setattr(telegram_widgets, "send_hub", no_hub)

    asyncio.run(start.handle_start(_context(db, mini_app_url="https://panel.test/api/tg-mini")))

    fallback = sent[-1]["markup"]
    assert fallback["inline_keyboard"][-1] == [
        {"text": i18n.BTN_OPEN_MINI_APP, "web_app": {"url": "https://panel.test/api/tg-mini"}}
    ]
    assert "nav:portal" in _callbacks(fallback)


def test_subscriber_history_is_private_and_keeps_long_messages(db, monkeypatch):
    from html import unescape
    from unittest.mock import AsyncMock

    from app.models import UserMessage
    from app.services.telegram_bot_handlers import subscriber

    ctx = _context(db)
    ctx.chat_id = int(ctx.telegram_user_id)
    other = User(username="second", password_hash="x", role=UserRole.user, telegram_id="12")
    db.add(other)
    db.flush()
    db.add(UserMessage(user_id=other.id, direction="out", text="other-account"))
    db.add(UserMessage(user_id=ctx.user.id, direction="out", text="<🧭>" * 1365))
    db.commit()
    send = AsyncMock()
    monkeypatch.setattr(subscriber, "send_or_edit", send)
    monkeypatch.setattr(subscriber, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _: True))

    action = "support_history"
    chunks = []
    for _ in range(3):
        asyncio.run(subscriber.handle_subscriber_action(ctx, action))
        text = send.await_args.args[1]
        assert "other-account" not in text and "<🧭>" not in text
        decoded = unescape(text)
        assert len(decoded.encode("utf-16-le")) // 2 <= 4096
        chunks.append(decoded)
        next_pages = [v for v in _callbacks(send.await_args.kwargs["markup"]) if v.count(":") == 3]
        if not next_pages:
            break
        action = next_pages[0].removeprefix("nav:")
    assert sum(text.count("🧭") for text in chunks) == 1365
    send.reset_mock()
    ctx.chat_id = 12
    asyncio.run(subscriber.handle_subscriber_action(ctx, "support_history"))
    send.assert_not_awaited()


def test_subscriber_connection_uses_the_selected_os_and_rechecks_config_access(db, monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from app.services.telegram_bot_handlers import subscriber

    ctx = _context(db)
    ctx.chat_id = int(ctx.telegram_user_id)
    monkeypatch.setattr(subscriber, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _: True))
    send = AsyncMock()
    monkeypatch.setattr(subscriber.configs, "send_message", send)
    files = MagicMock()
    monkeypatch.setattr(subscriber.configs, "_fetch_profile_files", files)
    asyncio.run(subscriber.handle_subscriber_action(ctx, "connect:ios:81:0"))
    files.assert_not_called()
    send.assert_awaited_once()
    deliver = AsyncMock()
    monkeypatch.setattr(subscriber.configs, "handle_config_file_send", deliver)
    asyncio.run(subscriber.handle_subscriber_action(ctx, "connect:ios:81:2"))
    deliver.assert_awaited_once_with(ctx, 81, 2, message_id=None, install_platform="ios")
    monkeypatch.setattr(subscriber, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _: False))
    monkeypatch.setattr(subscriber, "send_or_edit", AsyncMock())
    asyncio.run(subscriber.handle_subscriber_action(ctx, "connect:ios:81:2"))
    assert deliver.await_count == 1


def test_access_hides_private_suspension_reason_and_reports_actual_quota(db, monkeypatch):
    from datetime import datetime
    from unittest.mock import AsyncMock

    from app.services.telegram_bot_handlers import subscriber

    ctx = _context(db)
    ctx.chat_id = int(ctx.telegram_user_id)
    ctx.user.suspended_at = datetime(2026, 1, 1)
    ctx.user.suspend_reason = "<staff-only>"
    ctx.user.config_quota = 37
    ctx.user.traffic_limit_bytes = 900
    ctx.user.traffic_counter_reset_at = datetime(2026, 1, 1)
    ctx.user.traffic_used_bytes = 302
    db.commit()
    send = AsyncMock()
    monkeypatch.setattr(subscriber, "send_or_edit", send)
    asyncio.run(subscriber.handle_subscriber_action(ctx, "access"))
    text = send.await_args.args[1]
    assert "staff-only" not in text and all(value in text for value in ("37", "900", "302", "598"))
    ctx.user.suspend_reason_visible = True
    db.commit()
    asyncio.run(subscriber.handle_subscriber_action(ctx, "access"))
    assert "&lt;staff-only&gt;" in send.await_args.args[1]


def test_redeem_result_shows_actual_per_protocol_deadlines_and_retries(db, monkeypatch):
    from unittest.mock import AsyncMock

    from app.services.telegram_bot_handlers import user_renew

    ctx = _context(db)
    send = AsyncMock()
    monkeypatch.setattr(user_renew, "send_message", send)
    monkeypatch.setattr(user_renew.unlock_redeem_rate_limit_service, "consume", lambda _: None)
    result = {
        "grant_days": 30,
        "access_until_by_protocol": {"openvpn": "2032-05-04T13:03:00", "wireguard": "2032-07-12T12:09:00"},
        "warnings": ["private details"],
    }
    monkeypatch.setattr(user_renew, "redeem_unlock_code_for_user", lambda *_a, **_kw: result)
    tid = ctx.telegram_user_id
    asyncio.run(user_renew.start_redeem_prompt("token", tid))
    asyncio.run(user_renew.try_handle_code_message(db, "token", telegram_id=tid, text="example"))
    body = send.await_args.args[2]
    assert "04.05.2032" in body and "12.07.2032" in body
    assert "private details" not in body

    def reject(*_args, **_kwargs):
        raise ValueError("invalid")

    monkeypatch.setattr(user_renew, "redeem_unlock_code_for_user", reject)
    asyncio.run(user_renew.start_redeem_prompt("token", tid))
    asyncio.run(user_renew.try_handle_code_message(db, "token", telegram_id=tid, text="bad"))
    assert "nav:redeem_unlock" in _callbacks(send.await_args.kwargs["reply_markup"])
