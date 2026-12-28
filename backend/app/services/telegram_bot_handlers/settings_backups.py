"""Telegram bot /settings → Backups section (Phase 3)."""

from __future__ import annotations

import hashlib
from html import escape

from fastapi import HTTPException

from app.models import Node
from app.schemas import BackupCreateRequest, BackupRestoreRequest, BackupSettingsUpdate, BackupTestTelegramRequest
from app.services import backup_operations
from app.services.admin_action_context import actor_from_telegram_bot
from app.services.feature_guards import get_feature_service
from app.services.long_task_executor import run_long_task
from app.services.telegram_api import send_message
from app.services.telegram_bot_handlers.base import BotContext, inline_button, inline_keyboard
from app.services.telegram_bot_handlers import settings_fsm
from app.services import telegram_bot_i18n as i18n
from app.services.telegram_bot_handlers.settings import (
    _on_off,
    _parse_int,
    _require_admin_ctx,
    _send_or_edit,
)
from app.services.telegram_bot_handlers.ui import confirm_button, take_confirmation

_LIST_PAGE_SIZE = 5
_BACKUP_TOKEN_LEN = 16

_FIELD_LABELS = {
    "bk_days": (i18n.BK_FIELD_DAYS, 1, 90),
    "bk_ret": (i18n.BK_FIELD_RETENTION, 1, 30),
}

_DAY_PRESETS = (1, 3, 7, 14)
_RETENTION_PRESETS = (3, 5, 7, 14)

_ASK_CALLBACKS = {
    "days": "bk_days",
    "ret": "bk_ret",
}


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def _get_backup_settings(ctx: BotContext):
    return backup_operations.get_backup_settings(ctx.db)


def _list_backups(db=None):
    return backup_operations.list_backups(db)


def _actor(ctx: BotContext):
    return actor_from_telegram_bot(ctx.user, ctx.telegram_user_id)


def _apply_backup_settings_patch(ctx: BotContext, payload: BackupSettingsUpdate, *, log_details: str):
    try:
        return backup_operations.update_backup_settings(ctx.db, payload, _actor(ctx))
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        raise ValueError(detail) from exc


def _backup_token(file_name: str) -> str:
    """Stable short id for callback_data (64-byte limit); list positions shift as backups rotate."""
    return hashlib.sha256(file_name.encode("utf-8")).hexdigest()[:_BACKUP_TOKEN_LEN]


def _backup_by_token(token: str, db=None):
    """Return (entry, list_index) for the archive with this token, or (None, -1)."""
    if len(token) != _BACKUP_TOKEN_LEN:
        return None, -1
    for idx, entry in enumerate(_list_backups(db)):
        if _backup_token(entry.file_name) == token:
            return entry, idx
    return None, -1


_SKIP_NODE_LAYERS = "x"


def _restore_node_text(ctx: BotContext, entry) -> tuple[str, str]:
    """What happens to the node, and the node id for the confirmation button."""
    if not {"configs", "awg2"} & set(entry.components):
        return "", ""
    node = ctx.db.get(Node, entry.restore_node_id) if entry.restore_node_id else None
    if node is None:
        return i18n.BK_RESTORE_NODE_UNKNOWN.format(node=escape(entry.node_name or "—")), _SKIP_NODE_LAYERS
    return i18n.BK_RESTORE_NODE.format(node=escape(node.name)), str(node.id)


def _format_backup_menu(settings, backups) -> str:
    lines = [
        i18n.BK_TITLE,
        i18n.BK_AUTO_LINE.format(
            state=_on_off(settings.auto_backup_enabled), days=settings.auto_backup_days
        ),
        i18n.BK_TG_LINE.format(state=_on_off(settings.telegram_on_backup)),
        i18n.BK_AZ_LINE.format(state=_on_off(settings.backup_az_enabled)),
    ]
    if get_feature_service().is_enabled("awg2"):
        lines.append(i18n.BK_AWG2_LINE.format(state=_on_off(settings.backup_awg2_enabled)))
    lines.extend(
        [
            i18n.BK_RETENTION_LINE.format(count=settings.retention_count),
            "",
            i18n.BK_ARCHIVE_COUNT_LINE.format(count=len(backups)),
        ]
    )
    if backups:
        lines.append(f"\n{i18n.BK_LAST_TITLE}")
        for entry in backups[:3]:
            lines.append(
                i18n.BK_ENTRY_LINE.format(file_name=entry.file_name, size=_format_size(entry.size_bytes))
            )
    return "\n".join(lines)


def _backup_main_keyboard(settings) -> dict:
    auto = settings.auto_backup_enabled
    tg = settings.telegram_on_backup
    az = settings.backup_az_enabled
    rows = [
        [
            inline_button(
                i18n.BTN_BK_AUTO.format(state=_on_off(auto)),
                callback_data=f"st:bk:auto:{0 if auto else 1}",
            )
        ],
        [
            inline_button(
                i18n.BTN_BK_TG.format(state=_on_off(tg)),
                callback_data=f"st:bk:tg:{0 if tg else 1}",
            ),
            inline_button(
                i18n.BTN_BK_AZ.format(state=_on_off(az)),
                callback_data=f"st:bk:az:{0 if az else 1}",
            ),
        ],
    ]
    if get_feature_service().is_enabled("awg2"):
        awg2 = settings.backup_awg2_enabled
        rows.append(
            [
                inline_button(
                    i18n.BTN_BK_AWG2.format(state=_on_off(awg2)),
                    callback_data=f"st:bk:awg2:{0 if awg2 else 1}",
                )
            ]
        )
    rows.extend(
        [
        [
            *[
                inline_button(
                    i18n.BK_PRESET_DAYS_BUTTON.format(days=days),
                    callback_data=f"st:bk:days:{days}",
                )
                for days in _DAY_PRESETS
            ]
        ],
        [
            inline_button(i18n.BK_CUSTOM_DAYS_BUTTON, callback_data="st:bk:ask:days"),
        ],
        [
            *[
                inline_button(
                    i18n.BK_PRESET_RETENTION_BUTTON.format(count=count),
                    callback_data=f"st:bk:ret:{count}",
                )
                for count in _RETENTION_PRESETS
            ]
        ],
        [
            inline_button(i18n.BK_CUSTOM_RETENTION_BUTTON, callback_data="st:bk:ask:ret"),
        ],
        [
            inline_button(i18n.BTN_BK_CREATE, callback_data="st:bk:cfrm:create"),
            inline_button(i18n.BTN_BK_TEST_TG, callback_data="st:bk:test"),
        ],
        [
            inline_button(i18n.BTN_BK_LIST, callback_data="st:bk:p:0"),
            inline_button(i18n.BTN_REFRESH, callback_data="st:bk"),
        ],
        [inline_button(i18n.BTN_BACK_TO_SETTINGS, callback_data="st:root")],
        ]
    )
    return inline_keyboard(rows)


def _format_backup_list(backups, *, page: int) -> str:
    total_pages = max(1, (len(backups) + _LIST_PAGE_SIZE - 1) // _LIST_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * _LIST_PAGE_SIZE
    chunk = backups[start : start + _LIST_PAGE_SIZE]
    lines = [i18n.BK_LIST_TITLE.format(page=page + 1, total_pages=total_pages)]
    if not chunk:
        lines.append(i18n.BK_LIST_EMPTY)
    else:
        for idx, entry in enumerate(chunk, start=start):
            lines.append(
                i18n.BK_ENTRY_INDEXED_LINE.format(
                    index=idx + 1,
                    file_name=entry.file_name,
                    size=_format_size(entry.size_bytes),
                    created_at=entry.created_at[:16],
                )
            )
    return "\n".join(lines)


def _backup_list_keyboard(backups, *, page: int) -> dict:
    total_pages = max(1, (len(backups) + _LIST_PAGE_SIZE - 1) // _LIST_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * _LIST_PAGE_SIZE
    chunk = backups[start : start + _LIST_PAGE_SIZE]

    rows: list[list] = []
    for entry in chunk:
        short = entry.file_name[:28] + "…" if len(entry.file_name) > 29 else entry.file_name
        token = _backup_token(entry.file_name)
        rows.append(
            [
                inline_button(i18n.BTN_BK_RESTORE.format(name=short), callback_data=f"st:bk:cfrm:rst:{token}"),
                inline_button(i18n.BTN_BK_DELETE, callback_data=f"st:bk:cfrm:del:{token}"),
            ]
        )

    nav: list = []
    if page > 0:
        nav.append(inline_button("◀️", callback_data=f"st:bk:p:{page - 1}"))
    if page < total_pages - 1:
        nav.append(inline_button("▶️", callback_data=f"st:bk:p:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([inline_button(i18n.BTN_BK_BACK, callback_data="st:bk")])
    return inline_keyboard(rows)


async def handle_settings_backups(ctx: BotContext, *, message_id: int | None = None) -> None:
    if not await _require_admin_ctx(ctx, feature="backups"):
        return
    settings = _get_backup_settings(ctx)
    backups = _list_backups()
    await _send_or_edit(
        ctx,
        _format_backup_menu(settings, backups),
        markup=_backup_main_keyboard(settings),
        message_id=message_id,
    )


async def _show_backup_list(ctx: BotContext, *, page: int, message_id: int | None) -> None:
    backups = _list_backups()
    await _send_or_edit(
        ctx,
        _format_backup_list(backups, page=page),
        markup=_backup_list_keyboard(backups, page=page),
        message_id=message_id,
    )


async def handle_backups_callback(ctx: BotContext, data: str, *, message_id: int | None) -> None:
    if not await _require_admin_ctx(ctx, feature="backups"):
        return

    rest = data[len("st:bk") :].lstrip(":")

    if rest.startswith("do:") and not await take_confirmation(ctx, data):
        return

    try:
        if rest == "":
            await handle_settings_backups(ctx, message_id=message_id)
            return

        if rest.startswith("p:"):
            page = int(rest.split(":", 1)[1]) if rest.split(":", 1)[1].isdigit() else 0
            await _show_backup_list(ctx, page=page, message_id=message_id)
            return

        if rest.startswith("auto:"):
            enabled = rest.endswith(":1")
            _apply_backup_settings_patch(
                ctx,
                BackupSettingsUpdate(auto_backup_enabled=enabled),
                log_details=f"field=auto_backup_enabled; value={enabled}",
            )
            await handle_settings_backups(ctx, message_id=message_id)
            return

        if rest.startswith("tg:"):
            enabled = rest.endswith(":1")
            _apply_backup_settings_patch(
                ctx,
                BackupSettingsUpdate(telegram_on_backup=enabled),
                log_details=f"field=telegram_on_backup; value={enabled}",
            )
            await handle_settings_backups(ctx, message_id=message_id)
            return

        if rest.startswith("az:"):
            enabled = rest.endswith(":1")
            _apply_backup_settings_patch(
                ctx,
                BackupSettingsUpdate(backup_az_enabled=enabled),
                log_details=f"field=backup_az_enabled; value={enabled}",
            )
            await handle_settings_backups(ctx, message_id=message_id)
            return

        if rest.startswith("awg2:"):
            enabled = rest.endswith(":1")
            _apply_backup_settings_patch(
                ctx,
                BackupSettingsUpdate(backup_awg2_enabled=enabled),
                log_details=f"field=backup_awg2_enabled; value={enabled}",
            )
            await handle_settings_backups(ctx, message_id=message_id)
            return

        if rest.startswith("days:"):
            raw = rest.split(":", 1)[1]
            value = int(raw) if raw.isdigit() else -1
            if value not in _DAY_PRESETS:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_UNKNOWN_PARAM)
                return
            _apply_backup_settings_patch(
                ctx,
                BackupSettingsUpdate(auto_backup_days=value),
                log_details=f"field=bk_days; value={value}",
            )
            await handle_settings_backups(ctx, message_id=message_id)
            return

        if rest.startswith("ret:"):
            raw = rest.split(":", 1)[1]
            value = int(raw) if raw.isdigit() else -1
            if value not in _RETENTION_PRESETS:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_UNKNOWN_PARAM)
                return
            _apply_backup_settings_patch(
                ctx,
                BackupSettingsUpdate(retention_count=value),
                log_details=f"field=bk_ret; value={value}",
            )
            await handle_settings_backups(ctx, message_id=message_id)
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

        if rest == "cfrm:create":
            markup = inline_keyboard(
                [
                    [
                        confirm_button(ctx, i18n.BK_BTN_CREATE_CONFIRM, callback_data="st:bk:do:create"),
                        inline_button(i18n.BTN_CANCEL, callback_data="st:bk"),
                    ]
                ]
            )
            await _send_or_edit(
                ctx,
                i18n.BK_CREATE_PROMPT,
                markup=markup,
                message_id=message_id,
            )
            return

        if rest == "do:create":
            backup_settings = _get_backup_settings(ctx)
            entry = await run_long_task(
                backup_operations.create_backup,
                ctx.db,
                BackupCreateRequest(
                    include_configs=True,
                    include_antizapret_backup=backup_settings.backup_az_enabled,
                    include_awg2_backup=backup_settings.backup_awg2_enabled,
                ),
                _actor(ctx),
            )
            text = i18n.BK_CREATED.format(file_name=entry.file_name)
            if entry.warnings:
                text += "\n" + i18n.BK_INCOMPLETE.format(warnings=escape("; ".join(entry.warnings)))
            await send_message(ctx.bot_token, ctx.chat_id, text)
            await handle_settings_backups(ctx)
            return

        if rest == "test":
            backup_settings = _get_backup_settings(ctx)
            result = await run_long_task(
                backup_operations.test_backup_telegram,
                ctx.db,
                BackupTestTelegramRequest(
                    include_antizapret_backup=backup_settings.backup_az_enabled,
                    include_awg2_backup=backup_settings.backup_awg2_enabled,
                ),
                _actor(ctx),
            )
            message = result.get("message") if isinstance(result, dict) else i18n.BK_TEST_QUEUED
            await send_message(ctx.bot_token, ctx.chat_id, f"✅ {message}")
            return

        if rest.startswith("cfrm:del:"):
            token = rest.split(":", 2)[2]
            entry, idx = _backup_by_token(token)
            if entry is None:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.BK_NOT_FOUND)
                return
            markup = inline_keyboard(
                [
                    [
                        confirm_button(ctx, i18n.BK_BTN_DELETE_CONFIRM, callback_data=f"st:bk:do:del:{token}"),
                        inline_button(i18n.BTN_CANCEL, callback_data=f"st:bk:p:{idx // _LIST_PAGE_SIZE}"),
                    ]
                ]
            )
            await _send_or_edit(
                ctx,
                i18n.BK_DELETE_PROMPT.format(file_name=entry.file_name),
                markup=markup,
                message_id=message_id,
            )
            return

        if rest.startswith("do:del:"):
            entry, idx = _backup_by_token(rest.split(":", 2)[2])
            if entry is None:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.BK_NOT_FOUND)
                return
            await run_long_task(
                backup_operations.delete_backup,
                entry.file_name,
                _actor(ctx),
                db=ctx.db,
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.BK_DELETED.format(file_name=entry.file_name))
            await _show_backup_list(ctx, page=idx // _LIST_PAGE_SIZE, message_id=message_id)
            return

        if rest.startswith("cfrm:rst:"):
            token = rest.split(":", 2)[2]
            entry, idx = _backup_by_token(token, ctx.db)
            if entry is None:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.BK_NOT_FOUND)
                return
            node_text, node_id = _restore_node_text(ctx, entry)
            markup = inline_keyboard(
                [
                    [
                        confirm_button(
                            ctx, i18n.BK_BTN_RESTORE_CONFIRM, callback_data=f"st:bk:do:rst:{token}:{node_id}"
                        ),
                        inline_button(i18n.BTN_CANCEL, callback_data=f"st:bk:p:{idx // _LIST_PAGE_SIZE}"),
                    ]
                ]
            )
            await _send_or_edit(
                ctx,
                i18n.BK_RESTORE_PROMPT.format(file_name=entry.file_name, restore_warn=node_text + i18n.BK_RESTORE_WARN),
                markup=markup,
                message_id=message_id,
            )
            return

        if rest.startswith("do:rst:"):
            token, _, node_id = rest.split(":", 2)[2].partition(":")
            entry, _ = _backup_by_token(token)
            if entry is None:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.BK_NOT_FOUND)
                return
            response = await run_long_task(
                backup_operations.restore_backup,
                ctx.db,
                BackupRestoreRequest(
                    file_name=entry.file_name,
                    node_id=int(node_id) if node_id.isdigit() else None,
                    skip_node_layers=node_id == _SKIP_NODE_LAYERS,
                ),
                _actor(ctx),
            )
            detail = getattr(response, "detail", None)
            raw_warnings = detail.get("warnings") if isinstance(detail, dict) else None
            warnings = (
                [str(item).strip() for item in raw_warnings if str(item).strip()]
                if isinstance(raw_warnings, list)
                else []
            )
            if warnings:
                await send_message(
                    ctx.bot_token,
                    ctx.chat_id,
                    i18n.BK_RESTORED_WARNINGS.format(
                        file_name=entry.file_name,
                        restart_message=backup_operations.RESTORE_RESTART_MESSAGE,
                        warnings=escape("\n".join(f"• {warning}" for warning in warnings)),
                    ),
                )
            else:
                await send_message(
                    ctx.bot_token,
                    ctx.chat_id,
                    i18n.BK_RESTORED.format(
                        file_name=entry.file_name,
                        restart_message=backup_operations.RESTORE_RESTART_MESSAGE,
                    ),
                )
            return

    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
        return
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(detail)}")
        return


async def handle_backups_text(ctx: BotContext, text: str) -> bool:
    pending = settings_fsm.get_pending(ctx.telegram_user_id)
    if pending is None or not pending.field.startswith("bk_"):
        return False

    if not await _require_admin_ctx(ctx, feature="backups"):
        settings_fsm.clear_pending(ctx.telegram_user_id)
        return True

    field = pending.field
    label, lo, hi = _FIELD_LABELS.get(field, (i18n.BK_DEFAULT_FIELD, 1, 30))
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
    if field == "bk_days":
        payload_kwargs["auto_backup_days"] = value
    elif field == "bk_ret":
        payload_kwargs["retention_count"] = value

    try:
        _apply_backup_settings_patch(
            ctx,
            BackupSettingsUpdate(**payload_kwargs),
            log_details=f"field={field}; value={value}",
        )
        await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_VALUE_SAVED.format(label=label, value=value))
        await handle_settings_backups(ctx)
    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
    return True
