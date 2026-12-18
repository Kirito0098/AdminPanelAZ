"""Inactive-user grace period: one-shot admin alert + manual config purge."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from app.models import User, UserReminderLog, VpnConfig
from app.services.admin_notify import admin_notify_service
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.config_provisioning import deprovision_config
from app.services.shared_helpers import as_utc as _as_utc, utcnow_naive as _utcnow

SETTING_GRACE_MONTHS = "inactive_user_grace_period_months"
ALLOWED_MONTHS = frozenset({0, 1, 2, 3, 6, 12})


def get_grace_months(db: Session) -> int:
    raw = _get_setting(db, SETTING_GRACE_MONTHS, "0").strip()
    try:
        value = int(raw)
    except ValueError:
        return 0
    return value if value in ALLOWED_MONTHS else 0


def set_grace_months(db: Session, months: int) -> int:
    if months not in ALLOWED_MONTHS:
        raise ValueError("grace months must be one of 0,1,2,3,6,12")
    _set_setting(db, SETTING_GRACE_MONTHS, str(months))
    db.flush()
    return months


def _grace_dedup_key(user: User) -> str:
    until = _as_utc(user.access_until)
    return f"grace:{until.isoformat()}" if until is not None else ""


def scan_grace_period_alerts(db: Session) -> dict:
    months = get_grace_months(db)
    if months <= 0:
        return {"alerted": 0}
    threshold = _utcnow() - timedelta(days=30 * months)
    # Отбор «кому положен алерт» — в SQL, а не полной выборкой всех абонентов.
    users = (
        db.query(User)
        .filter(User.access_until.isnot(None), User.access_until <= threshold)
        .all()
    )
    if not users:
        return {"alerted": 0}
    dedup_keys = {_grace_dedup_key(user) for user in users}
    existing = {
        (row.user_id, row.dedup_key)
        for row in (
            db.query(UserReminderLog)
            .filter(
                UserReminderLog.reminder_type == "grace_cleanup",
                UserReminderLog.dedup_key.in_(sorted(dedup_keys)),
            )
            .all()
        )
    }
    alerted = 0
    for user in users:
        dedup = _grace_dedup_key(user)
        if (user.id, dedup) in existing:
            continue
        # Сначала строка дедупликации (flush), потом отправка: падение отправки
        # не должно приводить к повторному спаму. send сам может закоммитить.
        db.add(
            UserReminderLog(
                user_id=user.id,
                reminder_type="grace_cleanup",
                dedup_key=dedup,
            )
        )
        db.flush()
        existing.add((user.id, dedup))
        message = f"{user.username}: доступ истёк {months} мес. назад — удалить конфиги?"
        admin_notify_service.send(
            db,
            event_type="user_grace_cleanup",
            target_name=user.username,
            details=message,
        )
        alerted += 1
    db.commit()
    return {"alerted": alerted}


