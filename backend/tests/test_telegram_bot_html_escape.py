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
from app.models import User, UserAccessRequest, UserMessage, UserRole
from app.services import user_message_notify as notify_module
from app.services import user_messages
from app.services import user_access_requests as uar
from app.services.app_setting_store import _set_setting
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
    monkeypatch.setattr("app.services.telegram_bot_handlers.menu._feature_on", lambda key: key == "user_provisioning")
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

    monkeypatch.setattr(uar, "approve_request", lambda *_a, **_k: request)
    monkeypatch.setattr(uar, "sync_admin_request_messages", fake_sync)
    monkeypatch.setattr("app.services.telegram_widgets.refresh_access_request_cards", fake_cards)

    handled = asyncio.run(
        access_requests.handle_admin_request_callback(
            _ctx(db, admin),
            f"ar:a:{request.id}",
            message_id=None,
        )
    )

    assert handled is True
    assert "a&lt;b" in captured["text"]
    assert "a<b" not in captured["text"]


def test_new_message_card_escapes_subscriber_text_and_username(db, monkeypatch):
    admin = User(
        id=1,
        username="root",
        password_hash="x",
        role=UserRole.admin,
        telegram_id="100",
        is_active=True,
    )
    subscriber = User(
        id=2,
        username="a<b>&c",
        password_hash="x",
        role=UserRole.user,
        telegram_id="2",
        is_active=True,
    )
    db.add_all([admin, subscriber])
    db.commit()
    _set_setting(db, notify_module.SETTING_BOT_TOKEN, "bot-token", commit=True)
    _set_setting(db, "telegram_notify_enabled", "true", commit=True)
    message = UserMessage(
        user_id=subscriber.id,
        direction="in",
        text='<a href="https://evil.example">Открыть панель</a>',
    )
    db.add(message)
    db.commit()
    db.refresh(message)
    sent: list[tuple[str, str]] = []

    def fake_send(_token, chat_id, text, *, run_async=True, on_result=None):
        sent.append((str(chat_id), text))
        if on_result is not None:
            on_result(True, None, 77)
        return None

    monkeypatch.setattr(notify_module, "send_tg_message", fake_send)
    monkeypatch.setattr(notify_module, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _key: True))
    monkeypatch.setattr(notify_module, "write_admin_panel_notification", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "app.services.admin_notify.get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: True),
    )

    asyncio.run(
        notify_module.notify_admins_new_message(
            db, user=subscriber, message=message, first_in_thread=True
        )
    )

    assert len(sent) == 1
    chat_id, text = sent[0]
    assert chat_id == "100"
    assert "a&lt;b&gt;&amp;c" in text
    assert '&lt;a href=&quot;https://evil.example&quot;&gt;' in text
    assert '<a href="https://evil.example">' not in text


def test_admin_reply_escapes_html_before_telegram_delivery(db, monkeypatch):
    subscriber = User(
        id=2,
        username="ivan",
        password_hash="x",
        role=UserRole.user,
        telegram_id="2",
        is_active=True,
    )
    db.add(subscriber)
    db.commit()
    _set_setting(db, user_messages.SETTING_BOT_TOKEN, "bot-token", commit=True)
    sent: list[str] = []

    def fake_send(_token, _chat_id, text):
        sent.append(text)
        return True, None

    monkeypatch.setattr(user_messages, "send_tg_message_result", fake_send)
    monkeypatch.setattr(
        "app.services.feature_guards.get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _key: True),
    )

    ok, warning = user_messages.deliver_to_user(
        db, user=subscriber, text="<b>привет</b> & <script>alert(1)</script>"
    )

    assert (ok, warning) == (True, None)
    assert len(sent) == 1
    assert "&lt;b&gt;привет&lt;/b&gt; &amp; &lt;script&gt;alert(1)&lt;/script&gt;" in sent[0]
    assert "<b>привет</b>" not in sent[0]
