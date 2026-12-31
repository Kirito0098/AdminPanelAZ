"""Режим переписки абонент ↔ админ из бота (telegram-01-F6).

Вход/выход из режима, ответ реплаем на карточку админа и дедупликация повторной
доставки апдейта Telegram: регресс здесь дублирует сообщения админам или теряет
ответ абонента, поэтому тексты и записи в ``user_messages`` пинятся.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserMessage, UserMessageCard, UserRole
from app.services import user_messages as chat_service
from app.services.telegram_bot_handlers import chat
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
def bot(monkeypatch):
    calls: dict[str, list] = {"sent": [], "edited": [], "notified": []}

    async def fake_send(_token, _chat_id, text, **kwargs):
        calls["sent"].append((str(text), kwargs))
        return True

    async def fake_send_result(_token, _chat_id, text, **kwargs):
        calls["sent"].append((str(text), kwargs))
        return {"message_id": 55}

    async def fake_edit(_token, _chat_id, message_id, **kwargs):
        calls["edited"].append((message_id, kwargs))
        return True

    async def fake_notify(_db, **kwargs):
        calls["notified"].append(kwargs)

    monkeypatch.setattr(chat, "send_message", fake_send)
    monkeypatch.setattr(chat, "send_message_result", fake_send_result)
    monkeypatch.setattr(chat, "edit_message_reply_markup", fake_edit)
    monkeypatch.setattr(chat, "notify_admins_new_message", fake_notify)
    return calls


@pytest.fixture()
def messaging_enabled(monkeypatch):
    state = {"enabled": True}
    monkeypatch.setattr(
        chat,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda name: state["enabled"] if name == "user_messaging" else True),
    )
    return state


def _user(user_id: int, username: str, role: UserRole = UserRole.user, telegram_id: str | None = None) -> User:
    return User(id=user_id, username=username, password_hash="x", role=role, telegram_id=telegram_id)


def _ctx(db, user: User | None, *, telegram_user_id: str = "1") -> BotContext:
    return BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=int(telegram_user_id),
        telegram_user_id=telegram_user_id,
        user=user,
        settings=_SNAP,
    )


def _texts(calls: dict) -> list[str]:
    return [text for text, _kwargs in calls["sent"]]


def test_enter_marks_the_user_and_offers_a_stop_button(db, bot, messaging_enabled):
    user = _user(2, "ivan", telegram_id="2")
    db.add(user)
    db.commit()

    asyncio.run(chat.handle_admin_chat(_ctx(db, user, telegram_user_id="2")))

    db.refresh(user)
    assert user.chat_mode_since is not None
    assert len(_texts(bot)) == 1
    assert bot["sent"][0][1]["reply_markup"]["keyboard"]
    assert bot["edited"][0][0] == 55
    markup = bot["edited"][0][1]["reply_markup"]["inline_keyboard"]
    assert "nav:chat_stop" in [button["callback_data"] for row in markup for button in row]


def test_admin_opens_inbox_instead_of_entering_chat_mode(db, bot, messaging_enabled):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add(admin)
    db.commit()

    asyncio.run(chat.handle_admin_chat(_ctx(db, admin)))

    db.refresh(admin)
    assert admin.chat_mode_since is None
    assert len(_texts(bot)) == 1


def test_unlinked_guest_cannot_enter_chat_mode(db, bot, messaging_enabled):
    asyncio.run(chat.handle_admin_chat(_ctx(db, None, telegram_user_id="42")))

    assert len(_texts(bot)) == 1
    assert db.query(UserMessage).count() == 0


def test_disabled_messaging_module_blocks_the_mode(db, bot, messaging_enabled):
    user = _user(2, "ivan", telegram_id="2")
    db.add(user)
    db.commit()
    messaging_enabled["enabled"] = False

    asyncio.run(chat.handle_admin_chat(_ctx(db, user, telegram_user_id="2")))

    db.refresh(user)
    assert user.chat_mode_since is None
    assert len(_texts(bot)) == 1


def test_stop_closes_the_mode(db, bot):
    user = _user(2, "ivan", telegram_id="2")
    db.add(user)
    db.commit()
    chat_service.enter_chat_mode(db, user)

    asyncio.run(chat.handle_chat_stop(_ctx(db, user, telegram_user_id="2")))

    db.refresh(user)
    assert user.chat_mode_since is None
    assert len(_texts(bot)) == 1


def test_text_in_chat_mode_lands_in_the_admin_thread(db, bot, messaging_enabled):
    user = _user(2, "ivan", telegram_id="2")
    db.add(user)
    db.commit()
    chat_service.enter_chat_mode(db, user)

    handled = asyncio.run(
        chat.handle_chat_text(_ctx(db, user, telegram_user_id="2"), {"message_id": 101, "text": "  помогите  "})
    )

    assert handled is True
    stored = db.query(UserMessage).filter(UserMessage.user_id == user.id).one()
    assert (stored.direction, stored.text, stored.telegram_message_id) == ("in", "помогите", 101)
    assert len(bot["notified"]) == 1
    assert bot["notified"][0]["first_in_thread"] is True
    assert bot["notified"][0]["message"].id == stored.id
    assert len(_texts(bot)) == 1


def test_redelivered_update_is_stored_once_and_not_answered_twice(db, bot, messaging_enabled):
    user = _user(2, "ivan", telegram_id="2")
    db.add(user)
    db.commit()
    chat_service.enter_chat_mode(db, user)
    db.add(UserMessage(user_id=user.id, direction="in", text="старое", telegram_message_id=202))
    db.commit()

    handled = asyncio.run(
        chat.handle_chat_text(_ctx(db, user, telegram_user_id="2"), {"message_id": 202, "text": "дубль"})
    )

    assert handled is True
    assert db.query(UserMessage).filter(UserMessage.user_id == user.id).count() == 1
    assert bot["notified"] == []
    assert bot["sent"] == []


def test_text_outside_chat_mode_falls_through_to_the_regular_router(db, bot):
    user = _user(2, "ivan", telegram_id="2")
    db.add(user)
    db.commit()

    handled = asyncio.run(
        chat.handle_chat_text(_ctx(db, user, telegram_user_id="2"), {"message_id": 7, "text": "привет"})
    )

    assert handled is False
    assert bot["sent"] == []
    assert db.query(UserMessage).count() == 0


def test_oversized_message_is_rejected_before_storage(db, bot, messaging_enabled):
    user = _user(2, "ivan", telegram_id="2")
    db.add(user)
    db.commit()
    chat_service.enter_chat_mode(db, user)

    handled = asyncio.run(
        chat.handle_chat_text(
            _ctx(db, user, telegram_user_id="2"),
            {"message_id": 8, "text": "x" * (chat_service.MESSAGE_MAX_LEN + 1)},
        )
    )

    assert handled is True
    assert len(_texts(bot)) == 1
    assert bot["notified"] == []
    assert db.query(UserMessage).count() == 0


def test_attachment_in_chat_mode_gets_the_text_only_hint(db, bot, messaging_enabled):
    user = _user(2, "ivan", telegram_id="2")
    db.add(user)
    db.commit()
    chat_service.enter_chat_mode(db, user)

    handled = asyncio.run(
        chat.handle_chat_text(_ctx(db, user, telegram_user_id="2"), {"message_id": 9, "photo": [{"file_id": "p"}]})
    )

    assert handled is True
    assert len(_texts(bot)) == 1
    assert db.query(UserMessage).count() == 0


def test_admin_reply_to_a_card_is_stored_and_reports_undelivered(db, bot, messaging_enabled):
    admin = _user(1, "root", UserRole.admin, "1")
    target = _user(2, "ivan", telegram_id="2")
    db.add_all([admin, target])
    db.commit()
    db.add(UserMessageCard(admin_chat_id="1", message_id=5, user_id=target.id))
    db.commit()

    handled = asyncio.run(
        chat.handle_admin_card_reply(
            _ctx(db, admin),
            {"reply_to_message": {"message_id": 5}, "text": "  ответ абоненту  "},
        )
    )

    assert handled is True
    stored = db.query(UserMessage).filter(UserMessage.user_id == target.id).one()
    assert (stored.direction, stored.text, stored.admin_id) == ("out", "ответ абоненту", admin.id)
    assert len(_texts(bot)) == 1


def test_admin_reply_over_the_server_limit_is_rejected(db, bot, messaging_enabled):
    admin = _user(1, "root", UserRole.admin, "1")
    target = _user(2, "ivan", telegram_id="2")
    db.add_all([admin, target])
    db.commit()
    db.add(UserMessageCard(admin_chat_id="1", message_id=5, user_id=target.id))
    db.commit()
    limit = chat_service.MESSAGE_MAX_LEN - len(chat_service.REPLY_PREFIX) - 1

    handled = asyncio.run(
        chat.handle_admin_card_reply(
            _ctx(db, admin),
            {"reply_to_message": {"message_id": 5}, "text": "x" * (limit + 1)},
        )
    )

    assert handled is True
    assert len(_texts(bot)) == 1
    assert db.query(UserMessage).count() == 0


def test_admin_reply_to_a_non_card_is_ignored(db, bot, messaging_enabled):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add(admin)
    db.commit()

    handled = asyncio.run(
        chat.handle_admin_card_reply(
            _ctx(db, admin),
            {"reply_to_message": {"message_id": 404}, "text": "ответ"},
        )
    )

    assert handled is False
    assert bot["sent"] == []
    assert db.query(UserMessage).count() == 0


@pytest.mark.parametrize("role, enabled", [(None, True), (UserRole.user, True), (UserRole.admin, False)])
def test_inbox_rechecks_permissions_before_disclosing_messages(db, bot, messaging_enabled, role, enabled):
    viewer = _user(1, "viewer", role, "1") if role else None
    target = _user(2, "subscriber")
    db.add(target)
    if viewer:
        db.add(viewer)
    db.commit()
    chat_service.record_inbound(db, user=target, text="private-body", telegram_message_id=42)
    messaging_enabled["enabled"] = enabled
    ctx = _ctx(db, viewer)

    asyncio.run(chat.handle_inbox(ctx))
    asyncio.run(chat.handle_inbox_thread(ctx, target.id))

    assert all("private-body" not in text for text in _texts(bot))
    assert db.query(UserMessageCard).count() == 0
    assert chat_service.unread_total(db) == 1


def test_inbox_read_receipts_and_reply_are_scoped_to_the_delivered_card(db, bot, messaging_enabled, monkeypatch):
    admin = _user(1, "admin", UserRole.admin, "1")
    first = _user(2, "first")
    second = _user(3, "second")
    db.add_all([admin, first, second])
    db.commit()
    chat_service.record_inbound(db, user=first, text="<private>", telegram_message_id=1)
    chat_service.record_inbound(db, user=second, text="other", telegram_message_id=2)
    ctx = _ctx(db, admin)
    asyncio.run(chat.handle_inbox(ctx))
    assert chat_service.unread_total(db) == 2

    async def failed(*args, **kwargs):
        return None

    with monkeypatch.context() as patch:
        patch.setattr(chat, "send_message_result", failed)
        asyncio.run(chat.handle_inbox_thread(ctx, first.id))
    assert chat_service.unread_total(db) == 2
    assert db.query(UserMessageCard).count() == 0

    asyncio.run(chat.handle_inbox_thread(ctx, first.id))
    assert "&lt;private&gt;" in _texts(bot)[-1]
    assert "other" not in _texts(bot)[-1]
    assert chat_service.unread_for_user(db, user_id=first.id) == 0
    assert chat_service.unread_for_user(db, user_id=second.id) == 1
    assert chat_service.find_card(db, admin_chat_id="1", message_id=55).user_id == first.id
    assert chat_service.find_card(db, admin_chat_id="2", message_id=55) is None


def test_inbox_pages_do_not_drop_or_repeat_threads(db, bot, messaging_enabled):
    admin = _user(1, "admin", UserRole.admin, "1")
    db.add(admin)
    ids = set(range(2, chat._INBOX_PAGE_SIZE + 3))
    for user_id in sorted(ids):
        target = _user(user_id, f"subscriber-{user_id}")
        db.add(target)
        db.flush()
        chat_service.record_inbound(db, user=target, text="hello", telegram_message_id=user_id)

    seen = []
    for page in (0, 1):
        asyncio.run(chat.handle_inbox(_ctx(db, admin), page=page))
        buttons = bot["sent"][-1][1]["reply_markup"]["inline_keyboard"]
        callbacks = [button["callback_data"] for row in buttons for button in row]
        assert f"nav:inbox:{1 - page}" in callbacks
        seen.extend(int(value.split(":")[-1]) for value in callbacks if value.startswith("nav:thread:"))
    assert seen == sorted(ids, reverse=True)


def test_disabled_messaging_drops_active_chat_mode_before_storing(db, bot, messaging_enabled):
    user = _user(2, "ivan", telegram_id="2")
    db.add(user)
    db.commit()
    chat_service.enter_chat_mode(db, user)
    messaging_enabled["enabled"] = False
    assert asyncio.run(chat.handle_chat_text(_ctx(db, user, telegram_user_id="2"), {"message_id": 7, "text": "test"}))
    assert not chat_service.in_chat_mode(user)
    assert db.query(UserMessage).count() == 0
    assert not bot["notified"]


def test_template_requires_confirm_and_does_not_send_twice(db, bot, messaging_enabled, monkeypatch):
    admin = _user(1, "root", UserRole.admin, "1")
    target = _user(2, "subscriber")
    db.add_all([admin, target])
    db.commit()
    chat_service.record_inbound(db, user=target, text="hello", telegram_message_id=1)
    monkeypatch.setattr(chat_service, "deliver_to_user", lambda *_args, **_kwargs: (True, None))
    ctx = _ctx(db, admin)
    asyncio.run(chat.handle_inbox_callback(ctx, "ib:preview:2:0"))
    assert db.query(UserMessage).count() == 1
    confirm = bot["sent"][-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    monkeypatch.setattr("app.services.telegram_bot_handlers.ui.send_message", chat.send_message)
    for _ in range(2):
        asyncio.run(chat.handle_inbox_callback(ctx, confirm))
    reply = db.query(UserMessage).filter_by(direction="out").one()
    assert (reply.user_id, reply.admin_id) == (target.id, admin.id)


def test_long_messages_and_earlier_pages_are_read_only_when_delivered(db, bot, messaging_enabled):
    admin = _user(1, "root", UserRole.admin, "1")
    target = _user(2, "subscriber")
    db.add_all([admin, target])
    db.commit()
    chat_service.record_inbound(db, user=target, text="before", telegram_message_id=1)
    chat_service.record_inbound(db, user=target, text="x" * 4095 + "!", telegram_message_id=2)
    ctx = _ctx(db, admin)
    asyncio.run(chat.handle_inbox_thread(ctx, target.id))
    assert sum(text.count("x") for text in _texts(bot)) == 4095
    assert "!" in _texts(bot)[-1]
    assert chat_service.unread_for_user(db, user_id=target.id) == 1
    rows = bot["sent"][-1][1]["reply_markup"]["inline_keyboard"]
    before = next(b["callback_data"] for row in rows for b in row if b["callback_data"].startswith("ib:before:"))
    asyncio.run(chat.handle_inbox_callback(ctx, before))
    assert "before" in _texts(bot)[-1]
    assert chat_service.unread_for_user(db, user_id=target.id) == 0
