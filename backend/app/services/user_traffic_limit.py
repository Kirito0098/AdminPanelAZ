"""Per-user traffic accounting and enforcement on top of ``get_client_consumed_traffic_bytes``.

Считает потреблённый пользователем трафик с момента ``User.traffic_counter_reset_at``
по всем его конфигам на всех узлах (включая HA-тени с тем же ``client_name``).
Без ``traffic_limit_bytes`` или без ``traffic_counter_reset_at`` — ноль.

Enforcement (`reconcile_user_traffic_limits`) вешает / снимает sticky блок
``user_traffic_limit`` и шлёт напоминания 80/95% один раз на счётный период.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from sqlalchemy.orm import Session

from app.models import User, VpnConfig
from app.services.admin_notify import admin_notify_service
from app.services.app_setting_store import _get_setting
from app.services.feature_guards import get_feature_service
from app.services.self_service import record_reminder_sent, reminder_ever_sent
from app.services.telegram import send_tg_message
from app.services.traffic_limit import (
    consumed_bytes_by_names,
    human_bytes,
    normalize_client_name,
    normalize_traffic_since,
)
from app.services.user_blocks import apply_user_block, lift_user_block

logger = logging.getLogger(__name__)

REMINDER_USER_TRAFFIC = "user_traffic_limit"
TRAFFIC_REMINDER_PCT = (80, 95)


def _owned_config_names(db: Session, user_id: int) -> list[str]:
    """Уникальные имена owned-конфигов пользователя (без HA-теневиков по primary_config_id)."""
    names: set[str] = set()
    for config in (
        db.query(VpnConfig)
        .filter(VpnConfig.owner_id == user_id, VpnConfig.ha_primary_config_id.is_(None))
        .all()
    ):
        name = (config.client_name or "").strip()
        if name:
            names.add(name)
    return sorted(names)


def user_consumed_bytes(db: Session, user: User) -> int:
    """Байт, потребил пользователь с ``traffic_counter_reset_at`` по все узлы.

    Суммируется по уникальным именам — конфиг с одинаковым именем на первичном узле и на
    его HA-реплике учитывается один раз (запрос по имени без фильтра node_id уже охватывает
    все узлы для этого имени).
    """
    if not user.traffic_limit_bytes or not user.traffic_counter_reset_at:
        return 0
    names = _owned_config_names(db, user.id)
    if not names:
        return 0
    totals = consumed_bytes_by_names(
        db, names_since=[(name, user.traffic_counter_reset_at) for name in names]
    )
    return sum(sum(by_since.values()) for by_since in totals.values())


def users_consumed_bytes(db: Session, users: list[User], names_by_user) -> dict[int, int]:
    """То же, что ``user_consumed_bytes``, для списка абонентов — одним агрегатным запросом.

    ``names_by_user`` — уже собранные имена owned-конфигов ``{user_id: iterable[str]}``,
    чтобы список не делал запрос на каждого пользователя.
    """
    limited = [u for u in users if u.traffic_limit_bytes and u.traffic_counter_reset_at]
    totals = consumed_bytes_by_names(
        db,
        names_since=[
            (name, user.traffic_counter_reset_at)
            for user in limited
            for name in names_by_user.get(user.id, ())
        ],
    )
    consumed: dict[int, int] = {}
    for user in limited:
        since = normalize_traffic_since(user.traffic_counter_reset_at)
        consumed[user.id] = sum(
            totals.get(normalize_client_name(name), {}).get(since, 0)
            for name in names_by_user.get(user.id, ())
        )
    return consumed


def _tg_text_exhausted(limit: int) -> str:
    return (
        f"Лимит трафика {human_bytes(limit)} исчерпан. "
        "Доступ откроется после продления или после сброса счётчика администратором."
    )


def _tg_text_cleared() -> str:
    return "Доступ снова открыт."


def _tg_text_reminder(pct: int, consumed: int, limit: int) -> str:
    consumed_h = human_bytes(consumed)
    limit_h = human_bytes(limit)
    if pct >= 95:
        return f"Лимит трафика почти исчерпан: {consumed_h or '—'} из {limit_h or '—'}."
    return f"Использовано {consumed_h or '—'} из {limit_h or '—'} ({pct}%) — скоро может исчерпаться лимит трафика."


def _notify_owner(db: Session, user: User, text: str) -> None:
    if not user.telegram_id:
        return
    bot_token = _get_setting(db, "telegram_bot_token")
    if bot_token:
        send_tg_message(bot_token, str(user.telegram_id), text)


def _notify_limit_exhausted(db: Session, user: User, limit: int) -> None:
    _notify_owner(db, user, _tg_text_exhausted(limit))
    try:
        admin_notify_service.send(
            db,
            event_type="traffic_limit",
            actor_username="user_traffic_limit",
            target_name=user.username,
            details=f"user_traffic_limit exceeded limit={human_bytes(limit)}",
        )
    except Exception:  # уведомление не должно ломать enforce
        logger.exception("admin notify traffic limit exhausted failed user_id=%s", user.id)


def _notify_limit_cleared(db: Session, user: User) -> None:
    _notify_owner(db, user, _tg_text_cleared())


def _lift_all_user_traffic_blocks(db: Session) -> int:
    """Снять user_traffic_limit со всех пользователей (например, выключили traffic_sync)."""
    lifted = 0
    for user in db.query(User).filter(User.traffic_limit_blocked.is_(True)).all():
        user.traffic_limit_blocked = False
        db.add(user)
        lift_user_block(db, user, "user_traffic_limit", actor="traffic_sync_off")
        lifted += 1
    db.commit()
    return lifted


def _remind_threshold(db: Session, user: User, *, consumed: int, limit: int) -> bool:
    """Напомнить о старшем достигнутом пороге: один раз за период счётчика и размер лимита.

    Исчерпанному лимиту напоминание не нужно: о нём пишет ``_notify_limit_exhausted``.
    """
    if consumed >= limit or not user.telegram_id:
        return False
    reached = [pct for pct in TRAFFIC_REMINDER_PCT if consumed >= limit * pct // 100]
    if not reached:
        return False
    pct = max(reached)
    period = f"{user.traffic_counter_reset_at.isoformat()}:{limit}"
    # Порог выше уже отправлен (расход мог уменьшиться после чистки статистики) — молчим.
    keys = [f"{period}:{item}" for item in TRAFFIC_REMINDER_PCT if item >= pct]
    if reminder_ever_sent(db, user.id, REMINDER_USER_TRAFFIC, keys):
        return False
    db.commit()  # no open transaction while Telegram is called
    _notify_owner(db, user, _tg_text_reminder(pct, consumed, limit))
    record_reminder_sent(db, user.id, REMINDER_USER_TRAFFIC, f"{period}:{pct}")
    return True


def reconcile_user_traffic_limits(db: Session) -> dict:
    """Для каждого пользователя с лимитом: блок/разблок user_traffic_limit, напоминания 80/95.

    Если модуль сбора трафика выключен — снимает все user_traffic_limit блоки.
    """
    if not get_feature_service().is_enabled("traffic_sync"):
        return {
            "blocked": 0,
            "unblocked": _lift_all_user_traffic_blocks(db),
            "reminded": 0,
        }

    blocked = unblocked = reminded = 0
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    users = db.query(User).filter(User.traffic_limit_bytes.isnot(None)).all()
    for user in users:
        limit = int(user.traffic_limit_bytes or 0)
        if limit <= 0:
            was_blocked = bool(user.traffic_limit_blocked)
            user.traffic_limit_bytes = None
            user.traffic_limit_blocked = False
            db.add(user)
            db.commit()
            if was_blocked:
                lift_user_block(db, user, "user_traffic_limit", actor="user_traffic_limit")
                if user.suspended_at is not None:
                    apply_user_block(db, user, "user_suspended", actor="user_traffic_limit")
                _notify_limit_cleared(db, user)
                unblocked += 1
            continue
        if user.traffic_counter_reset_at is None:
            user.traffic_counter_reset_at = now
            db.add(user)
            db.commit()
        consumed = user_consumed_bytes(db, user)
        if _remind_threshold(db, user, consumed=consumed, limit=limit):
            reminded += 1
        if consumed >= limit and not user.traffic_limit_blocked:
            if user.suspended_at is None:  # suspend outranks traffic
                apply_user_block(db, user, "user_traffic_limit", actor="user_traffic_limit")
            user.traffic_limit_blocked = True
            db.commit()
            _notify_limit_exhausted(db, user, limit)
            blocked += 1
        elif consumed < limit and user.traffic_limit_blocked:
            user.traffic_limit_blocked = False
            db.commit()
            lift_user_block(db, user, "user_traffic_limit", actor="user_traffic_limit")
            if user.suspended_at is not None:
                apply_user_block(db, user, "user_suspended", actor="user_traffic_limit")
            _notify_limit_cleared(db, user)
            unblocked += 1
    return {"blocked": blocked, "unblocked": unblocked, "reminded": reminded}


def reset_user_traffic_counter(
    db: Session, user: User, *, actor: str
) -> User:
    """Сбросить счётчик пользователя и снять его блок user_traffic_limit."""
    user.traffic_counter_reset_at = datetime.now(timezone.utc).replace(tzinfo=None)
    if user.traffic_limit_blocked:
        user.traffic_limit_blocked = False
        db.add(user)
        db.flush()
        lift_user_block(db, user, "user_traffic_limit", actor=actor)
    db.commit()
    db.refresh(user)
    return user
