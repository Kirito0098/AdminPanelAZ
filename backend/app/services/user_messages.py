"""Чат абонент ↔ администратор: запись, чтение, счётчики, режим переписки и доставка."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from html import escape
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models import MessageThreadNote, MessageThreadState, User, UserMessage, UserMessageCard
from app.services.app_setting_store import _get_setting
from app.services.telegram import send_tg_message_result

logger = logging.getLogger(__name__)

MESSAGE_MAX_LEN = 4096
SETTING_BOT_TOKEN = "telegram_bot_token"
DIRECTION_IN = "in"
DIRECTION_OUT = "out"
REPLY_PREFIX = "Сообщение от администратора:"
# Префикс уходит в Telegram вместе с текстом ответа — отсюда меньший лимит.
ADMIN_REPLY_MAX_LEN = MESSAGE_MAX_LEN - len(REPLY_PREFIX) - 1


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def in_chat_mode(user: User) -> bool:
    return user.chat_mode_since is not None


def enter_chat_mode(db: Session, user: User) -> None:
    user.chat_mode_since = _now()
    db.add(user)
    db.commit()


def leave_chat_mode(db: Session, user: User) -> None:
    if user.chat_mode_since is None:
        return
    user.chat_mode_since = None
    db.add(user)
    db.commit()


def record_inbound(
    db: Session,
    *,
    user: User,
    text: str,
    telegram_message_id: int | None,
    attachment_file_id: str | None = None,
) -> UserMessage | None:
    """Сохранить сообщение абонента; None — повторная доставка того же апдейта."""
    message = UserMessage(
        user_id=user.id,
        direction=DIRECTION_IN,
        text=text[:MESSAGE_MAX_LEN],
        telegram_message_id=telegram_message_id,
        attachment_file_id=attachment_file_id,
    )
    db.query(MessageThreadState).filter(
        MessageThreadState.user_id == user.id, MessageThreadState.status.in_([2, 3])
    ).update({MessageThreadState.status: 0}, synchronize_session="fetch")
    db.add(message)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        logger.info("duplicate telegram message %s for user_id=%s", telegram_message_id, user.id)
        return None
    db.refresh(message)
    return message


def deliver_to_user(db: Session, *, user: User, text: str) -> tuple[bool, str | None]:
    """Best-effort доставка: сообщение уже сохранено, ошибка не отменяет запись."""
    if not user.telegram_id:
        return False, "у абонента не привязан Telegram"
    token = (_get_setting(db, SETTING_BOT_TOKEN, "") or "").strip()
    if not token:
        return False, "не задан токен бота"
    from app.services.feature_guards import get_feature_service

    if not get_feature_service().is_enabled("telegram"):
        return False, "модуль Telegram выключен"
    ok, code = send_tg_message_result(
        token, str(user.telegram_id), f"{REPLY_PREFIX}\n{escape(text)}"
    )
    if ok:
        return True, None
    if code == 403:
        return False, "бот заблокирован абонентом"
    if code is None:
        # Сеть или узел-релей недоступны: сообщение сохранено, можно отправить повторно.
        return False, "Telegram недоступен — проверьте сеть или узел-релей"
    return False, f"Telegram вернул ошибку {code}"


def reply_excerpt(db: Session, user_id: int, reply_to_id: int | None) -> str | None:
    if reply_to_id is None:
        return None
    target = db.get(UserMessage, reply_to_id)
    if not target or target.user_id != user_id:
        raise HTTPException(404, "Сообщение не найдено")
    return target.text[:300] or "Вложение"


def set_thread_status(db: Session, user_id: int, status: int) -> None:
    if db.get(User, user_id) is None:
        raise HTTPException(404, "Абонент не найден")
    stmt = insert(MessageThreadState).values(user_id=user_id, status=status)
    db.execute(stmt.on_conflict_do_update(index_elements=["user_id"], set_={"status": status}))
    db.commit()


def add_note(db: Session, user_id: int, author: str, text: str) -> MessageThreadNote:
    if db.get(User, user_id) is None:
        raise HTTPException(404, "Абонент не найден")
    note = MessageThreadNote(user_id=user_id, author=author, text=text.strip(), created_at=_now())
    db.add(note)
    db.commit()
    db.refresh(note)
    return note


def list_notes(db: Session, user_id: int) -> list[MessageThreadNote]:
    return db.query(MessageThreadNote).filter_by(user_id=user_id).order_by(MessageThreadNote.id.desc()).all()


def send_admin_reply(
    db: Session, *, user: User, admin: User, text: str, reply_text: str | None = None
) -> tuple[UserMessage, bool, str | None]:
    message = UserMessage(
        user_id=user.id, direction=DIRECTION_OUT, admin_id=admin.id, text=text, reply_text=reply_text
    )
    db.add(message)
    # An answer means the thread was read; otherwise the next messages arrive without a Telegram alert.
    mark_read(db, user_id=user.id)
    db.refresh(message)
    delivered, warning = deliver_to_user(db, user=user, text=text)
    return message, delivered, warning


def list_messages(
    db: Session, *, user_id: int, limit: int = 50, before_id: int | None = None
) -> list[UserMessage]:
    query = db.query(UserMessage).filter(UserMessage.user_id == user_id)
    if before_id is not None:
        query = query.filter(UserMessage.id < before_id)
    rows = query.options(selectinload(UserMessage.attachment)).order_by(UserMessage.id.desc()).limit(limit).all()
    return list(reversed(rows))


def list_threads(
    db: Session,
    *,
    query: str | None = None,
    unread_only: bool = False,
    awaiting_reply: bool = False,
    status: int | None = None,
    limit: int = 50,
    offset: int = 0,
    before_last_message_id: int | None = None,
) -> list[dict[str, Any]]:
    unread = (
        db.query(
            UserMessage.user_id.label("user_id"),
            func.count(UserMessage.id).label("unread_count"),
        )
        .filter(
            UserMessage.direction == DIRECTION_IN,
            UserMessage.read_by_admin_at.is_(None),
        )
        .group_by(UserMessage.user_id)
        .subquery()
    )
    last_ids = (
        db.query(
            UserMessage.user_id.label("user_id"),
            func.max(UserMessage.id).label("last_id"),
        )
        .group_by(UserMessage.user_id)
        .subquery()
    )
    rows = (
        db.query(User, UserMessage, unread.c.unread_count, func.coalesce(MessageThreadState.status, 0))
        .outerjoin(MessageThreadState, MessageThreadState.user_id == User.id)
        .join(last_ids, last_ids.c.user_id == User.id)
        .join(UserMessage, UserMessage.id == last_ids.c.last_id)
        .outerjoin(unread, unread.c.user_id == User.id)
        .order_by(UserMessage.id.desc())
    )
    if status is not None:
        rows = rows.filter(func.coalesce(MessageThreadState.status, 0) == status)
    if query:
        rows = rows.filter(User.username.ilike(f"%{query}%"))
    if awaiting_reply:
        rows = rows.filter(UserMessage.direction == DIRECTION_IN)
    if unread_only:
        rows = rows.filter(func.coalesce(unread.c.unread_count, 0) > 0)
    if before_last_message_id is not None:
        rows = rows.filter(UserMessage.id < before_last_message_id)
    return [
        {
            "user_id": user.id,
            "username": user.username,
            "last_text": message.text,
            "status": thread_status,
            "last_at": message.created_at,
            "last_direction": message.direction,
            "last_message_id": message.id,
            "unread_count": int(unread_count or 0),
        }
        for user, message, unread_count, thread_status in rows.offset(offset).limit(limit).all()
    ]


def mark_read(db: Session, *, user_id: int, ids: list[int] | None = None) -> int:
    query = db.query(UserMessage).filter(
        UserMessage.user_id == user_id,
        UserMessage.direction == DIRECTION_IN,
        UserMessage.read_by_admin_at.is_(None),
    )
    if ids is not None:
        unique_ids = {int(message_id) for message_id in ids}
        if not unique_ids:
            return 0
        query = query.filter(UserMessage.id.in_(unique_ids))
    updated = query.update({UserMessage.read_by_admin_at: _now()}, synchronize_session=False)
    db.commit()
    return int(updated or 0)


def unread_for_user(db: Session, *, user_id: int) -> int:
    count = (
        db.query(func.count(UserMessage.id))
        .filter(
            UserMessage.user_id == user_id,
            UserMessage.direction == DIRECTION_IN,
            UserMessage.read_by_admin_at.is_(None),
        )
        .scalar()
    )
    return int(count or 0)


def unread_for_user_side(db: Session, *, user_id: int) -> int:
    """Непрочитанные самим абонентом ответы администратора."""
    count = (
        db.query(func.count(UserMessage.id))
        .filter(
            UserMessage.user_id == user_id,
            UserMessage.direction == DIRECTION_OUT,
            UserMessage.read_by_user_at.is_(None),
        )
        .scalar()
    )
    return int(count or 0)


def mark_read_by_user(db: Session, *, user_id: int, ids: list[int] | None = None) -> int:
    """Отметить показанные ответы администратора. Старые клиенты не передают ids."""
    query = db.query(UserMessage).filter(
        UserMessage.user_id == user_id,
        UserMessage.direction == DIRECTION_OUT,
        UserMessage.read_by_user_at.is_(None),
    )
    if ids is not None:
        if not ids:
            return 0
        query = query.filter(UserMessage.id.in_(set(ids)))
    updated = query.update({UserMessage.read_by_user_at: _now()}, synchronize_session=False)
    db.commit()
    return int(updated or 0)


def record_card(db: Session, *, admin_chat_id: str, message_id: int, user_id: int) -> None:
    """Запомнить карточку в Telegram, чтобы принимать ответы реплаем."""
    db.add(
        UserMessageCard(
            admin_chat_id=str(admin_chat_id), message_id=int(message_id), user_id=user_id
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()


def find_card(db: Session, *, admin_chat_id: str, message_id: int) -> UserMessageCard | None:
    return (
        db.query(UserMessageCard)
        .filter(
            UserMessageCard.admin_chat_id == str(admin_chat_id),
            UserMessageCard.message_id == int(message_id),
        )
        .first()
    )


def unread_total(db: Session) -> int:
    count = (
        db.query(func.count(UserMessage.id))
        .filter(
            UserMessage.direction == DIRECTION_IN,
            UserMessage.read_by_admin_at.is_(None),
        )
        .scalar()
    )
    return int(count or 0)
