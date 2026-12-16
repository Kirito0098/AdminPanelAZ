"""Telegram-виджеты: авторизация widget_query и обновление карточки заявки."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import TelegramWidget, UserAccessRequest
from app.services import telegram_api
from app.services.telegram_widgets import access_request as ar
from app.services.telegram_widgets import common, dispatch


class _FilteredQuery:
    def __init__(self, row):
        self._row = row

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def count(self):
        return 0

    def first(self):
        return self._row

    def all(self):
        return []


class _FakeDb:
    def __init__(self, *, row=None, request=None):
        self.row = row
        self.request = request
        self.commits = 0
        self.active = False
        self.deleted = []

    def query(self, model):
        self.active = True
        return _FilteredQuery(self.row)

    def get(self, model, pk):
        self.active = True
        return self.request

    def commit(self):
        self.active = False
        self.commits += 1

    def rollback(self):
        self.active = False

    def delete(self, obj):
        self.deleted.append(obj)

    def in_transaction(self):
        return self.active


def _row(*, telegram_id: str = "42", last_state: str | None = None):
    return SimpleNamespace(
        chat_id="42",
        message_id=100,
        telegram_id=telegram_id,
        kind=ar.KIND_ACCESS_REQUEST,
        ref_id=7,
        last_state=last_state,
    )


def _request(status: str = "approved"):
    return SimpleNamespace(
        status=status,
        created_at=datetime(2026, 11, 12, 10, 0),
    )


def _query(
    *,
    chat_type: str = "private",
    from_id: int = 42,
    chat_id: int = 42,
    message_id: int = 100,
    data: str = "r",
):
    return {
        "id": "wq-1",
        "from": {"id": from_id},
        "chat": {"id": chat_id, "type": chat_type},
        "message_id": message_id,
        "data": data,
    }


def _wire(monkeypatch, *, edit_ok: bool = True):
    answered = AsyncMock(return_value=True)
    edited = AsyncMock(return_value=edit_ok)
    captioned = AsyncMock(return_value=True)
    monkeypatch.setattr(dispatch, "answer_widget_query", answered)
    monkeypatch.setattr(ar, "answer_widget_query", answered)
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_widget_data", edited)
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_message_caption", captioned)
    return answered, edited, captioned


def _run(db, query):
    asyncio.run(dispatch.handle_widget_query(db, query, bot_token="bot-token"))


def test_group_chat_is_answered_without_data(monkeypatch):
    answered, edited, _ = _wire(monkeypatch)
    db = _FakeDb(row=_row(), request=_request())

    _run(db, _query(chat_type="group", chat_id=-100))

    assert answered.await_args.kwargs.get("data") is None
    edited.assert_not_awaited()
    assert db.commits == 0


def test_foreign_sender_gets_no_data(monkeypatch):
    answered, edited, _ = _wire(monkeypatch)
    db = _FakeDb(row=_row(telegram_id="42"), request=_request())

    _run(db, _query(from_id=99, chat_id=42))

    # chat.id != from.id уже отсекает запрос до поиска строки.
    assert answered.await_args.kwargs.get("data") is None
    edited.assert_not_awaited()


def test_unknown_message_is_answered_empty(monkeypatch):
    answered, edited, _ = _wire(monkeypatch)
    db = _FakeDb(row=None, request=_request())

    _run(db, _query())

    assert answered.await_args.kwargs.get("data") is None
    edited.assert_not_awaited()


def test_unknown_action_answers_error_without_edit(monkeypatch):
    answered, edited, _ = _wire(monkeypatch)
    db = _FakeDb(row=_row(), request=_request())

    _run(db, _query(data="approve:7"))

    assert answered.await_args.kwargs["data"] == '{"e":"unknown"}'
    edited.assert_not_awaited()


def test_owner_refresh_updates_changed_status(monkeypatch):
    answered, edited, captioned = _wire(monkeypatch)
    request = _request(status="approved")
    db = _FakeDb(row=_row(last_state='{"s":"pending","t":"12.11.2026 10:00 UTC"}'), request=request)

    _run(db, _query())

    assert '"s":"approved"' in answered.await_args.kwargs["data"]
    edited.assert_awaited_once()
    captioned.assert_awaited_once()
    assert db.commits == 2


def test_owner_refresh_skips_unchanged_state(monkeypatch):
    answered, edited, _ = _wire(monkeypatch)
    request = _request(status="pending")
    db = _FakeDb(row=_row(last_state=ar._state_text(request)), request=request)

    _run(db, _query())

    assert '"s":"pending"' in answered.await_args.kwargs["data"]
    edited.assert_not_awaited()
    assert db.commits == 1


def test_owner_refresh_runs_telegram_calls_without_open_transaction(monkeypatch):
    request = _request(status="approved")
    db = _FakeDb(row=_row(last_state=None), request=request)
    seen: list[tuple[str, bool]] = []

    async def spy_answer(*_args, **_kwargs):
        seen.append(("answer", db.in_transaction()))
        return True

    async def spy_edit(*_args, **_kwargs):
        seen.append(("edit", db.in_transaction()))
        return True

    async def spy_caption(*_args, **_kwargs):
        seen.append(("caption", db.in_transaction()))
        return True

    monkeypatch.setattr(dispatch, "answer_widget_query", spy_answer)
    monkeypatch.setattr(ar, "answer_widget_query", spy_answer)
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_widget_data", spy_edit)
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_message_caption", spy_caption)

    _run(db, _query())

    assert seen == [("answer", False), ("edit", False), ("caption", False)], seen


def test_bot_service_dispatches_widget_query(monkeypatch):
    from app.services import telegram_widgets as widgets
    from app.services.telegram_bot import TelegramBotService
    from app.services.telegram_bot_handlers.base import TelegramBotSettingsSnapshot

    snap = TelegramBotSettingsSnapshot(
        bot_token="bot-token",
        interactive_enabled=True,
        bot_username="bot",
        webhook_set_at="",
        webhook_secret_set=True,
        token_set=True,
    )
    monkeypatch.setattr(
        "app.services.telegram_bot.load_telegram_bot_settings_snapshot", lambda _db: snap
    )
    handler = AsyncMock()
    monkeypatch.setattr(widgets, "handle_widget_query", handler)

    asyncio.run(
        TelegramBotService().handle_update(
            MagicMock(), {"widget_query": _query()}, mini_app_url="https://p/api/tg-mini"
        )
    )

    handler.assert_awaited_once()


class _Gone:
    """Ложный результат правки: сообщение или чат уже недоступны."""

    permanent = True

    def __bool__(self):
        return False


def test_apply_state_retries_caption_when_edit_caption_fails(monkeypatch):
    edited = AsyncMock(return_value=True)
    captioned = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_widget_data", edited)
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_message_caption", captioned)
    db = _FakeDb()
    row = _row(last_state='{"s":"pending"}')

    first = asyncio.run(
        common.apply_state(
            db, row, bot_token="bot-token", new_state='{"s":"approved"}', caption="new"
        )
    )

    assert first is False
    assert row.last_state == '{"s":"pending"}'

    second = asyncio.run(
        common.apply_state(
            db, row, bot_token="bot-token", new_state='{"s":"approved"}', caption="new"
        )
    )

    assert second is True
    assert row.last_state == '{"s":"approved"}'
    assert edited.await_count == 2
    assert captioned.await_count == 2


def test_apply_state_deletes_card_when_message_is_gone(monkeypatch):
    monkeypatch.setattr(
        "app.services.telegram_widgets.common.edit_widget_data",
        AsyncMock(return_value=_Gone()),
    )
    db = _FakeDb()
    row = _row(last_state='{"s":"pending"}')

    changed = asyncio.run(
        common.apply_state(db, row, bot_token="bot-token", new_state='{"s":"approved"}')
    )

    assert changed is False
    assert db.deleted == [row]
    assert row.last_state == '{"s":"pending"}'


@pytest.mark.parametrize(
    "error",
    [
        "Не удалось обновить виджет: Bad Request: message to edit not found",
        "Не удалось обновить виджет: Bad Request: chat not found",
        "Не удалось обновить виджет: Forbidden: bot was blocked by the user",
        "Не удалось обновить виджет: Forbidden: user is deactivated",
    ],
)
def test_edit_widget_data_marks_dead_chat_as_permanent(monkeypatch, error):
    monkeypatch.setattr(
        telegram_api,
        "call_bot_api_result",
        AsyncMock(return_value=telegram_api.BotApiResult(ok=False, error=error)),
    )

    result = asyncio.run(telegram_api.edit_widget_data("bot-token", "42", 100, chat_data="{}"))

    assert not result
    assert result.permanent is True


def test_edit_widget_data_keeps_temporary_error_retryable(monkeypatch):
    monkeypatch.setattr(
        telegram_api,
        "call_bot_api_result",
        AsyncMock(
            return_value=telegram_api.BotApiResult(
                ok=False, error="Не удалось обновить виджет: истекло время ожидания ответа"
            )
        ),
    )

    result = asyncio.run(telegram_api.edit_widget_data("bot-token", "42", 100, chat_data="{}"))

    assert not result
    assert result.permanent is False


def _widget_db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)


def _seed_approved_request(Session, *, status_after: str = "approved"):
    with Session() as db:
        request = UserAccessRequest(request_type="new_user", telegram_id="42", status="pending")
        db.add(request)
        db.commit()
        db.refresh(request)
        old_state = ar._state_text(request)
        row = TelegramWidget(
            chat_id="42",
            message_id=100,
            telegram_id="42",
            kind=ar.KIND_ACCESS_REQUEST,
            ref_id=request.id,
            last_state=old_state,
        )
        db.add(row)
        db.commit()
        request_id, row_id = request.id, row.id
        request.status = status_after
        db.commit()
    return request_id, row_id, old_state


def test_refresh_cards_retries_caption_via_common_helper(monkeypatch):
    engine, Session = _widget_db()
    request_id, row_id, old_state = _seed_approved_request(Session)
    monkeypatch.setattr("app.database.SessionLocal", Session)
    monkeypatch.setattr(ar, "_bot_token", lambda db: "bot-token")
    edited = AsyncMock(return_value=True)
    captioned = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_widget_data", edited)
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_message_caption", captioned)
    monkeypatch.setattr(
        telegram_api,
        "call_bot_api_result",
        AsyncMock(side_effect=AssertionError("refresh bypassed common helper")),
    )

    asyncio.run(ar.refresh_access_request_cards(request_id))

    with Session() as db:
        row = db.get(TelegramWidget, row_id)
        assert row.last_state == old_state
    assert edited.await_count == 1
    assert captioned.await_count == 1

    asyncio.run(ar.refresh_access_request_cards(request_id))

    with Session() as db:
        row = db.get(TelegramWidget, row_id)
        request = db.get(UserAccessRequest, request_id)
        assert row.last_state == ar._state_text(request)
    assert edited.await_count == 2
    assert captioned.await_count == 2
    engine.dispose()


def test_refresh_cards_deletes_row_when_message_is_gone(monkeypatch):
    engine, Session = _widget_db()
    request_id, row_id, old_state = _seed_approved_request(Session)
    monkeypatch.setattr("app.database.SessionLocal", Session)
    monkeypatch.setattr(ar, "_bot_token", lambda db: "bot-token")
    edited = AsyncMock(return_value=_Gone())
    captioned = AsyncMock(return_value=True)
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_widget_data", edited)
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_message_caption", captioned)
    monkeypatch.setattr(
        telegram_api,
        "call_bot_api_result",
        AsyncMock(side_effect=AssertionError("refresh bypassed common helper")),
    )

    asyncio.run(ar.refresh_access_request_cards(request_id))

    with Session() as db:
        assert db.get(TelegramWidget, row_id) is None
    captioned.assert_not_awaited()
    engine.dispose()
