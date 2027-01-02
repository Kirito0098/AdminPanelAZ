from __future__ import annotations

from html import escape

from app.services import telegram_bot_i18n as i18n
from app.services.telegram_api import send_message
from app.services.telegram_bot_commands import refresh_start_commands
from app.services.telegram_bot_handlers.base import BotContext, inline_button, is_admin
from app.services.telegram_bot_handlers.fsm_reset import reset_user_flows
from app.services.telegram_bot_handlers.menu import build_more_inline_menu, build_reply_keyboard


async def handle_start(ctx: BotContext, *, payload: str | None = None, refresh_commands: bool = False) -> None:
    await _show_start(ctx, payload)
    # Navigation and /link also render this screen. Only a real /start refreshes commands.
    if not refresh_commands or ctx.user is None or str(ctx.chat_id) != ctx.telegram_user_id:
        return
    user = ctx.user
    if not user.is_active or user.provision_state == "pending_deletion" or user.telegram_id != ctx.telegram_user_id:
        return
    role = user.role
    ctx.db.commit()
    await refresh_start_commands(ctx.bot_token, ctx.telegram_user_id, role)


async def _show_start(ctx: BotContext, payload: str | None) -> None:
    reset_user_flows(ctx.telegram_user_id)
    if ctx.user is None and str(ctx.chat_id) == ctx.telegram_user_id:
        # Public links only navigate. Applying and cancelling both require a separate tap in chat.
        action = {
            "guest_access": "how_to_connect",
            "guest_status": "my_request",
            "guest_link": "link_code",
        }.get(payload)
        if action:
            from app.services.telegram_bot_handlers.menu import _dispatch_action

            await _dispatch_action(ctx, action)
            return
    if payload and payload.startswith("node_"):
        from app.services.telegram_bot_handlers.nodes import handle_node_detail

        raw_id = payload.removeprefix("node_")
        if (is_admin(ctx.user) and str(ctx.chat_id) == ctx.telegram_user_id and ctx.user.telegram_id == ctx.telegram_user_id
                and raw_id.isascii() and raw_id.isdecimal() and len(raw_id) <= 18 and int(raw_id) > 0):
            # handle_node_detail проверяет доступность модуля и наличие узла.
            await handle_node_detail(ctx, int(raw_id))
            return
    if payload == "chat":
        from app.services.telegram_bot_handlers.chat import handle_admin_chat

        await handle_admin_chat(ctx)
        return
    if payload == "add_device":
        from app.services.telegram_bot_handlers.subscriber import handle_subscriber_action

        # Show the existing confirmation screen. Opening a link must not submit a request.
        await handle_subscriber_action(ctx, "devices")
        return
    if payload == "pay":
        from app.services.telegram_bot_handlers.access_requests import handle_pay_request

        await handle_pay_request(ctx)
        return
    if ctx.user is not None:
        from app.services.user_messages import leave_chat_mode

        leave_chat_mode(ctx.db, ctx.user)
    from app.services.telegram_widgets import send_hub

    if await send_hub(
        ctx.db,
        bot_token=ctx.bot_token,
        chat_id=ctx.chat_id,
        telegram_id=ctx.telegram_user_id,
        reply_markup=build_reply_keyboard(ctx),
    ):
        return
    if ctx.user is None:
        from app.services.telegram_bot_handlers.guest import welcome_text

        text = welcome_text(ctx)
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            text,
            reply_markup=build_reply_keyboard(ctx),
        )
        return

    if is_admin(ctx.user):
        from app.services.telegram_bot_handlers.operator_menu import operator_summary

        text, _ = operator_summary(ctx)
    else:
        from app.services.user_closed_access import access_label

        text = i18n.START_LINKED.format(username=escape(ctx.user.username), access=access_label(ctx.user))
    await send_message(
        ctx.bot_token,
        ctx.chat_id,
        text,
        reply_markup=build_reply_keyboard(ctx),
    )
    # Виджеты недоступны (например, INPUT_MEDIA_WIDGET_NOT_ALLOWED) — не теряем
    # действия, которые переехали в hub: показываем их inline-меню.
    fallback_menu = build_more_inline_menu(ctx)
    if ctx.mini_app_url:
        fallback_menu["inline_keyboard"].append(
            [inline_button(i18n.BTN_OPEN_MINI_APP, web_app_url=ctx.mini_app_url)]
        )
    await send_message(
        ctx.bot_token,
        ctx.chat_id,
        i18n.MENU_MORE_TITLE,
        reply_markup=fallback_menu,
    )
