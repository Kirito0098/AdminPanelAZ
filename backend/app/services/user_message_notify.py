"""Уведомления админам о новых сообщениях абонентов: колокол в панели и карточка в Telegram."""

from __future__ import annotations

import logging
from html import escape

from sqlalchemy import func
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.models import User, UserMessage, UserRole
from app.services.admin_notify import can_send_admin_telegram
from app.services.admin_panel_notifications import write_admin_panel_notification
from app.services.app_setting_store import _get_setting
from app.services.feature_guards import get_feature_service
from app.services.telegram import send_tg_message
from app.services.telegram_bot_i18n_admin import INBOX_NOTIFY
from app.services.telegram_recipients import filter_notify_recipients
from app.services.user_messages import DIRECTION_IN, record_card

logger = logging.getLogger(__name__)

SETTING_BOT_TOKEN = "telegram_bot_token"
PREVIEW_LEN = 120


def _dispatch_new_message(
    bind,
    *,
    user_id: int,
    username: str,
    message_id: int | None,
    text: str,
    passed_first: bool,
) -> None:
    session = Session(bind=bind)
    try:
        write_admin_panel_notification(
            session,
            event_type="user_message",
            title=f"{username[:200]}: новое сообщение",
            message=text[:PREVIEW_LEN],
            level="info",
            action_payload={"user_id": user_id},
        )

        if message_id is None:
            is_first = passed_first
        else:
            first_unread_id = (
                session.query(func.min(UserMessage.id))
                .filter(
                    UserMessage.user_id == user_id,
                    UserMessage.direction == DIRECTION_IN,
                    UserMessage.read_by_admin_at.is_(None),
                )
                .scalar()
            )
            is_first = first_unread_id == message_id
        if not is_first:
            return
        if not can_send_admin_telegram(session) or not get_feature_service().is_enabled("user_messaging"):
            return
        token = (_get_setting(session, SETTING_BOT_TOKEN, "") or "").strip()
        if not token:
            return
        admins = (
            session.query(User)
            .filter(
                User.role == UserRole.admin,
                User.is_active.is_(True),
                User.telegram_id.isnot(None),
            )
            .all()
        )
        admins = [
            admin
            for admin in admins
            if (admin.telegram_id or "").strip() and admin.has_tg_notify_event("user_message")
        ]
        admins = filter_notify_recipients(
            admins, lambda key, default="": _get_setting(session, key, default)
        )
        chat_ids = [str(admin.telegram_id) for admin in admins]
    finally:
        session.close()

    if not chat_ids:
        return
    body = (
        f"✉️ {escape(username)}: новое сообщение\n"
        f"{escape(text[:PREVIEW_LEN])}\n\n"
        f"{INBOX_NOTIFY}"
    )

    def _on_result(ok: bool, _code: int | None, tg_message_id: int | None, chat_id: str = "") -> None:
        if not ok or not isinstance(tg_message_id, int):
            return
        card_db = Session(bind=bind)
        try:
            record_card(
                card_db,
                admin_chat_id=chat_id,
                message_id=tg_message_id,
                user_id=user_id,
            )
        finally:
            card_db.close()

    for chat_id in chat_ids:
        queued = send_tg_message(
            token,
            chat_id,
            body,
            run_async=True,
            on_result=lambda ok, code, msg_id, cid=chat_id: _on_result(ok, code, msg_id, cid),
        )
        if queued is False:
            logger.warning("user_message admin TG enqueue failed chat_id=%s", chat_id)


async def notify_admins_new_message(
    db: Session, *, user: User, message: UserMessage, first_in_thread: bool
) -> None:
    """Колокол на каждое сообщение; карточка в Telegram — только на первое в диалоге.

    «Первое непрочитанное» определяется атомарно по минимальному id непрочитанного
    сообщения в БД, а не по счётчику вызывающего кода: параллельные запросы не дадут
    дубль или потерю карточки. Сетевые вызовы идут через очередь Telegram, а сессия
    вызывающего не держит транзакцию открытой.
    """
    bind = db.get_bind()
    await run_in_threadpool(
        _dispatch_new_message,
        bind,
        user_id=int(user.id),
        username=str(user.username),
        message_id=getattr(message, "id", None),
        text=str(getattr(message, "text", "") or ""),
        passed_first=bool(first_in_thread),
    )
