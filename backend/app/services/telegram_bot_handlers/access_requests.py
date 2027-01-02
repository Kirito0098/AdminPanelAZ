"""Telegram bot: заявки на доступ (Task 10) и приём чеков (Task 11).

Все взаимодействия — только в личном чате (chat.id == from.id). Карточки заявок
отправляются только в личные чаты админов (их telegram_id), callback_data —
только id заявки (ar:a:{id}, ar:r:{id}, ar:e30:{id}, ar:e60:{id}, ar:ec:{id}),
никогда ссылки на портал.
"""

from __future__ import annotations

import logging
import secrets
from datetime import timedelta

from app.services import shared_state
from html import escape

from sqlalchemy.orm import Session

from app.models import User, UserAccessRequest
from app.services.rate_limit.sliding_window import RateLimitExceeded
from app.services.telegram_api import edit_message_reply_markup, send_message
from app.services.telegram_bot_handlers.base import (
    BotContext,
    inline_button,
    inline_keyboard,
    is_admin,
    panel_root_url,
)
from app.services import telegram_bot_i18n as i18n
from app.services.telegram_bot_handlers.ui import send_or_edit

logger = logging.getLogger(__name__)
from app.services.user_access_requests import (
    REQUEST_TYPE_LABELS,
    _admin_request_keyboard,
    _admin_request_text,
    pending_guest_request,
    pending_requests,
    AlreadyDecided,
    AlreadyHasAccess,
    AlreadyPending,
    Banned,
    CooldownActive,
    NotBound,
    PresetRequired,
    ReceiptMustBePhoto,
    RequestsClosed,
    TelegramAlreadyBound,
    attach_receipt_from_update,
    decide_access_request_async,
    send_receipt_card_to_admins,
    submit_access_request,
)

SETTING_BOT_TOKEN = "telegram_bot_token"


async def _reply(ctx: BotContext, text: str) -> None:
    """Ответ сообщением: на нажатие кнопки бот уже ответил, второй ответ Telegram не показывает."""
    await send_message(ctx.bot_token, ctx.chat_id, escape(text, quote=False))


def _panel_request_markup(ctx: BotContext, request_id: int) -> dict | None:
    """Кнопка-ссылка на заявку в панели (если известен публичный адрес Mini App)."""
    root = panel_root_url(ctx.mini_app_url)
    if not root.startswith(("http://", "https://")):
        return None
    return inline_keyboard(
        [[inline_button(i18n.BTN_OPEN_REQUEST_PANEL, url=f"{root}/users?request={request_id}")]]
    )


async def _send_open_in_panel(ctx: BotContext, request_id: int, text: str | None = None) -> None:
    await send_message(
        ctx.bot_token,
        ctx.chat_id,
        text or i18n.REQUEST_OPEN_IN_PANEL.format(request_id=request_id),
        reply_markup=_panel_request_markup(ctx, request_id),
    )


def _linked_keyboard(ctx: BotContext) -> dict | None:
    """Reply-клавиатура абонента (``None``, если Telegram не привязан к пользователю)."""
    if ctx.user is None:
        return None
    from app.services.telegram_bot_handlers.menu import build_reply_keyboard

    return build_reply_keyboard(ctx)


async def _submit_and_reply(
    ctx: BotContext,
    *,
    request_type: str,
    ok_text: str | None = None,
    user_id: int | None = None,
    requested_count: int = 1,
) -> UserAccessRequest | None:
    """Единая подача заявки и ответ на доменные ошибки.

    ``ok_text=None`` — успешный ответ отправляет вызывающий (карточка new_user).
    """
    try:
        request = submit_access_request(
            ctx.db,
            request_type=request_type,
            telegram_id=ctx.telegram_user_id,
            telegram_username=ctx.telegram_username or None,
            telegram_name=ctx.telegram_name or None,
            user_id=user_id,
            requested_count=requested_count,
        )
    except AlreadyHasAccess as exc:
        # Старая клавиатура «Запросить доступ» после одобрения: заявку не создаём,
        # а присылаем меню абонента — так кнопка «Запросить доступ» пропадает.
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            str(exc),
            reply_markup=_linked_keyboard(ctx),
        )
        return None
    except RequestsClosed as exc:
        await send_message(ctx.bot_token, ctx.chat_id, str(exc) or i18n.REQUESTS_CLOSED)
        return None
    except AlreadyPending as exc:
        await send_message(ctx.bot_token, ctx.chat_id, str(exc))
        return None
    except CooldownActive as exc:
        await send_message(ctx.bot_token, ctx.chat_id, str(exc))
        return None
    except Banned as exc:
        await send_message(ctx.bot_token, ctx.chat_id, str(exc) or i18n.REQUESTS_CLOSED)
        return None
    except NotBound:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_NEED_LINK)
        return None
    except TelegramAlreadyBound:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.REQUEST_E1)
        return None
    if ok_text is not None:
        await send_message(ctx.bot_token, ctx.chat_id, ok_text)
    return request


_PAGE_SIZE = 5


def _queue_page(ctx: BotContext, request_id: int) -> int:
    return pending_requests(ctx.db).filter(UserAccessRequest.id < request_id).count() // _PAGE_SIZE


async def handle_requests(ctx: BotContext, *, page: int, message_id: int | None) -> None:
    if not is_admin(ctx.user) or str(ctx.chat_id) != str(ctx.telegram_user_id):
        return
    size = _PAGE_SIZE
    queue = pending_requests(ctx.db).order_by(UserAccessRequest.id)
    items = queue.offset(page * size).limit(size + 1).all()
    if not items and page:
        page = 0
        items = queue.limit(size + 1).all()
    rows = []
    for item in items[:size]:
        name = item.telegram_name or item.telegram_username or item.telegram_id
        kind = REQUEST_TYPE_LABELS.get(item.request_type, item.request_type)
        label = f"№{item.id} · {kind} · {name[:25]}"
        rows.append([inline_button(label, callback_data=f"nav:request_card:{item.id}")])
    pager = []
    if page:
        pager.append(inline_button(i18n.BTN_PREV, callback_data=f"nav:requests:{page - 1}"))
    if len(items) > size:
        pager.append(inline_button(i18n.BTN_NEXT, callback_data=f"nav:requests:{page + 1}"))
    if pager:
        rows.append(pager)
    rows.append([inline_button(i18n.BTN_MENU_HOME, callback_data="nav:home"),
                 inline_button(i18n.BTN_REFRESH, callback_data=f"nav:requests:{page}")])
    title = i18n.REQUEST_QUEUE_TITLE if items else i18n.REQUEST_QUEUE_EMPTY
    await send_or_edit(ctx, title, markup=inline_keyboard(rows), message_id=message_id)


async def handle_request_card(ctx: BotContext, request_id: int, *, message_id: int | None) -> None:
    if not is_admin(ctx.user) or str(ctx.chat_id) != str(ctx.telegram_user_id):
        return
    item = pending_requests(ctx.db).filter_by(id=request_id).first()
    rows = []
    text = i18n.REQUEST_GONE
    if item is not None:
        text = _admin_request_text(ctx.db, item)
        markup = _admin_request_keyboard(ctx.db, item)
        if markup:
            rows.extend(markup["inline_keyboard"])
    rows.append([inline_button(i18n.BTN_REQUESTS, callback_data=f"nav:requests:{_queue_page(ctx, request_id)}")])
    await send_or_edit(ctx, text, markup=inline_keyboard(rows), message_id=message_id)


async def handle_request_access(ctx: BotContext) -> None:
    """«Запросить доступ» — новая заявка new_user (только если приём включён)."""
    from app.services.telegram_bot_handlers.menu import build_reply_keyboard

    if ctx.user is None and pending_guest_request(ctx.db, ctx.telegram_user_id):
        from app.services.telegram_bot_handlers.guest import handle_guest_action
        await handle_guest_action(ctx, "my_request")
        return
    request = await _submit_and_reply(ctx, request_type="new_user")
    if request is None:
        return
    from app.services.telegram_widgets import send_access_request_card

    keyboard = build_reply_keyboard(ctx)
    if await send_access_request_card(
        ctx.db,
        bot_token=ctx.bot_token,
        chat_id=ctx.chat_id,
        request=request,
        reply_markup=keyboard,
    ):
        return
    await send_message(ctx.bot_token, ctx.chat_id, i18n.REQUEST_SUBMITTED, reply_markup=keyboard)


async def handle_request_more_config(ctx: BotContext) -> None:
    """«Запросить ещё конфиг» — заявка add_config от привязанного пользователя."""
    if ctx.user is None:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.UNLINKED)
        return
    await _submit_and_reply(
        ctx,
        request_type="add_config",
        ok_text=i18n.REQUEST_MORE_SUBMITTED,
        user_id=ctx.user.id,
        requested_count=1,
    )


async def handle_pay_request(ctx: BotContext) -> None:
    from app.services.user_messages import leave_chat_mode

    if ctx.user is None or str(ctx.chat_id) != ctx.telegram_user_id:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CHAT_NEED_LINK)
        return
    leave_chat_mode(ctx.db, ctx.user)
    req = _pending_request(ctx, request_type="extend_access")
    if req is None:
        req = await _submit_and_reply(ctx, request_type="extend_access", user_id=ctx.user.id)
    if req is None:
        return
    if req.user_id != ctx.user.id or req.receipt_file_id:
        await _reply(ctx, i18n.RECEIPT_EXISTS if req.user_id == ctx.user.id else i18n.RECEIPT_STALE)
        return
    nonce = secrets.token_hex(8)
    shared_state.put_state("tg_receipt", ctx.telegram_user_id, {"id": req.id, "token": nonce},
                           ttl=timedelta(minutes=10))
    markup = inline_keyboard([[inline_button(i18n.BTN_RECEIPT_CANCEL, callback_data=f"receipt:cancel:{nonce}")]])
    await send_message(ctx.bot_token, ctx.chat_id, i18n.PAY_REQUEST_CREATED, reply_markup=markup)


def _record_receipt_in_chat(ctx: BotContext, req: UserAccessRequest, message: dict) -> None:
    """Фото чека попадает и в переписку «Сообщения», не только в заявку."""
    try:
        from app.services.user_messages import record_inbound

        user = (
            ctx.db.query(User)
            .filter(User.telegram_id == str(ctx.telegram_user_id))
            .first()
        )
        if user is None:
            return
        photo = message.get("photo") or []
        file_id = photo[-1].get("file_id") if photo else None
        record_inbound(
            ctx.db,
            user=user,
            text=f"📷 Чек по заявке №{req.id}",
            telegram_message_id=message.get("message_id"),
            attachment_file_id=file_id,
        )
    except Exception:  # noqa: BLE001 — переписка не должна ломать приём чека
        logger.warning("receipt chat record failed", exc_info=True)


def _pending_request(
    ctx: BotContext, *, request_type: str | None = None
) -> UserAccessRequest | None:
    query = pending_requests(ctx.db).filter(
        UserAccessRequest.telegram_id == ctx.telegram_user_id,
        UserAccessRequest.status == "pending",
    )
    if request_type is not None:
        query = query.filter(UserAccessRequest.request_type == request_type)
    return query.order_by(UserAccessRequest.id.desc()).first()


async def handle_request_photo(ctx: BotContext, message: dict) -> bool:
    """Фото от пользователя — приложить как чек к его pending-заявке. True — обработано."""
    req = _pending_request(ctx, request_type="extend_access")
    if req is None:
        if _pending_request(ctx) is not None:
            await send_message(ctx.bot_token, ctx.chat_id, i18n.RECEIPT_ONLY_FOR_EXTEND)
            return True
        return False
    photo = message.get("photo") or []
    if not photo or not photo[-1].get("file_id"):
        await _reply(ctx, i18n.RECEIPT_NOT_PHOTO)
        return True
    key = ctx.telegram_user_id
    draft = shared_state.get_state("tg_receipt", key)
    if (not draft or draft.get("id") != req.id or ctx.user is None or req.user_id != ctx.user.id
            or req.receipt_file_id or str(ctx.chat_id) != key):
        await _reply(ctx, i18n.RECEIPT_INACTIVE)
        return True
    if draft.get("file_id") or message.get("media_group_id"):
        await _reply(ctx, i18n.RECEIPT_ONE)
        return True
    nonce = secrets.token_hex(8)
    def stage(current):
        if current != draft:
            raise ValueError
        return dict(current, token=nonce, file_id=photo[-1]["file_id"], message_id=message.get("message_id"))

    try:
        shared_state.mutate_state("tg_receipt", key, stage, ttl=timedelta(minutes=10))
    except ValueError:
        await _reply(ctx, i18n.RECEIPT_STALE)
        return True
    markup = inline_keyboard([
        [inline_button(i18n.BTN_RECEIPT_SEND, callback_data=f"receipt:send:{nonce}")],
        [inline_button(i18n.BTN_RECEIPT_CANCEL, callback_data=f"receipt:cancel:{nonce}")],
    ])
    sent = await send_message(
        ctx.bot_token, ctx.chat_id, i18n.RECEIPT_CONFIRM.format(number=req.id),
        reply_markup=markup, reply_to_message_id=message.get("message_id"),
    )
    if not sent:
        await _reply(ctx, i18n.RECEIPT_INACTIVE)
    return True


async def handle_receipt_callback(ctx: BotContext, data: str, *, message_id: int | None) -> bool:
    _, _, payload = data.partition(":")
    action, _, token = payload.partition(":")
    key = ctx.telegram_user_id
    if ctx.user is None or str(ctx.chat_id) != key or action not in {"send", "cancel"}:
        return True
    draft = shared_state.get_state("tg_receipt", key)
    def consume(current):
        if not current or current != draft or current.get("token") != token:
            raise ValueError
        return {}

    try:
        shared_state.mutate_state("tg_receipt", key, consume, ttl=timedelta(seconds=1))
    except ValueError:
        await _reply(ctx, i18n.RECEIPT_STALE)
        return True
    if message_id:
        await edit_message_reply_markup(ctx.bot_token, ctx.chat_id, message_id, reply_markup={"inline_keyboard": []})
    if action == "cancel":
        await _reply(ctx, i18n.RECEIPT_CANCELLED)
        return True
    req = _pending_request(ctx, request_type="extend_access")
    if (not draft.get("file_id") or req is None or req.id != draft["id"] or req.user_id != ctx.user.id
            or req.receipt_file_id):
        await _reply(ctx, i18n.RECEIPT_STALE)
        return True
    message = {"message_id": draft["message_id"], "photo": [{"file_id": draft["file_id"]}]}
    try:
        req = attach_receipt_from_update(
            ctx.db,
            request_id=req.id,
            message=message,
            telegram_id=ctx.telegram_user_id,
        )
    except ReceiptMustBePhoto:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.RECEIPT_NOT_PHOTO)
        return True
    except RateLimitExceeded as exc:
        await send_message(ctx.bot_token, ctx.chat_id, exc.detail)
        return True
    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, str(exc))
        return True
    # Чек пришёл после карточки: у админов появляется фото-карточка с кнопками решения.
    await send_receipt_card_to_admins(ctx.db, req)
    _record_receipt_in_chat(ctx, req, message)
    await send_message(ctx.bot_token, ctx.chat_id, i18n.REQUEST_RECEIPT_OK)
    return True


async def handle_request_document(ctx: BotContext) -> bool:
    """Документ вместо чека у пользователя с pending-заявкой — нейтральный ответ."""
    req = _pending_request(ctx, request_type="extend_access")
    if req is None:
        if _pending_request(ctx) is not None:
            await send_message(ctx.bot_token, ctx.chat_id, i18n.RECEIPT_ONLY_FOR_EXTEND)
            return True
        return False
    await send_message(ctx.bot_token, ctx.chat_id, i18n.RECEIPT_NOT_PHOTO)
    return True


async def handle_admin_request_callback(
    ctx: BotContext,
    data: str,
    *,
    message_id: int | None,
) -> bool:
    """Админские callback по заявке: ar:a:{id} / ar:r:{id} / ar:e30:{id} / ar:e60:{id} / ar:ec:{id}."""
    if not data.startswith("ar:"):
        return False
    # «Запросить продление у админа» из напоминания — доступно любому привязанному пользователю.
    if data == "ar:ext":
        if ctx.user is None:
            await send_message(ctx.bot_token, ctx.chat_id, i18n.UNLINKED)
            return True
        await handle_pay_request(ctx)
        return True
    if not is_admin(ctx.user):
        await _reply(ctx, i18n.ADMIN_NO_RIGHTS)
        return True
    from app.services.feature_guards import module_disabled_message
    from app.services.telegram_bot_handlers.menu import _action_visible

    parts = data.split(":")
    if len(parts) != 3 or not parts[2].isascii() or not parts[2].isdecimal() or len(parts[2]) > 18:
        return True
    if not _action_visible(ctx, "requests"):
        await _reply(ctx, module_disabled_message("user_provisioning"))
        return True
    action, request_id = parts[1], int(parts[2])
    db: Session = ctx.db
    admin: User = ctx.user
    request = pending_requests(db).filter_by(id=request_id).first()
    if request is None:
        if message_id is not None:
            await edit_message_reply_markup(
                ctx.bot_token, ctx.chat_id, message_id, reply_markup={"inline_keyboard": []}
            )
        await _reply(ctx, i18n.REQUEST_ALREADY_DECIDED)
        return True

    if action == "ec":
        if request.request_type != "extend_access":
            await _reply(ctx, "Это заявка не на продление")
            return True
        await send_message(ctx.bot_token, ctx.chat_id, i18n.REQUEST_EXTEND_CUSTOM_TEXT)
        await _send_open_in_panel(ctx, request_id)
        return True
    if action == "a" and request.request_type not in ("new_user", "add_config"):
        await _reply(ctx, "Это заявка не на выдачу конфига")
        return True
    if action in ("e30", "e60") and request.request_type != "extend_access":
        await _reply(ctx, "Это заявка не на продление")
        return True
    if action == "r":
        rows = [
            [inline_button(label, callback_data=f"ar:{code}:{request_id}")]
            for code, label in i18n.REJECT_REASONS.items()
            if code != "payment" or request.request_type == "extend_access"
        ]
        rows.append([inline_button(i18n.BTN_BACK_REQUEST, callback_data=f"nav:request_card:{request_id}")])
        if message_id:
            await edit_message_reply_markup(ctx.bot_token, ctx.chat_id, message_id, reply_markup={"inline_keyboard": []})
        await send_message(ctx.bot_token, ctx.chat_id, i18n.REJECT_PROMPT.format(number=request_id),
                           reply_markup=inline_keyboard(rows))
        return True
    if action not in ("a", "e30", "e60") and action not in i18n.REJECT_REASONS:
        return True

    approve = action in ("a", "e30", "e60")
    days = 30 if action == "e30" else 60 if action == "e60" else None
    page = _queue_page(ctx, request_id)
    try:
        decided = await decide_access_request_async(
            db,
            request_id=request_id,
            admin=admin,
            approve=approve,
            days=days,
            reason=None if action == "other" else i18n.REJECT_REASONS.get(action),
        )
    except AlreadyDecided:
        if message_id is not None:
            await edit_message_reply_markup(
                ctx.bot_token, ctx.chat_id, message_id, reply_markup={"inline_keyboard": []}
            )
        await _reply(ctx, i18n.REQUEST_ALREADY_DECIDED)
        return True
    except PresetRequired:
        await _send_open_in_panel(ctx, request_id, i18n.REQUEST_NEED_PRESET)
        return True
    except TelegramAlreadyBound as exc:
        # E1: администратору — чёткий admin_detail (и только ему), заявляющему — нейтральный текст.
        await _reply(ctx, exc.admin_detail)
        try:
            await send_message(ctx.bot_token, str(request.telegram_id), i18n.REQUEST_E1)
        except Exception:  # noqa: BLE001 — уведомление requester'а не ломает решение
            logger.warning(
                "already-bound notify failed for request %s", request_id, exc_info=True
            )
        return True
    except ValueError as exc:
        await _reply(ctx, str(exc))
        return True

    if decided is None:
        await _reply(ctx, i18n.REQUEST_ALREADY_DECIDED)
        return True
    if message_id:
        await edit_message_reply_markup(ctx.bot_token, ctx.chat_id, message_id, reply_markup={"inline_keyboard": []})
    result = i18n.DECISION_APPROVE if approve else i18n.DECISION_REJECT
    markup = inline_keyboard([[inline_button(i18n.BTN_REQUESTS, callback_data=f"nav:requests:{page}")]])
    await send_message(ctx.bot_token, ctx.chat_id, i18n.DECISION_RESULT.format(number=request_id, result=result),
                       reply_markup=markup)
    return True
