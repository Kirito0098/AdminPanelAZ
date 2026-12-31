"""Режим переписки абонента с администратором (модуль user_messaging)."""

from __future__ import annotations

from html import escape
from secrets import token_hex

from starlette.concurrency import run_in_threadpool

from app.services import telegram_bot_i18n as i18n
from app.services import telegram_bot_i18n_admin as labels
from app.services import user_messages as chat_service
from app.services.feature_guards import get_feature_service
from app.services.telegram_api import edit_message_reply_markup, send_message, send_message_result
from app.services.telegram_bot_handlers.base import BotContext, inline_button, inline_keyboard, is_admin
from app.services.telegram_bot_handlers.menu import build_reply_keyboard
from app.services.telegram_bot_handlers.ui import (
    confirm_button,
    nav_footer_keyboard,
    role_label,
    send_or_edit,
    take_confirmation,
)
from app.models import User, UserRole
from app.services.user_message_notify import notify_admins_new_message


def chat_available() -> bool:
    return get_feature_service().is_enabled("user_messaging")


_INBOX_PAGE_SIZE = 6


async def _inbox_allowed(ctx: BotContext) -> bool:
    if str(ctx.chat_id) != str(ctx.telegram_user_id):
        return False
    if not is_admin(ctx.user):
        await send_message(ctx.bot_token, ctx.chat_id, i18n.ADMIN_ONLY)
        return False
    if not chat_available():
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_DISABLED)
        return False
    return True


async def handle_inbox(ctx: BotContext, *, message_id: int | None = None, page: int = 0) -> None:
    """Список диалогов. Просмотр очереди не меняет счётчики прочтения."""
    if not await _inbox_allowed(ctx):
        return
    if not 0 <= page <= (2**63 - 1) // _INBOX_PAGE_SIZE:
        page = 0
    threads = chat_service.list_threads(ctx.db, offset=page * _INBOX_PAGE_SIZE, limit=_INBOX_PAGE_SIZE + 1)
    if not threads and page:
        page = 0
        threads = chat_service.list_threads(ctx.db, limit=_INBOX_PAGE_SIZE + 1)
    lines = [i18n.INBOX_TITLE]
    rows = []
    for item in threads[:_INBOX_PAGE_SIZE]:
        name = item["username"]
        count = item["unread_count"]
        badge = f" · {count}" if count else ""
        preview = " ".join(item["last_text"].split())
        prefix = "↙" if item["last_direction"] == chat_service.DIRECTION_IN else "↗"
        excerpt = preview[:80] + ("…" if len(preview) > 80 else "")
        lines.append(f"<b>{escape(name)}</b>{badge} · {item['last_at']:%d.%m %H:%M} UTC\n{prefix} {escape(excerpt)}")
        rows.append([inline_button(f"{name}{badge}", callback_data=f"nav:thread:{item['user_id']}")])
    if not threads:
        lines.append(i18n.INBOX_EMPTY)
    pager = []
    if page:
        pager.append(inline_button(i18n.BTN_PREV, callback_data=f"nav:inbox:{page - 1}"))
    if len(threads) > _INBOX_PAGE_SIZE:
        pager.append(inline_button(i18n.BTN_NEXT, callback_data=f"nav:inbox:{page + 1}"))
    if pager:
        rows.append(pager)
    markup = nav_footer_keyboard(refresh=f"nav:inbox:{page}", include_help=False, extra_rows=rows)
    # Карточку ответа нельзя превращать в список с привязкой к старому получателю.
    if message_id is not None and chat_service.find_card(ctx.db, admin_chat_id=str(ctx.chat_id), message_id=message_id):
        message_id = None
    text = "\n\n".join(lines)
    if message_id is None:
        await send_message(ctx.bot_token, ctx.chat_id, text, reply_markup=markup)
    else:
        await send_or_edit(ctx, text, markup=markup, message_id=message_id)


async def handle_inbox_thread(ctx: BotContext, user_id: int, *, before_id: int | None = None) -> None:
    """Каждый диалог получает отдельное сообщение для Telegram Reply."""
    if not await _inbox_allowed(ctx):
        return
    target = ctx.db.get(User, user_id) if 0 < user_id < 2**63 else None
    if target is None or target.role != UserRole.user or target.provision_state == "pending_deletion":
        await send_message(ctx.bot_token, ctx.chat_id, i18n.INBOX_MISSING)
        return
    messages = chat_service.list_messages(ctx.db, user_id=user_id, limit=6, before_id=before_id)
    if not messages:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.INBOX_MISSING)
        return

    # Сначала самые свежие сообщения. Длинное делим без потери текста,
    # остальные доступны через курсор по ID, не зависящий от новых ответов.
    budget = 1450
    parts: list[str] = []
    shown: list[int] = []
    name = escape(target.username)
    for message in reversed(messages[-5:]):
        if parts and len(message.text) > budget:
            break
        incoming = message.direction == chat_service.DIRECTION_IN
        sender = name if incoming else role_label("admin")
        body = message.text
        parts.append(f"<b>{sender}</b> · {message.created_at:%d.%m %H:%M} UTC\n")
        if incoming and not message.attachment_file_id:
            shown.append(message.id)
        budget -= len(body)
        if budget < 0:
            break
        parts[-1] += escape(body)

    rows = [[inline_button(labels.BTN_TEMPLATES, callback_data=f"ib:templates:{user_id}")]]
    if len(parts) < len(messages):
        oldest = messages[-len(parts)].id
        rows.append([inline_button(labels.BTN_HISTORY, callback_data=f"ib:before:{user_id}:{oldest}")])
    header = f"{i18n.INBOX_TITLE} · <b>{name}</b>"
    if budget < 0:
        body = messages[-1].text
        pages = [parts[0] + escape(body[i : i + 1450]) for i in range(0, len(body), 1450)]
    else:
        pages = ["\n\n".join(reversed(parts))]
    for index, content in enumerate(pages):
        text = "\n\n".join([header, content, i18n.INBOX_REPLY_HINT])
        sent = await send_message_result(
            ctx.bot_token, ctx.chat_id, text, reply_markup=inline_keyboard(rows) if index == len(pages) - 1 else None
        )
        message_id = (sent or {}).get("message_id")
        if type(message_id) is not int or message_id <= 0:
            return
        chat_service.record_card(ctx.db, admin_chat_id=str(ctx.chat_id), message_id=message_id, user_id=user_id)
    if shown:
        chat_service.mark_read(ctx.db, user_id=user_id, ids=shown)


async def handle_inbox_callback(ctx: BotContext, data: str) -> bool:
    if not data.startswith("ib:"):
        return False
    if not await _inbox_allowed(ctx):
        return True
    parts = data.split(":")
    if len(parts) < 3 or not parts[2].isascii() or not parts[2].isdecimal() or len(parts[2]) > 18:
        return True
    user_id = int(parts[2])
    if parts[1] == "before" and len(parts) == 4:
        if parts[3].isascii() and parts[3].isdecimal() and len(parts[3]) <= 18:
            await handle_inbox_thread(ctx, user_id, before_id=int(parts[3]))
        return True
    target = ctx.db.get(User, user_id)
    if (
        target is None
        or target.role != UserRole.user
        or target.provision_state == "pending_deletion"
        or not chat_service.list_messages(ctx.db, user_id=user_id, limit=1)
    ):
        await send_message(ctx.bot_token, ctx.chat_id, i18n.INBOX_MISSING)
        return True
    name = escape(target.username)
    if parts[1] == "templates" and len(parts) == 3:
        rows = [
            [inline_button(label, callback_data=f"ib:preview:{user_id}:{i}")]
            for i, (label, _) in enumerate(labels.TEMPLATES)
        ]
        await send_message(
            ctx.bot_token, ctx.chat_id, f"{labels.BTN_TEMPLATES} · <b>{name}</b>", reply_markup=inline_keyboard(rows)
        )
        return True
    if len(parts) < 4 or parts[3] not in {str(i) for i in range(len(labels.TEMPLATES))}:
        return True
    reply = labels.TEMPLATES[int(parts[3])][1]
    if parts[1] == "preview" and len(parts) == 4:
        key = f"ib:send:{user_id}:{parts[3]}:{token_hex(6)}"
        rows = [
            [confirm_button(ctx, labels.BTN_SEND, key)],
            [inline_button(i18n.BTN_BACK, callback_data=f"ib:templates:{user_id}")],
        ]
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            f"{labels.PREVIEW.format(name=name)}\n\n{escape(reply)}",
            reply_markup=inline_keyboard(rows),
        )
    elif parts[1] == "send" and len(parts) == 5 and await take_confirmation(ctx, data):
        await _reply_to_subscriber(ctx, target, reply)
    return True


async def handle_admin_chat(ctx: BotContext) -> None:
    """Вход в режим переписки: запоминаем время входа и просим написать."""
    if not chat_available():
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_DISABLED)
        return
    if ctx.user is None:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_NEED_LINK)
        return
    if ctx.user.role == UserRole.admin:
        await handle_inbox(ctx)
        return
    chat_service.enter_chat_mode(ctx.db, ctx.user)
    sent = await send_message_result(
        ctx.bot_token, ctx.chat_id, i18n.CHAT_ENTER, reply_markup=build_reply_keyboard(ctx)
    )
    # Reply-клавиатуру в Telegram можно свернуть (кнопка-иконка у поля ввода) — тогда
    # «Завершить» не видно. Дублируем её inline-кнопкой в самом сообщении.
    message_id = (sent or {}).get("message_id")
    if isinstance(message_id, int):
        await edit_message_reply_markup(
            ctx.bot_token,
            ctx.chat_id,
            message_id,
            reply_markup=inline_keyboard([[inline_button(i18n.BTN_CHAT_STOP, callback_data="nav:chat_stop")]]),
        )


async def handle_chat_stop(ctx: BotContext) -> None:
    """Выход из режима переписки."""
    if ctx.user is not None:
        chat_service.leave_chat_mode(ctx.db, ctx.user)
    await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_STOPPED, reply_markup=build_reply_keyboard(ctx))


async def handle_admin_card_reply(ctx: BotContext, message: dict) -> bool:
    """Ответ админа реплаем на карточку «новое сообщение» → абоненту."""
    if ctx.user is None or ctx.user.role != UserRole.admin:
        return False
    if not chat_available():
        return False
    reply = message.get("reply_to_message") or {}
    reply_id = reply.get("message_id")
    if not isinstance(reply_id, int):
        return False
    card = chat_service.find_card(ctx.db, admin_chat_id=str(ctx.chat_id), message_id=reply_id)
    if card is None:
        return False
    target = ctx.db.get(User, card.user_id)
    if target is None or target.role != UserRole.user or target.provision_state == "pending_deletion":
        await send_message(ctx.bot_token, ctx.chat_id, i18n.INBOX_MISSING)
        return True
    text = (message.get("text") or "").strip()
    if not text:
        return False
    limit = chat_service.MESSAGE_MAX_LEN - len(chat_service.REPLY_PREFIX) - 1
    if len(text) > limit:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_TOO_LONG)
        return True
    await _reply_to_subscriber(ctx, target, text)
    return True


async def _reply_to_subscriber(ctx: BotContext, target: User, text: str) -> None:
    if not await _inbox_allowed(ctx):
        return
    _, delivered, warning = await run_in_threadpool(
        chat_service.send_admin_reply, ctx.db, user=target, admin=ctx.user, text=text
    )
    confirm = (
        f"Отправлено абоненту {escape(target.username)}."
        if delivered
        else f"Сохранено, но не доставлено: {escape(warning or '')}"
    )
    await send_message(ctx.bot_token, ctx.chat_id, confirm)


async def handle_chat_text(ctx: BotContext, message: dict) -> bool:
    """Текст в режиме переписки → в чат админу.

    ``False`` — режим выключен или сообщение пустое: пусть решает обычная
    маршрутизация (меню, коды, «не понял»).
    """
    if ctx.user is None or ctx.user.role == UserRole.admin:
        return False
    if not chat_service.in_chat_mode(ctx.user):
        return False
    if not chat_available():
        chat_service.leave_chat_mode(ctx.db, ctx.user)
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_DISABLED)
        return True
    text = (message.get("text") or "").strip()
    if not text:
        # Фото, файлы, стикеры и прочие вложения в переписке не принимаем:
        # чек идёт через «Оплатить (чек)».
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_TEXT_ONLY)
        return True
    if len(text) > chat_service.MESSAGE_MAX_LEN:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_TOO_LONG)
        return True
    raw_id = message.get("message_id")
    stored = chat_service.record_inbound(
        ctx.db,
        user=ctx.user,
        text=text,
        telegram_message_id=raw_id if isinstance(raw_id, int) else None,
    )
    if stored is None:
        # Повторная доставка того же апдейта: молчим, чтобы не дублировать ответ.
        return True
    first_in_thread = chat_service.unread_for_user(ctx.db, user_id=ctx.user.id) == 1
    await notify_admins_new_message(ctx.db, user=ctx.user, message=stored, first_in_thread=first_in_thread)
    await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_SENT)
    return True
