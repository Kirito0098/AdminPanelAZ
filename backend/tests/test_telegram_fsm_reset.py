from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.services import shared_state
from app.services import telegram_bot_i18n as i18n
from app.services.telegram_bot_handlers import (
    menu,
    settings,
    settings_fsm,
    start,
    unlock_codes_fsm,
    user_renew,
)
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


@pytest.fixture()
def sent(monkeypatch):
    calls: list[tuple[str, dict]] = []

    async def fake_send(_token, _chat_id, text, **kwargs):
        calls.append((text, kwargs))
        return True

    async def fake_edit(_ctx, text, **kwargs):
        calls.append((text, kwargs))
        return True

    for module in (settings, start, menu):
        monkeypatch.setattr(module, "send_message", fake_send)
    monkeypatch.setattr(settings, "_send_or_edit", fake_edit)
    monkeypatch.setattr(menu, "send_or_edit", fake_edit)
    return calls


def _admin(db) -> User:
    admin = User(
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="42",
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


def _ctx(db, user: User | None) -> BotContext:
    return BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=42,
        telegram_user_id="42",
        user=user,
        settings=_SNAP,
        mini_app_url="https://panel.test/api/tg-mini",
    )


def _seed_all_flows():
    settings_fsm.set_pending("42", "token")
    settings_fsm.set_pending_value("42", "123:secret")
    unlock_codes_fsm.set_pending("42", step="protocols", grant_days=30)
    shared_state.put_state(user_renew.NAMESPACE, "42", {"awaiting": True}, ttl=user_renew.PENDING_TTL)


def test_settings_root_clears_every_pending_flow(db, sent):
    _seed_all_flows()

    asyncio.run(settings.handle_settings_root(_ctx(db, _admin(db))))

    assert settings_fsm.get_pending("42") is None
    assert unlock_codes_fsm.get_pending("42") is None
    assert shared_state.get_state(user_renew.NAMESPACE, "42") is None


def test_switching_to_telegram_settings_clears_old_token_input(db, sent):
    _seed_all_flows()

    asyncio.run(settings.handle_settings_callback(_ctx(db, _admin(db)), "st:tg", message_id=None))

    assert settings_fsm.get_pending("42") is None
    assert unlock_codes_fsm.get_pending("42") is None
    assert shared_state.get_state(user_renew.NAMESPACE, "42") is None


def test_token_confirm_step_keeps_pending_value(db, sent):
    _seed_all_flows()

    asyncio.run(
        settings.handle_settings_callback(_ctx(db, _admin(db)), "st:tg:cfrm:token", message_id=None)
    )

    pending = settings_fsm.get_pending("42")
    assert pending is not None
    assert pending.field == "token"
    assert pending.value == "123:secret"
    assert any(i18n.SETTINGS_TG_CONFIRM_TOKEN in text for text, _ in sent)


def test_menu_navigation_clears_other_flows(db, sent, monkeypatch):
    _seed_all_flows()
    dispatched = AsyncMock()
    monkeypatch.setattr(menu, "_dispatch_action", dispatched)

    handled = asyncio.run(menu.handle_menu_text(_ctx(db, _admin(db)), i18n.BTN_MENU_CONFIGS))

    assert handled is True
    dispatched.assert_awaited_once()
    assert settings_fsm.get_pending("42") is None
    assert unlock_codes_fsm.get_pending("42") is None
    assert shared_state.get_state(user_renew.NAMESPACE, "42") is None


def test_start_clears_unlock_and_redeem_flows(db, sent, monkeypatch):
    _seed_all_flows()
    monkeypatch.setattr("app.services.telegram_widgets.send_hub", AsyncMock(return_value=True))

    asyncio.run(start.handle_start(_ctx(db, _admin(db))))

    assert settings_fsm.get_pending("42") is None
    assert unlock_codes_fsm.get_pending("42") is None
    assert shared_state.get_state(user_renew.NAMESPACE, "42") is None


def test_admin_cannot_start_redeem_flow(db, sent, monkeypatch):
    prompt = AsyncMock()
    monkeypatch.setattr(user_renew, "start_redeem_prompt", prompt)

    asyncio.run(menu._dispatch_action(_ctx(db, _admin(db)), "redeem_unlock"))

    prompt.assert_not_awaited()
    assert shared_state.get_state(user_renew.NAMESPACE, "42") is None
    assert sent and "абонент" in sent[-1][0].lower()
