"""Telegram bot update dispatcher."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.services.telegram_api import answer_callback_query, leave_chat
from app.services.telegram_bot_handlers.base import (
    BotContext,
    TelegramBotSettingsSnapshot,
    is_admin,
    load_telegram_bot_settings_snapshot,
    resolve_user,
)
from app.services.telegram_bot_handlers.configs import (
    handle_config,
)
from app.services.telegram_bot_handlers.link import handle_link
from app.services.telegram_bot_handlers.nodes import (
    handle_node_activate,
    handle_node_detail,
    handle_node_health,
    handle_nodes_root,
)
from app.services.telegram_bot_handlers.settings import (
    handle_settings_callback,
    handle_settings_root,
    handle_settings_text,
)
from app.services.telegram_bot_handlers.start import handle_start
from app.services.telegram_bot_handlers.menu import (
    _dispatch_action,
    guest_text_allowed,
    handle_menu_callback,
    handle_menu_text,
    send_guest_unlinked,
)
from app.services.telegram_bot_handlers.unlock_codes import (
    handle_unlock_codes_callback,
    handle_unlock_codes_root,
    handle_unlock_codes_text,
)
from app.services.telegram_bot_handlers.ui import handle_unknown_text, nav_footer_keyboard
from app.services.telegram_bot_handlers.inline import handle_chosen_inline_result, handle_inline_query
from app.services.telegram_bot_command_rate_limit import telegram_bot_command_rate_limit_service
from app.services import telegram_bot_i18n as i18n

logger = logging.getLogger(__name__)

_PUBLIC_COMMANDS = frozenset({"/start", "/help", "/link"})

# Гость может работать только со своей заявкой и общедоступной навигацией.
_GUEST_CALLBACK_ACTIONS = frozenset({"home", "help", "my_request", "how_to_connect", "link_code", "request_access"})

# Префиксы callback'ов, которые не должны выполняться у обычного пользователя.
# Fail-closed сеть: даже если хендлер забудет свою проверку, dispatch не пустит.
_ADMIN_CALLBACK_PREFIXES = ("st:", "uc:", "nodes:", "nd:", "ndh:", "nda:", "ar:", "ib:")


def _is_admin_callback(data: str) -> bool:
    """True for admin-only callback prefixes; ``ar:ext`` is a user renew request."""
    if data == "ar:ext":
        return False
    return data.startswith(_ADMIN_CALLBACK_PREFIXES)


def _is_shared_chat(chat: dict[str, Any]) -> bool:
    """Group/supergroup/channel: replies (configs, QR, links) would be visible to other members."""
    chat_type = chat.get("type")
    return chat_type is not None and chat_type != "private"


def _guest_callback_allowed(data: str) -> bool:
    """Гостю доступна навигация и работа только со своей заявкой."""
    action = data[len("nav:") :] if data.startswith("nav:") else data
    if data.startswith(("nav:cancel_request:", "nav:confirm_cancel:")):
        return True
    return action in _GUEST_CALLBACK_ACTIONS


def _parse_command(text: str) -> tuple[str, str]:
    raw = (text or "").strip()
    if not raw.startswith("/"):
        return "", ""
    parts = raw.split(maxsplit=1)
    command = parts[0].split("@")[0].lower()
    args = parts[1].strip() if len(parts) > 1 else ""
    return command, args


def _build_context(
    db: Session,
    *,
    chat_id: int | str,
    telegram_user_id: str,
    mini_app_url: str,
    settings: TelegramBotSettingsSnapshot | None = None,
    telegram_username: str = "",
    telegram_name: str = "",
) -> BotContext:
    snap = settings or load_telegram_bot_settings_snapshot(db)
    user = resolve_user(db, telegram_user_id)
    return BotContext(
        db=db,
        bot_token=snap.bot_token,
        chat_id=chat_id,
        telegram_user_id=telegram_user_id,
        user=user,
        settings=snap,
        mini_app_url=mini_app_url,
        telegram_username=telegram_username,
        telegram_name=telegram_name,
    )


def _profile_from_user(from_user: dict[str, Any]) -> tuple[str, str]:
    """Ник и отображаемое имя из Telegram ``from`` (пустые строки, если не пришло)."""
    username = str(from_user.get("username") or "").strip()
    name = " ".join(
        str(part).strip()
        for part in (from_user.get("first_name"), from_user.get("last_name"))
        if part
    ).strip()
    return username, name


async def _dispatch_command(ctx: BotContext, command: str, args: str) -> None:
    from app.services.telegram_bot_handlers.fsm_reset import reset_user_flows

    reset_user_flows(ctx.telegram_user_id)
    if command in _PUBLIC_COMMANDS:
        # Публичные команды тоже лимитируем: каждый /start пересоздаёт hub-виджет
        # и пишет в БД, а /help — дешёвый спам-вектор. Перебор — молча, без ответа.
        if telegram_bot_command_rate_limit_service.consume(ctx.db, ctx.telegram_user_id):
            return
        if command == "/start":
            await handle_start(ctx, payload=args.strip() or None, refresh_commands=True)
        elif command == "/help":
            await _dispatch_action(ctx, "help")
        else:
            await handle_link(ctx, args)
        return
    rate_error = telegram_bot_command_rate_limit_service.consume(ctx.db, ctx.telegram_user_id)
    if command == "/admin":
        if rate_error:
            if ctx.user is not None:
                from app.services.telegram_api import send_message

                await send_message(ctx.bot_token, ctx.chat_id, rate_error)
            return
        from app.services.telegram_bot_handlers.chat import handle_admin_chat

        await handle_admin_chat(ctx)
        return

    if ctx.user is None:
        if rate_error:
            return
        await send_guest_unlinked(ctx)
        return

    if rate_error:
        from app.services.telegram_api import send_message

        await send_message(ctx.bot_token, ctx.chat_id, rate_error)
        return

    if command in {"/requests", "/inbox"}:
        await _dispatch_action(ctx, command[1:])
    elif command == "/status":
        await _dispatch_action(ctx, "status")
    elif command == "/configs" or command == "/myconfigs":
        await _dispatch_action(ctx, "hub_configs")
    elif command == "/traffic":
        await _dispatch_action(ctx, "hub_traffic")
    elif command == "/portal":
        from app.services.telegram_bot_handlers.portal import handle_portal

        await handle_portal(ctx)
    elif command == "/config":
        await handle_config(ctx, args)
    elif command == "/settings":
        await handle_settings_root(ctx)
    elif command == "/unlock":
        await handle_unlock_codes_root(ctx)
    elif command == "/cidr":
        await _dispatch_action(ctx, "cidr")
    elif command == "/nodes":
        await _dispatch_action(ctx, "hub_nodes")
    elif command == "/warper":
        await _dispatch_action(ctx, "warper")
    elif command == "/awg2":
        await _dispatch_action(ctx, "awg2")
    else:
        from app.services.telegram_api import send_message

        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            i18n.UNKNOWN_COMMAND,
            reply_markup=nav_footer_keyboard(refresh=None, include_help=True, include_home=True),
        )


async def _dispatch_callback(ctx: BotContext, data: str, *, message_id: int | None) -> None:
    if data.startswith("receipt:"):
        from app.services.telegram_bot_handlers.access_requests import handle_receipt_callback
        await handle_receipt_callback(ctx, data, message_id=message_id)
        return
    if not data.startswith(("st:", "uc:", "nav:")):
        from app.services.telegram_bot_handlers.fsm_reset import reset_user_flows

        reset_user_flows(ctx.telegram_user_id)
    if _is_admin_callback(data) and not is_admin(ctx.user):
        from app.services.telegram_api import send_message

        await send_message(ctx.bot_token, ctx.chat_id, i18n.ADMIN_ONLY)
        return
    if data.startswith("ib:"):
        from app.services.telegram_bot_handlers.chat import handle_inbox_callback
        await handle_inbox_callback(ctx, data)
        return
    if data.startswith("ar:"):
        from app.services.telegram_bot_handlers.access_requests import (
            handle_admin_request_callback,
        )

        await handle_admin_request_callback(ctx, data, message_id=message_id)
        return
    if await handle_menu_callback(ctx, data, message_id=message_id):
        return
    if data.startswith("configs:"):
        from app.services.telegram_bot_handlers.configs import handle_configs, parse_configs_callback

        page, filter_key, node_id = parse_configs_callback(data)
        await handle_configs(ctx, page=page, filter_key=filter_key, node_id=node_id, message_id=message_id)
        return
    if data.startswith("cfgf:"):
        parts = data.split(":")
        config_id = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        file_index = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else -1
        filter_key = parts[3] if len(parts) > 3 else "all"
        from app.services.telegram_bot_handlers.configs import handle_config_file_send

        await handle_config_file_send(
            ctx, config_id, file_index, filter_key=filter_key, message_id=message_id
        )
        return
    if data.startswith("cfgg:"):
        parts = data.split(":")
        config_id = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        group_key = parts[2] if len(parts) > 2 else ""
        filter_key = parts[3] if len(parts) > 3 else "all"
        from app.services.telegram_bot_handlers.configs import handle_config_group_callback

        await handle_config_group_callback(
            ctx, config_id, group_key, filter_key=filter_key, message_id=message_id
        )
        return
    if data.startswith("cfg:"):
        from app.services.telegram_bot_handlers.configs import handle_config_callback, parse_config_callback

        config_id, filter_key = parse_config_callback(data)
        await handle_config_callback(ctx, config_id, filter_key=filter_key, message_id=message_id)
        return
    if data.startswith("st:"):
        await handle_settings_callback(ctx, data, message_id=message_id)
        return
    if data.startswith("uc:"):
        await handle_unlock_codes_callback(ctx, data, message_id=message_id)
        return
    if data.startswith("nodes:"):
        page = int(data.split(":", 1)[1]) if data.split(":", 1)[1].isdigit() else 0
        await handle_nodes_root(ctx, page=page, message_id=message_id)
        return
    if data.startswith("ndh:"):
        node_id = int(data.split(":", 1)[1]) if data.split(":", 1)[1].isdigit() else 0
        await handle_node_health(ctx, node_id, message_id=message_id)
        return
    if data.startswith("nda:"):
        node_id = int(data.split(":", 1)[1]) if data.split(":", 1)[1].isdigit() else 0
        await handle_node_activate(ctx, node_id, message_id=message_id)
        return
    if data.startswith("nd:"):
        node_id = int(data.split(":", 1)[1]) if data.split(":", 1)[1].isdigit() else 0
        await handle_node_detail(ctx, node_id, message_id=message_id)
        return


class TelegramBotService:
    async def handle_update(self, db: Session, update: dict[str, Any], *, mini_app_url: str) -> None:
        snap = load_telegram_bot_settings_snapshot(db)
        if not snap.interactive_enabled or not snap.bot_token:
            return

        my_chat_member = update.get("my_chat_member")
        if my_chat_member:
            await self._handle_my_chat_member(snap.bot_token, my_chat_member)
            return

        widget_query = update.get("widget_query")
        if widget_query:
            widget_user = str((widget_query.get("from") or {}).get("id") or "")
            if widget_user and telegram_bot_command_rate_limit_service.consume(db, widget_user):
                return
            from app.services.telegram_widgets import handle_widget_query

            await handle_widget_query(
                db, widget_query, bot_token=snap.bot_token, mini_app_url=mini_app_url
            )
            return

        callback = update.get("callback_query")
        if callback:
            await self._handle_callback(db, callback, mini_app_url=mini_app_url, settings=snap)
            return

        inline_query = update.get("inline_query")
        if inline_query:
            inline_user = str((inline_query.get("from") or {}).get("id") or "")
            if inline_user and telegram_bot_command_rate_limit_service.consume(db, inline_user):
                return
            await self._handle_inline_query(db, inline_query, mini_app_url=mini_app_url, settings=snap)
            return

        chosen = update.get("chosen_inline_result")
        if chosen:
            await self._handle_chosen_inline_result(db, chosen, mini_app_url=mini_app_url, settings=snap)
            return

        edited = update.get("edited_message")
        if edited:
            await self._handle_edited_message(db, snap.bot_token, edited)
            return

        message = update.get("message")
        if not message:
            return

        text = message.get("text") or ""
        command, args = _parse_command(text)

        from_user = message.get("from") or {}
        chat = message.get("chat") or {}
        # Stage 2 privacy: заявки и прочие сообщения бота — только личный чат,
        # и только когда chat.id == from.id (никогда не чужой/групповой id).
        if chat.get("type") != "private" or chat.get("id") != from_user.get("id"):
            return
        telegram_user_id = str(from_user.get("id", ""))
        chat_id = chat.get("id", telegram_user_id)
        if not telegram_user_id:
            return

        tg_username, tg_name = _profile_from_user(from_user)
        ctx = _build_context(
            db,
            chat_id=chat_id,
            telegram_user_id=telegram_user_id,
            mini_app_url=mini_app_url,
            settings=snap,
            telegram_username=tg_username,
            telegram_name=tg_name,
        )
        if not command:
            if text.strip() and ctx.user is None:
                # Гость: текстом доступны только безопасные пункты меню. Всё прочее —
                # тот же ответ, что у непубличной команды, и никакого FSM продления.
                from app.services.telegram_bot_handlers.user_renew import cancel_redeem_prompt

                cancel_redeem_prompt(telegram_user_id)
                if not guest_text_allowed(ctx, text):
                    await send_guest_unlinked(ctx)
                    return
            if text.strip():
                from app.services.telegram_bot_handlers.chat import handle_admin_card_reply

                if await handle_admin_card_reply(ctx, message):
                    return
            if text.strip() and await handle_menu_text(ctx, text):
                return
            if text.strip() and is_admin(ctx.user) and not message.get("reply_to_message"):
                from app.services.telegram_bot_handlers.operator_menu import handle_search_text
                if await handle_search_text(ctx, text):
                    return
            if text.strip() and await handle_settings_text(
                ctx, text, message_id=message.get("message_id")
            ):
                return
            if text.strip() and await handle_unlock_codes_text(ctx, text):
                return
            if text.strip():
                from app.services.telegram_bot_handlers.user_renew import try_handle_code_message

                if await try_handle_code_message(
                    db,
                    ctx.bot_token,
                    telegram_id=telegram_user_id,
                    text=text,
                ):
                    return
            # Режим переписки: текст уходит админу, вложения — подсказкой (чек через «Оплатить»).
            from app.services.telegram_bot_handlers.chat import handle_chat_text

            if await handle_chat_text(ctx, message):
                return
            if message.get("photo"):
                from app.services.telegram_bot_handlers.access_requests import (
                    handle_request_photo,
                )

                if await handle_request_photo(ctx, message):
                    return
            if message.get("document"):
                from app.services.telegram_bot_handlers.access_requests import (
                    handle_request_document,
                )

                if await handle_request_document(ctx):
                    return
            if text.strip():
                await handle_unknown_text(ctx)
            return

        await _dispatch_command(ctx, command, args)

    async def _handle_edited_message(self, db: Session, bot_token: str, message: dict[str, Any]) -> None:
        """Правка не выполняется повторно: команда или ответ админу уже обработаны."""
        from app.services import telegram_bot_i18n as i18n
        from app.services.telegram_api import send_message

        user_id = (message.get("from") or {}).get("id")
        chat = message.get("chat") or {}
        if not message.get("text") or chat.get("type") != "private" or not user_id or chat.get("id") != user_id:
            return
        if telegram_bot_command_rate_limit_service.consume(db, str(user_id)):
            return
        await send_message(bot_token, user_id, i18n.EDITED_MESSAGE_IGNORED)

    async def _handle_callback(
        self,
        db: Session,
        callback: dict[str, Any],
        *,
        mini_app_url: str,
        settings: TelegramBotSettingsSnapshot | None = None,
    ) -> None:
        snap = settings or load_telegram_bot_settings_snapshot(db)
        callback_id = str(callback.get("id", ""))
        data = str(callback.get("data") or "")
        from_user = callback.get("from") or {}
        message = callback.get("message") or {}
        telegram_user_id = str(from_user.get("id", ""))
        chat = message.get("chat") or {}
        chat_id = chat.get("id", telegram_user_id)
        message_id = message.get("message_id")

        if callback_id:
            await answer_callback_query(snap.bot_token, callback_id)

        if not data or not telegram_user_id or _is_shared_chat(chat):
            return
        # Stage 2 privacy 6.9: заявки и админские колбэки — только из личного чата,
        # когда chat.id == from.id (никогда не чужой/групповой id).
        if chat.get("id") != from_user.get("id"):
            return
        if telegram_bot_command_rate_limit_service.consume(db, telegram_user_id):
            return

        tg_username, tg_name = _profile_from_user(from_user)
        ctx = _build_context(
            db,
            chat_id=chat_id,
            telegram_user_id=telegram_user_id,
            mini_app_url=mini_app_url,
            settings=snap,
            telegram_username=tg_username,
            telegram_name=tg_name,
        )
        if ctx.user is None and not _guest_callback_allowed(data):
            from app.services.telegram_api import send_message
            from app.services.telegram_bot_handlers.base import unlinked_message

            await send_message(ctx.bot_token, ctx.chat_id, unlinked_message())
            return

        await _dispatch_callback(ctx, data, message_id=message_id)

    async def _handle_inline_query(
        self,
        db: Session,
        inline_query: dict[str, Any],
        *,
        mini_app_url: str,
        settings: TelegramBotSettingsSnapshot | None = None,
    ) -> None:
        from_user = inline_query.get("from") or {}
        telegram_user_id = str(from_user.get("id", ""))
        if not telegram_user_id:
            return

        tg_username, tg_name = _profile_from_user(from_user)
        ctx = _build_context(
            db,
            chat_id=telegram_user_id,
            telegram_user_id=telegram_user_id,
            mini_app_url=mini_app_url,
            settings=settings,
            telegram_username=tg_username,
            telegram_name=tg_name,
        )
        await handle_inline_query(ctx, inline_query)

    async def _handle_chosen_inline_result(
        self,
        db: Session,
        chosen: dict[str, Any],
        *,
        mini_app_url: str,
        settings: TelegramBotSettingsSnapshot | None = None,
    ) -> None:
        from_user = chosen.get("from") or {}
        telegram_user_id = str(from_user.get("id", ""))
        if not telegram_user_id:
            return

        tg_username, tg_name = _profile_from_user(from_user)
        ctx = _build_context(
            db,
            chat_id=telegram_user_id,
            telegram_user_id=telegram_user_id,
            mini_app_url=mini_app_url,
            settings=settings,
            telegram_username=tg_username,
            telegram_name=tg_name,
        )
        if ctx.user is None:
            return

        await handle_chosen_inline_result(ctx, chosen)

    async def _handle_my_chat_member(self, bot_token: str, my_chat_member: dict[str, Any]) -> None:
        """Leave groups/channels — configs must never be available outside private chats."""
        chat = my_chat_member.get("chat") or {}
        if not _is_shared_chat(chat):
            return
        new_status = str((my_chat_member.get("new_chat_member") or {}).get("status") or "")
        if new_status in {"left", "kicked"}:
            return
        chat_id = chat.get("id")
        if chat_id is None:
            return
        ok = await leave_chat(bot_token, chat_id)
        if ok:
            logger.info("Left non-private Telegram chat type=%s id=%s", chat.get("type"), chat_id)
        else:
            logger.warning("Failed to leave Telegram chat type=%s id=%s", chat.get("type"), chat_id)


telegram_bot_service = TelegramBotService()
