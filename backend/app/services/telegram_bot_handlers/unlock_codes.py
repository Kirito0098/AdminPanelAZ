"""Telegram bot flow for creating unlock codes."""

from __future__ import annotations

import re
from html import escape

from app.services import telegram_bot_i18n as i18n
from app.services.protocols import protocol_badge
from app.services.telegram_api import send_message
from app.services.telegram_bot_handlers.base import (
    BotContext,
    inline_button,
    inline_keyboard,
)
from app.services.telegram_bot_handlers.fsm_reset import reset_user_flows
from app.services.telegram_bot_handlers.settings import _require_admin_ctx
from app.services.telegram_bot_handlers.unlock_codes_fsm import (
    clear_pending,
    get_pending,
    set_pending,
)
from app.services.telegram_bot_handlers.ui import send_or_edit
from app.services.unlock_codes import _parse_code_protocols, create_unlock_code

_ALLOWED_PROTOCOLS = ("openvpn", "wireguard", "amneziawg2")
_PROTOCOL_ALIASES = {
    "ovpn": "openvpn",
    "openvpn": "openvpn",
    "wg": "wireguard",
    "wireguard": "wireguard",
    "awg": "wireguard",
    "amneziawg": "wireguard",
    "awg2": "amneziawg2",
    "amneziawg2": "amneziawg2",
}
_MODE_BUTTONS = inline_keyboard(
    [
        [
            inline_button(i18n.BTN_UNLOCK_SINGLE, callback_data="uc:mode:single"),
            inline_button(i18n.BTN_UNLOCK_MULTI, callback_data="uc:mode:multi"),
        ],
        [inline_button(i18n.BTN_UNLOCK_CANCEL, callback_data="uc:cancel")],
    ]
)
_ROOT_BUTTONS = inline_keyboard(
    [
        [
            inline_button(i18n.BTN_UNLOCK_PRESET_OVPN30, callback_data="uc:preset:ovpn30"),
            inline_button(i18n.BTN_UNLOCK_PRESET_ALL30, callback_data="uc:preset:all30"),
        ],
        [inline_button(i18n.BTN_UNLOCK_BACK, callback_data="nav:more")],
    ]
)
_MULTI_DEFAULT_MAX_REDEMPTIONS = 10
_FORCE_REPLY = {"force_reply": True, "selective": True}


def _format_protocols(protocols: tuple[str, ...] | list[str]) -> str:
    return ", ".join(protocol_badge(protocol) for protocol in protocols)


def _parse_grant_days(text: str) -> int:
    match = re.search(r"\d+", (text or "").strip())
    if not match:
        raise ValueError(i18n.UNLOCK_DAYS_INVALID)
    grant_days = int(match.group(0))
    if grant_days < 1 or grant_days > 3650:
        raise ValueError(i18n.UNLOCK_DAYS_RANGE)
    return grant_days


def _parse_protocols(text: str) -> tuple[str, ...]:
    raw = (text or "").strip().lower()
    if not raw:
        raise ValueError(i18n.UNLOCK_PROTOCOLS_EMPTY)
    if raw in {"all", "все", "all protocols", "все протоколы"}:
        return _ALLOWED_PROTOCOLS

    tokens = [part for part in re.split(r"[,\s;/|]+", raw) if part]
    protocols: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        protocol = _PROTOCOL_ALIASES.get(token)
        if protocol is None:
            raise ValueError(i18n.UNLOCK_PROTOCOLS_UNKNOWN)
        if protocol in seen:
            continue
        seen.add(protocol)
        protocols.append(protocol)
    if not protocols:
        raise ValueError(i18n.UNLOCK_PROTOCOLS_NEED_ONE)
    return tuple(protocols)


def _parse_mode(text: str) -> str:
    raw = (text or "").strip().lower()
    if raw in {"single", "1", "one", "один", "разовый", "single-use"}:
        return "single"
    if raw in {"multi", "2", "many", "много", "мульти", "multi-use"}:
        return "multi"
    raise ValueError(i18n.UNLOCK_MODE_INVALID)


def _root_text() -> str:
    return i18n.UNLOCK_ROOT_TEXT


def _mode_text(draft_protocols: tuple[str, ...], grant_days: int) -> str:
    return i18n.UNLOCK_MODE_TEXT.format(
        days=grant_days, protocols=_format_protocols(draft_protocols)
    )


def _success_text(code) -> str:
    protocols = tuple(_parse_code_protocols(code.protocols))
    return i18n.UNLOCK_CREATED_TEXT.format(
        code=escape(code.code),
        days=code.grant_days,
        mode=escape(code.mode),
        count=code.max_redemptions,
        protocols=escape(_format_protocols(protocols)),
    )


def _start_grant_days_flow(telegram_user_id: str) -> None:
    clear_pending(telegram_user_id)
    set_pending(telegram_user_id, step="grant_days")


def _start_protocols_flow(telegram_user_id: str, *, grant_days: int) -> None:
    set_pending(telegram_user_id, step="protocols", grant_days=grant_days)


def _start_mode_flow(telegram_user_id: str, *, grant_days: int, protocols: tuple[str, ...]) -> None:
    set_pending(telegram_user_id, step="mode", grant_days=grant_days, protocols=protocols)


async def handle_unlock_codes_root(ctx: BotContext, *, message_id: int | None = None) -> None:
    if not await _require_admin_ctx(ctx, feature="unlock_codes"):
        return
    reset_user_flows(ctx.telegram_user_id)
    _start_grant_days_flow(ctx.telegram_user_id)
    await send_or_edit(ctx, _root_text(), markup=_ROOT_BUTTONS, message_id=message_id)


async def handle_unlock_codes_callback(ctx: BotContext, data: str, *, message_id: int | None) -> bool:
    if not data.startswith("uc:"):
        return False
    if not await _require_admin_ctx(ctx, feature="unlock_codes"):
        return True

    parts = data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    reset_user_flows(ctx.telegram_user_id, keep="unlock" if action == "mode" else None)

    try:
        if action == "cancel":
            clear_pending(ctx.telegram_user_id)
            await send_or_edit(
                ctx,
                i18n.UNLOCK_CANCELLED,
                markup=None,
                message_id=message_id,
            )
            return True

        if action == "preset":
            preset = parts[2] if len(parts) > 2 else ""
            if preset == "ovpn30":
                protocols = ("openvpn",)
            elif preset == "all30":
                protocols = _ALLOWED_PROTOCOLS
            else:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.UNLOCK_BAD_PRESET)
                return True
            _start_mode_flow(ctx.telegram_user_id, grant_days=30, protocols=protocols)
            await send_or_edit(
                ctx,
                _mode_text(protocols, 30),
                markup=_MODE_BUTTONS,
                message_id=message_id,
            )
            return True

        if action != "mode":
            await send_message(ctx.bot_token, ctx.chat_id, i18n.UNLOCK_BAD_ACTION)
            return True

        pending = get_pending(ctx.telegram_user_id)
        if pending is None or pending.step != "mode" or pending.grant_days is None or not pending.protocols:
            await send_message(ctx.bot_token, ctx.chat_id, i18n.UNLOCK_NEED_DRAFT)
            return True

        mode = parts[2] if len(parts) > 2 else ""
        normalized_mode = _parse_mode(mode)
        max_redemptions = 1 if normalized_mode == "single" else _MULTI_DEFAULT_MAX_REDEMPTIONS
        created = create_unlock_code(
            ctx.db,
            grant_days=pending.grant_days,
            protocols=list(pending.protocols),
            mode=normalized_mode,
            max_redemptions=max_redemptions,
            code_expires_at=None,
            creator=ctx.user,
        )
        clear_pending(ctx.telegram_user_id)
        await send_or_edit(ctx, _success_text(created), markup=None, message_id=message_id)
        return True
    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
        return True


async def handle_unlock_codes_text(ctx: BotContext, text: str) -> bool:
    pending = get_pending(ctx.telegram_user_id)
    if pending is None:
        return False
    if not await _require_admin_ctx(ctx, feature="unlock_codes"):
        clear_pending(ctx.telegram_user_id)
        return True

    raw = (text or "").strip()
    if not raw:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.VALUE_EMPTY)
        return True

    try:
        if pending.step == "grant_days":
            grant_days = _parse_grant_days(raw)
            _start_protocols_flow(ctx.telegram_user_id, grant_days=grant_days)
            await send_message(
                ctx.bot_token,
                ctx.chat_id,
                i18n.UNLOCK_ASK_PROTOCOLS,
                reply_markup=_FORCE_REPLY,
            )
            return True

        if pending.step == "protocols":
            protocols = _parse_protocols(raw)
            _start_mode_flow(
                ctx.telegram_user_id,
                grant_days=pending.grant_days or 30,
                protocols=protocols,
            )
            await send_message(
                ctx.bot_token,
                ctx.chat_id,
                _mode_text(protocols, pending.grant_days or 30),
                reply_markup=_MODE_BUTTONS,
            )
            return True

        if pending.step == "mode":
            mode = _parse_mode(raw)
            pending = get_pending(ctx.telegram_user_id)
            if pending is None or pending.grant_days is None or not pending.protocols:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.UNLOCK_NEED_DRAFT)
                return True
            max_redemptions = 1 if mode == "single" else _MULTI_DEFAULT_MAX_REDEMPTIONS
            created = create_unlock_code(
                ctx.db,
                grant_days=pending.grant_days,
                protocols=list(pending.protocols),
                mode=mode,
                max_redemptions=max_redemptions,
                code_expires_at=None,
                creator=ctx.user,
            )
            clear_pending(ctx.telegram_user_id)
            await send_message(ctx.bot_token, ctx.chat_id, _success_text(created))
            return True
    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
        return True

    return False
