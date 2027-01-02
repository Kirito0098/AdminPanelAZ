"""Telegram settings, notification and webhook operations without Starlette Request."""

from __future__ import annotations

import html
import json
import logging
import secrets
from datetime import datetime, timezone
from typing import Callable
from urllib.parse import urlsplit

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import DEFAULT_TG_NOTIFY_EVENTS, Node, User
from app.schemas import (
    AdminNotifyEventItem,
    AdminNotifyGroupInfo,
    AdminNotifySettingsResponse,
    AdminNotifySettingsUpdate,
    MessageResponse,
    TelegramRelayNode,
    TelegramSettingsResponse,
    TelegramSettingsUpdate,
)
from app.services.admin_action_context import (
    AdminActor,
    audit_admin_action,
    notify_admin_settings_change,
)
from app.services.admin_notify import (
    TG_NOTIFY_EVENT_GROUP_BY_KEY,
    TG_NOTIFY_EVENT_GROUPS,
    TG_NOTIFY_EVENT_LABELS,
)
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.panel_publish_info import resolve_published_url_root
from app.services.telegram import send_tg_message, send_tg_message_result
from app.services.telegram_api import (
    delete_webhook_sync,
    get_me_sync,
    reset_chat_menu_button_sync,
    set_webhook_sync,
)
from app.services.telegram_bot_command_rate_limit import get_bot_command_rate_limits, set_bot_command_rate_limits
from app.services.active_web_session import active_web_session_service
from app.services.telegram_link import notify_telegram_unlinked, release_telegram_of_pending_deletion
from app.services.telegram_recipients import (
    ALL_RECIPIENTS_SETTING,
    get_notify_recipient_user_ids,
    get_setting_chat_ids,
    join_chat_ids,
    join_user_ids,
    parse_chat_ids,
    resolve_notify_recipient_users,
)
from app.services.telegram_transport import RELAY_NODES_SETTING, parse_relay_node_ids, relay_node_ineligible_reason

logger = logging.getLogger(__name__)



def normalize_bot_username(value: str) -> str:
    return value.strip().lstrip("@")


def ensure_webhook_secret(db: Session) -> str:
    secret = _get_setting(db, "telegram_webhook_secret")
    if not secret:
        secret = secrets.token_urlsafe(32)
        _set_setting(db, "telegram_webhook_secret", secret)
    return secret


def webhook_url(request_root: str, secret: str) -> str:
    root = (request_root or "").rstrip("/")
    return f"{root}/api/telegram/webhook/{secret}"


def build_mini_app_url(root: str) -> str:
    return f"{(root or '').rstrip('/')}/api/tg-mini"


def resolve_telegram_mini_app_url(db: Session, *, request_root: str | None = None) -> str:
    if request_root:
        return build_mini_app_url(request_root)
    published_root = resolve_published_url_root()
    if published_root:
        return build_mini_app_url(published_root)
    return _get_setting(db, "telegram_mini_app_url")


def configure_bot_menu(db: Session, token: str) -> None:
    from app.services.telegram_bot_commands import sync_bot_commands

    synced = sync_bot_commands(db, token)
    if not synced["default"]:
        detail = synced["errors"][0] if synced["errors"] else "Не удалось настроить команды бота"
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=detail)
    ok, error = reset_chat_menu_button_sync(token)
    if not ok:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=error)


def sync_bot_commands_best_effort(token: str) -> None:
    from app.services.telegram_bot_commands import sync_bot_commands

    if not token:
        return
    session = SessionLocal()
    try:
        sync_bot_commands(session, token)
    except Exception:  # noqa: BLE001 - Telegram/network failure must not break saving settings
        logger.warning("bot commands sync failed", exc_info=True)
    finally:
        session.close()


def register_webhook(
    db: Session,
    request_root: str,
    bot_token: str,
    *,
    set_webhook_fn: Callable | None = None,
    configure_menu_fn: Callable | None = None,
    url_builder: Callable[[str], str] | None = None,
    menu_best_effort: bool = False,
) -> str:
    secret = ensure_webhook_secret(db)
    db.commit()
    set_fn = set_webhook_fn or set_webhook_sync
    target_url = url_builder(secret) if url_builder is not None else webhook_url(request_root, secret)
    ok, error = set_fn(bot_token, target_url, secret_token=secret)
    if not ok:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=error)
    _set_setting(db, "telegram_webhook_set_at", datetime.now(timezone.utc).isoformat())
    _set_setting(db, "telegram_webhook_secret_required", "true")
    db.commit()
    menu_fn = configure_menu_fn or configure_bot_menu
    try:
        menu_fn(db, bot_token)
    except HTTPException as exc:
        if not menu_best_effort:
            raise
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        logger.warning("telegram bot menu configuration failed after webhook registration: %s", detail)
        return detail
    return ""


def build_telegram_settings_response(
    db: Session,
    *,
    request_root: str,
) -> TelegramSettingsResponse:
    max_age_raw = _get_setting(db, "telegram_auth_max_age_seconds")
    max_age = int(max_age_raw) if max_age_raw.isdigit() else 300
    max_age = max(30, min(max_age, 86400))
    root = (request_root or "https://localhost").rstrip("/")
    parsed_root = urlsplit(root)
    trusted_origin = (
        f"{parsed_root.scheme}://{parsed_root.netloc}"
        if parsed_root.scheme and parsed_root.netloc
        else root
    )
    webhook_set_at = _get_setting(db, "telegram_webhook_set_at")
    webhook_secret = _get_setting(db, "telegram_webhook_secret")
    bot_token_set = bool(_get_setting(db, "telegram_bot_token"))
    bot_username = _get_setting(db, "telegram_bot_username")
    oidc_enabled = _get_setting(db, "telegram_oidc_enabled", "false") == "true"
    oidc_client_id = _get_setting(db, "telegram_oidc_client_id")
    oidc_client_secret_set = bool(_get_setting(db, "telegram_oidc_client_secret"))
    legacy_login_enabled = _get_setting(db, "telegram_legacy_login_enabled", "true") != "false" and not oidc_enabled
    oidc_ready = oidc_enabled and bool(oidc_client_id and oidc_client_secret_set)
    legacy_ready = legacy_login_enabled and bot_token_set and bool(bot_username)
    auth_method: str = "oidc" if oidc_enabled else ("legacy" if legacy_login_enabled else "none")
    chat_ids = get_setting_chat_ids(lambda key, default="": _get_setting(db, key, default))
    bot_limits = get_bot_command_rate_limits(db)
    relay_nodes = [
        TelegramRelayNode(id=node.id, name=node.name, unavailable_reason=relay_node_ineligible_reason(node))
        for node in db.query(Node).order_by(Node.name).all()
        if not node.is_local and (node.node_kind or "vpn") == "vpn"
    ]
    return TelegramSettingsResponse(
        bot_token_set=bot_token_set,
        bot_username=bot_username,
        auth_max_age_seconds=max_age,
        mini_app_url=build_mini_app_url(root),
        chat_id=join_chat_ids(chat_ids),
        chat_ids=chat_ids,
        notify_on_backup=_get_setting(db, "backup_telegram_enabled", "false") == "true",
        notify_enabled=_get_setting(db, "telegram_notify_enabled", "false") == "true",
        interactive_enabled=_get_setting(db, "telegram_bot_interactive_enabled", "false") == "true",
        webhook_registered=bool(webhook_set_at),
        webhook_secret_set=bool(webhook_secret),
        webhook_set_at=webhook_set_at,
        oidc_enabled=oidc_enabled,
        oidc_client_id=oidc_client_id,
        oidc_client_secret_set=oidc_client_secret_set,
        oidc_callback_url=f"{root}/api/auth/telegram/oidc/callback",
        oidc_trusted_origin=trusted_origin,
        legacy_login_enabled=legacy_login_enabled,
        auth_method=auth_method,
        login_ready=oidc_ready or legacy_ready,
        bot_command_rate_max=bot_limits["max_requests"],
        bot_command_rate_window_seconds=bot_limits["window_seconds"],
        bot_command_rate_limit_enabled=get_settings().telegram_bot_command_rate_limit_enabled,
        relay_node_ids=parse_relay_node_ids(_get_setting(db, RELAY_NODES_SETTING)),
        relay_nodes=relay_nodes,
        relay_last_ok_at=_get_setting(db, "telegram_relay_last_ok_at"),
        relay_last_error=_get_setting(db, "telegram_relay_last_error"),
        relay_last_node=_get_setting(db, "telegram_relay_last_node"),
        accept_access_requests=_get_setting(db, "telegram_accept_access_requests", "false") == "true",
        pending_request_cap=int(_get_setting(db, "telegram_new_user_request_pending_cap", "50") or 50),
    )


def _setting_changes(payload: TelegramSettingsUpdate) -> str:
    return ", ".join(sorted(payload.model_dump(exclude_none=True).keys())) or "no-op"


def update_telegram_settings(
    payload: TelegramSettingsUpdate,
    *,
    db: Session,
    admin: User,
    actor: AdminActor,
    request_root: str,
    public_webhook_root: bool,
    background=None,
    sync_commands_task: Callable[[str], None] | None = None,
    get_me_fn: Callable | None = None,
    delete_webhook_fn: Callable | None = None,
    set_webhook_fn: Callable | None = None,
    configure_menu_fn: Callable | None = None,
    audit: bool = True,
    audit_action: str = "settings_telegram_update",
    audit_details: str | None = None,
) -> TelegramSettingsResponse:
    old_token = (_get_setting(db, "telegram_bot_token") or "").strip()
    new_token = payload.bot_token.strip() if payload.bot_token is not None else None
    token_changed = new_token is not None and new_token != old_token
    relay_enabled = bool((_get_setting(db, RELAY_NODES_SETTING) or "").strip())
    db.commit()

    get_me = get_me_fn or get_me_sync
    delete_webhook = delete_webhook_fn or delete_webhook_sync

    webhook_error = ""
    if token_changed and new_token:
        ok, error = get_me(new_token)
        if not ok:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error)
    if token_changed and old_token:
        ok, error = delete_webhook(old_token)
        if not ok:
            webhook_error = error
    if payload.interactive_enabled is False and not token_changed and old_token:
        ok, error = delete_webhook(old_token)
        if not ok:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=error)

    if payload.bot_token is not None:
        _set_setting(db, "telegram_bot_token", new_token or "")
    if payload.bot_username is not None:
        _set_setting(db, "telegram_bot_username", normalize_bot_username(payload.bot_username))
    if payload.auth_max_age_seconds is not None:
        _set_setting(db, "telegram_auth_max_age_seconds", str(payload.auth_max_age_seconds))
    if payload.chat_ids is not None:
        _set_setting(db, "telegram_chat_id", join_chat_ids(payload.chat_ids))
    elif payload.chat_id is not None:
        _set_setting(db, "telegram_chat_id", join_chat_ids(parse_chat_ids(payload.chat_id)))
    if payload.notify_enabled is not None:
        _set_setting(db, "telegram_notify_enabled", "true" if payload.notify_enabled else "false")
    if payload.notify_on_backup is not None:
        _set_setting(db, "backup_telegram_enabled", "true" if payload.notify_on_backup else "false")
    if payload.interactive_enabled is not None:
        _set_setting(db, "telegram_bot_interactive_enabled", "true" if payload.interactive_enabled else "false")
        if payload.interactive_enabled:
            ensure_webhook_secret(db)
        else:
            _set_setting(db, "telegram_webhook_set_at", "")
    if payload.auth_method is not None:
        if payload.auth_method == "oidc":
            _set_setting(db, "telegram_oidc_enabled", "true")
            _set_setting(db, "telegram_legacy_login_enabled", "false")
        elif payload.auth_method == "legacy":
            _set_setting(db, "telegram_oidc_enabled", "false")
            _set_setting(db, "telegram_legacy_login_enabled", "true")
        else:
            _set_setting(db, "telegram_oidc_enabled", "false")
            _set_setting(db, "telegram_legacy_login_enabled", "false")
    if payload.oidc_enabled is not None:
        _set_setting(db, "telegram_oidc_enabled", "true" if payload.oidc_enabled else "false")
        if payload.oidc_enabled:
            _set_setting(db, "telegram_legacy_login_enabled", "false")
    if payload.oidc_client_id is not None:
        _set_setting(db, "telegram_oidc_client_id", payload.oidc_client_id.strip())
    if payload.oidc_client_secret is not None:
        _set_setting(db, "telegram_oidc_client_secret", payload.oidc_client_secret.strip())
    if payload.legacy_login_enabled is not None and payload.auth_method is None:
        if payload.legacy_login_enabled:
            _set_setting(db, "telegram_oidc_enabled", "false")
            _set_setting(db, "telegram_legacy_login_enabled", "true")
        else:
            _set_setting(db, "telegram_legacy_login_enabled", "false")
    if payload.bot_command_rate_max is not None or payload.bot_command_rate_window_seconds is not None:
        set_bot_command_rate_limits(
            db,
            max_requests=payload.bot_command_rate_max,
            window_seconds=payload.bot_command_rate_window_seconds,
        )
    if payload.accept_access_requests is not None:
        _set_setting(db, "telegram_accept_access_requests", "true" if payload.accept_access_requests else "false")
    if payload.pending_request_cap is not None:
        _set_setting(db, "telegram_new_user_request_pending_cap", str(payload.pending_request_cap))
    if request_root:
        _set_setting(db, "telegram_mini_app_url", build_mini_app_url(request_root))
    if token_changed:
        _set_setting(db, "telegram_webhook_secret", "")
        _set_setting(db, "telegram_webhook_secret_required", "false")
        _set_setting(db, "telegram_webhook_set_at", "")
    db.commit()

    bot_token = (_get_setting(db, "telegram_bot_token") or "").strip()
    bot_enabled = _get_setting(db, "telegram_bot_interactive_enabled", "false") == "true"
    if token_changed and bot_token and bot_enabled and not relay_enabled and public_webhook_root:
        try:
            register_webhook(
                db,
                request_root,
                bot_token,
                set_webhook_fn=set_webhook_fn,
                configure_menu_fn=configure_menu_fn,
            )
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
            webhook_error = f"{webhook_error}; {detail}" if webhook_error else detail
    if bot_token and background is not None and (bot_enabled or token_changed):
        background.add_task(sync_commands_task or sync_bot_commands_best_effort, bot_token)
    if audit:
        audit_admin_action(db, actor, audit_action, audit_details or _setting_changes(payload))
    notify_admin_settings_change(db, actor, "settings_telegram_auth_update")
    response = build_telegram_settings_response(db, request_root=request_root)
    response.webhook_error = webhook_error
    return response


def build_admin_notify_settings_response(db: Session, user: User) -> AdminNotifySettingsResponse:
    from app.services.node_status_notify import get_node_offline_grace_seconds
    from app.services.user_reminder_service import get_reminder_settings

    merged = user.merged_tg_notify_events()
    stored_recipients = get_notify_recipient_user_ids(lambda key, default="": _get_setting(db, key, default))
    recipient_user_ids = stored_recipients or []
    return AdminNotifySettingsResponse(
        telegram_id=user.telegram_id or "",
        recipient_user_ids=recipient_user_ids,
        recipient_user_ids_all=stored_recipients is None,
        notify_enabled=_get_setting(db, "telegram_notify_enabled", "false") == "true",
        bot_token_set=bool(_get_setting(db, "telegram_bot_token")),
        events=[
            AdminNotifyEventItem(
                key=key,
                label=label,
                enabled=merged.get(key, False),
                group=TG_NOTIFY_EVENT_GROUP_BY_KEY.get(key, ""),
            )
            for key, label in TG_NOTIFY_EVENT_LABELS
        ],
        groups=[
            AdminNotifyGroupInfo(group=group_id, title=title, icon=icon, keys=list(keys))
            for group_id, title, icon, keys in TG_NOTIFY_EVENT_GROUPS
        ],
        node_offline_grace_seconds=get_node_offline_grace_seconds(db),
        user_reminders=get_reminder_settings(db),
    )


def apply_notify_recipient_update(
    db: Session,
    *,
    recipient_user_ids: list[int] | None,
    recipient_user_ids_all: bool | None,
) -> None:
    if recipient_user_ids_all is not None:
        _set_setting(db, ALL_RECIPIENTS_SETTING, "true" if recipient_user_ids_all else "false")
        if recipient_user_ids_all:
            _set_setting(db, "telegram_notify_recipient_user_ids", "")
        elif recipient_user_ids is not None:
            _set_setting(db, "telegram_notify_recipient_user_ids", join_user_ids(recipient_user_ids))
        elif not (_get_setting(db, "telegram_notify_recipient_user_ids", "") or "").strip():
            _set_setting(db, "telegram_notify_recipient_user_ids", "[]")
        return
    if recipient_user_ids is not None:
        _set_setting(db, "telegram_notify_recipient_user_ids", join_user_ids(recipient_user_ids))
        _set_setting(db, ALL_RECIPIENTS_SETTING, "false")


def update_admin_notify_settings(
    db: Session,
    payload: AdminNotifySettingsUpdate,
    admin: User,
    actor: AdminActor,
    *,
    details: str | None = None,
    audit: bool = True,
    keep_session_id: str | None = None,
) -> AdminNotifySettingsResponse:
    old_telegram_id = admin.telegram_id
    apply_notify_recipient_update(
        db,
        recipient_user_ids=payload.recipient_user_ids,
        recipient_user_ids_all=payload.recipient_user_ids_all,
    )
    if payload.telegram_id is not None:
        tg_id = payload.telegram_id.strip()
        if tg_id:
            release_telegram_of_pending_deletion(db, tg_id, keep_user_id=admin.id)
            existing = (
                db.query(User)
                .filter(
                    User.telegram_id == tg_id,
                    User.id != admin.id,
                    User.provision_state != "pending_deletion",
                )
                .first()
            )
            if existing:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Этот Telegram ID уже привязан к другому пользователю",
                )
            admin.telegram_id = tg_id
        else:
            admin.telegram_id = None
        active_web_session_service.end_sessions_after_telegram_change(
            db, admin, old_telegram_id=old_telegram_id, keep_session_id=keep_session_id
        )
    if payload.events is not None:
        merged = admin.merged_tg_notify_events()
        for key in DEFAULT_TG_NOTIFY_EVENTS:
            if key in payload.events:
                merged[key] = payload.events[key]
        admin.tg_notify_events = json.dumps(merged)
    if payload.node_offline_grace_seconds is not None:
        from app.services.node_status_notify import set_node_offline_grace_seconds

        set_node_offline_grace_seconds(db, payload.node_offline_grace_seconds)
    if payload.user_reminders is not None:
        from app.services.user_reminder_service import set_reminder_settings

        set_reminder_settings(db, payload.user_reminders)
    db.commit()
    db.refresh(admin)
    if payload.telegram_id is not None:
        notify_telegram_unlinked(
            db,
            old_telegram_id=old_telegram_id,
            new_telegram_id=admin.telegram_id,
            username=admin.username,
        )
    if audit:
        audit_admin_action(db, actor, "settings_admin_notify_update", details or "settings_admin_notify_update")
    return build_admin_notify_settings_response(db, admin)


def _notify_recipients_for_tests(db: Session, admin: User) -> list[User]:
    recipients = resolve_notify_recipient_users(db, lambda key, default="": _get_setting(db, key, default))
    if recipients:
        return recipients
    if admin.telegram_id:
        return [admin]
    return []


def _send_test_message_to_recipients(db: Session, admin: User, text: str) -> tuple[int, int]:
    from app.services.notification_delivery import record

    bot_token = _get_setting(db, "telegram_bot_token")
    if not bot_token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Токен бота не настроен")
    recipients = _notify_recipients_for_tests(db, admin)
    if not recipients:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Выберите получателей с Telegram ID в настройках уведомлений",
        )
    sent = 0
    targets = [(user.id, user.username, user.telegram_id) for user in recipients if user.telegram_id]
    db.commit()
    for user_id, username, chat in targets:
        ok, code = send_tg_message_result(bot_token, chat, text, single_attempt=True)
        record(db.get_bind(), username, "test", ok, code, test=True, user_id=user_id)
        if ok:
            sent += 1
    if sent == 0:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Не удалось отправить сообщение в Telegram")
    return sent, len(recipients)


def send_test_admin_notify(
    db: Session,
    admin: User,
    actor: AdminActor,
    *,
    audit: bool = True,
) -> MessageResponse:
    merged = admin.merged_tg_notify_events()
    enabled = [label for key, label in TG_NOTIFY_EVENT_LABELS if merged.get(key)]
    events_text = "\n".join(f"  ✓ {item}" for item in enabled) if enabled else "  (нет включённых событий)"
    text = (
        "🔔 <b>Тест уведомлений AdminPanelAZ</b>\n\n"
        f"Аккаунт: <code>{html.escape(admin.username)}</code>\n\n"
        f"Включённые события:\n{events_text}"
    )
    sent, total = _send_test_message_to_recipients(db, admin, text)
    if audit:
        audit_admin_action(db, actor, "settings_admin_notify_test", "action=test")
    return MessageResponse(message=f"Тестовое сообщение отправлено ({sent} из {total})")


def send_test_telegram_message(
    db: Session,
    *,
    missing_recipients_detail: str = "Укажите токен бота и получателей бэкапа",
) -> MessageResponse:
    bot_token = _get_setting(db, "telegram_bot_token")
    chat_ids = get_setting_chat_ids(lambda key, default="": _get_setting(db, key, default))
    if not bot_token or not chat_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=missing_recipients_detail)
    sent = 0
    for chat_id in chat_ids:
        if send_tg_message(
            bot_token,
            chat_id,
            "✅ <b>AdminPanelAZ</b>: тестовое уведомление Telegram",
            run_async=False,
        ):
            sent += 1
    if sent == 0:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Не удалось отправить сообщение в Telegram")
    return MessageResponse(message=f"Тестовое сообщение отправлено ({sent} из {len(chat_ids)})")


def test_telegram(db: Session, actor: AdminActor, *, audit: bool = True) -> MessageResponse:
    result = send_test_telegram_message(db)
    if audit:
        audit_admin_action(db, actor, "settings_telegram_test", "action=test")
    return result


def register_telegram_webhook(
    db: Session,
    actor: AdminActor,
    *,
    request_root: str,
    audit: bool = True,
) -> TelegramSettingsResponse:
    if not get_feature_service().is_enabled("telegram"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=module_disabled_message("telegram"))
    bot_token = _get_setting(db, "telegram_bot_token")
    if not bot_token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Токен бота не настроен")
    if _get_setting(db, "telegram_bot_interactive_enabled", "false") != "true":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Интерактивный бот не включён")
    if _get_setting(db, RELAY_NODES_SETTING):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Включена связь через узел: webhook не нужен"
        )
    register_webhook(db, request_root, bot_token)
    db.commit()
    if audit:
        audit_admin_action(db, actor, "settings_telegram_webhook", "action=register")
    notify_admin_settings_change(db, actor, "settings_telegram_auth_update")
    return build_telegram_settings_response(db, request_root=request_root)


def unregister_telegram_webhook(
    db: Session,
    actor: AdminActor,
    *,
    request_root: str,
    audit: bool = True,
) -> TelegramSettingsResponse:
    bot_token = _get_setting(db, "telegram_bot_token")
    db.commit()
    if bot_token:
        ok, error = delete_webhook_sync(bot_token)
        if not ok:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=error)
        menu_ok, menu_error = reset_chat_menu_button_sync(bot_token)
        if not menu_ok:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=menu_error)
    _set_setting(db, "telegram_webhook_set_at", "")
    db.commit()
    if audit:
        audit_admin_action(db, actor, "settings_telegram_webhook", "action=delete")
    notify_admin_settings_change(db, actor, "settings_telegram_auth_update")
    return build_telegram_settings_response(db, request_root=request_root)
