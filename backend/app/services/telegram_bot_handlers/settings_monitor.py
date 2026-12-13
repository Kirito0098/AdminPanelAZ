"""Telegram bot /settings → Monitoring section (Phase 3)."""

from __future__ import annotations

from html import escape

from fastapi import HTTPException

from app.schemas import MonitorSettingsUpdate
from app.services import telegram_bot_i18n as i18n
from app.services.telegram_api import send_message
from app.services.telegram_bot_handlers.base import BotContext, inline_button, inline_keyboard
from app.services.telegram_bot_handlers import settings_fsm
from app.services.telegram_bot_handlers.settings import (
    _log_bot_action,
    _make_bot_request,
    _parse_int,
    _require_admin_ctx,
    _send_or_edit,
)

_FIELD_LABELS = {
    "mon_cpu": ("CPU порог, %", 1, 100),
    "mon_ram": ("RAM порог, %", 1, 100),
    "mon_int": ("Интервал проверки, сек", 10, 3600),
    "mon_cd": ("Cooldown, мин", 1, 1440),
    "mon_sust": ("Мин. длительность нагрузки, сек", 0, 3600),
}

_ASK_CALLBACKS = {
    "cpu": "mon_cpu",
    "ram": "mon_ram",
    "int": "mon_int",
    "cd": "mon_cd",
    "sust": "mon_sust",
}


def _get_monitor_settings():
    from app.routers.settings import get_monitor_settings

    return get_monitor_settings()


def _apply_monitor_patch(ctx: BotContext, payload: MonitorSettingsUpdate, *, log_details: str):
    from app.routers.settings import update_monitor_settings

    try:
        result = update_monitor_settings(payload, _make_bot_request(ctx), ctx.db, ctx.user)
        _log_bot_action(ctx, "settings_monitor_update", log_details)
        return result
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        raise ValueError(detail) from exc


def _format_monitor_menu(settings) -> str:
    body = "\n".join(
        [
            i18n.MON_CPU_LINE.format(value=settings.cpu_threshold),
            i18n.MON_RAM_LINE.format(value=settings.ram_threshold),
            i18n.MON_INTERVAL_LINE.format(value=settings.interval_seconds),
            i18n.MON_COOLDOWN_LINE.format(value=settings.cooldown_minutes),
            i18n.MON_SUSTAINED_LINE.format(value=settings.sustained_seconds),
        ]
    )
    return f"{i18n.MON_TITLE}{body}\n\n{i18n.MON_ENV_NOTE}"


def _monitor_keyboard() -> dict:
    return inline_keyboard(
        [
            [
                inline_button(i18n.BTN_MON_CPU, callback_data="st:mon:ask:cpu"),
                inline_button(i18n.BTN_MON_RAM, callback_data="st:mon:ask:ram"),
            ],
            [
                inline_button(i18n.BTN_MON_INTERVAL, callback_data="st:mon:ask:int"),
                inline_button(i18n.BTN_MON_COOLDOWN, callback_data="st:mon:ask:cd"),
            ],
            [
                inline_button(i18n.BTN_MON_SUSTAINED, callback_data="st:mon:ask:sust"),
            ],
            [
                inline_button(i18n.BTN_REFRESH, callback_data="st:mon"),
                inline_button(i18n.BTN_BACK_TO_SETTINGS, callback_data="st:root"),
            ],
        ]
    )


async def handle_settings_monitor(ctx: BotContext, *, message_id: int | None = None) -> None:
    if not await _require_admin_ctx(ctx):
        return
    settings = _get_monitor_settings()
    await _send_or_edit(
        ctx,
        _format_monitor_menu(settings),
        markup=_monitor_keyboard(),
        message_id=message_id,
    )


async def handle_monitor_callback(ctx: BotContext, data: str, *, message_id: int | None) -> None:
    if not await _require_admin_ctx(ctx):
        return

    rest = data[len("st:mon") :].lstrip(":")

    if rest == "":
        await handle_settings_monitor(ctx, message_id=message_id)
        return

    if rest.startswith("ask:"):
        key = rest.split(":", 1)[1]
        field = _ASK_CALLBACKS.get(key)
        if not field:
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_UNKNOWN_PARAM)
            return
        label, lo, hi = _FIELD_LABELS[field]
        settings_fsm.set_pending(ctx.telegram_user_id, field)
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            i18n.SETTINGS_ASK_INT.format(label=label, lo=lo, hi=hi),
            reply_markup={"force_reply": True, "selective": True},
        )
        return


async def handle_monitor_text(ctx: BotContext, text: str) -> bool:
    pending = settings_fsm.get_pending(ctx.telegram_user_id)
    if pending is None or not pending.field.startswith("mon_"):
        return False

    if not await _require_admin_ctx(ctx):
        settings_fsm.clear_pending(ctx.telegram_user_id)
        return True

    field = pending.field
    label, lo, hi = _FIELD_LABELS.get(field, ("значение", 1, 100))
    raw = (text or "").strip()
    value = _parse_int(raw, lo=lo, hi=hi)
    if value is None:
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            i18n.SETTINGS_INT_RANGE.format(lo=lo, hi=hi, label=label),
        )
        return True

    settings_fsm.clear_pending(ctx.telegram_user_id)
    payload_kwargs: dict[str, int] = {}
    log_field = field
    if field == "mon_cpu":
        payload_kwargs["cpu_threshold"] = value
    elif field == "mon_ram":
        payload_kwargs["ram_threshold"] = value
    elif field == "mon_int":
        payload_kwargs["interval_seconds"] = value
    elif field == "mon_cd":
        payload_kwargs["cooldown_minutes"] = value
    elif field == "mon_sust":
        payload_kwargs["sustained_seconds"] = value

    try:
        _apply_monitor_patch(
            ctx,
            MonitorSettingsUpdate(**payload_kwargs),
            log_details=f"field={log_field}; value={value}",
        )
        await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_VALUE_SAVED.format(label=label, value=value))
        await handle_settings_monitor(ctx)
    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
    return True
