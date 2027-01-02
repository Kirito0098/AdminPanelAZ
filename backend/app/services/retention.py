"""Batch retention purge for traffic samples, session history, action logs, tokens, reboots, Buffer Guard events, Telegram update ids, and resource metrics."""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    BackgroundTask,
    ConnectionCountSample,
    NodeResourceSample,
    OpenVpnBufferGuardEvent,
    PanelResourceSample,
    RefreshToken,
    ServerRebootRecord,
    TelegramProcessedUpdate,
    TrafficSessionState,
    UserActionLog,
    UserTrafficSample,
    WarperDoctorRun,
)

from app.models import (
    AdminPanelNotification,
    TelegramUserArchive,
    TelegramWidget,
    User,
    UserAccessRequest,
    UserMessage,
    UserMessageCard,
)
from app.services.server_reboot import ACTIVE_STATUSES as REBOOT_ACTIVE_STATUSES
from app.services.telegram_update_dedup import PROCESSED_UPDATE_RETENTION
from app.services.shared_helpers import utcnow_naive as _utcnow
from app.services.storage_metrics import database_path, disk_report, disk_sample

# An expired refresh token is rejected on its own; the grace only keeps it around for audit.
REFRESH_TOKEN_EXPIRED_GRACE_DAYS = 7
REBOOT_REQUEST_RETENTION_DAYS = 30
BUFFER_GUARD_EVENT_RETENTION_DAYS = 30

BACKGROUND_TASK_RETENTION_DAYS = 90
NOTIFICATION_RETENTION_DAYS = 30
RECEIPT_CLEAR_DAYS = 30
ARCHIVE_RETENTION_DAYS = 365
TELEGRAM_WIDGET_RESOLVED_RETENTION_DAYS = 30
TELEGRAM_WIDGET_RETENTION_DAYS = 60


def _purge_where(db: Session, model, *criteria, batch_size: int) -> int:
    total = 0
    while True:
        ids = [
            row[0]
            for row in db.query(model.id)
            .filter(*criteria)
            .order_by(model.id.asc())
            .limit(batch_size)
            .all()
        ]
        if not ids:
            break
        deleted = db.query(model).filter(model.id.in_(ids)).delete(synchronize_session=False)
        db.commit()
        total += int(deleted or 0)
    return total


def _purge_model_before(
    db: Session,
    model,
    cutoff: datetime,
    *,
    batch_size: int,
) -> int:
    return _purge_where(db, model, model.created_at < cutoff, batch_size=batch_size)


def _purge_telegram_widgets(db: Session, *, now: datetime, batch_size: int) -> int:
    """Удалить необслуживаемые карточки: решённые заявки, старые и без владельца."""
    resolved_cutoff = now - timedelta(days=TELEGRAM_WIDGET_RESOLVED_RETENTION_DAYS)
    old_cutoff = now - timedelta(days=TELEGRAM_WIDGET_RETENTION_DAYS)
    resolved_request_ids = select(UserAccessRequest.id).where(
        UserAccessRequest.status != "pending",
        func.coalesce(UserAccessRequest.reviewed_at, UserAccessRequest.created_at)
        < resolved_cutoff,
    )
    existing_request_ids = select(UserAccessRequest.id)
    portal_user_exists = exists().where(
        User.id == TelegramWidget.ref_id,
        User.telegram_id == TelegramWidget.telegram_id,
    )
    telegram_id_exists = exists().where(User.telegram_id == TelegramWidget.telegram_id)
    criteria = (
        (
            TelegramWidget.kind == "access_request",
            or_(
                TelegramWidget.ref_id.is_(None),
                ~TelegramWidget.ref_id.in_(existing_request_ids),
                TelegramWidget.ref_id.in_(resolved_request_ids),
            ),
        ),
        (
            func.coalesce(TelegramWidget.updated_at, TelegramWidget.created_at)
            < old_cutoff,
        ),
        (TelegramWidget.kind == "portal", ~portal_user_exists),
        (
            TelegramWidget.kind == "hub",
            or_(
                TelegramWidget.last_state.contains('"r":"user"'),
                TelegramWidget.last_state.contains('"r":"admin"'),
            ),
            ~telegram_id_exists,
        ),
    )
    removed = 0
    for condition in criteria:
        removed += _purge_where(db, TelegramWidget, *condition, batch_size=batch_size)
    return removed


def run_retention_purge(db: Session) -> dict[str, int]:
    """Delete rows older than configured retention windows. Returns per-table counts."""
    from app.services.warper_history import MAX_AGE as doctor_max_age

    settings = get_settings()
    batch_size = max(100, int(settings.retention_batch_size or 5000))
    now = _utcnow()
    counts: dict[str, int] = {}
    counts["warper_doctor_runs"] = _purge_model_before(db, WarperDoctorRun, now - doctor_max_age, batch_size=batch_size)

    traffic_days = max(1, int(settings.traffic_sample_retention_days or 90))
    counts["user_traffic_sample"] = _purge_model_before(
        db,
        UserTrafficSample,
        now - timedelta(days=traffic_days),
        batch_size=batch_size,
    )

    session_days = max(1, int(settings.traffic_session_retention_days or 30))
    counts["traffic_session_state"] = _purge_where(
        db,
        TrafficSessionState,
        TrafficSessionState.is_active.is_(False),
        TrafficSessionState.last_seen_at < now - timedelta(days=session_days),
        batch_size=batch_size,
    )

    counts["refresh_tokens"] = _purge_where(
        db,
        RefreshToken,
        RefreshToken.expires_at < now - timedelta(days=REFRESH_TOKEN_EXPIRED_GRACE_DAYS),
        batch_size=batch_size,
    )

    counts["server_reboot_requests"] = _purge_where(
        db,
        ServerRebootRecord,
        ServerRebootRecord.status.not_in(REBOOT_ACTIVE_STATUSES),
        ServerRebootRecord.created_at < now - timedelta(days=REBOOT_REQUEST_RETENTION_DAYS),
        batch_size=batch_size,
    )

    # A set ban_expires_at means the temporary ban has not been lifted yet.
    counts["openvpn_buffer_guard_events"] = _purge_where(
        db,
        OpenVpnBufferGuardEvent,
        OpenVpnBufferGuardEvent.ban_expires_at.is_(None),
        OpenVpnBufferGuardEvent.created_at < now - timedelta(days=BUFFER_GUARD_EVENT_RETENTION_DAYS),
        batch_size=batch_size,
    )

    counts["background_task"] = _purge_where(
        db,
        BackgroundTask,
        BackgroundTask.status.not_in(("queued", "running")),
        BackgroundTask.created_at < now - timedelta(days=BACKGROUND_TASK_RETENTION_DAYS),
        batch_size=batch_size,
    )

    counts["telegram_processed_updates"] = int(
        db.query(TelegramProcessedUpdate)
        .filter(TelegramProcessedUpdate.received_at < now - PROCESSED_UPDATE_RETENTION)
        .delete(synchronize_session=False)
        or 0
    )
    db.commit()

    log_days = max(1, int(settings.action_log_retention_days or 365))
    counts["user_action_log"] = _purge_model_before(
        db,
        UserActionLog,
        now - timedelta(days=log_days),
        batch_size=batch_size,
    )

    node_days = max(1, int(settings.resource_metrics_retention_days or 30))
    counts["node_resource_sample"] = _purge_model_before(
        db,
        NodeResourceSample,
        now - timedelta(days=node_days),
        batch_size=batch_size,
    )

    counts["connection_count_samples"] = _purge_model_before(
        db,
        ConnectionCountSample,
        now - timedelta(days=node_days),
        batch_size=batch_size,
    )

    panel_days = max(1, int(settings.panel_resource_metrics_retention_days or 30))
    counts["panel_resource_sample"] = _purge_model_before(
        db,
        PanelResourceSample,
        now - timedelta(days=panel_days),
        batch_size=batch_size,
    )

    # Notifications older than 30 days are purged from the bell center.
    counts["admin_panel_notifications"] = _purge_model_before(
        db,
        AdminPanelNotification,
        now - timedelta(days=NOTIFICATION_RETENTION_DAYS),
        batch_size=batch_size,
    )

    # Pending requests older than the TTL expire; applicant cards refresh after commit.
    from app.services.user_access_requests import (
        expire_stale_pending_requests,
        refresh_expired_request_cards,
    )

    expired_ids = expire_stale_pending_requests(db)
    counts["user_access_requests_expired"] = len(expired_ids)
    refresh_expired_request_cards(expired_ids)

    # receipt_file_id is cleared on decided requests after 30 days.
    cleared = (
        db.query(UserAccessRequest)
        .filter(
            UserAccessRequest.receipt_file_id.isnot(None),
            UserAccessRequest.status != "pending",
            UserAccessRequest.reviewed_at.isnot(None),
            UserAccessRequest.reviewed_at < now - timedelta(days=RECEIPT_CLEAR_DAYS),
        )
        .update({UserAccessRequest.receipt_file_id: None}, synchronize_session=False)
    )
    db.commit()
    counts["receipt_file_id_cleared"] = int(cleared or 0)

    # Telegram user archive is purged after 12 months (tracked by deleted_at).
    counts["telegram_user_archive"] = _purge_where(
        db,
        TelegramUserArchive,
        TelegramUserArchive.deleted_at < now - timedelta(days=ARCHIVE_RETENTION_DAYS),
        batch_size=batch_size,
    )

    messages_days = max(1, int(settings.user_messages_retention_days or 180))
    counts["user_messages"] = _purge_model_before(
        db, UserMessage, now - timedelta(days=messages_days), batch_size=batch_size
    )
    counts["user_message_cards"] = _purge_model_before(
        db, UserMessageCard, now - timedelta(days=messages_days), batch_size=batch_size
    )
    counts["telegram_widgets"] = _purge_telegram_widgets(
        db, now=now, batch_size=batch_size
    )

    counts["total"] = sum(counts.values())
    return counts


# These are the user-selectable categories, not the unrelated token/notification purge.
_STORAGE = {
    "traffic": ("traffic_sample_retention_days", (UserTrafficSample,)),
    "sessions": ("traffic_session_retention_days", (TrafficSessionState,)),
    "actions": ("action_log_retention_days", (UserActionLog,)),
    "nodes": ("resource_metrics_retention_days", (NodeResourceSample, ConnectionCountSample)),
    "panel": ("panel_resource_metrics_retention_days", (PanelResourceSample,)),
}


def _storage_filter(model, cutoff):
    if model is TrafficSessionState:
        return (model.is_active.is_(False), model.last_seen_at < cutoff)
    return (model.created_at < cutoff,)


@contextmanager
def storage_lock(db: Session):
    """Serialize manual and scheduled cleanup across panel workers."""
    path = database_path(db)
    if path is None:
        yield
        return
    fd = os.open(f"{path}.retention.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise HTTPException(409, "Очистка уже выполняется") from exc
        yield
    finally:
        os.close(fd)


def storage_report(db: Session, days_override: int | None = None) -> dict:

    cfg = get_settings()
    now = _utcnow()
    groups = []
    for key, (field, models) in _STORAGE.items():
        days = max(1, getattr(cfg, field))
        total = eligible = extra = 0
        suggested_days = 7 if key == "nodes" else 14
        series = {}
        for model in models:
            stamp = model.last_seen_at if model is TrafficSessionState else model.created_at
            total += db.query(func.count(model.id)).scalar()
            cutoff = now - timedelta(days=days_override or days)
            eligible += db.query(func.count(model.id)).filter(*_storage_filter(model, cutoff)).scalar()
            if days_override is None and days > suggested_days:
                extra += db.query(func.count(model.id)).filter(
                    *_storage_filter(model, now - timedelta(days=suggested_days)), stamp >= cutoff,
                ).scalar()
            day = func.date(stamp)
            for date, count in db.query(day, func.count()).filter(
                stamp >= now.date() - timedelta(days=89)
            ).group_by(day):
                series[date] = series.get(date, 0) + count
        groups.append(dict(key=key, total=total, eligible=eligible, days=days, series=series,
                           extra=extra, suggested_days=suggested_days))
    history = db.query(UserActionLog).filter(
        UserActionLog.action.in_((
            "storage_cleanup", "storage_cleanup_failed", "storage_policy", "storage_auto", "storage_auto_failed",
            "geoip_check", "geoip_update",
            "geoip_schedule", "geoip_check_failed", "geoip_update_failed",
        ))
    ).order_by(UserActionLog.id.desc()).limit(100).all()
    return {
        **disk_report(db, now), "groups": groups, "days_override": days_override,
        "history": [dict(id=r.id, at=r.created_at, actor=r.username, action=r.action, details=r.details) for r in history],
    }


def cleanup_storage(db: Session, selection: dict[str, int], at: datetime, actor: User,
                    days_override: int | None = None) -> int:
    with storage_lock(db):
        return _cleanup_locked(db, selection, at, actor, days_override)


def _cleanup_locked(db: Session, selection: dict[str, int], at: datetime, actor: User,
                    days_override: int | None) -> int:
    now = _utcnow()
    if at.tzinfo is not None or not now - timedelta(minutes=15) <= at <= now:
        raise HTTPException(409, "Обновите расчёт перед очисткой")
    if not selection or not selection.keys() <= _STORAGE.keys() or min(selection.values()) <= 0:
        raise HTTPException(422, "Выберите категории для очистки")
    if days_override is not None and not 1 <= days_override <= 3650:
        raise HTTPException(422, "Разовый срок: от 1 до 3650 дней")
    cfg = get_settings()
    removed = 0
    details = []
    labels = {"traffic": "Трафик", "sessions": "Сессии", "actions": "Журнал",
              "nodes": "Метрики узлов", "panel": "Метрики панели"}
    try:
        for key, expected in selection.items():
            field, models = _STORAGE[key]
            days = days_override or max(1, getattr(cfg, field))
            cutoff = at - timedelta(days=days)
            count = sum(db.query(model).filter(*_storage_filter(model, cutoff)).delete(
                synchronize_session=False
            ) for model in models)
            if count != expected:
                raise HTTPException(409, "Данные изменились. Обновите расчёт перед очисткой")
            removed += count
            details.append(f"{labels[key]} · старше {days} дн. · {count}")
        db.add(UserActionLog(action="storage_cleanup", username=actor.username, user_id=actor.id,
                             details=f"Удалено записей · {removed}. " + "; ".join(details)))
        db.commit()
        return removed
    finally:
        if db.in_transaction():
            db.rollback()


def manual_cleanup_result(db: Session, payload, actor: User) -> dict:
    from sqlalchemy.exc import SQLAlchemyError

    before = disk_sample(db, _utcnow())["database"]
    try:
        removed = cleanup_storage(db, payload.selection, payload.at, actor, payload.days_override)
    except (HTTPException, SQLAlchemyError, OSError) as exc:
        db.rollback()
        reason = exc.detail if isinstance(exc, HTTPException) else "Ошибка записи данных"
        db.add(UserActionLog(action="storage_cleanup_failed", username=actor.username, user_id=actor.id,
                             details=f"{reason}. Записи не удалены."))
        db.commit()
        raise
    after = disk_sample(db, _utcnow())["database"]
    return {"removed": removed, "database_delta": after - before if None not in (before, after) else None}
