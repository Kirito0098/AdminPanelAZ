from __future__ import annotations

import logging
from html import escape

from app.services.telegram_api import send_message
from app.services.telegram_bot_data import build_dashboard_summary, build_server_status_block
from app.services.telegram_bot_handlers.base import BotContext, inline_button, is_admin, unlinked_message
from app.services.telegram_bot_handlers.ui import format_bot_timestamp, nav_footer_keyboard, send_or_edit
from app.services import telegram_bot_i18n as i18n
from app.services.traffic_limit import human_bytes
from app.services.user_closed_access import access_label
from app.services.user_traffic_limit import user_consumed_bytes

logger = logging.getLogger(__name__)


async def handle_status(ctx: BotContext, *, message_id: int | None = None) -> None:
    if ctx.user is None:
        await send_message(ctx.bot_token, ctx.chat_id, unlinked_message())
        return

    # Пользователь видит свою сводку доступа — как в hub-виде status.
    if not is_admin(ctx.user):
        from app.services.telegram_bot_data import list_user_configs

        configs_count = len(list_user_configs(ctx.db, ctx.user))
        text = i18n.STATUS_USER_BODY.format(
            title=i18n.STATUS_USER_TITLE,
            configs=configs_count,
            access=escape(access_label(ctx.user)),
        )
        if ctx.user.suspended_at is not None and ctx.user.suspend_reason_visible and ctx.user.suspend_reason:
            text += i18n.STATUS_USER_REASON.format(reason=escape(ctx.user.suspend_reason))
        if ctx.user.traffic_limit_bytes:
            text += i18n.STATUS_USER_TRAFFIC.format(
                used=human_bytes(user_consumed_bytes(ctx.user)) or "0 B",
                limit=human_bytes(ctx.user.traffic_limit_bytes),
            )
        await send_or_edit(
            ctx,
            text,
            markup=nav_footer_keyboard(refresh="nav:status"),
            message_id=message_id,
        )
        return

    try:
        summary = build_dashboard_summary(ctx.db, ctx.user)
    except Exception:  # noqa: BLE001 — ошибка узла не должна оставлять /status без ответа
        logger.warning("telegram status: dashboard summary failed", exc_info=True)
        await send_or_edit(
            ctx,
            i18n.STATUS_UNAVAILABLE,
            markup=nav_footer_keyboard(refresh="nav:status"),
            message_id=message_id,
        )
        return
    text = i18n.STATUS_BODY.format(
        title=i18n.STATUS_TITLE,
        node_name=escape(str(summary["node_name"])),
        total_configs=summary["total_configs"],
        connected_openvpn=summary["connected_openvpn"],
        connected_wireguard=summary["connected_wireguard"],
        server_ip=escape(str(summary["server_ip"] or "—")),
    )

    try:
        server_block = build_server_status_block(ctx.db)
    except Exception:  # noqa: BLE001 — блок ресурсов сервера необязателен для статуса
        logger.warning("telegram status: server status block failed", exc_info=True)
        server_block = ""
    if server_block:
        text += server_block

    text += i18n.STATUS_FOOTER.format(timestamp=format_bot_timestamp(summary["timestamp"]))

    markup = nav_footer_keyboard(
        refresh="nav:status",
        extra_rows=[[inline_button(i18n.BTN_MENU_CONFIGS, callback_data="nav:configs")]],
    )
    await send_or_edit(ctx, text, markup=markup, message_id=message_id)
