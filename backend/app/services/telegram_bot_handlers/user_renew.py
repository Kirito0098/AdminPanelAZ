"""Bound-user Telegram flow: redeem unlock code («Продлить по ключу»)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from app.models import User, UserRole
from app.services import telegram_bot_i18n as i18n
from app.services.shared_state import delete_state, pop_state, put_state
from app.services.telegram_api import send_message
from app.services.unlock_codes import redeem_unlock_code_for_user
from app.services.unlock_redeem_rate_limit import unlock_redeem_rate_limit_service

NAMESPACE = "tg_redeem_code"
PENDING_TTL = timedelta(minutes=15)


async def start_redeem_prompt(bot_token: str, chat_id: str) -> None:
    put_state(NAMESPACE, str(chat_id), {"awaiting": True}, ttl=PENDING_TTL)
    await send_message(bot_token, chat_id, i18n.RENEW_PROMPT)


def cancel_redeem_prompt(telegram_id: str) -> None:
    """Сбросить ожидание ключа (гость, /start, выход из сценария)."""
    delete_state(NAMESPACE, str(telegram_id))


async def try_handle_code_message(
    db: Session, bot_token: str, *, telegram_id: str, text: str
) -> bool:
    """If user is in redeem FSM, consume message. Returns True if handled."""
    tid = str(telegram_id)
    if pop_state(NAMESPACE, tid) is None:
        return False
    limited = unlock_redeem_rate_limit_service.consume(tid)
    if limited:
        await send_message(bot_token, tid, limited)
        return True
    user = (
        db.query(User)
        .filter(User.telegram_id == tid, User.role == UserRole.user, User.is_active.is_(True))
        .first()
    )
    if user is None:
        await send_message(bot_token, tid, i18n.RENEW_NO_ACCOUNT)
        return True
    try:
        result = redeem_unlock_code_for_user(db, code=text.strip(), user=user)
        days = result.get("grant_days") or 0
        await send_message(bot_token, tid, i18n.RENEW_ACCEPTED.format(days=days))
    except ValueError as exc:
        await send_message(bot_token, tid, str(exc))
    return True
