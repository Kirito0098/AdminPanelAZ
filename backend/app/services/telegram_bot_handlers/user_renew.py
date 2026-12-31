"""Bound-user Telegram flow: redeem unlock code («Продлить по ключу»)."""

from __future__ import annotations

from datetime import timedelta
from html import escape

from sqlalchemy.orm import Session

from app.models import User, UserRole
from app.services import telegram_bot_i18n as i18n
from app.services import telegram_bot_i18n_subscriber as labels
from app.services.protocols import protocol_label
from app.services.shared_state import delete_state, pop_state, put_state
from app.services.telegram_api import send_message
from app.services.telegram_bot_handlers.base import inline_button, inline_keyboard
from app.services.telegram_bot_handlers.ui import format_bot_timestamp
from app.services.unlock_codes import public_redeem_warnings, redeem_unlock_code_for_user
from app.services.unlock_redeem_rate_limit import unlock_redeem_rate_limit_service

NAMESPACE = "tg_redeem_code"
PENDING_TTL = timedelta(minutes=15)


async def start_redeem_prompt(bot_token: str, chat_id: str) -> None:
    put_state(NAMESPACE, str(chat_id), {"awaiting": True}, ttl=PENDING_TTL)
    await send_message(
        bot_token,
        chat_id,
        i18n.RENEW_PROMPT,
        reply_markup=inline_keyboard([[inline_button(i18n.BTN_PREV, callback_data="nav:renew")]]),
    )


def cancel_redeem_prompt(telegram_id: str) -> None:
    """Сбросить ожидание ключа (гость, /start, выход из сценария)."""
    delete_state(NAMESPACE, str(telegram_id))


async def try_handle_code_message(db: Session, bot_token: str, *, telegram_id: str, text: str) -> bool:
    """If user is in redeem FSM, consume message. Returns True if handled."""
    tid = str(telegram_id)
    if pop_state(NAMESPACE, tid) is None:
        return False
    retry = inline_keyboard(
        [
            [
                inline_button(labels.RETRY, callback_data="nav:redeem_unlock"),
                inline_button(i18n.BTN_PREV, callback_data="nav:renew"),
            ]
        ]
    )
    limited = unlock_redeem_rate_limit_service.consume(tid)
    if limited:
        await send_message(bot_token, tid, escape(limited), reply_markup=retry)
        return True
    user = (
        db.query(User)
        .filter(
            User.telegram_id == tid,
            User.role == UserRole.user,
            User.is_active.is_(True),
            User.provision_state != "pending_deletion",
        )
        .first()
    )
    if user is None:
        await send_message(bot_token, tid, i18n.RENEW_NO_ACCOUNT)
        return True
    try:
        result = redeem_unlock_code_for_user(db, code=text.strip(), user=user)
    except ValueError as exc:
        db.rollback()
        await send_message(bot_token, tid, escape(str(exc)), reply_markup=retry)
        return True
    days = result.get("grant_days") or 0
    deadlines = result.get("access_until_by_protocol") or {}
    warnings = public_redeem_warnings(result.get("warnings"))
    lines = [labels.ACCEPTED.format(days=days) if deadlines or warnings else i18n.RENEW_ACCEPTED.format(days=days)]
    for protocol, raw in deadlines.items():
        until = labels.UNTIL.format(date=escape(format_bot_timestamp(raw))) if raw else labels.FOREVER
        lines.append(f"{escape(protocol_label(protocol))} · {until}")
    lines.extend(escape(warning) for warning in warnings)
    markup = inline_keyboard(
        [
            [
                inline_button(i18n.BTN_MY_ACCESS, callback_data="nav:access"),
                inline_button(i18n.BTN_MY_CONFIGS, callback_data="nav:hub_configs"),
            ]
        ]
    )
    await send_message(bot_token, tid, "\n".join(lines), reply_markup=markup)
    return True
