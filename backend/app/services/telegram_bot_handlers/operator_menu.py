"""Сводка и поиск абонентов в личном чате администратора."""

from __future__ import annotations

from datetime import datetime, timedelta
from html import escape
from secrets import randbelow

from sqlalchemy import or_
from starlette.concurrency import run_in_threadpool

from app.models import Node, NodeStatus, User, UserRole
from app.services import telegram_bot_i18n as i18n
from app.services import telegram_bot_i18n_admin as labels
from app.services.action_log import log_action
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.shared_state import delete_state, get_state, pop_state, put_state
from app.services.telegram_bot_handlers.base import BotContext, inline_button, is_admin
from app.services.telegram_bot_handlers.ui import nav_footer_keyboard, send_or_edit
from app.services.user_access_extend import compute_extended_access_until
from app.services.user_access_requests import pending_requests
from app.services.user_messages import unread_total
from app.services.user_subscription import get_user_access_until, set_user_access_until

_SEARCH = "telegram_admin_search"
_EXTEND = "telegram_admin_extend"


def clear_search(telegram_user_id: str) -> None:
    delete_state(_SEARCH, str(telegram_user_id))


def clear_extension(telegram_user_id: str) -> None:
    delete_state(_EXTEND, str(telegram_user_id))


def _private_admin(ctx: BotContext) -> bool:
    return is_admin(ctx.user) and str(ctx.chat_id) == str(ctx.telegram_user_id)


def _subscribers(ctx: BotContext):
    return ctx.db.query(User).filter(User.role == UserRole.user, User.provision_state != "pending_deletion")


def _offline(ctx: BotContext):
    return ctx.db.query(Node).filter(Node.status == NodeStatus.offline)


def operator_summary(ctx: BotContext) -> tuple[str, list]:
    enabled = get_feature_service().is_enabled
    rows = []
    lines = [labels.SUMMARY]
    if enabled("user_provisioning"):
        lines.append(f"{labels.WAITING} · {pending_requests(ctx.db).count()}")
        rows.append([inline_button(i18n.BTN_REQUESTS, callback_data="nav:requests")])
        rows.append([inline_button(labels.BTN_SUBSCRIBERS, callback_data="nav:subscribers")])
    if enabled("user_messaging"):
        lines.append(f"{labels.UNREAD} · {unread_total(ctx.db)}")
        rows.append([inline_button(i18n.BTN_INBOX, callback_data="nav:inbox")])
    if enabled("nodes"):
        count = _offline(ctx).count()
        lines.append(f"{labels.OFFLINE} · {count}")
        if count:
            rows.append([inline_button(labels.BTN_ALERTS, callback_data="nav:node_alerts")])
        else:
            rows.append([inline_button(i18n.BTN_MENU_NODES, callback_data="nav:nodes")])
    return "\n".join(lines), rows


def _subscriber_card(ctx: BotContext, user_id: int, action: str) -> tuple[str, list]:
    key = str(ctx.telegram_user_id)
    if action == "extend_confirm":
        # В callback только одноразовый токен, абонент и срок хранятся на сервере.
        state = get_state(_EXTEND, key)
        if not state or state.get("token") != user_id or state["admin"] != ctx.user.id:
            return labels.EXPIRED, []
        if not pop_state(_EXTEND, f"{key}:{user_id}"):
            return labels.EXPIRED, []
        user_id = state["target"]
    else:
        clear_extension(key)
    user = _subscribers(ctx).filter(User.id == user_id).first()
    if not user:
        return labels.MISSING, []
    until = get_user_access_until(user)
    lines = [f"<b>{escape(user.username)}</b> · {labels.ID.format(id=user.id)}"]
    if user.telegram_id:
        lines.append(f"Telegram ID · <code>{escape(user.telegram_id)}</code>")
    lines.append(labels.UNTIL.format(date=f"{until:%d.%m.%Y %H:%M} UTC") if until else labels.UNLIMITED)
    rows = []
    if not user.is_active or user.suspended_at:
        lines.append(labels.SUSPENDED)
    elif until:
        # Не заменяем бессрочный доступ срочным. Повторный клик не продлевает дважды.
        if action == "extend30":
            new_until = compute_extended_access_until(until, 30)
            token = randbelow(9 * 10**17) + 10**17
            ttl = timedelta(minutes=3)
            put_state(_EXTEND, f"{key}:{token}", {"pending": True}, ttl=ttl)
            put_state(
                _EXTEND,
                key,
                {
                    "token": token,
                    "target": user.id,
                    "admin": ctx.user.id,
                    "name": user.username,
                    "until": until.isoformat(),
                    "new": new_until.isoformat(),
                },
                ttl=ttl,
            )
            lines.append(labels.CONFIRM_EXTEND.format(date=f"{new_until:%d.%m.%Y %H:%M} UTC"))
            rows.append([inline_button(labels.BTN_EXTEND, callback_data=f"nav:extend_confirm:{token}")])
            rows.append([inline_button(i18n.BTN_BACK, callback_data=f"nav:subscriber:{user.id}")])
        elif action == "extend_confirm":
            if state["name"] != user.username or state["until"] != until.isoformat():
                return labels.EXPIRED, []
            new_until = datetime.fromisoformat(state["new"])
            _, cascade = set_user_access_until(ctx.db, user, new_until, actor=ctx.user.username)
            log_action(
                ctx.db,
                action="user_extend",
                user_id=ctx.user.id,
                username=ctx.user.username,
                details=f"target={user.username} via=telegram",
                target_user_id=user.id,
            )
            lines[-1] = labels.EXTENDED.format(date=f"{new_until:%d.%m.%Y %H:%M} UTC")
            if cascade and cascade.get("warning"):
                lines.append(escape(str(cascade["warning"])))
        else:
            rows.append([inline_button(labels.BTN_EXTEND, callback_data=f"nav:extend30:{user.id}")])
    rows.append([inline_button(labels.BTN_SUBSCRIBERS, callback_data="nav:subscribers")])
    return "\n".join(lines), rows


async def handle_operator(
    ctx: BotContext, action: str, *, argument: int | None = None, message_id: int | None = None
) -> None:
    if not _private_admin(ctx):
        return
    enabled = get_feature_service().is_enabled
    rows = []
    refresh = None
    if action == "summary":
        text, rows = operator_summary(ctx)
        refresh = "nav:summary"
    elif action == "node_alerts":
        if not enabled("nodes"):
            text = module_disabled_message("nodes")
        else:
            nodes = _offline(ctx).order_by(Node.name).limit(10).all()
            text = labels.OFFLINE if nodes else labels.NO_ALERTS
            rows = [[inline_button(n.name[:60], callback_data=f"nd:{n.id}")] for n in nodes]
            rows.append([inline_button(i18n.BTN_MENU_NODES, callback_data="nav:nodes")])
            refresh = "nav:node_alerts"
    elif not enabled("user_provisioning"):
        text = module_disabled_message("user_provisioning")
    elif action == "subscribers":
        put_state(_SEARCH, ctx.telegram_user_id, {"admin": ctx.user.id}, ttl=timedelta(minutes=3))
        text = labels.SEARCH
    elif action in {"subscriber", "extend30", "extend_confirm"} and argument and 0 < argument < 2**63:
        text, rows = await run_in_threadpool(_subscriber_card, ctx, argument, action)
    else:
        return
    markup = nav_footer_keyboard(extra_rows=rows, refresh=refresh, include_help=False)
    await send_or_edit(ctx, text, markup=markup, message_id=message_id)


async def handle_search_text(ctx: BotContext, text: str) -> bool:
    if not _private_admin(ctx) or not text.strip() or text.startswith("/"):
        return False
    state = get_state(_SEARCH, ctx.telegram_user_id)
    if not state or state.get("admin") != ctx.user.id:
        return False
    if not get_feature_service().is_enabled("user_provisioning"):
        clear_search(ctx.telegram_user_id)
        await send_or_edit(ctx, module_disabled_message("user_provisioning"))
        return True
    query = text.strip().lstrip("@#")[:100]
    if not query:
        await send_or_edit(ctx, labels.SEARCH)
        return True
    conditions = [User.username.icontains(query, autoescape=True), User.telegram_id == query]
    if query.isascii() and query.isdecimal() and len(query) <= 18:
        conditions.append(User.id == int(query))
    matches = _subscribers(ctx).filter(or_(*conditions)).order_by(User.username).limit(9).all()
    rows = [
        [inline_button(f"{u.username[:34]} · №{u.id}", callback_data=f"nav:subscriber:{u.id}")] for u in matches[:8]
    ]
    label = labels.SEARCH_EMPTY if not matches else labels.SEARCH_MORE if len(matches) > 8 else labels.BTN_SUBSCRIBERS
    await send_or_edit(ctx, label, markup=nav_footer_keyboard(extra_rows=rows, include_help=False))
    return True
