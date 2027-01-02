"""Guest onboarding and confirmation-bound cancellation of a personal request."""

import logging
from html import escape

from app.models import UserAccessRequest
from app.services import telegram_bot_i18n as i18n
from app.services import telegram_bot_i18n_guest as copy
from app.services import user_access_requests as requests
from app.services.telegram_api import send_message
from app.services.telegram_bot_handlers.base import BotContext, inline_button, inline_keyboard
from app.services.telegram_bot_handlers.ui import confirm_button, send_or_edit, take_confirmation

logger = logging.getLogger(__name__)


def welcome_text(ctx: BotContext) -> str:
    item = requests.guest_request(ctx.db, ctx.telegram_user_id)
    status = requests.guest_request_status(item)
    lines = [copy.WELCOME]
    if status != "none":
        lines.append(copy.STATUS.get(status, copy.STATUS["none"]))
    if reason := copy.rejection_reason(item):
        lines.append(escape(reason))
    if status != "pending":
        lines.append(copy.OPEN if requests._accept_requests(ctx.db) else copy.CLOSED)
    return "\n\n".join([*lines, copy.LINK])


async def _refresh_after_cancel(ctx: BotContext, request_id: int) -> None:
    from app.services.telegram_widgets import refresh_access_request_cards

    try:
        item = ctx.db.get(UserAccessRequest, request_id)
        if item and item.admin_message_refs:
            await requests.sync_admin_request_messages(
                ctx.db, item, text=copy.ADMIN_CANCELLED.format(number=request_id)
            )
    except Exception:  # noqa: BLE001 — cancellation is committed, still update applicant widgets
        logger.warning("Could not refresh admin request %s", request_id, exc_info=True)
    finally:
        ctx.db.rollback()
    try:
        await refresh_access_request_cards(request_id)
    except Exception:  # noqa: BLE001 — widget refresh is best effort
        logger.warning("Could not refresh applicant request %s", request_id, exc_info=True)


async def handle_guest_action(
    ctx: BotContext, action: str, *, message_id: int | None = None, argument: int | None = None
) -> None:
    from app.services.telegram_bot_handlers.menu import build_reply_keyboard

    if ctx.user is not None or str(ctx.chat_id) != str(ctx.telegram_user_id):
        return
    if action == "confirm_cancel" and argument and 0 < argument < 2**63:
        if not await take_confirmation(ctx, f"nav:confirm_cancel:{argument}"):
            return
        if requests.cancel_guest_request(ctx.db, ctx.telegram_user_id, argument):
            await _refresh_after_cancel(ctx, argument)
            if message_id:
                await send_or_edit(ctx, copy.STATUS["cancelled"], message_id=message_id)
            next_step = copy.OPEN if requests._accept_requests(ctx.db) else copy.CLOSED
            if not message_id:
                next_step = copy.STATUS["cancelled"] + "\n" + next_step
            await send_message(ctx.bot_token, ctx.chat_id, next_step, reply_markup=build_reply_keyboard(ctx))
            return

    item = requests.guest_request(ctx.db, ctx.telegram_user_id)
    status = requests.guest_request_status(item)
    if action == "cancel_request" and item and item.id == argument and status == "pending":
        markup = inline_keyboard(
            [
                [inline_button(copy.NO, callback_data="nav:my_request")],
                [confirm_button(ctx, copy.YES, f"nav:confirm_cancel:{item.id}")],
            ]
        )
        await send_or_edit(ctx, copy.CONFIRM.format(number=item.id), markup=markup, message_id=message_id)
        return

    text = copy.STATUS.get(status, copy.STATUS["none"])
    if reason := copy.rejection_reason(item):
        text += "\n" + escape(reason)
    if item and item.created_at:
        text = copy.TITLE.format(number=item.id, date=item.created_at.strftime("%d.%m.%Y %H:%M")) + "\n" + text
    if action == "how_to_connect":
        text = welcome_text(ctx) + "\n\n" + copy.HOW
    rows = []
    if item and status == "pending":
        rows.append([inline_button(i18n.BTN_REFRESH, callback_data="nav:my_request")])
        rows.append([inline_button(copy.CANCEL, callback_data=f"nav:cancel_request:{item.id}")])
    elif requests._accept_requests(ctx.db):
        rows.append([inline_button(i18n.BTN_REQUEST_ACCESS, callback_data="nav:request_access")])
    elif action != "how_to_connect":
        text += "\n\n" + copy.CLOSED
    rows.append([inline_button(i18n.BTN_BIND, callback_data="nav:link_code")])
    rows.append([inline_button(i18n.BTN_MENU_HOME, callback_data="nav:home")])
    await send_or_edit(ctx, text, markup=inline_keyboard(rows), message_id=message_id)
