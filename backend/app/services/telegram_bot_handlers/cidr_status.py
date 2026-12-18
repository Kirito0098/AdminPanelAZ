"""Telegram bot /cidr — CIDR pipeline status (Phase 4, admin)."""

from __future__ import annotations

import logging
from html import escape

from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.tg_mini_status import build_cidr_status_payload
from app.services.telegram_bot_handlers.base import BotContext, is_admin, unlinked_message
from app.services.telegram_bot_handlers.ui import nav_footer_keyboard, send_or_edit
from app.services import telegram_bot_i18n as i18n

logger = logging.getLogger(__name__)


def _format_cidr_status(db) -> str:
    data = build_cidr_status_payload(db)
    return i18n.CIDR_BODY.format(
        title=i18n.CIDR_TITLE,
        total=data["total_cidrs"],
        last_status=escape(str(data.get("last_refresh_status") or i18n.CIDR_NONE)),
        last_finished=escape(str(data.get("last_refresh_finished") or i18n.CIDR_NONE)),
        active_task=escape(str(data.get("active_task") or i18n.CIDR_NONE)),
        last_compile=escape(str(
            (data.get("last_compile") or {}).get("finished_at")
            or (data.get("last_compile") or {}).get("started_at")
            or i18n.CIDR_NONE
        )),
        last_deploy=escape(str(
            (data.get("last_deploy") or {}).get("status")
            or (data.get("last_deploy") or {}).get("finished_at")
            or i18n.CIDR_NONE
        )),
    )


async def handle_cidr_status(ctx: BotContext, *, message_id: int | None = None) -> None:
    if ctx.user is None:
        from app.services.telegram_api import send_message

        await send_message(ctx.bot_token, ctx.chat_id, unlinked_message())
        return
    if not is_admin(ctx.user):
        from app.services.telegram_api import send_message

        await send_message(ctx.bot_token, ctx.chat_id, i18n.ADMIN_ONLY)
        return
    if not get_feature_service().is_enabled("routing"):
        from app.services.telegram_api import send_message

        await send_message(ctx.bot_token, ctx.chat_id, module_disabled_message("routing"))
        return

    try:
        text = _format_cidr_status(ctx.db)
    except Exception as exc:  # noqa: BLE001 - status screen must report the payload error instead of failing silently
        logger.warning("CIDR status screen failed: %s", exc)
        from app.services.telegram_api import send_message

        await send_message(ctx.bot_token, ctx.chat_id, i18n.CIDR_ERROR.format(detail=escape(str(exc))))
        return

    markup = nav_footer_keyboard(refresh="nav:cidr")
    await send_or_edit(ctx, text, markup=markup, message_id=message_id)
