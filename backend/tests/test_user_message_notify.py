from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import User, UserMessage, UserMessageCard, UserRole
from app.services import admin_notify, user_message_notify
from app.services.app_setting_store import _set_setting


def _setup(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'messages.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    admin = User(
        id=1,
        username="root",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="1001",
    )
    second_admin = User(
        id=2,
        username="ops",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="1002",
    )
    subscriber = User(
        id=3,
        username="ivan",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        telegram_id="2003",
    )
    db.add_all([admin, second_admin, subscriber])
    db.commit()
    return engine, factory, db, admin, second_admin, subscriber


def _message(db, subscriber_id: int, text: str) -> UserMessage:
    row = UserMessage(user_id=subscriber_id, direction="in", text=text)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _patch_common(monkeypatch, *, enabled: bool = True, messaging: bool = True):
    monkeypatch.setattr(
        user_message_notify,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: messaging),
    )
    monkeypatch.setattr(
        user_message_notify, "write_admin_panel_notification", MagicMock()
    )
    monkeypatch.setattr(
        admin_notify,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: enabled),
    )
    sent: list[tuple[str, str]] = []

    def fake_send(_token, chat_id, text, *, run_async=True, on_result=None):
        sent.append((str(chat_id), text))
        if on_result is not None:
            on_result(True, None, 900 + len(sent))
        return None

    monkeypatch.setattr(user_message_notify, "send_tg_message", fake_send)
    return sent


def test_global_switch_off_sends_bell_but_no_telegram(tmp_path, monkeypatch):
    engine, _factory, db, _admin, _second, subscriber = _setup(tmp_path)
    try:
        _set_setting(db, "telegram_bot_token", "token", commit=True)
        _set_setting(db, "telegram_notify_enabled", "false", commit=True)
        message = _message(db, subscriber.id, "hello")
        sent = _patch_common(monkeypatch, enabled=True)

        asyncio.run(
            user_message_notify.notify_admins_new_message(
                db, user=subscriber, message=message, first_in_thread=True
            )
        )

        assert sent == []
        assert user_message_notify.write_admin_panel_notification.call_count == 1
    finally:
        db.close()
        engine.dispose()


@pytest.mark.parametrize(("enabled", "messaging"), [(False, True), (True, False)])
def test_telegram_feature_disabled_sends_no_telegram(tmp_path, monkeypatch, enabled, messaging):
    engine, _factory, db, _admin, _second, subscriber = _setup(tmp_path)
    try:
        _set_setting(db, "telegram_bot_token", "token", commit=True)
        _set_setting(db, "telegram_notify_enabled", "true", commit=True)
        message = _message(db, subscriber.id, "hello")
        sent = _patch_common(monkeypatch, enabled=enabled, messaging=messaging)

        asyncio.run(
            user_message_notify.notify_admins_new_message(
                db, user=subscriber, message=message, first_in_thread=True
            )
        )

        assert sent == []
    finally:
        db.close()
        engine.dispose()


def test_only_first_unread_message_sends_card_regardless_of_caller_flag(tmp_path, monkeypatch):
    engine, _factory, db, _admin, _second, subscriber = _setup(tmp_path)
    try:
        _set_setting(db, "telegram_bot_token", "token", commit=True)
        _set_setting(db, "telegram_notify_enabled", "true", commit=True)
        first = _message(db, subscriber.id, "first")
        second = _message(db, subscriber.id, "second")
        sent = _patch_common(monkeypatch, enabled=True)

        asyncio.run(
            user_message_notify.notify_admins_new_message(
                db, user=subscriber, message=second, first_in_thread=True
            )
        )
        assert sent == []

        asyncio.run(
            user_message_notify.notify_admins_new_message(
                db, user=subscriber, message=first, first_in_thread=False
            )
        )
        assert len(sent) == 2
        assert {chat_id for chat_id, _text in sent} == {"1001", "1002"}
    finally:
        db.close()
        engine.dispose()


def test_cards_are_recorded_for_each_admin_after_queued_send(tmp_path, monkeypatch):
    engine, _factory, db, _admin, _second, subscriber = _setup(tmp_path)
    try:
        _set_setting(db, "telegram_bot_token", "token", commit=True)
        _set_setting(db, "telegram_notify_enabled", "true", commit=True)
        message = _message(db, subscriber.id, "hello")
        sent = _patch_common(monkeypatch, enabled=True)

        asyncio.run(
            user_message_notify.notify_admins_new_message(
                db, user=subscriber, message=message, first_in_thread=True
            )
        )

        db.expire_all()
        cards = db.query(UserMessageCard).order_by(UserMessageCard.admin_chat_id).all()
        assert len(sent) == 2
        assert [(card.admin_chat_id, card.user_id) for card in cards] == [
            ("1001", subscriber.id),
            ("1002", subscriber.id),
        ]
        assert [card.message_id for card in cards] == [901, 902]
    finally:
        db.close()
        engine.dispose()
