from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.services import telegram_bot_i18n as i18n
from app.services.telegram_bot_handlers import status as status_handler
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


def test_status_reports_node_error_as_message(db, monkeypatch):
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True, telegram_id="42")
    db.add(admin)
    db.commit()
    db.refresh(admin)
    ctx = BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=42,
        telegram_user_id="42",
        user=admin,
        settings=_SNAP,
        mini_app_url="https://panel.test/api/tg-mini",
    )
    sent_messages: list[str] = []

    async def fake_send(_token, _chat_id, text, **_kwargs):
        sent_messages.append(text)
        return True

    async def fake_edit(_ctx, text, **_kwargs):
        sent_messages.append(text)
        return None

    def broken_summary(*_args, **_kwargs):
        raise RuntimeError("node down")

    monkeypatch.setattr(status_handler, "send_message", fake_send)
    monkeypatch.setattr(status_handler, "send_or_edit", fake_edit)
    monkeypatch.setattr(status_handler, "build_dashboard_summary", broken_summary)

    asyncio.run(status_handler.handle_status(ctx))

    assert sent_messages == [i18n.STATUS_UNAVAILABLE]
