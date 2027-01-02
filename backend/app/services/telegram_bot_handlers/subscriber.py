"""Private, account-scoped subscriber menus for Telegram."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from html import escape
from typing import cast

from app.models import UserAccessRequest, UserRole
from app.services import telegram_bot_i18n as ui
from app.services import telegram_bot_i18n_subscriber as labels
from app.services import user_messages
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.protocols import protocol_label
from app.services.self_service import count_user_configs, get_user_config_quota_limit
from app.services.telegram_bot_data import list_user_configs, node_labels
from app.services.telegram_bot_handlers import configs
from app.services.telegram_bot_handlers.base import BotContext, inline_button, unlinked_message
from app.services.telegram_bot_handlers.ui import nav_footer_keyboard, send_or_edit
from app.services.telegram_profile_ui import file_button_label
from app.services.traffic_limit import human_bytes
from app.services.user_access_requests import PENDING_REQUEST_TTL_DAYS, REQUEST_TYPE_ADD_CONFIG, REQUEST_TYPE_EXTEND
from app.services.user_closed_access import access_label, closed_access_view
from app.services.user_traffic_limit import user_consumed_bytes
from app.services.vpn_install_instructions import InstallPlatform

_PAGE = 8
_ACTION = re.compile(
    r"access|devices|renew|support_history(?::[1-9][0-9]{0,17}(?::[12])?)?|"
    r"connect(?::(?:android|ios|windows|mac|linux)(?::(?:p[0-9]{1,6}|[1-9][0-9]{0,17}(?::[0-9]{1,4})?))?)?"
)


def is_subscriber_action(action: str) -> bool:
    return bool(_ACTION.fullmatch(action))


def _button(title: str, action: str) -> dict:
    return inline_button(title, callback_data=f"nav:{action}")


def _quota(ctx: BotContext) -> str:
    count = count_user_configs(ctx.db, ctx.user.id)
    limit = get_user_config_quota_limit(ctx.db, ctx.user)
    return (labels.QUOTA if limit else labels.NO_QUOTA).format(count=count, limit=limit)


def _access(ctx: BotContext, rows: list) -> str:
    user = ctx.user
    view = closed_access_view(user) or {}
    lines = [labels.ACCESS.format(state=access_label(user))]
    if view.get("reason"):
        lines.append(escape(view["reason"]))
    lines.append(_quota(ctx))
    limit = user.traffic_limit_bytes
    if limit:
        used = user_consumed_bytes(user)
        lines.append(
            labels.TRAFFIC.format(
                used=human_bytes(used), limit=human_bytes(limit), left=human_bytes(max(0, limit - used))
            )
        )
    else:
        lines.append(labels.NO_LIMIT)
    rows.append([_button(ui.BTN_RENEW, "renew"), _button(ui.BTN_DEVICES, "devices")])
    if get_feature_service().is_enabled("user_messaging"):
        rows.append([_button(ui.BTN_SUPPORT, "support_history")])
    return "\n".join(lines)


def _request_screen(ctx: BotContext, rows: list, *, renewal: bool) -> str:
    kind = REQUEST_TYPE_EXTEND if renewal else REQUEST_TYPE_ADD_CONFIG
    request = (
        ctx.db.query(UserAccessRequest)
        .filter_by(user_id=ctx.user.id, telegram_id=ctx.telegram_user_id, request_type=kind)
        .order_by(UserAccessRequest.id.desc())
        .first()
    )
    lines = [labels.RENEW.format(state=access_label(ctx.user))] if renewal else [labels.DEVICES, _quota(ctx)]
    pending = False
    if request:
        state = request.status
        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=PENDING_REQUEST_TTL_DAYS)
        if state == "pending" and request.created_at < cutoff:
            state = "expired"
        pending = state == "pending"
        if state in labels.REQUEST_STATES:
            lines.append(labels.REQUEST.format(number=request.id, state=labels.REQUEST_STATES[state]))
        if state == "rejected" and request.reject_reason:
            lines.append(escape(request.reject_reason))
    if renewal:
        if pending and request.receipt_file_id:
            lines.append(labels.RECEIVED)
        else:
            lines.append(labels.RECEIPT_HINT)
            rows.append([_button(ui.BTN_RECEIPT_SEND, "pay_request")])
        if get_feature_service().is_enabled("unlock_codes"):
            lines.append(labels.KEY_HINT)
            rows.append([_button(ui.BTN_RENEW_KEY, "redeem_unlock")])
    else:
        if get_feature_service().is_enabled("qr_downloads"):
            rows.append([_button(ui.BTN_CONNECT, "connect")])
        rows.append([_button(ui.BTN_MY_CONFIGS, "hub_configs")])
        if not pending:
            rows.append([_button(ui.BTN_ADD_DEVICE, "request_more_config")])
    rows.append([_button(ui.BTN_MY_ACCESS, "access")])
    return "\n\n".join(lines)


def _history(ctx: BotContext, rows: list, before: int | None, page: int = 0) -> str:
    messages = user_messages.list_messages(ctx.db, user_id=ctx.user.id, before_id=before, limit=6)
    lines = []
    earliest = None
    for message in reversed(messages):
        sender = labels.ME if message.direction == user_messages.DIRECTION_IN else labels.OPERATOR
        # Telegram counts UTF-16 units. Split before HTML escaping to preserve entities.
        body = message.text
        if not lines and len(body) > 1600:
            offset = 1600 * page
            if offset >= len(body):
                return labels.EMPTY
            if len(body) > offset + 1600:
                rows.append([_button(labels.CONTINUE, f"support_history:{message.id + 1}:{page + 1}")])
            body = body[offset : offset + 1600]
        text = f"<b>{sender}</b> · {message.created_at:%d.%m %H:%M} UTC\n{escape(body)}"
        if lines and (len(lines) >= 5 or sum(map(len, lines)) + len(text) > 1600):
            break
        earliest = message.id
        lines.append(text)
    rows.append([_button(labels.WRITE, "admin_chat")])
    if earliest is not None and len(messages) > len(lines):
        rows.append([_button(labels.OLDER, f"support_history:{earliest}")])
    if before:
        rows.append([_button(labels.LATEST, "support_history")])
    return "\n\n".join([f"<b>{labels.HISTORY}</b>", *reversed(lines or [labels.EMPTY])])


async def _connect(ctx: BotContext, parts: list[str], rows: list, message_id: int | None) -> str | None:
    if len(parts) == 1:
        choices = [_button(name, f"connect:{key}") for key, name in labels.PLATFORMS.items()]
        rows.extend(choices[i : i + 2] for i in range(0, len(choices), 2))
        return labels.CONNECT
    os = cast(InstallPlatform, parts[1])
    platform = labels.PLATFORMS[os]
    if len(parts) == 2 or parts[2].startswith("p"):
        candidates = list_user_configs(ctx.db, ctx.user)
        if not candidates:
            rows.append([_button(ui.BTN_DEVICES, "devices")])
            return ui.CONFIGS_NONE_USER
        page = min(int(parts[2][1:]) if len(parts) > 2 else 0, (len(candidates) - 1) // _PAGE)
        shown = candidates[page * _PAGE : (page + 1) * _PAGE]
        nodes = node_labels(ctx.db, {item.node_id for item in shown})
        for config in shown:
            node = nodes.get(config.node_id, str(config.node_id))
            name = f"{config.client_name} · {protocol_label(config.vpn_type.value)} · {node[:18]}"
            rows.append([_button(name, f"connect:{os}:{config.id}")])
        pager = []
        if page:
            pager.append(_button(ui.BTN_PREV, f"connect:{os}:p{page - 1}"))
        if (page + 1) * _PAGE < len(candidates):
            pager.append(_button(ui.BTN_NEXT, f"connect:{os}:p{page + 1}"))
        if pager:
            rows.append(pager)
        rows.append([_button(labels.OTHER_OS, "connect")])
        return labels.CHOOSE_PROFILE.format(platform=platform)
    config_id = int(parts[2])
    if len(parts) == 4:
        await configs.handle_config_file_send(
            ctx,
            config_id,
            int(parts[3]),
            message_id=message_id,
            install_platform=os,
        )
        return None
    config = await configs._get_accessible_config(ctx, config_id)
    if not config:
        return ui.CONFIG_NOT_FOUND_ID
    try:
        groups = configs._load_profile_groups(ctx, config)
    except configs._ConfigNodeError:
        return ui.CONFIG_NODE_UNAVAILABLE_USER
    for group in groups:
        for entry in group.files:
            protocol = protocol_label(entry.file.get("protocol")) or group.title
            label = f"{protocol} · {file_button_label(entry.file)}"
            rows.append([_button(label, f"connect:{os}:{config_id}:{entry.index}")])
    rows.append([_button(labels.OTHER_PROFILE, f"connect:{os}")])
    if not groups:
        return ui.CONFIG_FILE_NOT_FOUND
    return labels.CHOOSE_FILE.format(name=escape(config.client_name), platform=platform)


async def handle_subscriber_action(ctx: BotContext, action: str, *, message_id: int | None = None) -> None:
    if not is_subscriber_action(action) or str(ctx.chat_id) != ctx.telegram_user_id:
        return
    user = ctx.user
    if (
        not user
        or not user.is_active
        or user.provision_state == "pending_deletion"
        or user.telegram_id != ctx.telegram_user_id
    ):
        await send_or_edit(ctx, unlinked_message(), message_id=message_id)
        return
    if user.role != UserRole.user:
        await send_or_edit(ctx, labels.SUBSCRIBER_ONLY, message_id=message_id)
        return
    parts = action.split(":")
    root = parts[0]
    feature = {"support_history": "user_messaging", "connect": "qr_downloads"}.get(root)
    if feature and not get_feature_service().is_enabled(feature):
        await send_or_edit(ctx, module_disabled_message(feature), message_id=message_id)
        return
    rows = []
    if root == "connect":
        text = await _connect(ctx, parts, rows, message_id)
        if text is None:
            return
    elif root == "access":
        text = _access(ctx, rows)
    elif root == "support_history":
        text = _history(ctx, rows, int(parts[1]) if len(parts) > 1 else None, int(parts[2]) if len(parts) > 2 else 0)
    else:
        text = _request_screen(ctx, rows, renewal=root == "renew")
    markup = nav_footer_keyboard(
        refresh=f"nav:{root}" if root != "connect" else None, include_help=False, extra_rows=rows
    )
    ctx.db.commit()
    await send_or_edit(ctx, text, markup=markup, message_id=message_id)
