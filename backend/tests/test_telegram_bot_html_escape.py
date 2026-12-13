"""Bot HTML messages escape user-controlled substitutions (telegram-01-F1).

``send_message`` defaults to ``parse_mode="HTML"``; a username with ``<`` or ``&``
inside a template made Telegram reject the whole message, so the admin never saw the
delivery confirmation and request cards stopped updating.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserAccessRequest, UserRole
from app.services.telegram_bot_handlers import access_requests, chat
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


def _ctx(db, user) -> BotContext:
    return BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=1,
        telegram_user_id="1",
        user=user,
        settings=_SNAP,
    )


def test_admin_chat_reply_confirmation_escapes_the_username(db, monkeypatch):
    admin = User(id=1, username="root", password_hash="x", role=UserRole.admin, telegram_id="1")
    target = User(id=2, username="a<b", password_hash="x", role=UserRole.user, telegram_id="2")
    sent: list[str] = []

    async def fake_send(_token, _chat_id, text, **_kwargs):
        sent.append(text)

    monkeypatch.setattr(chat, "send_message", fake_send)
    monkeypatch.setattr(chat, "chat_available", lambda: True)
    monkeypatch.setattr(chat.chat_service, "find_card", lambda *_a, **_k: SimpleNamespace(user_id=2))
    monkeypatch.setattr(chat.chat_service, "send_admin_reply", lambda *_a, **_k: (None, True, None))
    db.get = MagicMock(return_value=target)

    handled = asyncio.run(
        chat.handle_admin_card_reply(
            _ctx(db, admin),
            {"reply_to_message": {"message_id": 5}, "text": "ответ"},
        )
    )

    assert handled is True
    assert len(sent) == 1
    assert "a&lt;b" in sent[0]
    assert "a<b" not in sent[0]


def test_approval_card_escapes_the_admin_username(db, monkeypatch):
    admin = User(id=1, username="a<b", password_hash="x", role=UserRole.admin, telegram_id="1")
    request = UserAccessRequest(
        request_type="add_config",
        telegram_id="2",
        requested_count=1,
        status="pending",
    )
    db.add_all([admin, request])
    db.commit()

    captured: dict[str, str] = {}

    async def fake_sync(_db, _request, *, text):
        captured["text"] = text

    async def fake_cards(_request_id):
        return None

    monkeypatch.setattr(access_requests, "approve_request", lambda *_a, **_k: None)
    monkeypatch.setattr(access_requests, "sync_admin_request_messages", fake_sync)
    monkeypatch.setattr(access_requests, "answer_callback_query", AsyncMock())
    monkeypatch.setattr(access_requests, "_tg_answer", AsyncMock())
    monkeypatch.setattr("app.services.telegram_widgets.refresh_access_request_cards", fake_cards)

    handled = asyncio.run(
        access_requests.handle_admin_request_callback(
            _ctx(db, admin),
            f"ar:a:{request.id}",
            message_id=None,
            callback_id="cb",
        )
    )

    assert handled is True
    assert "a&lt;b" in captured["text"]
    assert "a<b" not in captured["text"]
