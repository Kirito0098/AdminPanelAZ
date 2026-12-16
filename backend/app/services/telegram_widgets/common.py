"""Общие примитивы виджетов: сериализация chatData и запись отправленного состояния."""

from __future__ import annotations

import json
import logging
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import TelegramWidget
from app.services.telegram_api import WidgetEditResult, edit_message_caption, edit_widget_data

logger = logging.getLogger(__name__)


def state_text(state: dict) -> str:
    return json.dumps(state, ensure_ascii=False, separators=(",", ":"))


async def push_state(
    bot_token: str,
    chat_id: str | int,
    message_id: int,
    *,
    new_state: str,
    caption: str | None = None,
) -> WidgetEditResult:
    """Отправить chatData и caption в уже отправленную карточку (без записи в БД)."""
    result = await edit_widget_data(bot_token, chat_id, message_id, chat_data=new_state)
    if not result:
        permanent = bool(getattr(result, "permanent", False))
        return WidgetEditResult(ok=False, permanent=permanent)
    if caption is not None and not await edit_message_caption(
        bot_token, chat_id, message_id, caption=caption
    ):
        return WidgetEditResult(ok=False)
    return WidgetEditResult(ok=True)


async def apply_state(
    db: Session,
    row: TelegramWidget,
    *,
    bot_token: str,
    new_state: str,
    caption: str | None = None,
) -> bool:
    """Отправить chatData в уже отправленную карточку и сохранить ``last_state``.

    Коммитит переданную сессию: read-транзакция закрывается до сетевого вызова
    (SQLite не держим через Telegram), а ``last_state`` записывается только после
    успешной правки chatData и caption. Мёртвую карточку (удалённый чат/сообщение,
    заблокированный бот) удаляем, чтобы не биться в Telegram на каждом тапе.
    """
    if (row.last_state or "") == new_state:
        return False
    chat_id = row.chat_id
    message_id = row.message_id
    if db.in_transaction():
        db.commit()
    result = await push_state(
        bot_token, chat_id, message_id, new_state=new_state, caption=caption
    )
    if not result:
        if result.permanent:
            try:
                db.delete(row)
                db.commit()
            except Exception:  # noqa: BLE001 — строка останется до следующего тапа
                logger.exception("telegram widgets: stale card delete failed")
                db.rollback()
        return False
    row.last_state = new_state
    row.updated_at = datetime.utcnow()
    try:
        db.commit()
    except Exception:  # noqa: BLE001 — ответ уже ушёл, состояние дошлётся следующим тапом
        logger.exception("telegram widgets: state save failed")
        db.rollback()
    return True
