"""Telegram bot /settings menu — Phase 3 settings from panel."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from html import escape
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import HTTPException
from starlette.requests import Request

from app.schemas import TelegramSettingsUpdate
from app.services.action_log import log_action
from app.services.admin_action_context import AdminActor, actor_from_telegram_bot
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.long_task_executor import run_long_task
from app.services import telegram_settings_service
from app.services.telegram_api import delete_message, get_webhook_info_result, send_message
from app.services.telegram_bot_handlers.base import (
    BotContext,
    TelegramBotSettingsSnapshot,
    inline_button,
    inline_keyboard,
    is_admin,
    load_telegram_bot_settings_snapshot,
    panel_root_url,
    unlinked_message,
)
from app.services.telegram_bot_handlers.ui import send_or_edit as _send_or_edit
from app.services.telegram_bot_handlers import settings_fsm
from app.services.telegram_bot_handlers.fsm_reset import reset_user_flows
from app.services import telegram_bot_i18n as i18n

_TG_WEBHOOK_TEXT_LIMIT = 3500


def _make_bot_request(ctx: BotContext) -> Request:
    from urllib.parse import urlparse

    url_root = (ctx.mini_app_url or "").removesuffix("/api/tg-mini").rstrip("/")
    if not url_root:
        url_root = "https://localhost"
    parsed = urlparse(url_root)
    scheme = parsed.scheme or "https"
    host = parsed.netloc or "localhost"
    hostname = parsed.hostname or "localhost"
    port = parsed.port or (443 if scheme == "https" else 80)
    headers = [
        (b"host", host.encode()),
        (b"x-forwarded-proto", scheme.encode()),
        (b"x-forwarded-host", host.encode()),
    ]
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/api/settings/telegram",
        "headers": headers,
        "scheme": scheme,
        "server": (hostname, port),
        "client": ("127.0.0.1", 0),
    }
    return Request(scope)


def _remote_addr(ctx: BotContext) -> str:
    return f"telegram:{ctx.telegram_user_id}"


def _bot_actor(ctx: BotContext) -> AdminActor:
    return actor_from_telegram_bot(ctx.user, ctx.telegram_user_id)


def _request_root(ctx: BotContext) -> str:
    return panel_root_url(ctx.mini_app_url) or "https://localhost"


def _log_bot_action(ctx: BotContext, action: str, details: str) -> None:
    if ctx.user is None:
        return
    if not details.startswith("source=telegram_bot"):
        details = f"source=telegram_bot; {details}"
    log_action(
        ctx.db,
        action=action,
        user_id=ctx.user.id,
        username=ctx.user.username,
        details=details,
        remote_addr=_remote_addr(ctx),
    )


def _get_telegram_settings(ctx: BotContext):
    return telegram_settings_service.build_telegram_settings_response(
        ctx.db, request_root=_request_root(ctx)
    )


def _apply_telegram_patch(
    ctx: BotContext,
    payload: TelegramSettingsUpdate,
    *,
    log_action_name: str = "settings_telegram_update",
    log_details: str,
) -> Any:
    try:
        if payload.bot_token is not None:
            from app.routers.settings_telegram import update_telegram_settings_from_bot

            result = update_telegram_settings_from_bot(
                payload,
                _make_bot_request(ctx),
                db=ctx.db,
                admin=ctx.user,
                background=None,
            )
            _log_bot_action(ctx, log_action_name, log_details)
            return result
        return telegram_settings_service.update_telegram_settings(
            payload,
            db=ctx.db,
            admin=ctx.user,
            actor=_bot_actor(ctx),
            request_root=_request_root(ctx),
            public_webhook_root=False,
            background=None,
            audit=True,
            audit_action=log_action_name,
            audit_details=log_details,
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        raise ValueError(detail) from exc


def _on_off(value: bool) -> str:
    return i18n.on_off(value)


def _yes_no(value: bool) -> str:
    return i18n.yes_no(value)


def _mask_webhook_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return i18n.TG_WEBHOOK_NONE
    try:
        parts = urlsplit(raw)
        path = parts.path or ""
        secret_prefix = "/api/telegram/webhook/"
        if path.startswith(secret_prefix):
            masked_path = f"{secret_prefix}***"
        elif path:
            segments = [segment for segment in path.split("/") if segment]
            if segments:
                segments[-1] = "***"
                masked_path = "/" + "/".join(segments)
            else:
                masked_path = path
        else:
            masked_path = path
        return escape(urlunsplit((parts.scheme, parts.netloc, masked_path, "", "")))
    except Exception:  # noqa: BLE001 - unparseable URL may carry the webhook secret; echo a placeholder
        return i18n.TG_WEBHOOK_URL_UNREADABLE


def _format_webhook_timestamp(value: Any) -> str:
    try:
        ts = int(value)
    except (TypeError, ValueError):
        return i18n.TG_WEBHOOK_NONE
    if ts <= 0:
        return i18n.TG_WEBHOOK_NONE
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _build_webhook_health_text(info: dict[str, Any], last_error_value: str) -> str:
    raw_url = str(info.get("url") or "")
    allowed_updates = info.get("allowed_updates") or []
    if isinstance(allowed_updates, (list, tuple, set)):
        allowed_updates_text = ", ".join(str(item) for item in allowed_updates if item) or i18n.TG_WEBHOOK_NONE
    else:
        allowed_updates_text = str(allowed_updates or i18n.TG_WEBHOOK_NONE)
    pending = info.get("pending_update_count")
    status_text = i18n.TG_WEBHOOK_REGISTERED if raw_url else i18n.TG_WEBHOOK_NOT_REGISTERED
    lines = [
        i18n.TG_WEBHOOK_HEALTH_TITLE,
        "",
        i18n.TG_WEBHOOK_LINE_STATUS.format(value=status_text),
        i18n.TG_WEBHOOK_LINE_URL.format(value=_mask_webhook_url(raw_url)),
        i18n.TG_WEBHOOK_LINE_PENDING.format(value=escape(str(pending if pending is not None else 0))),
        i18n.TG_WEBHOOK_LINE_IP.format(value=escape(str(info.get("ip_address") or i18n.TG_WEBHOOK_NONE))),
        i18n.TG_WEBHOOK_LINE_LAST_ERROR.format(value=last_error_value),
        i18n.TG_WEBHOOK_LINE_LAST_ERROR_DATE.format(
            value=escape(_format_webhook_timestamp(info.get("last_error_date")))
        ),
        i18n.TG_WEBHOOK_LINE_SYNC_ERROR_DATE.format(
            value=escape(_format_webhook_timestamp(info.get("last_synchronization_error_date")))
        ),
        i18n.TG_WEBHOOK_LINE_MAX_CONNECTIONS.format(
            value=escape(str(info.get("max_connections") or i18n.TG_WEBHOOK_NONE))
        ),
        i18n.TG_WEBHOOK_LINE_ALLOWED_UPDATES.format(value=escape(allowed_updates_text)),
        i18n.TG_WEBHOOK_LINE_CUSTOM_CERT.format(
            value=i18n.TG_WEBHOOK_CUSTOM_CERT_YES
            if info.get("has_custom_certificate")
            else i18n.TG_WEBHOOK_CUSTOM_CERT_NO
        ),
    ]
    return "\n".join(lines)


def format_webhook_health_text(info: dict) -> str:
    raw_error = str(info.get("last_error_message") or "").strip()
    if not raw_error:
        return _build_webhook_health_text(info, i18n.TG_WEBHOOK_NONE)

    def render(error_text: str) -> str:
        return _build_webhook_health_text(info, escape(error_text))

    full_text = render(raw_error)
    if len(full_text) <= _TG_WEBHOOK_TEXT_LIMIT:
        return full_text

    lo, hi = 0, len(raw_error)
    best = "..."
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = raw_error[:mid].rstrip() + "..."
        text = render(candidate)
        if len(text) <= _TG_WEBHOOK_TEXT_LIMIT:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    return render(best)


def format_webhook_health_error_text(error: str) -> str:
    detail = escape((error or "").strip() or i18n.SETTINGS_TG_WEBHOOK_URL_UNREADABLE_ERROR)
    return i18n.TG_WEBHOOK_FETCH_FAILED.format(detail=detail)


def _relay_enabled(ctx: BotContext) -> bool:
    from app.services.app_setting_store import _get_setting
    from app.services.telegram_transport import RELAY_NODES_SETTING, parse_relay_node_ids

    return bool(parse_relay_node_ids(_get_setting(ctx.db, RELAY_NODES_SETTING, "")))


def _relay_state(settings) -> str:
    if settings.relay_last_error:
        return i18n.TG_RELAY_STATE_ERROR
    if settings.relay_last_ok_at:
        return i18n.TG_RELAY_STATE_OK
    return i18n.TG_RELAY_STATE_PENDING


def _relay_status_text(settings) -> str:
    lines = [
        i18n.TG_RELAY_STATUS_TITLE,
        i18n.TG_RELAY_NODE_LINE.format(value=escape(settings.relay_last_node or "—")),
        i18n.TG_RELAY_LAST_OK_LINE.format(value=escape(settings.relay_last_ok_at or "—")),
    ]
    if settings.relay_last_error:
        lines.append(i18n.TG_RELAY_LAST_ERROR_LINE.format(value=escape(settings.relay_last_error)))
    return "\n".join(lines)


def _format_telegram_menu(settings) -> str:
    username = settings.bot_username or i18n.TG_USERNAME_DEFAULT
    if username and not username.startswith("@"):
        username = f"@{username}"
    chat = settings.chat_id or i18n.TG_CHAT_DEFAULT
    if settings.relay_node_ids:
        return i18n.TG_SETTINGS_BODY_RELAY.format(
            title=i18n.TG_SETTINGS_TITLE,
            token_icon=_yes_no(settings.bot_token_set),
            token_state=i18n.token_set(settings.bot_token_set),
            username=escape(username),
            max_age=settings.auth_max_age_seconds,
            chat_id=escape(chat),
            notify=_on_off(settings.notify_enabled),
            notify_backup=_on_off(settings.notify_on_backup),
            interactive=_on_off(settings.interactive_enabled),
            relay_state=_relay_state(settings),
            mini_app_url=escape(settings.mini_app_url or ""),
        )
    return i18n.TG_SETTINGS_BODY.format(
        title=i18n.TG_SETTINGS_TITLE,
        token_icon=_yes_no(settings.bot_token_set),
        token_state=i18n.token_set(settings.bot_token_set),
        username=escape(username),
        max_age=settings.auth_max_age_seconds,
        chat_id=escape(chat),
        notify=_on_off(settings.notify_enabled),
        notify_backup=_on_off(settings.notify_on_backup),
        interactive=_on_off(settings.interactive_enabled),
        webhook_icon=_yes_no(settings.webhook_registered),
        webhook_state=i18n.webhook_registered(settings.webhook_registered),
        mini_app_url=escape(settings.mini_app_url or ""),
    )


def _telegram_keyboard(settings) -> dict:
    ne = settings.notify_enabled
    nb = settings.notify_on_backup
    ie = settings.interactive_enabled
    token_ok = settings.bot_token_set
    rows = [
        [
            inline_button(
                i18n.BTN_TG_NOTIFY.format(state=_on_off(ne)),
                callback_data=f"st:tg:ne:{0 if ne else 1}",
            )
        ],
        [
            inline_button(
                i18n.BTN_TG_BACKUP.format(state=_on_off(nb)),
                callback_data=f"st:tg:nb:{0 if nb else 1}",
            )
        ],
        [
            inline_button(
                i18n.BTN_TG_INTERACTIVE.format(state=_on_off(ie)),
                callback_data="st:tg:ie:1" if not ie else "st:tg:cfrm:ie:0",
            )
        ],
        [
            inline_button(i18n.BTN_TG_USERNAME, callback_data="st:tg:ask:user"),
            inline_button(i18n.BTN_TG_CHAT, callback_data="st:tg:ask:chat"),
        ],
        [
            inline_button(i18n.BTN_TG_AGE, callback_data="st:tg:ask:age"),
            inline_button(i18n.BTN_TG_TOKEN, callback_data="st:tg:ask:token"),
        ],
    ]
    action_row: list = []
    if token_ok and settings.chat_id:
        action_row.append(inline_button(i18n.BTN_TG_TEST_CHAT, callback_data="st:tg:test"))
    action_row.append(
        inline_button(
            i18n.BTN_TG_RELAY_STATUS if settings.relay_node_ids else i18n.BTN_TG_WEBHOOK_STATUS,
            callback_data="st:tg:wh:status",
        )
    )
    if action_row:
        rows.append(action_row)
    rows.extend(
        [
            [inline_button(i18n.BTN_REFRESH, callback_data="st:tg")],
            [inline_button(i18n.BTN_BACK_TO_SETTINGS, callback_data="st:root")],
        ]
    )
    return inline_keyboard(rows)


def _settings_root_keyboard(*, relay_enabled: bool = False) -> dict:
    features = get_feature_service()
    rows: list[list[dict]] = []
    if not relay_enabled:
        rows.append(
            [
                inline_button(
                    i18n.BTN_SETTINGS_TELEGRAM_WEBHOOK,
                    callback_data="st:tg:wh:status",
                )
            ]
        )
    rows.extend(
        [
            [
                inline_button(i18n.BTN_SETTINGS_TELEGRAM, callback_data="st:tg"),
                inline_button(i18n.BTN_SETTINGS_NOTIFY, callback_data="st:an"),
            ]
        ]
    )
    monitoring_row = [
        inline_button(i18n.BTN_SETTINGS_MONITOR, callback_data="st:mon"),
    ]
    if features.is_enabled("backups"):
        monitoring_row.insert(
            0, inline_button(i18n.BTN_SETTINGS_BACKUPS, callback_data="st:bk")
        )
    rows.append(monitoring_row)
    module_row: list[dict] = []
    if features.is_enabled("security"):
        module_row.append(inline_button(i18n.BTN_SETTINGS_SECURITY, callback_data="st:sec"))
    if features.is_enabled("maintenance"):
        module_row.append(
            inline_button(i18n.BTN_SETTINGS_MAINTENANCE, callback_data="st:mnt")
        )
    if module_row:
        rows.append(module_row)
    rows.append([inline_button(i18n.BTN_BACK, callback_data="st:back")])
    return inline_keyboard(rows)


def _webhook_health_keyboard(*, relay_enabled: bool = False) -> dict:
    rows: list[list[dict]] = [
        [inline_button(i18n.BTN_REFRESH, callback_data="st:tg:wh:status")],
    ]
    if not relay_enabled:
        rows.append([inline_button(i18n.BTN_TG_WEBHOOK_REREGISTER, callback_data="st:tg:wh:reg")])
        rows.append([inline_button(i18n.BTN_TG_WEBHOOK_DELETE, callback_data="st:tg:cfrm:wh:del")])
    rows.append([inline_button(i18n.BTN_BACK_SETTINGS, callback_data="st:tg")])
    return inline_keyboard(rows)


def _settings_root_text(settings: TelegramBotSettingsSnapshot) -> str:
    return i18n.SETTINGS_ROOT_BODY.format(
        interactive=i18n.interactive_on_off(settings.interactive_enabled),
        token_state=i18n.token_set(settings.token_set),
        webhook_state=i18n.settings_root_webhook_state(settings.webhook_set_at),
        secret_state=i18n.settings_root_secret_state(settings.webhook_secret_set),
    )


async def _require_admin_ctx(ctx: BotContext, *, feature: str | None = None) -> bool:
    if ctx.user is None:
        await send_message(ctx.bot_token, ctx.chat_id, unlinked_message())
        return False
    if not is_admin(ctx.user):
        await send_message(ctx.bot_token, ctx.chat_id, i18n.ADMIN_ONLY)
        return False
    if feature is not None:
        if not get_feature_service().is_enabled(feature):
            await send_message(ctx.bot_token, ctx.chat_id, module_disabled_message(feature))
            return False
    return True


def _parse_int(raw: str, *, lo: int, hi: int) -> int | None:
    if not raw.isdigit():
        return None
    value = int(raw)
    if value < lo or value > hi:
        return None
    return value


async def handle_settings_root(ctx: BotContext, *, message_id: int | None = None) -> None:
    if not await _require_admin_ctx(ctx):
        return
    reset_user_flows(ctx.telegram_user_id)
    await _send_or_edit(
        ctx,
        _settings_root_text(ctx.settings),
        markup=_settings_root_keyboard(relay_enabled=_relay_enabled(ctx)),
        message_id=message_id,
    )


async def handle_settings_telegram(ctx: BotContext, *, message_id: int | None = None) -> None:
    if not await _require_admin_ctx(ctx):
        return
    reset_user_flows(ctx.telegram_user_id)
    settings = _get_telegram_settings(ctx)
    await _send_or_edit(
        ctx,
        _format_telegram_menu(settings),
        markup=_telegram_keyboard(settings),
        message_id=message_id,
    )


async def handle_webhook_health(ctx: BotContext, *, message_id: int | None = None) -> None:
    if not await _require_admin_ctx(ctx):
        return
    if _relay_enabled(ctx):
        settings = _get_telegram_settings(ctx)
        await _send_or_edit(
            ctx,
            _relay_status_text(settings),
            markup=_webhook_health_keyboard(relay_enabled=True),
            message_id=message_id,
        )
        return
    result = await get_webhook_info_result(ctx.bot_token)
    text = (
        format_webhook_health_text(result.result if isinstance(result.result, dict) else {})
        if result.ok
        else format_webhook_health_error_text(result.error or "")
    )
    await _send_or_edit(
        ctx,
        text,
        markup=_webhook_health_keyboard(),
        message_id=message_id,
    )


async def _ask_text_input(ctx: BotContext, field: settings_fsm.FieldKind, prompt: str) -> None:
    settings_fsm.set_pending(ctx.telegram_user_id, field)
    await send_message(
        ctx.bot_token,
        ctx.chat_id,
        prompt,
        reply_markup={"force_reply": True, "selective": True},
    )


async def handle_settings_callback(ctx: BotContext, data: str, *, message_id: int | None) -> None:
    keeps_token_step = data in {"st:tg:cfrm:token", "st:tg:do:token"}
    keeps_security_step = data.startswith("st:sec:tmp:") and data.rsplit(":", 1)[-1].isdigit()
    reset_user_flows(
        ctx.telegram_user_id,
        keep="settings" if keeps_token_step or keeps_security_step else None,
    )
    if data == "st:back":
        from app.services.telegram_bot_handlers.start import handle_start

        if message_id is not None:
            await delete_message(ctx.bot_token, ctx.chat_id, message_id)
        await handle_start(ctx)
        return

    if data == "st:root":
        await handle_settings_root(ctx, message_id=message_id)
        return

    if data == "st:tg":
        await handle_settings_telegram(ctx, message_id=message_id)
        return

    if data == "st:an" or data.startswith("st:an:"):
        from app.services.telegram_bot_handlers.settings_admin_notify import handle_admin_notify_callback

        await handle_admin_notify_callback(ctx, data, message_id=message_id)
        return

    if data == "st:mon" or data.startswith("st:mon:"):
        from app.services.telegram_bot_handlers.settings_monitor import handle_monitor_callback

        await handle_monitor_callback(ctx, data, message_id=message_id)
        return

    if data == "st:bk" or data.startswith("st:bk:"):
        from app.services.telegram_bot_handlers.settings_backups import handle_backups_callback

        await handle_backups_callback(ctx, data, message_id=message_id)
        return

    if data == "st:mnt" or data.startswith("st:mnt:"):
        from app.services.telegram_bot_handlers.settings_maintenance import handle_maintenance_callback

        await handle_maintenance_callback(ctx, data, message_id=message_id)
        return

    if data == "st:sec" or data.startswith("st:sec:"):
        from app.services.telegram_bot_handlers.settings_security import handle_security_callback

        await handle_security_callback(ctx, data, message_id=message_id)
        return

    if not data.startswith("st:tg:"):
        return

    if not await _require_admin_ctx(ctx):
        return

    rest = data[len("st:tg:") :]

    try:
        if rest.startswith("ne:"):
            enabled = rest.endswith(":1")
            await run_long_task(
                _apply_telegram_patch,
                ctx,
                TelegramSettingsUpdate(notify_enabled=enabled),
                log_details=f"field=notify_enabled; value={enabled}",
            )
            await handle_settings_telegram(ctx, message_id=message_id)
            return

        if rest.startswith("nb:"):
            enabled = rest.endswith(":1")
            await run_long_task(
                _apply_telegram_patch,
                ctx,
                TelegramSettingsUpdate(notify_on_backup=enabled),
                log_details=f"field=notify_on_backup; value={enabled}",
            )
            await handle_settings_telegram(ctx, message_id=message_id)
            return

        if rest == "ie:1":
            await run_long_task(
                _apply_telegram_patch,
                ctx,
                TelegramSettingsUpdate(interactive_enabled=True),
                log_details="field=interactive_enabled; value=true",
            )
            await handle_settings_telegram(ctx, message_id=message_id)
            return

        if rest == "cfrm:ie:0":
            markup = inline_keyboard(
                [
                    [
                        inline_button(i18n.BTN_YES, callback_data="st:tg:do:ie:0"),
                        inline_button(i18n.BTN_CANCEL, callback_data="st:tg"),
                    ]
                ]
            )
            await _send_or_edit(
                ctx,
                i18n.SETTINGS_TG_CONFIRM_DISABLE,
                markup=markup,
                message_id=message_id,
            )
            return

        if rest == "do:ie:0":
            await run_long_task(
                _apply_telegram_patch,
                ctx,
                TelegramSettingsUpdate(interactive_enabled=False),
                log_details="field=interactive_enabled; value=false",
            )
            await handle_settings_telegram(ctx, message_id=message_id)
            return

        if rest == "ask:user":
            await _ask_text_input(ctx, "user", i18n.TG_ASK_USERNAME)
            return

        if rest == "ask:chat":
            await _ask_text_input(ctx, "chat", i18n.TG_ASK_CHAT)
            return

        if rest == "ask:age":
            await _ask_text_input(ctx, "age", i18n.TG_ASK_AGE)
            return

        if rest == "ask:token":
            await _ask_text_input(ctx, "token", i18n.TG_ASK_TOKEN)
            return

        if rest == "cfrm:token":
            pending = settings_fsm.get_pending(ctx.telegram_user_id)
            if not pending or pending.field != "token" or not pending.value:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.TG_NO_PENDING_TOKEN)
                return
            markup = inline_keyboard(
                [
                    [
                        inline_button(i18n.BTN_YES, callback_data="st:tg:do:token"),
                        inline_button(i18n.BTN_CANCEL, callback_data="st:tg"),
                    ]
                ]
            )
            await _send_or_edit(
                ctx,
                i18n.SETTINGS_TG_CONFIRM_TOKEN,
                markup=markup,
                message_id=message_id,
            )
            return

        if rest == "do:token":
            pending = settings_fsm.get_pending(ctx.telegram_user_id)
            if not pending or pending.field != "token" or not pending.value:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.TG_NO_PENDING_TOKEN_SHORT)
                return
            token = pending.value.strip()
            settings_fsm.clear_pending(ctx.telegram_user_id)
            result = await run_long_task(
                _apply_telegram_patch,
                ctx,
                TelegramSettingsUpdate(bot_token=token),
                log_action_name="settings_telegram_token",
                log_details="action=token_change",
            )
            new_ctx = replace(
                ctx,
                bot_token=token,
                settings=load_telegram_bot_settings_snapshot(ctx.db),
            )
            from app.routers.settings_telegram import _sync_bot_commands_best_effort

            await asyncio.to_thread(_sync_bot_commands_best_effort, token)
            text = "✅ Токен бота обновлён."
            webhook_error = getattr(result, "webhook_error", "") or ""
            if webhook_error:
                text += f"\n⚠️ {escape(webhook_error)}"
            elif (
                getattr(result, "interactive_enabled", False)
                and not getattr(result, "relay_node_ids", [])
                and not getattr(result, "webhook_registered", False)
            ):
                text += "\n⚠️ Webhook не зарегистрирован — откройте «Telegram» и нажмите «Подключить бота»."
            await send_message(new_ctx.bot_token, new_ctx.chat_id, text)
            await handle_settings_telegram(new_ctx)
            return

        if rest == "test":
            result = await run_long_task(
                telegram_settings_service.test_telegram,
                ctx.db,
                _bot_actor(ctx),
                audit=True,
            )
            message = result.message if result is not None else ""
            await send_message(ctx.bot_token, ctx.chat_id, f"✅ {message}")
            return

        if rest == "wh:reg":
            if _relay_enabled(ctx):
                await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_TG_RELAY_NO_WEBHOOK)
                return
            await run_long_task(
                telegram_settings_service.register_telegram_webhook,
                ctx.db,
                _bot_actor(ctx),
                request_root=_request_root(ctx),
                audit=True,
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_TG_WEBHOOK_REGISTERED)
            await handle_webhook_health(ctx, message_id=message_id)
            return

        if rest == "wh:status":
            await handle_webhook_health(ctx, message_id=message_id)
            return

        if rest == "cfrm:wh:del":
            if _relay_enabled(ctx):
                await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_TG_RELAY_NO_WEBHOOK)
                return
            markup = inline_keyboard(
                [
                    [
                        inline_button(i18n.BTN_YES, callback_data="st:tg:do:wh:del"),
                        inline_button(i18n.BTN_CANCEL, callback_data="st:tg"),
                    ]
                ]
            )
            await _send_or_edit(
                ctx,
                i18n.SETTINGS_TG_CONFIRM_WEBHOOK_DELETE,
                markup=markup,
                message_id=message_id,
            )
            return

        if rest == "do:wh:del":
            if _relay_enabled(ctx):
                await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_TG_RELAY_NO_WEBHOOK)
                return
            await run_long_task(
                telegram_settings_service.unregister_telegram_webhook,
                ctx.db,
                _bot_actor(ctx),
                request_root=_request_root(ctx),
                audit=True,
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_TG_WEBHOOK_DELETED)
            await handle_webhook_health(ctx, message_id=message_id)
            return

    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
        return
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(detail)}")
        return


async def handle_settings_text(ctx: BotContext, text: str, *, message_id: int | None = None) -> bool:
    """Process FSM text input. Returns True if consumed."""
    from app.services.telegram_bot_handlers.settings_admin_notify import handle_admin_notify_text
    from app.services.telegram_bot_handlers.settings_monitor import handle_monitor_text
    from app.services.telegram_bot_handlers.settings_backups import handle_backups_text
    from app.services.telegram_bot_handlers.settings_security import handle_security_text

    if await handle_admin_notify_text(ctx, text):
        return True
    if await handle_monitor_text(ctx, text):
        return True
    if await handle_backups_text(ctx, text):
        return True
    if await handle_security_text(ctx, text):
        return True

    pending = settings_fsm.get_pending(ctx.telegram_user_id)
    if pending is None:
        return False
    if not await _require_admin_ctx(ctx):
        settings_fsm.clear_pending(ctx.telegram_user_id)
        return True

    raw = (text or "").strip()
    if not raw:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.VALUE_EMPTY)
        return True

    try:
        if pending.field == "token":
            settings_fsm.set_pending_value(ctx.telegram_user_id, raw)
            if message_id is not None:
                await delete_message(ctx.bot_token, ctx.chat_id, message_id)
            markup = inline_keyboard(
                [
                    [
                        inline_button(i18n.SETTINGS_TG_BTN_CONFIRM_TOKEN, callback_data="st:tg:cfrm:token"),
                        inline_button(i18n.BTN_CANCEL, callback_data="st:tg"),
                    ]
                ]
            )
            await send_message(
                ctx.bot_token,
                ctx.chat_id,
                i18n.SETTINGS_TG_CONFIRM_TOKEN,
                reply_markup=markup,
            )
            return True

        if pending.field == "user":
            settings_fsm.clear_pending(ctx.telegram_user_id)
            await run_long_task(
                _apply_telegram_patch,
                ctx,
                TelegramSettingsUpdate(bot_username=raw),
                log_details=f"field=bot_username; value={raw.lstrip('@')}",
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_TG_USERNAME_SAVED)
            await handle_settings_telegram(ctx)
            return True

        if pending.field == "chat":
            settings_fsm.clear_pending(ctx.telegram_user_id)
            await run_long_task(
                _apply_telegram_patch,
                ctx,
                TelegramSettingsUpdate(chat_id=raw),
                log_details=f"field=chat_id; value={raw}",
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_TG_CHAT_SAVED)
            await handle_settings_telegram(ctx)
            return True

        if pending.field == "age":
            if not raw.isdigit():
                await send_message(ctx.bot_token, ctx.chat_id, i18n.TG_AGE_INVALID)
                return True
            age = int(raw)
            if age < 30 or age > 86400:
                await send_message(ctx.bot_token, ctx.chat_id, i18n.TG_AGE_RANGE)
                return True
            settings_fsm.clear_pending(ctx.telegram_user_id)
            await run_long_task(
                _apply_telegram_patch,
                ctx,
                TelegramSettingsUpdate(auth_max_age_seconds=age),
                log_details=f"field=auth_max_age_seconds; value={age}",
            )
            await send_message(ctx.bot_token, ctx.chat_id, i18n.SETTINGS_TG_AGE_SAVED.format(age=age))
            await handle_settings_telegram(ctx)
            return True

    except ValueError as exc:
        await send_message(ctx.bot_token, ctx.chat_id, f"❌ {escape(str(exc))}")
        return True

    return True
