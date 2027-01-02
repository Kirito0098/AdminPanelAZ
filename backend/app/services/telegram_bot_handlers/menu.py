"""Telegram bot main menu — Reply Keyboard, inline nav, and text/callback routing."""

from __future__ import annotations

import logging

from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.telegram_api import send_message
from app.services.telegram_bot_handlers.base import (
    BotContext,
    inline_button,
    inline_keyboard,
    is_admin,
    reply_button,
    reply_keyboard,
)
from app.services.telegram_bot_handlers.ui import send_or_edit
from app.services import telegram_bot_i18n as i18n
from app.services.telegram_bot_handlers.fsm_reset import reset_user_flows
from app.services.telegram_bot_handlers.menu_matrix import (
    ADMIN_ONLY_ACTIONS,
    OPERATOR_ACTIONS,
    action_available,
    module_key_for,
)
from app.services.user_access_requests import _accept_requests, pending_guest_request

_ADMIN_ACTIONS = ADMIN_ONLY_ACTIONS

# Что гостю (Telegram без привязки) разрешено текстом/кнопкой: навигация, /link и заявка.
_GUEST_ACTIONS = frozenset({"home", "help", "link_code", "request_access", "my_request", "how_to_connect", "cancel_request", "confirm_cancel"})

logger = logging.getLogger(__name__)



def _linked_user_menu_visible(ctx: BotContext) -> bool:
    return ctx.user is not None


def _menu_button_label(action: str) -> str:
    from app.services import telegram_bot_i18n_admin as admin_text

    return {
        "summary": admin_text.BTN_SUMMARY,
        "subscribers": admin_text.BTN_SUBSCRIBERS,
        "node_alerts": admin_text.BTN_ALERTS,
        "connect": i18n.BTN_CONNECT,
        "renew": i18n.BTN_RENEW,
        "devices": i18n.BTN_DEVICES,
        "support_history": i18n.BTN_SUPPORT,
        "home": i18n.BTN_MENU_HOME,
        "requests": i18n.BTN_REQUESTS,
        "inbox": i18n.BTN_INBOX,
        "status": i18n.BTN_MENU_STATUS,
        "configs": i18n.BTN_MENU_CONFIGS,
        "more": i18n.BTN_MENU_MORE,
        "traffic": i18n.BTN_MENU_TRAFFIC,
        "help": i18n.BTN_MENU_HELP,
        "settings": i18n.BTN_MENU_SETTINGS,
        "nodes": i18n.BTN_MENU_NODES,
        "cidr": i18n.BTN_MENU_CIDR,
        "warper": i18n.BTN_MENU_WARPER,
        "awg2": i18n.BTN_MENU_AWG2,
        "unlock": i18n.BTN_MENU_UNLOCK_CODES,
        "redeem_unlock": i18n.BTN_REDEEM_UNLOCK,
        "request_more_config": i18n.BTN_REQUEST_MORE_CONFIG,
        "portal": i18n.BTN_MENU_PORTAL,
        "admin_chat": i18n.BTN_MENU_ADMIN,
        "pay_request": i18n.BTN_PAY,
    }[action]


def _feature_on(key: str) -> bool:
    try:
        return get_feature_service().is_enabled(key)
    except Exception:  # noqa: BLE001 — раскладка меню не должна падать из-за тоглов
        logger.warning("menu: feature %s check failed", key, exc_info=True)
        return False


def _action_visible(ctx: BotContext, action: str) -> bool:
    """Действие доступно роли и включённым модулям (единая матрица с hub-виджетом)."""
    return action_available(action, is_admin=is_admin(ctx.user), feature_on=_feature_on)


def _more_menu_row_actions(ctx: BotContext) -> list[list[str]]:
    """Второстепенные разделы: у админа — модули, у абонента — свои действия."""
    if ctx.user is None:
        return [["home", "help"]]
    rows: list[list[str]] = []
    if is_admin(ctx.user):
        for group in (("requests", "inbox"), ("subscribers", "configs"), ("nodes", "node_alerts"), ("status", "traffic"), ("settings", "portal"),
                      ("cidr", "warper", "awg2"), ("unlock", "help")):
            if visible := [action for action in group if _action_visible(ctx, action)]:
                rows.append(visible)
        return rows
    for group in (("connect",), ("devices", "renew"), ("traffic", "portal"), ("support_history", "help")):
        if visible := [action for action in group if _action_visible(ctx, action)]:
            rows.append(visible)
    return rows


def build_linked_reply_keyboard(
    *, is_admin: bool = False, in_chat: bool = False
) -> dict:
    """Частые действия роли. Используется также после одобрения заявки."""
    if is_admin:
        from app.services import telegram_bot_i18n_admin as admin_text

        labels = [
            [i18n.BTN_REQUESTS if _feature_on("user_provisioning") else None,
             i18n.BTN_INBOX if _feature_on("user_messaging") else None],
            [admin_text.BTN_SUBSCRIBERS if _feature_on("user_provisioning") else None, i18n.BTN_MENU_CONFIGS],
            [i18n.BTN_MENU_NODES if _feature_on("nodes") else None, admin_text.BTN_SUMMARY],
            [i18n.BTN_MENU_HUB, i18n.BTN_MENU_SETTINGS],
        ]
    else:
        support = i18n.BTN_SUPPORT if _feature_on("user_messaging") else i18n.BTN_MENU_HELP
        labels = [
            [i18n.BTN_CONNECT if _feature_on("qr_downloads") else None],
            [i18n.BTN_MY_CONFIGS, i18n.BTN_MY_ACCESS],
            [i18n.BTN_RENEW, i18n.BTN_CHAT_STOP if in_chat else support],
            [i18n.BTN_MENU_HUB, i18n.BTN_MENU_TRAFFIC],
        ]
    rows = [[reply_button(label) for label in pair if label] for pair in labels if any(pair)]
    return reply_keyboard(
        rows,
        placeholder=(
            i18n.MENU_KEYBOARD_PLACEHOLDER if is_admin else i18n.MENU_KEYBOARD_PLACEHOLDER_USER
        ),
    )


def build_reply_keyboard(ctx: BotContext) -> dict:
    if not _linked_user_menu_visible(ctx):
        rows = [[reply_button(i18n.BTN_MENU_HUB), reply_button(i18n.BTN_MENU_HELP)]]
        if pending_guest_request(ctx.db, ctx.telegram_user_id):
            rows.append([reply_button(i18n.BTN_MY_REQUEST)])
        elif _accept_requests(ctx.db):
            rows.append([reply_button(i18n.BTN_REQUEST_ACCESS)])
        from app.services import telegram_bot_i18n_guest as guest_text
        rows.append([reply_button(i18n.BTN_BIND)])
        rows.append([reply_button(guest_text.BTN_HOW)])
        return reply_keyboard(rows, placeholder=i18n.MENU_KEYBOARD_PLACEHOLDER_GUEST)

    return build_linked_reply_keyboard(
        is_admin=is_admin(ctx.user),
        in_chat=ctx.user.chat_mode_since is not None,
    )


def guest_action_allowed(ctx: BotContext, action: str) -> bool:
    """Гость (без привязки) может только навигацию, /link и заявку на доступ."""
    if action not in _GUEST_ACTIONS:
        return False
    return action != "request_access" or _accept_requests(ctx.db)


def guest_text_allowed(ctx: BotContext, text: str) -> bool:
    """Подпись пункта меню из безопасного набора гостя."""
    action = i18n.MENU_ACTIONS.get((text or "").strip())
    return bool(action) and guest_action_allowed(ctx, action)


async def send_guest_unlinked(ctx: BotContext) -> None:
    """Единый ответ гостю на всё недоступное: приглашение привязать аккаунт."""
    await send_message(
        ctx.bot_token,
        ctx.chat_id,
        i18n.UNLINKED,
        reply_markup=build_reply_keyboard(ctx),
    )


def build_more_inline_menu(ctx: BotContext) -> dict:
    rows = [
        [inline_button(_menu_button_label(action), callback_data=f"nav:{action}") for action in spec_row]
        for spec_row in _more_menu_row_actions(ctx)
    ]
    return inline_keyboard(rows)


async def handle_more_menu(ctx: BotContext, *, message_id: int | None = None) -> None:
    await send_or_edit(
        ctx,
        i18n.MENU_MORE_TITLE,
        markup=build_more_inline_menu(ctx),
        message_id=message_id,
    )


async def _open_hub_view(ctx: BotContext, view: str) -> bool:
    """Открыть hub на нужном виде; False — тоггл выключен или sendWidget упал."""
    from app.services.telegram_widgets import send_hub

    return await send_hub(
        ctx.db,
        bot_token=ctx.bot_token,
        chat_id=ctx.chat_id,
        telegram_id=ctx.telegram_user_id,
        reply_markup=build_reply_keyboard(ctx),
        view=view,
    )


async def _dispatch_action(ctx: BotContext, action: str, *, message_id: int | None = None, argument: int | None = None) -> None:
    if ctx.user is None and not guest_action_allowed(ctx, action):
        await send_guest_unlinked(ctx)
        return
    if action in _ADMIN_ACTIONS and not is_admin(ctx.user):
        await send_message(ctx.bot_token, ctx.chat_id, i18n.ADMIN_ONLY)
        return
    if not _action_visible(ctx, action):
        await send_message(
            ctx.bot_token, ctx.chat_id, module_disabled_message(module_key_for(action))
        )
        return

    # Любая кнопка/навигация выводит из режима переписки (кроме входа в него).
    if action != "admin_chat" and ctx.user is not None:
        from app.services.user_messages import leave_chat_mode

        leave_chat_mode(ctx.db, ctx.user)

    from app.services.telegram_bot_handlers.subscriber import handle_subscriber_action, is_subscriber_action

    if action in {"my_request", "how_to_connect", "cancel_request", "confirm_cancel"}:
        if ctx.user is None:
            from app.services.telegram_bot_handlers.guest import handle_guest_action
            await handle_guest_action(ctx, action, message_id=message_id, argument=argument)
        else:
            from app.services.telegram_bot_handlers.start import handle_start
            await handle_start(ctx)
    elif action in OPERATOR_ACTIONS:
        from app.services.telegram_bot_handlers.operator_menu import handle_operator
        await handle_operator(ctx, action, message_id=message_id, argument=argument)
    elif action == "status" and not is_admin(ctx.user):
        await handle_subscriber_action(ctx, "access", message_id=message_id)
    elif is_subscriber_action(action):
        await handle_subscriber_action(ctx, action, message_id=message_id)
    elif action == "requests":
        if argument is None and await _open_hub_view(ctx, "requests"):
            return
        from app.services.telegram_bot_handlers.access_requests import handle_requests
        await handle_requests(ctx, page=argument or 0, message_id=message_id)
    elif action == "request_card" and argument:
        from app.services.telegram_bot_handlers.access_requests import handle_request_card
        await handle_request_card(ctx, argument, message_id=message_id)
    elif action == "inbox":
        from app.services.telegram_bot_handlers.chat import handle_inbox
        await handle_inbox(ctx, page=argument or 0, message_id=message_id)
    elif action == "thread" and argument:
        from app.services.telegram_bot_handlers.chat import handle_inbox_thread
        await handle_inbox_thread(ctx, argument)
    elif action == "more":
        if not await _open_hub_view(ctx, "more"):
            await handle_more_menu(ctx, message_id=message_id)
    elif action == "admin_chat":
        from app.services.telegram_bot_handlers.chat import handle_admin_chat

        await handle_admin_chat(ctx)
    elif action == "portal":
        from app.services.telegram_bot_handlers.portal import handle_portal

        await handle_portal(ctx)
    elif action == "chat_stop":
        from app.services.telegram_bot_handlers.chat import handle_chat_stop

        await handle_chat_stop(ctx)
    elif action == "pay_request":
        from app.services.telegram_bot_handlers.access_requests import handle_pay_request

        await handle_pay_request(ctx)
    elif action == "status":
        if not await _open_hub_view(ctx, "status"):
            from app.services.telegram_bot_handlers.status import handle_status

            await handle_status(ctx, message_id=message_id)
    elif action == "hub_configs":
        # Абоненту — вид «Конфиги» в hub; админу — полный список (у него все конфиги).
        from app.services.telegram_bot_handlers.configs import handle_configs

        if is_admin(ctx.user) or not await _open_hub_view(ctx, "configs"):
            await handle_configs(ctx, message_id=message_id)
    elif action == "hub_traffic":
        if not await _open_hub_view(ctx, "traffic"):
            from app.services.telegram_bot_handlers.traffic import handle_traffic

            await handle_traffic(ctx, message_id=message_id)
    elif action == "hub_nodes":
        if not await _open_hub_view(ctx, "nodes"):
            from app.services.telegram_bot_handlers.nodes import handle_nodes_root

            await handle_nodes_root(ctx, message_id=message_id)
    elif action == "configs":
        from app.services.telegram_bot_handlers.configs import handle_configs

        await handle_configs(ctx, message_id=message_id)
    elif action == "traffic":
        # Старые callback'и nav:traffic больше не шлют текстовый экран.
        if not await _open_hub_view(ctx, "traffic"):
            from app.services.telegram_bot_handlers.traffic import handle_traffic

            await handle_traffic(ctx, message_id=message_id)
    elif action == "help":
        if not await _open_hub_view(ctx, "help"):
            from app.services.telegram_bot_handlers.help import handle_help

            await handle_help(ctx, message_id=message_id)
    elif action == "home":
        from app.services.telegram_bot_handlers.start import handle_start

        await handle_start(ctx)
    elif action == "settings":
        from app.services.telegram_bot_handlers.settings import handle_settings_root

        await handle_settings_root(ctx, message_id=message_id)
    elif action == "nodes":
        from app.services.telegram_bot_handlers.nodes import handle_nodes_root

        await handle_nodes_root(ctx, message_id=message_id)
    elif action == "cidr":
        if not await _open_hub_view(ctx, "cidr"):
            from app.services.telegram_bot_handlers.cidr_status import handle_cidr_status

            await handle_cidr_status(ctx, message_id=message_id)
    elif action == "warper":
        if not await _open_hub_view(ctx, "warper"):
            from app.services.telegram_bot_handlers.warper_status import handle_warper_status

            await handle_warper_status(ctx, message_id=message_id)
    elif action == "awg2":
        if not await _open_hub_view(ctx, "awg2"):
            from app.services.telegram_bot_handlers.awg2_status import handle_awg2_status

            await handle_awg2_status(ctx, message_id=message_id)
    elif action == "unlock":
        from app.services.telegram_bot_handlers.unlock_codes import handle_unlock_codes_root

        await handle_unlock_codes_root(ctx, message_id=message_id)
    elif action == "request_access":
        from app.services.telegram_bot_handlers.access_requests import (
            handle_request_access,
        )

        await handle_request_access(ctx)
    elif action == "request_more_config":
        from app.services.telegram_bot_handlers.access_requests import (
            handle_request_more_config,
        )

        await handle_request_more_config(ctx)
    elif action == "redeem_unlock":
        if is_admin(ctx.user):
            await send_message(ctx.bot_token, ctx.chat_id, i18n.REDEEM_USER_ONLY)
            return
        if not get_feature_service().is_enabled("unlock_codes"):
            await send_message(ctx.bot_token, ctx.chat_id, i18n.UNLOCK_CODES_DISABLED)
            return
        from app.services.telegram_bot_handlers.user_renew import start_redeem_prompt

        await start_redeem_prompt(ctx.bot_token, str(ctx.chat_id))
    elif action == "link_code":
        if not await _open_hub_view(ctx, "link"):
            await send_message(ctx.bot_token, ctx.chat_id, i18n.REQUEST_LINK_HINT)


async def handle_menu_text(ctx: BotContext, text: str) -> bool:
    action = i18n.MENU_ACTIONS.get((text or "").strip())
    if not action:
        return False
    reset_user_flows(ctx.telegram_user_id)
    await _dispatch_action(ctx, action)
    return True


async def handle_menu_callback(ctx: BotContext, data: str, *, message_id: int | None) -> bool:
    if not data.startswith("nav:"):
        return False
    from app.services.telegram_bot_handlers.subscriber import is_subscriber_action

    raw_action = data[len("nav:") :]
    if is_subscriber_action(raw_action):
        reset_user_flows(ctx.telegram_user_id)
        await _dispatch_action(ctx, raw_action, message_id=message_id)
        return True
    action, separator, raw = raw_action.partition(":")
    argument = None
    if separator:
        if action not in {"requests", "inbox", "thread", "request_card", "cancel_request", "confirm_cancel", "subscriber", "extend30", "extend_confirm"}:
            return True
        if len(raw) > 18 or not raw.isascii() or not raw.isdecimal():
            return True
        argument = int(raw)
        if action in {"requests", "inbox"} and argument > 1_000_000:
            return True
    if not action:
        return True
    reset_user_flows(ctx.telegram_user_id, keep="extend" if action == "extend_confirm" else None)
    await _dispatch_action(ctx, action, message_id=message_id, argument=argument)
    return True
