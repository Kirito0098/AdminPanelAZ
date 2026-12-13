"""Общие примитивы виджетов: сериализация chatData и запись отправленного состояния."""

from __future__ import annotations

import json
import logging
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import TelegramWidget
from app.services.telegram_api import edit_message_caption, edit_widget_data

logger = logging.getLogger(__name__)


def state_text(state: dict) -> str:
    return json.dumps(state, ensure_ascii=False, separators=(",", ":"))


async def apply_state(
    db: Session,
    row: TelegramWidget,
    *,
    bot_token: str,
    new_state: str,
    caption: str | None = None,
) -> bool:
    """Отправить chatData в уже отправленную карточку и сохранить ``last_state``.

    Read-транзакция закрывается до сетевого вызова: SQLite не держим через Telegram.
    """
    if (row.last_state or "") == new_state:
        return False
    chat_id = row.chat_id
    message_id = row.message_id
    if db.in_transaction():
        db.commit()
    if not await edit_widget_data(bot_token, chat_id, message_id, chat_data=new_state):
        return False
    if caption is not None:
        await edit_message_caption(bot_token, chat_id, message_id, caption=caption)
    row.last_state = new_state
    row.updated_at = datetime.utcnow()
    try:
        db.commit()
    except Exception:  # noqa: BLE001 — ответ уже ушёл, состояние дошлётся следующим тапом
        logger.exception("telegram widgets: state save failed")
        db.rollback()
    return True
