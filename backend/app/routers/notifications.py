"""Центр уведомлений: REST-лента + SSE-поток с авторизацией через stream ticket.

Все эндпоинты админ-only. Лента и «отметить прочитанное» принимают обычный
Authorization-заголовок SPA; SSE-поток принимает разовый ticket (браузер не может
послать Authorization в query строке SSE) и шлёт событие только при изменении
снимка состояния.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from time import monotonic
from typing import Callable, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import SessionLocal, get_db
from app.models import BELL_NOTIFY_CATEGORIES, User, UserAccessRequest, UserRole
from app.schemas import (
    BellNotifyAdmin,
    BellNotifyAdminsResponse,
    MarkReadRequest,
    MarkReadResponse,
    NotificationPreferences,
    NotificationPreferencesUpdate,
    NotificationStateResponse,
    NotificationStateUpdate,
    NotificationsListResponse,
)
from app.services import notification_delivery, notification_policy as policy
from app.services.node_sync.groups import require_ha_primary_for_config_ops
from app.services.action_log import log_action
from app.services.admin_panel_notifications import (
    _UNSET,
    clear_stream_update,
    list_notifications_for_admin,
    mark_filtered_notifications_read,
    mark_notifications_read,
    notifications_stream_snapshot,
    set_notification_state,
    stream_update_pending,
)
from app.services.feature_guards import get_feature_service
from app.services.ip_restriction import ip_restriction_service
from app.services.stream_ticket import (
    admin_from_stream_ticket,
    stream_access_allowed,
    stream_ticket_context,
)
from app.services.user_access_requests import (
    expire_stale_pending_requests,
    refresh_expired_request_cards,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/notifications", tags=["notifications"])

_STREAM_NAME = "notifications"
# Fallback-опрос между тиками: сигнал живёт только в своём процессе, поэтому
# при нескольких воркерах uvicorn или смене состояния без уведомления (например,
# прогресс user_provision) лента обновляется не реже этого интервала.
_POLL_INTERVAL_SECONDS = 15.0
_HEARTBEAT_INTERVAL_SECONDS = 15
_STREAM_SIGNAL_POLL_SECONDS = 0.25
_MAX_CONSECUTIVE_TICK_ERRORS = 3

# Фабрика сессий для тиков SSE-потока. В проде — SessionLocal (живая БД),
# в тестах подменяется на тестовую sqlite-сессию через monkeypatch.
_db_session_factory: Callable[[], Session] = SessionLocal


@router.get(
    "",
    response_model=NotificationsListResponse,
    summary="Лента уведомлений для админа",
)
def get_notifications(
    category: str | None = Query(default=None, description="Фильтр по категории"),
    level: Literal["info", "warning", "error"] | None = Query(default=None, description="Фильтр по уровню"),
    unread_only: bool = Query(default=False, description="Только непрочитанные"),
    q: str | None = Query(default=None, max_length=100, description="Поиск по заголовку и тексту"),
    hidden_only: bool = Query(default=False, description="Только скрытые"),
    limit: int = Query(default=50, ge=1, le=100, description="Размер страницы"),
    before_id: int | None = Query(default=None, description="id строго меньше — страница назад"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    items, unread, counts = list_notifications_for_admin(
        db,
        admin,
        category=category,
        level=level,
        unread_only=unread_only,
        q=q,
        hidden_only=hidden_only,
        before_id=before_id,
        limit=limit,
    )
    pending = 0
    if get_feature_service().is_enabled("user_provisioning"):
        refresh_expired_request_cards(expire_stale_pending_requests(db))
        pending = (
            db.query(UserAccessRequest)
            .filter(UserAccessRequest.status == "pending")
            .count()
        )
    return {
        "items": items,
        "unread_count": unread,
        "pending_requests_count": pending,
        "counts": counts,
    }


@router.get(
    "/preferences",
    response_model=NotificationPreferences,
    summary="Подписка админа на категории уведомлений",
)
def get_notification_preferences(admin: User = Depends(require_admin)):
    return {"categories": admin.bell_categories()}


def _merged_bell_categories(existing: dict[str, bool], patch: dict[str, bool]) -> dict[str, bool]:
    unknown = set(patch) - set(BELL_NOTIFY_CATEGORIES)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Неизвестные категории: {', '.join(sorted(unknown))}",
        )
    merged = {key: bool(existing.get(key, True)) for key in BELL_NOTIFY_CATEGORIES}
    for key, value in patch.items():
        merged[key] = bool(value)
    return merged


@router.put(
    "/preferences",
    response_model=NotificationPreferences,
    summary="Сохранить подписку на категории уведомлений",
)
def put_notification_preferences(
    request: Request,
    body: NotificationPreferencesUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    merged = _merged_bell_categories(admin.bell_categories(), body.categories)
    admin.bell_notify_categories = json.dumps(merged, ensure_ascii=False)
    db.add(admin)
    db.commit()
    db.refresh(admin)
    result = {"categories": admin.bell_categories()}
    log_action(
        db,
        action="bell_prefs_update",
        user_id=admin.id,
        username=admin.username,
        remote_addr=ip_restriction_service.get_client_ip(request),
        details=f"target={admin.username} categories={json.dumps(merged, sort_keys=True)}",
    )
    return result


@router.get(
    "/admins",
    response_model=BellNotifyAdminsResponse,
    summary="Подписки админов на категории уведомлений",
)
def get_bell_notify_admins(
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    admins = (
        db.query(User)
        .filter(User.role == UserRole.admin)
        .order_by(User.username)
        .all()
    )
    return {
        "admins": [
            {
                "user_id": item.id,
                "username": item.username,
                "categories": item.bell_categories(),
            }
            for item in admins
        ]
    }


@router.put(
    "/admins/{user_id}",
    response_model=BellNotifyAdmin,
    summary="Сохранить подписку админа на категории уведомлений",
)
def put_bell_notify_admin(
    user_id: int,
    request: Request,
    body: NotificationPreferencesUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if target is None or target.role != UserRole.admin:
        raise HTTPException(status_code=404, detail="Админ не найден")
    merged = _merged_bell_categories(target.bell_categories(), body.categories)
    target.bell_notify_categories = json.dumps(merged, ensure_ascii=False)
    db.add(target)
    db.commit()
    db.refresh(target)
    result = {
        "user_id": target.id,
        "username": target.username,
        "categories": target.bell_categories(),
    }
    log_action(
        db,
        action="bell_prefs_update",
        user_id=admin.id,
        username=admin.username,
        remote_addr=ip_restriction_service.get_client_ip(request),
        details=f"target={target.username} categories={json.dumps(merged, sort_keys=True)}",
    )
    return result


@router.post(
    "/read",
    response_model=MarkReadResponse,
    summary="Отметить уведомления прочитанными до up_to_id",
)
def post_read(
    request: Request,
    body: MarkReadRequest,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    has_filters = (
        body.category is not None
        or body.level is not None
        or body.unread_only
        or bool((body.q or "").strip())
        or body.hidden_only
        or body.all_enabled
    )
    if body.up_to_id is not None and not has_filters:
        mark_notifications_read(db, admin, body.up_to_id)
    else:
        mark_filtered_notifications_read(
            db,
            admin,
            category=body.category,
            level=body.level,
            unread_only=body.unread_only,
            q=body.q,
            hidden_only=body.hidden_only,
            all_enabled=body.all_enabled,
        )
    log_action(
        db,
        action="notification_read",
        user_id=admin.id,
        username=admin.username,
        remote_addr=ip_restriction_service.get_client_ip(request),
        details=(
            f"up_to_id={body.up_to_id} category={body.category} level={body.level} "
            f"filtered={has_filters}"
        ),
    )
    return {"ok": True}


@router.post(
    "/{notification_id}/state",
    response_model=NotificationStateResponse,
    summary="Личное состояние уведомления: прочитано / скрыто / отложено",
)
def post_notification_state(
    request: Request,
    notification_id: int,
    body: NotificationStateUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    snoozed_until: object = _UNSET
    if "snoozed_until" in body.model_fields_set:
        snoozed_until = None
        if body.snoozed_until is not None:
            value = body.snoozed_until
            if value.tzinfo is not None:
                value = value.astimezone(timezone.utc).replace(tzinfo=None)
            if value <= datetime.utcnow():
                raise HTTPException(
                    status_code=422, detail="Срок откладывания должен быть в будущем"
                )
            snoozed_until = value
    state = set_notification_state(
        db,
        admin,
        notification_id,
        read=body.read,
        hidden=body.hidden,
        snoozed_until=snoozed_until,
    )
    if state is None:
        raise HTTPException(status_code=404, detail="Уведомление не найдено")
    if snoozed_until is _UNSET:
        snooze_text = "unchanged"
    else:
        snooze_text = snoozed_until.isoformat() if snoozed_until is not None else "cleared"
    log_action(
        db,
        action="notification_state",
        user_id=admin.id,
        username=admin.username,
        remote_addr=ip_restriction_service.get_client_ip(request),
        details=(
            f"notification_id={notification_id} read={body.read} hidden={body.hidden} "
            f"snoozed_until={snooze_text}"
        ),
    )
    return {"state": state}


@router.get(
    "/stream",
    summary="SSE-поток уведомлений (авторизация через stream ticket)",
)
def notifications_stream(
    request: Request,
    ticket: str = Query(..., description="Разовый ticket из POST /api/stream-ticket"),
):
    auth_db = _db_session_factory()
    try:
        stream_admin = admin_from_stream_ticket(auth_db, ticket, _STREAM_NAME)
        stream_ctx = stream_ticket_context(stream_admin)
    finally:
        auth_db.close()

    def _stream_access_ok() -> bool:
        check_db = _db_session_factory()
        try:
            return stream_access_allowed(check_db, stream_ctx, require_admin=True)
        finally:
            check_db.close()

    stream_user_id: int | None = None
    if isinstance(stream_ctx, dict):
        try:
            stream_user_id = int(stream_ctx.get("user_id"))
        except (TypeError, ValueError):
            stream_user_id = None

    async def _wait_for_stream_signal() -> bool:
        deadline = monotonic() + _POLL_INTERVAL_SECONDS
        while True:
            if stream_update_pending():
                return True
            remaining = deadline - monotonic()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(_STREAM_SIGNAL_POLL_SECONDS, remaining))

    async def event_generator() -> str:
        previous: str | None = None
        consecutive_errors = 0
        last_heartbeat = monotonic()
        while True:
            if await request.is_disconnected():
                break
            if stream_ctx is not None:
                try:
                    still_allowed = await asyncio.to_thread(_stream_access_ok)
                except Exception as exc:  # noqa: BLE001 - fail closed if auth storage fails
                    logger.warning("notifications stream auth check failed: %s", exc)
                    still_allowed = False
                if not still_allowed:
                    break
            now = monotonic()
            if now - last_heartbeat >= _HEARTBEAT_INTERVAL_SECONDS:
                yield ": heartbeat\n\n"
                last_heartbeat = monotonic()
            # Сначала снимок, потом ожидание сигнала: запись, случившаяся во время
            # снимка, выставит событие и будущий wait вернётся сразу.
            clear_stream_update()
            db = _db_session_factory()
            try:
                snap = await asyncio.to_thread(
                    notifications_stream_snapshot, db, stream_user_id
                )
            except Exception as exc:  # тик потока не должен рвать соединение
                logger.warning("notifications stream tick failed: %s", exc)
                previous = None
                consecutive_errors += 1
                yield f"event: error\ndata: {json.dumps({'detail': str(exc)}, default=str)}\n\n"
                if consecutive_errors >= _MAX_CONSECUTIVE_TICK_ERRORS:
                    break
            else:
                consecutive_errors = 0
                payload = json.dumps(snap, sort_keys=True, default=str)
                if payload != previous:
                    previous = payload
                    yield f"event: update\ndata: {payload}\n\n"
            finally:
                db.close()
            await _wait_for_stream_signal()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/deliveries")
def delivery_history(
    db: Session = Depends(get_db), _: User = Depends(require_admin),
    channel: Literal["", "panel", "telegram"] = "",
    result: Literal["", "accepted", "error", "unknown", "test", "suppressed"] = "",
    before_id: int | None = Query(None, ge=1), limit: int = Query(25, ge=1, le=100),
):
    return notification_delivery.page(db, channel=channel, result=result, before_id=before_id, limit=limit)


@router.post("/deliveries/{source_id}/retry")
def retry_delivery(
    source_id: int, ticket: str = Body(embed=True, pattern=r"^[a-f0-9]{32}$"),
    db: Session = Depends(get_db), admin: User = Depends(require_admin),
):
    require_ha_primary_for_config_ops(db)
    return notification_delivery.retry(db, source_id, ticket, actor=admin)


@router.get("/policy/preview")
def preview_delivery_policy(
    event: Literal["high_cpu", "high_ram", "alert_rule"],
    rule_id: int | None = Query(None, gt=0),
    node_id: int | None = Query(None, gt=0),
    backend_cpu: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    return policy.preview(db, event, rule_id, node_id=node_id, backend_cpu=backend_cpu)


@router.get("/policy")
def get_delivery_policy(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return policy.status(db)


@router.put("/policy")
def set_delivery_policy(body: policy.Change, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    policy.change(db, body)
    log_action(db, action="notification_policy", user_id=admin.id, username=admin.username,
               details=f"enabled={body.policy.enabled} quiet={body.policy.quiet} escalation={body.policy.escalate}")
    return policy.status(db)


@router.post("/policy/work")
def start_work_window(body: policy.Work, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    policy.start_work(db, body)
    log_action(db, action="notification_work_start", user_id=admin.id, username=admin.username,
               details=f"node={body.node_id} minutes={body.minutes}")
    return policy.status(db)


@router.delete("/policy/work/{work_id}")
def end_work_window(work_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    policy.finish_work(db, work_id)
    log_action(db, action="notification_work_end", user_id=admin.id, username=admin.username,details=f"work={work_id}")
    return policy.status(db)
