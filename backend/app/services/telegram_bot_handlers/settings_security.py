"""Telegram bot /settings → Security section (Phase 3)."""

from __future__ import annotations

import ipaddress
from html import escape

from fastapi import HTTPException

from app.services import security_operations
from app.services import telegram_bot_i18n as i18n
from app.services.admin_action_context import actor_from_telegram_bot
from app.services.long_task_executor import run_long_task
from app.services.telegram_api import send_message
from app.services.telegram_bot_handlers.base import BotContext, inline_button, inline_keyboard
from app.services.telegram_bot_handlers import settings_fsm
from app.services.telegram_bot_handlers.settings import (
    _on_off,
    _require_admin_ctx,
    _send_or_edit,
    _yes_no,
)


def _actor(ctx: BotContext):
    return actor_from_telegram_bot(ctx.user, ctx.telegram_user_id)


def _get_security(ctx: BotContext) -> dict:
    return security_operations.get_security_settings(ctx.db)


def _get_scanner_bans() -> list[dict]:
    return security_operations.get_scanner_bans()


def _validate_ip(value: str) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        ipaddress.ip_network(raw, strict=False)
        return raw
    except ValueError:
        return None


def _format_security_menu(settings: dict, *, ban_count: int) -> str:
    allowed = settings.get("allowed_ips") or []
    temp_list = settings.get("temp_whitelist") or []
    allowed_preview = ", ".join(allowed[:5]) if allowed else i18n.SEC_EMPTY_VALUE
    if len(allowed) > 5:
        allowed_preview += f" … +{len(allowed) - 5}"

    lines = [
        i18n.SEC_TITLE,
        i18n.SEC_IP_RESTRICTION_LINE.format(state=_on_off(settings.get("ip_restriction_enabled"))),
        i18n.SEC_WHITELIST_LINE.format(
            icon=_yes_no(settings.get("whitelist_firewall_active")),
            state=i18n.SEC_WHITELIST_ON
            if settings.get("whitelist_firewall_active")
            else i18n.SEC_WHITELIST_OFF,
        ),
        i18n.SEC_BLOCK_SCANNERS_LINE.format(state=_on_off(settings.get("block_scanners"))),
        i18n.SEC_ALLOWED_COUNT_LINE.format(count=len(allowed)),
        i18n.SEC_ALLOWED_LINE.format(value=allowed_preview),
        i18n.SEC_TEMP_COUNT_LINE.format(count=len(temp_list)),
        i18n.SEC_BANS_COUNT_LINE.format(count=ban_count),
    ]
    if temp_list:
        lines.append(f"\n{i18n.SEC_TEMP_LIST_TITLE}")
        for row in temp_list[:3]:
            lines.append(
                i18n.SEC_TEMP_ENTRY_LINE.format(ip=row.get("ip", "?"), hours=row.get("hours", "?"))
            )
    return "\n".join(lines)


def _security_keyboard(settings: dict) -> dict:
    ip_on = settings.get("ip_restriction_enabled")
    scan_on = settings.get("block_scanners")
    rows = [
        [
            inline_button(
                i18n.BTN_SEC_IP.format(state=_on_off(ip_on)),
                callback_data=f"st:sec:ip:{0 if ip_on else 1}",
            )
        ],
        [
            inline_button(
                i18n.BTN_SEC_SCAN.format(state=_on_off(scan_on)),
                callback_data=f"st:sec:scan:{0 if scan_on else 1}",
            )
        ],
        [
            inline_button(i18n.BTN_SEC_ALLOW, callback_data="st:sec:ask:allow"),
            inline_button(i18n.BTN_SEC_TMP, callback_data="st:sec:ask:tmp"),
        ],
        [
            inline_button(i18n.BTN_SEC_TMP_LIST, callback_data="st:sec:tmp:list"),
            inline_button(i18n.BTN_SEC_BANS, callback_data="st:sec:bans"),
        ],
        [
            inline_button(i18n.BTN_REFRESH, callback_data="st:sec"),
            inline_button(i18n.BTN_BACK_TO_SETTINGS, callback_data="st:root"),
        ],
    ]
    return inline_keyboard(rows)


async def handle_settings_security(ctx: BotContext, *, message_id: int | None = None) -> None:
    if not await _require_admin_ctx(ctx, feature="security"):
        return
    settings = _get_security(ctx)
    bans = _get_scanner_bans()
    await _send_or_edit(
        ctx,
        _format_security_menu(settings, ban_count=len(bans)),
        markup=_security_keyboard(settings),
        message_id=message_id,
    )


def _apply_security_patch(ctx: BotContext, payload: dict, *, log_details: str):
    try:
        return security_operations.update_security_settings(ctx.db, payload, _actor(ctx))
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        raise ValueError(detail) from exc


async def _show_temp_list(ctx: BotContext, *, message_id: int | None) -> None:
    settings = _get_security(ctx)
    temp_list = settings.get("temp_whitelist") or []
    if not temp_list:
        markup = inline_keyboard([[inline_button(i18n.BTN_BACK, callback_data="st:sec")]])
        await _send_or_edit(ctx, i18n.SEC_TEMP_LIST_EMPTY, markup=markup, message_id=message_id)
        return

    lines = [i18n.SEC_TEMP_LIST_HEADER]
    rows: list[list] = []
    for idx, row in enumerate(temp_list):
        ip = row.get("ip", "?")
        hours = row.get("hours", "?")
        lines.append(i18n.SEC_TEMP_ROW.format(index=idx + 1, ip=ip, hours=hours))
        rows.append([inline_button(f"🗑 {ip}", callback_data=f"st:sec:rm:{ip}")])
    rows.append([inline_button(i18n.BTN_BACK, callback_data="st:sec")])
    await _send_or_edit(ctx, "\n".join(lines), markup=inline_keyboard(rows), message_id=message_id)


async def _show_scanner_bans(ctx: BotContext, *, message_id: int | None) -> None:
    bans = _get_scanner_bans()
    if not bans:
        markup = inline_keyboard([[inline_button(i18n.BTN_BACK, callback_data="st:sec")]])
        await _send_or_edit(ctx, i18n.SEC_BANS_EMPTY, markup=markup, message_id=message_id)
        return

    lines = [i18n.SEC_BANS_TITLE]
    rows: list[list] = []
    for idx, ban in enumerate(bans[:10]):
        ip = ban.get("ip", "?")
        lines.append(i18n.SEC_BAN_ROW.format(index=idx + 1, ip=ip))
        rows.append([inline_button(f"♻️ {ip}", callback_data=f"st:sec:unban:{ip}")])
    rows.append([inline_button(i18n.BTN_BACK, callback_data="st:sec")])
    await _send_or_edit(ctx, "\n".join(lines), markup=inline_keyboard(rows), message_id=message_id)


async def handle_security_callback(ctx: BotContext, data: str, *, message_id: int | None) -> None:
    if not await _require_admin_ctx(ctx, feature="security"):
        return

    rest = data[len("st:sec") :].lstrip(":")

    try:
        if rest == "":
            await handle_settings_security(ctx, message_id=message_id)
            return

        if rest.startswith("ip:"):
            enabled = rest.endswith(":1")
            await run_long_task(
                _apply_security_patch,
                ctx,
                {"ip_restriction_enabled": enabled},
                log_details=f"field=ip_restriction_enabled; value={enabled}",
            )
            await handle_settings_security(ctx, message_id=message_id)
            return

        if rest.startswith("scan:"):
            enabled = rest.endswith(":1")
            await run_long_task(
                _apply_security_patch,
                ctx,
                {"block_scanners": enabled},
                log_details=f"field=block_scanners; value={enabled}",
            )
            await handle_settings_security(ctx, message_id=message_id)
            return

        if rest == "ask:allow":
            settings_fsm.set_pending(ctx.telegram_user_id, "sec_allow_ip")
            await send_message(
                ctx.bot_token,
                ctx.chat_id,
                i18n.SEC_ASK_ALLOW,
                reply_markup={"force_reply": True, "selective": True},
            )
            return

        if rest == "ask:tmp":
            settings_fsm.set_pending(ctx.telegram_user_id, "sec_tmp_ip")
            await send_message(
                ctx.bot_token,
                ctx.chat_id,
                i18n.SEC_ASK_TMP,
                reply_markup={"force_reply": True, "selective": True},
            )
            return

        if rest == "tmp:list":
            await _show_temp_list(ctx, message_id=message_id)
            return

        if rest == "bans":
            await _show_scanner_bans(ctx, message_id=message_id)
            return

        if rest.startswith("tmp:") and rest.split(":", 1)[1].isdigit():
            hours = int(rest.split(":", 1)[1])
            pending = settings_fsm.get_pending(ctx.telegram_user_id)
            if not pending or pending.field != "sec_tmp_ip" or not pending.value:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.SEC_TMP_NEED_IP)
                return
            ip = pending.value
            settings_fsm.clear_pending(ctx.telegram_user_id)
            await run_long_task(
                security_operations.add_temp_whitelist_entry,
                ctx.db,
                ip,
                hours,
                _actor(ctx),
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SEC_TMP_ADDED.format(ip=ip, hours=hours))
            await handle_settings_security(ctx, message_id=message_id)
            return

        if rest.startswith("rm:"):
            ip = rest.split(":", 1)[1].strip()
            settings = _get_security(ctx)
            temp_list = settings.get("temp_whitelist") or []
            if not ip or ip not in {row.get("ip") for row in temp_list}:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.SEC_RECORD_NOT_FOUND)
                return
            await run_long_task(
                security_operations.remove_temp_whitelist_entry,
                ctx.db,
                ip,
                _actor(ctx),
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SEC_TEMP_REMOVED.format(ip=ip))
            await _show_temp_list(ctx, message_id=message_id)
            return

        if rest.startswith("unban:"):
            ip = rest.split(":", 1)[1].strip()
            bans = _get_scanner_bans()
            if not ip or ip not in {ban.get("ip") for ban in bans}:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.SEC_BAN_NOT_FOUND)
                return
            await run_long_task(
                security_operations.unban_scanner_ip_action,
                ctx.db,
                ip,
                _actor(ctx),
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SEC_UNBANNED.format(ip=ip))
            await _show_scanner_bans(ctx, message_id=message_id)
            return

    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
        return
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(detail)}")
        return


async def handle_security_text(ctx: BotContext, text: str) -> bool:
    pending = settings_fsm.get_pending(ctx.telegram_user_id)
    if pending is None or not pending.field.startswith("sec_"):
        return False

    if not await _require_admin_ctx(ctx, feature="security"):
        settings_fsm.clear_pending(ctx.telegram_user_id)
        return True

    raw = (text or "").strip()
    ip = _validate_ip(raw)
    if not ip:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.SEC_BAD_IP)
        return True

    if pending.field == "sec_allow_ip":
        settings_fsm.clear_pending(ctx.telegram_user_id)
        settings = _get_security(ctx)
        allowed = list(settings.get("allowed_ips") or [])
        if ip in allowed:
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SEC_ALREADY_ALLOWED.format(ip=ip))
        else:
            allowed.append(ip)
            await run_long_task(
                _apply_security_patch,
                ctx,
                {"allowed_ips": allowed},
                log_details=f"field=allowed_ips; add={ip}",
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SEC_ALLOWED_ADDED.format(ip=ip))
        await handle_settings_security(ctx)
        return True

    if pending.field == "sec_tmp_ip":
        settings_fsm.set_pending_value(ctx.telegram_user_id, ip)
        markup = inline_keyboard(
            [
                [
                    inline_button(i18n.SEC_BTN_HOUR_1, callback_data="st:sec:tmp:1"),
                    inline_button(i18n.SEC_BTN_HOUR_12, callback_data="st:sec:tmp:12"),
                    inline_button(i18n.SEC_BTN_HOUR_24, callback_data="st:sec:tmp:24"),
                ],
                [inline_button(i18n.BTN_CANCEL, callback_data="st:sec")],
            ]
        )
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            i18n.SEC_TMP_CHOOSE_HOURS.format(ip=ip),
            reply_markup=markup,
        )
        return True

    return True
