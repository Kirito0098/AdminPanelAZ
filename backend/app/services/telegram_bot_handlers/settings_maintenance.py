"""Telegram bot /settings → Maintenance section (Phase 3)."""

from __future__ import annotations

import json
from html import escape

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from app.models import Node, NodeStatus
from app.schemas import ServerRebootRequest, ServiceRestartRequest
from app.services import admin_maintenance_operations
from app.services import telegram_bot_i18n as i18n
from app.services.admin_action_context import actor_from_telegram_bot
from app.services.long_task_executor import run_long_task
from app.services.node_manager import get_active_node, is_vpn_node
from app.services.telegram_api import send_message
from app.services.telegram_bot_handlers.base import BotContext, inline_button, inline_keyboard
from app.services.telegram_bot_handlers.nodes import _list_nodes
from app.services.telegram_bot_handlers.settings import (
    _require_admin_ctx,
    _send_or_edit,
)
from app.services.telegram_bot_handlers.ui import confirm_button, take_confirmation

_REBOOT_STATUS_ICON = {
    NodeStatus.online: "🟢",
    NodeStatus.offline: "🔴",
    NodeStatus.unknown: "🟡",
}

VPN_SERVICES = (
    "openvpn-server@antizapret-udp",
    "openvpn-server@antizapret-tcp",
    "openvpn-server@vpn-udp",
    "openvpn-server@vpn-tcp",
    "wg-quick@antizapret",
    "wg-quick@vpn",
)


def _actor(ctx: BotContext):
    return actor_from_telegram_bot(ctx.user, ctx.telegram_user_id)


def _antizapret_path(ctx: BotContext) -> str:
    from app.services.node_manager import get_node_antizapret_path

    return str(get_node_antizapret_path(ctx.db))


def _format_maintenance_menu(ctx: BotContext) -> str:
    path = escape(_antizapret_path(ctx))
    return "\n\n".join(
        (
            i18n.MNT_TITLE,
            i18n.MNT_ANTIZAPRET_PATH_LINE.format(path=path),
            i18n.MNT_DANGER_NOTE,
        )
    )


def _maintenance_keyboard() -> dict:
    return inline_keyboard(
        [
            [inline_button(i18n.MNT_BTN_DOALL, callback_data="st:mnt:cfrm:doall")],
            [inline_button(i18n.MNT_BTN_RECREATE, callback_data="st:mnt:cfrm:recreate")],
            [inline_button(i18n.MNT_BTN_REBOOT, callback_data="st:mnt:reboot")],
            [inline_button(i18n.MNT_BTN_SERVICE, callback_data="st:mnt:svc")],
            [
                inline_button(i18n.BTN_REFRESH, callback_data="st:mnt"),
                inline_button(i18n.BTN_BACK_TO_SETTINGS, callback_data="st:root"),
            ],
        ]
    )


def _service_keyboard() -> dict:
    rows: list[list] = []
    for idx, name in enumerate(VPN_SERVICES):
        short = name.replace("openvpn-server@", "ovpn:").replace("wg-quick@", "wg:")
        if idx % 2 == 0:
            rows.append([])
        rows[-1].append(inline_button(short, callback_data=f"st:mnt:cfrm:rst:{idx}"))
    rows.append([inline_button(i18n.BTN_BACK, callback_data="st:mnt")])
    return inline_keyboard(rows)


def _get_node(db, node_id: int) -> Node | None:
    return db.query(Node).filter(Node.id == node_id).first()


def _reboot_nodes_keyboard(nodes: list[Node]) -> dict:
    rows: list[list] = []
    for node in nodes:
        status = node.status
        icon = _REBOOT_STATUS_ICON.get(status, "🟡")
        rows.append([inline_button(f"{icon} {node.name}", callback_data=f"st:mnt:reboot:n:{node.id}")])
    rows.append([inline_button(i18n.BTN_BACK, callback_data="st:mnt")])
    return inline_keyboard(rows)


async def _show_reboot_nodes(ctx: BotContext, *, message_id: int | None = None) -> None:
    nodes = [n for n in _list_nodes(ctx.db) if is_vpn_node(n)]
    if not nodes:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.MNT_NO_NODES)
        return
    await _send_or_edit(
        ctx,
        i18n.MNT_REBOOT_LIST,
        markup=_reboot_nodes_keyboard(nodes),
        message_id=message_id,
    )


async def _show_reboot_confirm(ctx: BotContext, node_id: int, *, message_id: int | None = None) -> None:
    node = _get_node(ctx.db, node_id)
    if not node:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.MNT_NODE_NOT_FOUND)
        return
    markup = inline_keyboard(
        [
            [
                inline_button(i18n.BTN_YES, callback_data=f"st:mnt:reboot:ask:{node_id}"),
                inline_button(i18n.BTN_CANCEL, callback_data="st:mnt"),
            ]
        ]
    )
    await _send_or_edit(
        ctx,
        i18n.MNT_REBOOT_CONFIRM.format(node_name=escape(node.name)),
        markup=markup,
        message_id=message_id,
    )


async def _show_reboot_execute_confirm(
    ctx: BotContext, node_id: int, *, message_id: int | None = None
) -> None:
    node = _get_node(ctx.db, node_id)
    if not node:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.MNT_NODE_NOT_FOUND)
        return
    markup = inline_keyboard(
        [
            [
                confirm_button(ctx, i18n.BTN_MNT_REBOOT_EXECUTE, callback_data=f"st:mnt:reboot:do:{node_id}"),
                inline_button(i18n.BTN_CANCEL, callback_data="st:mnt"),
            ]
        ]
    )
    await _send_or_edit(
        ctx,
        i18n.MNT_REBOOT_FINAL_CONFIRM.format(node_name=escape(node.name)),
        markup=markup,
        message_id=message_id,
    )


async def _schedule_reboot(ctx: BotContext, node_id: int) -> None:
    try:
        result = await run_long_task(
            admin_maintenance_operations.schedule_server_reboot,
            ctx.db,
            ServerRebootRequest(node_id=node_id, confirm="REBOOT"),
            _actor(ctx),
        )
        warning = f"\n⚠️ {result.warning}" if result.warning else ""
        markup = inline_keyboard(
            [[inline_button(i18n.MNT_BTN_REBOOT_CANCEL, callback_data=f"st:mnt:reboot:cancel:{result.reboot_id}")]]
        )
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            i18n.MNT_REBOOT_SCHEDULED.format(
                node_name=escape(result.node_name),
                delay_seconds=result.delay_seconds,
                warning=escape(warning),
                execute_at=escape(result.execute_at.isoformat()),
            ),
            reply_markup=markup,
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(detail)}")


def _node_line(node: Node) -> str:
    return i18n.MNT_NODE_LINE.format(node_name=escape(node.name))


async def _confirmed_active_node(ctx: BotContext, node_id_raw: str) -> Node | None:
    """The active node, unless it was switched after the question had named another one."""
    node = get_active_node(ctx.db)
    if node_id_raw == str(node.id):
        return node
    asked = _get_node(ctx.db, int(node_id_raw)) if node_id_raw.isdigit() else None
    await send_message(
        ctx.bot_token,
        ctx.chat_id,
        i18n.MNT_NODE_CHANGED.format(asked=escape(asked.name if asked else "—"), current=escape(node.name)),
    )
    return None


async def handle_settings_maintenance(ctx: BotContext, *, message_id: int | None = None) -> None:
    if not await _require_admin_ctx(ctx, feature="maintenance"):
        return
    await _send_or_edit(
        ctx,
        _format_maintenance_menu(ctx),
        markup=_maintenance_keyboard(),
        message_id=message_id,
    )


async def handle_maintenance_callback(ctx: BotContext, data: str, *, message_id: int | None) -> None:
    if not await _require_admin_ctx(ctx, feature="maintenance"):
        return

    rest = data[len("st:mnt") :].lstrip(":")

    if rest.startswith(("do:", "reboot:do:")) and not await take_confirmation(ctx, data):
        return

    try:
        if rest == "":
            await handle_settings_maintenance(ctx, message_id=message_id)
            return

        if rest == "svc":
            await _send_or_edit(
                ctx,
                i18n.MNT_SVC_TITLE,
                markup=_service_keyboard(),
                message_id=message_id,
            )
            return

        if rest == "cfrm:doall":
            node = get_active_node(ctx.db)
            markup = inline_keyboard(
                [
                    [
                        confirm_button(ctx, i18n.MNT_BTN_START, callback_data=f"st:mnt:do:doall:{node.id}"),
                        inline_button(i18n.BTN_CANCEL, callback_data="st:mnt"),
                    ]
                ]
            )
            await _send_or_edit(
                ctx,
                _node_line(node) + i18n.MNT_DOALL_CONFIRM,
                markup=markup,
                message_id=message_id,
            )
            return

        if rest.startswith("do:doall"):
            node = await _confirmed_active_node(ctx, rest.removeprefix("do:doall").lstrip(":"))
            if node is None:
                return
            node_line = _node_line(node)
            result = await run_long_task(
                admin_maintenance_operations.run_doall,
                ctx.db,
                _actor(ctx),
            )
            if isinstance(result, JSONResponse):
                body = json.loads(result.body.decode())
                detail = body.get("detail", i18n.MNT_DOALL_BUSY_FALLBACK)
                await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(detail)}")
                return
            message = result.get("message", i18n.MNT_DOALL_QUEUED_FALLBACK)
            await send_message(ctx.bot_token, ctx.chat_id, f"{node_line}✅ {escape(message)}")
            return

        if rest == "cfrm:recreate":
            node = get_active_node(ctx.db)
            markup = inline_keyboard(
                [
                    [
                        confirm_button(
                            ctx, i18n.MNT_BTN_RECREATE_CONFIRM, callback_data=f"st:mnt:do:recreate:{node.id}"
                        ),
                        inline_button(i18n.BTN_CANCEL, callback_data="st:mnt"),
                    ]
                ]
            )
            await _send_or_edit(
                ctx,
                _node_line(node) + i18n.MNT_RECREATE_CONFIRM,
                markup=markup,
                message_id=message_id,
            )
            return

        if rest.startswith("do:recreate"):
            node = await _confirmed_active_node(ctx, rest.removeprefix("do:recreate").lstrip(":"))
            if node is None:
                return
            node_line = _node_line(node)
            result = await run_long_task(
                admin_maintenance_operations.recreate_profiles,
                ctx.db,
                _actor(ctx),
            )
            msg = result["message"] if isinstance(result, dict) else getattr(result, "message", "OK")
            await send_message(ctx.bot_token, ctx.chat_id, f"{node_line}✅ {escape(msg)}")
            return

        if rest.startswith("cfrm:rst:"):
            idx = int(rest.split(":", 2)[2]) if rest.split(":", 2)[2].isdigit() else -1
            if idx < 0 or idx >= len(VPN_SERVICES):
                await send_message(ctx.bot_token, ctx.chat_id, i18n.MNT_UNKNOWN_SERVICE)
                return
            service = VPN_SERVICES[idx]
            node = get_active_node(ctx.db)
            markup = inline_keyboard(
                [
                    [
                        confirm_button(
                            ctx, i18n.MNT_BTN_RESTART, callback_data=f"st:mnt:do:rst:{idx}:{node.id}"
                        ),
                        inline_button(i18n.BTN_CANCEL, callback_data="st:mnt:svc"),
                    ]
                ]
            )
            await _send_or_edit(
                ctx,
                _node_line(node) + i18n.MNT_SVC_CONFIRM.format(service=escape(service)),
                markup=markup,
                message_id=message_id,
            )
            return

        if rest.startswith("do:rst:"):
            idx_raw, _, node_id_raw = rest.split(":", 2)[2].partition(":")
            idx = int(idx_raw) if idx_raw.isdigit() else -1
            if idx < 0 or idx >= len(VPN_SERVICES):
                await send_message(ctx.bot_token, ctx.chat_id, i18n.MNT_UNKNOWN_SERVICE)
                return
            service = VPN_SERVICES[idx]
            node = await _confirmed_active_node(ctx, node_id_raw)
            if node is None:
                return
            node_line = _node_line(node)
            result = await run_long_task(
                admin_maintenance_operations.restart_service,
                ctx.db,
                ServiceRestartRequest(service_name=service),
                _actor(ctx),
            )
            await send_message(ctx.bot_token, ctx.chat_id, f"{node_line}✅ {escape(result.message)}")
            return

        if rest == "reboot":
            await _show_reboot_nodes(ctx, message_id=message_id)
            return

        if rest.startswith("reboot:n:"):
            node_id_raw = rest.split(":", 2)[2]
            if not node_id_raw.isdigit():
                await send_message(ctx.bot_token, ctx.chat_id, i18n.MNT_BAD_NODE)
                return
            await _show_reboot_confirm(ctx, int(node_id_raw), message_id=message_id)
            return

        if rest.startswith("reboot:ask:"):
            node_id_raw = rest.split(":", 2)[2]
            if not node_id_raw.isdigit():
                await send_message(ctx.bot_token, ctx.chat_id, i18n.MNT_BAD_NODE)
                return
            await _show_reboot_execute_confirm(ctx, int(node_id_raw), message_id=message_id)
            return

        if rest.startswith("reboot:do:"):
            node_id_raw = rest.split(":", 2)[2]
            if not node_id_raw.isdigit():
                await send_message(ctx.bot_token, ctx.chat_id, i18n.MNT_BAD_NODE)
                return
            node = _get_node(ctx.db, int(node_id_raw))
            if not node:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.MNT_NODE_NOT_FOUND)
                return
            await _schedule_reboot(ctx, int(node_id_raw))
            return

        if rest.startswith("reboot:cancel:"):
            reboot_id = rest.split(":", 2)[2]
            if not reboot_id:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.MNT_BAD_ID)
                return
            result = await run_long_task(
                admin_maintenance_operations.cancel_server_reboot,
                ctx.db,
                reboot_id,
                _actor(ctx),
            )
            await send_message(
                ctx.bot_token,
                ctx.chat_id,
                i18n.MNT_REBOOT_CANCELLED.format(node_name=escape(result.node_name)),
            )
            return

    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
        return
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(detail)}")
        return
