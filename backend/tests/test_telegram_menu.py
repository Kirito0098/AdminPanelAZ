from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.services import user_access_requests as uar
from app.services.app_setting_store import _set_setting
from app.services.telegram_bot_handlers import menu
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


def _user(user_id: int, username: str, telegram_id: str) -> User:
    return User(
        id=user_id,
        username=username,
        password_hash="x",
        role=UserRole.user,
        telegram_id=telegram_id,
    )


def _ctx(db, user: User | None, *, telegram_user_id: str) -> BotContext:
    return BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=int(telegram_user_id),
        telegram_user_id=telegram_user_id,
        user=user,
        settings=_SNAP,
    )


def _callbacks(keyboard: dict) -> list[str]:
    return [
        button["callback_data"]
        for row in keyboard["inline_keyboard"]
        for button in row
        if "callback_data" in button
    ]


def test_fallback_menu_shows_pay_for_linked_user_without_accept_new_requests(db):
    _set_setting(db, uar.SETTING_ACCEPT_REQUESTS, "false")
    db.commit()
    user = _user(2, "ivan", telegram_id="796")

    keyboard = menu.build_more_inline_menu(_ctx(db, user, telegram_user_id="796"))
    assert "nav:pay_request" in _callbacks(keyboard)

    guest_keyboard = menu.build_more_inline_menu(_ctx(db, None, telegram_user_id="797"))
    assert "nav:pay_request" not in _callbacks(guest_keyboard)
