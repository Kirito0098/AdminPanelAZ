"""Telegram bot /settings → AdminNotify section (Phase 3)."""

from __future__ import annotations

from html import escape

from fastapi import HTTPException

from app.schemas import AdminNotifySettingsUpdate
from app.services import telegram_bot_i18n as i18n
from app.services import telegram_settings_service
from app.services.admin_action_context import actor_from_telegram_bot
from app.services.admin_notify import TG_NOTIFY_EVENT_GROUPS, TG_NOTIFY_EVENT_LABELS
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

_EVENT_KEYS = [key for key, _ in TG_NOTIFY_EVENT_LABELS]
_EVENT_LABELS = dict(TG_NOTIFY_EVENT_LABELS)

_GROUP_META: dict[str, tuple[str, str, tuple[str, ...]]] = {
    group_id: (title, icon, tuple(keys)) for group_id, title, icon, keys in TG_NOTIFY_EVENT_GROUPS
}
_GROUP_ORDER = [group_id for group_id, _title, _icon, _keys in TG_NOTIFY_EVENT_GROUPS]
_GROUP_OF_KEY = {key: group_id for group_id in _GROUP_ORDER for key in _GROUP_META[group_id][2]}


def _actor(ctx: BotContext):
    return actor_from_telegram_bot(ctx.user, ctx.telegram_user_id)


def _get_admin_notify(ctx: BotContext):
    return telegram_settings_service.build_admin_notify_settings_response(ctx.db, ctx.user)


def _events_map(settings) -> dict[str, bool]:
    return {item.key: item.enabled for item in settings.events}


def _apply_admin_notify_patch(ctx: BotContext, payload: AdminNotifySettingsUpdate, *, log_details: str):
    try:
        return telegram_settings_service.update_admin_notify_settings(
            ctx.db, payload, ctx.user, _actor(ctx), details=log_details
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        raise ValueError(detail) from exc


def _group_counts(events: dict[str, bool], group_id: str) -> tuple[int, int]:
    keys = _GROUP_META[group_id][2]
    enabled = sum(1 for key in keys if events.get(key))
    return enabled, len(keys)


def _group_mark(enabled: int, total: int) -> str:
    if enabled >= total:
        return "✓"
    if enabled <= 0:
        return "✗"
    return "◐"


def _format_admin_notify_menu(settings, *, group: str | None = None) -> str:
    events = _events_map(settings)
    enabled_count = sum(1 for key in _EVENT_KEYS if events.get(key))
    tg_id = escape(str(settings.telegram_id or i18n.AN_TG_ID_NONE))
    token_state = i18n.AN_TOKEN_SET if settings.bot_token_set else i18n.AN_TOKEN_UNSET
    header = (
        i18n.AN_TITLE
        + "\n".join(
            (
                i18n.AN_TG_ID_LINE.format(value=tg_id),
                i18n.AN_GLOBAL_LINE.format(state=_on_off(settings.notify_enabled)),
                i18n.AN_TOKEN_LINE.format(icon=_yes_no(settings.bot_token_set), state=token_state),
                i18n.AN_ENABLED_COUNT.format(enabled=enabled_count, total=len(_EVENT_KEYS)),
            )
        )
        + "\n\n"
    )
    if group is not None and group in _GROUP_META:
        title, icon, _keys = _GROUP_META[group]
        enabled, total = _group_counts(events, group)
        return header + i18n.AN_GROUP_HINT.format(
            icon=icon, title=title, enabled=enabled, total=total
        )
    return header + i18n.AN_GROUPS_PROMPT


def _common_footer_rows(settings) -> list[list]:
    rows: list[list] = [
        [
            inline_button(i18n.AN_BTN_TG_ID, callback_data="st:an:ask:tgid"),
            inline_button(i18n.AN_BTN_MY_ID, callback_data="st:an:me"),
        ]
    ]
    if settings.telegram_id and settings.bot_token_set:
        rows.append([inline_button(i18n.AN_BTN_TEST, callback_data="st:an:test")])
    return rows


def _admin_notify_keyboard(settings, *, group: str | None = None) -> dict:
    events = _events_map(settings)

    rows: list[list] = []
    if group is not None and group in _GROUP_META:
        _title, _icon, keys = _GROUP_META[group]
        for key in keys:
            enabled = events.get(key, False)
            label = _EVENT_LABELS.get(key, key)
            mark = "✓" if enabled else "✗"
            rows.append([inline_button(f"{mark} {label}", callback_data=f"st:an:e:{key}")])
        rows.append(
            [
                inline_button(i18n.AN_BTN_GROUP_ON, callback_data=f"st:an:ge:{group}:1"),
                inline_button(i18n.AN_BTN_GROUP_OFF, callback_data=f"st:an:ge:{group}:0"),
            ]
        )
        rows.extend(_common_footer_rows(settings))
        rows.extend(
            [
                [inline_button(i18n.BTN_REFRESH, callback_data=f"st:an:g:{group}")],
                [inline_button(i18n.AN_BTN_GROUPS, callback_data="st:an")],
                [inline_button(i18n.BTN_BACK_TO_SETTINGS, callback_data="st:root")],
            ]
        )
        return inline_keyboard(rows)

    for group_id in _GROUP_ORDER:
        title, icon, _keys = _GROUP_META[group_id]
        enabled, total = _group_counts(events, group_id)
        mark = _group_mark(enabled, total)
        rows.append(
            [
                inline_button(
                    f"{mark} {icon} {title} ({enabled}/{total})",
                    callback_data=f"st:an:g:{group_id}",
                )
            ]
        )
    rows.extend(_common_footer_rows(settings))
    rows.append(
        [
            inline_button(i18n.AN_BTN_ALL_ON, callback_data="st:an:all:1"),
            inline_button(i18n.AN_BTN_ALL_OFF, callback_data="st:an:all:0"),
        ]
    )
    rows.extend(
        [
            [inline_button(i18n.BTN_REFRESH, callback_data="st:an")],
            [inline_button(i18n.BTN_BACK_TO_SETTINGS, callback_data="st:root")],
        ]
    )
    return inline_keyboard(rows)


async def handle_settings_admin_notify(
    ctx: BotContext,
    *,
    group: str | None = None,
    message_id: int | None = None,
) -> None:
    if not await _require_admin_ctx(ctx):
        return
    settings = _get_admin_notify(ctx)
    await _send_or_edit(
        ctx,
        _format_admin_notify_menu(settings, group=group),
        markup=_admin_notify_keyboard(settings, group=group),
        message_id=message_id,
    )


async def handle_admin_notify_callback(ctx: BotContext, data: str, *, message_id: int | None) -> None:
    if not await _require_admin_ctx(ctx):
        return

    rest = data[len("st:an") :].lstrip(":")

    try:
        if rest == "" or rest.startswith("p:"):
            await handle_settings_admin_notify(ctx, message_id=message_id)
            return

        if rest.startswith("ge:"):
            parts = rest.split(":")
            if len(parts) != 3 or parts[1] not in _GROUP_META or parts[2] not in {"0", "1"}:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.AN_UNKNOWN_GROUP)
                return
            group_id, enabled = parts[1], parts[2] == "1"
            keys = _GROUP_META[group_id][2]
            _apply_admin_notify_patch(
                ctx,
                AdminNotifySettingsUpdate(events={key: enabled for key in keys}),
                log_details=f"field=events_group:{group_id}; value={enabled}",
            )
            await handle_settings_admin_notify(ctx, group=group_id, message_id=message_id)
            return

        if rest.startswith("g:"):
            group_id = rest.split(":", 1)[1]
            if group_id not in _GROUP_META:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.AN_UNKNOWN_GROUP)
                return
            await handle_settings_admin_notify(ctx, group=group_id, message_id=message_id)
            return

        if rest.startswith("e:"):
            key = rest.split(":", 1)[1]
            if key not in _EVENT_KEYS:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.AN_UNKNOWN_EVENT)
                return
            settings = _get_admin_notify(ctx)
            events = _events_map(settings)
            new_value = not events.get(key, False)
            _apply_admin_notify_patch(
                ctx,
                AdminNotifySettingsUpdate(events={key: new_value}),
                log_details=f"field=event:{key}; value={new_value}",
            )
            await handle_settings_admin_notify(
                ctx, group=_GROUP_OF_KEY.get(key), message_id=message_id
            )
            return

        if rest.startswith("all:"):
            if rest not in {"all:0", "all:1"}:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.AN_UNKNOWN_COMMAND)
                return
            enabled = rest == "all:1"
            events = {key: enabled for key in _EVENT_KEYS}
            _apply_admin_notify_patch(
                ctx,
                AdminNotifySettingsUpdate(events=events),
                log_details=f"field=events_all; value={enabled}",
            )
            await handle_settings_admin_notify(ctx, message_id=message_id)
            return

        if rest == "ask:tgid":
            settings_fsm.set_pending(ctx.telegram_user_id, "an_tgid")
            await send_message(
                ctx.bot_token,
                ctx.chat_id,
                i18n.AN_ASK_TG_ID,
                reply_markup={"force_reply": True, "selective": True},
            )
            return

        if rest == "me":
            _apply_admin_notify_patch(
                ctx,
                AdminNotifySettingsUpdate(telegram_id=ctx.telegram_user_id),
                log_details=f"field=telegram_id; value={ctx.telegram_user_id}",
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.AN_TG_ID_SET.format(tg_id=ctx.telegram_user_id))
            await handle_settings_admin_notify(ctx, message_id=message_id)
            return

        if rest == "test":
            result = await run_long_task(
                telegram_settings_service.send_test_admin_notify,
                ctx.db,
                ctx.user,
                _actor(ctx),
            )
            message = result.message if result is not None else ""
            await send_message(ctx.bot_token, ctx.chat_id, f"✅ {message}")
            return

        await send_message(ctx.bot_token, ctx.chat_id, i18n.AN_UNKNOWN_COMMAND)

    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
        return
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(detail)}")
        return


async def handle_admin_notify_text(ctx: BotContext, text: str) -> bool:
    pending = settings_fsm.get_pending(ctx.telegram_user_id)
    if pending is None or pending.field != "an_tgid":
        return False

    if not await _require_admin_ctx(ctx):
        settings_fsm.clear_pending(ctx.telegram_user_id)
        return True

    raw = (text or "").strip()
    if raw in i18n.MENU_ACTIONS:
        settings_fsm.clear_pending(ctx.telegram_user_id)
        return False

    tg_id = "" if raw in {"-", "0", "clear", "очистить"} else raw
    if tg_id and not tg_id.isdigit():
        await send_message(ctx.bot_token, ctx.chat_id, i18n.AN_BAD_TG_ID)
        return True

    settings_fsm.clear_pending(ctx.telegram_user_id)
    try:
        _apply_admin_notify_patch(
            ctx,
            AdminNotifySettingsUpdate(telegram_id=tg_id),
            log_details=f"field=telegram_id; value={tg_id or 'cleared'}",
        )
        if tg_id:
            await send_message(ctx.bot_token, ctx.chat_id, i18n.AN_TG_ID_SAVED.format(tg_id=tg_id))
        else:
            await send_message(ctx.bot_token, ctx.chat_id, i18n.AN_TG_ID_CLEARED)
        await handle_settings_admin_notify(ctx)
    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
    return True
