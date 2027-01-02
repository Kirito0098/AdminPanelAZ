import logging
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.auth import bearer_session_id, require_admin
from app.config import get_settings
from app.database import get_db
from app.models import DEFAULT_TG_NOTIFY_EVENTS, Node, User
from app.schemas import (
    AdminNotifyEventTestRequest,
    AdminNotifySettingsResponse,
    AdminNotifySettingsUpdate,
    MessageResponse,
    NocReportPreviewRequest,
    TelegramRelayCheck,
    TelegramRelayUpdate,
    TelegramSettingsResponse,
    TelegramSettingsUpdate,
)
from app.services.admin_notify import (
    TG_NOTIFY_EVENT_LABELS,
    admin_notify_service,
    send_notify_event_preview,
)
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.noc_report import send_noc_report_preview, send_weekly_image_preview
from app.services.notify_time import get_client_timezone_from_request
from app.services.panel_publish_info import resolve_request_url_root
from app.services.telegram_api import (
    delete_webhook_sync,
    get_me_sync,
    set_webhook_sync,
)
from app.services.telegram_transport import (
    RELAY_CHECK_TIMEOUT,
    RELAY_NODES_SETTING,
    TelegramRelayError,
    call_via_node,
    mark_relay_node_failed,
    relay_node_ineligible_reason,
)
from app.services import telegram_preview, telegram_settings_service
from app.services.admin_action_context import actor_from_request, audit_admin_action

router = APIRouter(tags=["maintenance"])
logger = logging.getLogger(__name__)


def _normalize_bot_username(value: str) -> str:
    return telegram_settings_service.normalize_bot_username(value)


def _ensure_webhook_secret(db: Session) -> str:
    return telegram_settings_service.ensure_webhook_secret(db)


def _webhook_url(request: Request, secret: str) -> str:
    root = resolve_request_url_root(request, behind_nginx=get_settings().behind_nginx).rstrip("/")
    return telegram_settings_service.webhook_url(root, secret)


def _has_public_webhook_root(request: Request) -> bool:
    root = resolve_request_url_root(request, behind_nginx=get_settings().behind_nginx).rstrip("/")
    host = (urlsplit(root).hostname or "").lower()
    return bool(host) and host not in {"localhost", "127.0.0.1", "::1"}


def _configure_bot_menu(db: Session, token: str) -> None:
    telegram_settings_service.configure_bot_menu(db, token)


def _register_webhook(
    db: Session, request: Request, bot_token: str, *, menu_best_effort: bool = False
) -> str:
    return telegram_settings_service.register_webhook(
        db,
        "",
        bot_token,
        set_webhook_fn=set_webhook_sync,
        configure_menu_fn=_configure_bot_menu,
        url_builder=lambda secret: _webhook_url(request, secret),
        menu_best_effort=menu_best_effort,
    )


def _sync_bot_commands_best_effort(token: str) -> None:
    telegram_settings_service.sync_bot_commands_best_effort(token)


def _telegram_settings_response(db: Session, request: Request) -> TelegramSettingsResponse:
    root = resolve_request_url_root(request, behind_nginx=get_settings().behind_nginx).rstrip("/")
    return telegram_settings_service.build_telegram_settings_response(db, request_root=root)


@router.get("/settings/telegram", response_model=TelegramSettingsResponse)
def get_telegram_settings(
    request: Request,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    return _telegram_settings_response(db, request)


@router.patch("/settings/telegram", response_model=TelegramSettingsResponse)
def update_telegram_settings(
    payload: TelegramSettingsUpdate,
    request: Request,
    *,
    background: BackgroundTasks = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return _update_telegram_settings_impl(
        payload, request, background=background, db=db, admin=admin, audit=True
    )


def update_telegram_settings_from_bot(
    payload: TelegramSettingsUpdate,
    request: Request,
    *,
    background: BackgroundTasks = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return _update_telegram_settings_impl(
        payload, request, background=background, db=db, admin=admin, audit=False
    )


def _update_telegram_settings_impl(
    payload: TelegramSettingsUpdate,
    request: Request,
    *,
    background: BackgroundTasks = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    audit: bool = True,
):
    root = resolve_request_url_root(request, behind_nginx=get_settings().behind_nginx).rstrip("/")
    return telegram_settings_service.update_telegram_settings(
        payload,
        db=db,
        admin=admin,
        actor=actor_from_request(admin, request),
        request_root=root,
        public_webhook_root=_has_public_webhook_root(request),
        background=background,
        sync_commands_task=_sync_bot_commands_best_effort,
        get_me_fn=get_me_sync,
        delete_webhook_fn=delete_webhook_sync,
        set_webhook_fn=set_webhook_sync,
        configure_menu_fn=_configure_bot_menu,
        audit=audit,
    )


def _admin_notify_settings_response(db: Session, user: User) -> AdminNotifySettingsResponse:
    return telegram_settings_service.build_admin_notify_settings_response(db, user)


def _notify_recipients_for_tests(db: Session, admin: User) -> list[User]:
    return telegram_settings_service._notify_recipients_for_tests(db, admin)


def _send_test_message_to_recipients(db: Session, admin: User, text: str) -> tuple[int, int]:
    return telegram_settings_service._send_test_message_to_recipients(db, admin, text)


@router.get("/settings/admin-notify", response_model=AdminNotifySettingsResponse)
def get_admin_notify_settings(
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return _admin_notify_settings_response(db, admin)


@router.patch("/settings/admin-notify", response_model=AdminNotifySettingsResponse)
def update_admin_notify_settings(
    payload: AdminNotifySettingsUpdate,
    request: Request = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return telegram_settings_service.update_admin_notify_settings(
        db,
        payload,
        admin,
        actor_from_request(admin, request),
        audit=payload is not None,
        keep_session_id=bearer_session_id(request) if request is not None else None,
    )


@router.post("/settings/admin-notify/test", response_model=MessageResponse)
def test_admin_notify(
    request: Request = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return telegram_settings_service.send_test_admin_notify(
        db, admin, actor_from_request(admin, request)
    )


@router.post("/settings/admin-notify/test-event", response_model=MessageResponse)
def test_admin_notify_event(
    payload: AdminNotifyEventTestRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    event_key = payload.event.strip()
    if event_key not in DEFAULT_TG_NOTIFY_EVENTS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Неизвестный тип события")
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
    for user in recipients:
        if not user.telegram_id:
            continue
        if event_key == "noc_report":
            ok = send_noc_report_preview(
                db,
                period="daily",
                telegram_id=user.telegram_id,
                bot_token=bot_token,
            )
        else:
            ok = send_notify_event_preview(
                event_key=event_key,
                telegram_id=user.telegram_id,
                bot_token=bot_token,
                actor_username=user.username,
            )
        telegram_preview.record_delivery(db.get_bind(), user.username, event_key, ok, None,
                                         test=True, user_id=user.id)
        if ok:
            sent += 1
    if sent == 0:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Не удалось отправить сообщение в Telegram")

    label = dict(TG_NOTIFY_EVENT_LABELS).get(event_key, event_key)
    return MessageResponse(message=f"Пример «{label}» отправлен ({sent} из {len(recipients)})")


@router.post("/settings/admin-notify/test-noc-report", response_model=MessageResponse)
def test_noc_report_preview(
    payload: NocReportPreviewRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    if not get_feature_service().is_enabled("telegram"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=module_disabled_message("telegram"))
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
    for user in recipients:
        if not user.telegram_id:
            continue
        ok = send_noc_report_preview(
            db,
            period=payload.period,
            telegram_id=user.telegram_id,
            bot_token=bot_token,
        )
        telegram_preview.record_delivery(db.get_bind(), user.username, payload.period, ok, None,
                                         test=True, user_id=user.id)
        if ok:
            sent += 1
    if sent == 0:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Не удалось отправить сообщение в Telegram")

    label = "еженедельная" if payload.period == "weekly" else "ежедневная"
    return MessageResponse(message=f"NOC сводка ({label}) отправлена ({sent} из {len(recipients)})")


@router.post("/settings/admin-notify/test-noc-image", response_model=MessageResponse)
def test_noc_weekly_image_preview(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    if not get_feature_service().is_enabled("telegram"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=module_disabled_message("telegram"))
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
    for user in recipients:
        if not user.telegram_id:
            continue
        ok = send_weekly_image_preview(db, telegram_id=user.telegram_id, bot_token=bot_token)
        telegram_preview.record_delivery(db.get_bind(), getattr(user, "username", None), "image", ok, None,
                                         test=True, user_id=user.id)
        if ok:
            sent += 1
    if sent == 0:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Не удалось отправить изображение в Telegram")

    return MessageResponse(message=f"NOC weekly изображение отправлено ({sent} из {len(recipients)})")


def send_test_telegram_message(
    db: Session,
    *,
    missing_recipients_detail: str = "Укажите токен бота и получателей бэкапа",
) -> MessageResponse:
    return telegram_settings_service.send_test_telegram_message(
        db, missing_recipients_detail=missing_recipients_detail
    )


@router.post("/settings/telegram/test", response_model=MessageResponse)
def test_telegram(
    request: Request = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return telegram_settings_service.test_telegram(db, actor_from_request(admin, request))


@router.post("/settings/telegram/webhook/register", response_model=TelegramSettingsResponse)
def register_telegram_webhook(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    root = resolve_request_url_root(request, behind_nginx=get_settings().behind_nginx).rstrip("/")
    return telegram_settings_service.register_telegram_webhook(
        db, actor_from_request(admin, request), request_root=root
    )


@router.delete("/settings/telegram/webhook", response_model=TelegramSettingsResponse)
def unregister_telegram_webhook(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    root = resolve_request_url_root(request, behind_nginx=get_settings().behind_nginx).rstrip("/")
    return telegram_settings_service.unregister_telegram_webhook(
        db, actor_from_request(admin, request), request_root=root
    )


def _check_relay_node(token: str, node_id: int, node_name: str) -> TelegramRelayCheck:
    try:
        envelope, _name = call_via_node(
            node_id,
            lambda adapter: adapter.telegram_bot_api(
                token, "getMe", b"{}", "application/json", timeout=RELAY_CHECK_TIMEOUT
            ),
        )
    except TelegramRelayError as exc:
        mark_relay_node_failed(node_id)
        return TelegramRelayCheck(id=node_id, name=node_name, ok=False, error=str(exc))
    body = envelope["body"]
    if not body.get("ok"):
        return TelegramRelayCheck(
            id=node_id, name=node_name, ok=False, error=str(body.get("description") or "Telegram отклонил токен бота")
        )
    return TelegramRelayCheck(id=node_id, name=node_name, ok=True)


@router.put("/settings/telegram/relay", response_model=TelegramSettingsResponse)
def update_telegram_relay(
    payload: TelegramRelayUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    checks: list[TelegramRelayCheck] = []
    webhook_warning = ""
    if not payload.node_ids:
        previous = _get_setting(db, RELAY_NODES_SETTING)
        previous_webhook_set_at = _get_setting(db, "telegram_webhook_set_at")
        previous_secret_required = _get_setting(db, "telegram_webhook_secret_required")
        _set_setting(db, RELAY_NODES_SETTING, "")
        token = _get_setting(db, "telegram_bot_token")
        if token and _get_setting(db, "telegram_bot_interactive_enabled", "false") == "true":
            db.commit()
            try:
                webhook_warning = _register_webhook(db, request, token, menu_best_effort=True)
            except HTTPException:
                _set_setting(db, RELAY_NODES_SETTING, previous)
                _set_setting(db, "telegram_webhook_set_at", previous_webhook_set_at)
                _set_setting(db, "telegram_webhook_secret_required", previous_secret_required)
                db.commit()
                raise
        else:
            _set_setting(db, "telegram_webhook_set_at", "")
    else:
        node_refs: list[tuple[int, str]] = []
        for node_id in payload.node_ids:
            node = db.get(Node, node_id)
            if node is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Узел #{node_id} не найден")
            reason = relay_node_ineligible_reason(node)
            if reason:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"«{node.name}»: {reason}")
            node_refs.append((node.id, node.name))
        token = _get_setting(db, "telegram_bot_token")
        # Проверка узлов ходит по сети — транзакцию чтения закрываем заранее.
        db.commit()
        if token:
            checks = [_check_relay_node(token, node_id, name) for node_id, name in node_refs]
            if not any(check.ok for check in checks):
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Ни один узел не достучался до Telegram: " + "; ".join(c.error for c in checks),
                )
        previous = _get_setting(db, RELAY_NODES_SETTING)
        previous_mini_app_url = _get_setting(db, "telegram_mini_app_url")
        previous_last_error = _get_setting(db, "telegram_relay_last_error")
        root = resolve_request_url_root(request, behind_nginx=get_settings().behind_nginx).rstrip("/")
        _set_setting(db, RELAY_NODES_SETTING, ",".join(str(node_id) for node_id in payload.node_ids))
        _set_setting(db, "telegram_mini_app_url", f"{root}/api/tg-mini")
        _set_setting(db, "telegram_relay_last_error", "")
        db.commit()
        if token:
            ok, error = delete_webhook_sync(token)
            if not ok:
                _set_setting(db, RELAY_NODES_SETTING, previous)
                _set_setting(db, "telegram_mini_app_url", previous_mini_app_url)
                _set_setting(db, "telegram_relay_last_error", previous_last_error)
                db.commit()
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=error)
        _set_setting(db, "telegram_webhook_set_at", "")
        db.commit()
        if token:
            try:
                _configure_bot_menu(db, token)
            except HTTPException as exc:
                webhook_warning = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
                logger.warning(
                    "telegram bot menu configuration failed after switching to relay: %s", webhook_warning
                )
    db.commit()
    audit_admin_action(
        db,
        actor_from_request(admin, request),
        "settings_telegram_relay",
        details=f"action={'enable' if payload.node_ids else 'disable'}; nodes={len(payload.node_ids)}",
    )
    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="settings_telegram_auth_update",
        client_timezone=get_client_timezone_from_request(request),
    )
    response = _telegram_settings_response(db, request)
    if webhook_warning:
        response.webhook_error = webhook_warning
    response.relay_check = checks
    return response

@router.get("/settings/admin-notify/history")
def telegram_delivery_log(
    db: Session = Depends(get_db), _: User = Depends(require_admin),
    before_id: int | None = Query(None, ge=1), limit: int = Query(100, ge=1, le=100),
    result: Literal["", "accepted", "error", "unknown", "test", "suppressed"] = "",
):
    return telegram_preview.history(db, before_id=before_id, limit=limit, result=result)


@router.post("/settings/admin-notify/preview")
def telegram_notify_preview(
    payload: AdminNotifyEventTestRequest, db: Session = Depends(get_db), admin: User = Depends(require_admin)
):
    return telegram_preview.preview(db, admin, payload.event)


@router.post("/settings/admin-notify/test-self")
def telegram_notify_test_self(
    payload: AdminNotifyEventTestRequest, db: Session = Depends(get_db), admin: User = Depends(require_admin)
):
    return telegram_preview.preview(db, admin, payload.event, send=True)


@router.post("/settings/telegram/diagnostics")
def telegram_diagnostics(request: Request, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    root = resolve_request_url_root(request, behind_nginx=get_settings().behind_nginx)
    return telegram_preview.diagnostics(db, _telegram_settings_response(db, request), _check_relay_node, root=root)
