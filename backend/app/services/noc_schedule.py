"""Per-admin NOC report schedule matching (local HH:MM + optional env cron fallback)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.services.cron_schedule import cron_matches_now, cron_weekday_value
from app.services.notify_time import effective_user_timezone

# A report missed at its minute (restart, no Telegram) is still sent within this time.
CATCH_UP_WINDOW = timedelta(hours=3)


def parse_hhmm(raw: str | None) -> tuple[int, int] | None:
    text = str(raw or "").strip()
    if not text or ":" not in text:
        return None
    left, _, right = text.partition(":")
    if not left.isdigit() or not right.isdigit():
        return None
    hour, minute = int(left), int(right)
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def parse_cron_dow(raw: str | None) -> int | None:
    text = str(raw or "").strip()
    if not text.isdigit():
        return None
    value = int(text)
    if value < 0 or value > 6:
        return None
    return value


def local_now_for_user(user: Any, now_utc: datetime) -> datetime:
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    tz_name = effective_user_timezone(user) or "UTC"
    return now_utc.astimezone(ZoneInfo(tz_name))


def _last_local_slot(local: datetime, hour: int, minute: int, *, dow: int | None = None) -> datetime:
    # fold=0: when the clock goes back, the repeated hour is still the same slot.
    slot = local.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
    days_back = 0 if dow is None else (cron_weekday_value(local) - dow) % 7
    slot -= timedelta(days=days_back)
    if slot > local:
        slot -= timedelta(days=1 if dow is None else 7)
    return slot


def _last_cron_slot(cron_expr: str, now_utc: datetime) -> datetime | None:
    slot = now_utc.replace(second=0, microsecond=0)
    while now_utc - slot <= CATCH_UP_WINDOW:
        if cron_matches_now(cron_expr, slot):
            return slot
        slot -= timedelta(minutes=1)
    return None


def _within_window(slot: datetime | None, now_utc: datetime) -> datetime | None:
    if slot is None:
        return None
    slot_utc = slot.astimezone(timezone.utc)
    return slot_utc if now_utc - slot_utc <= CATCH_UP_WINDOW else None


def due_daily_slot(user: Any, *, now_utc: datetime, env_daily_cron: str) -> datetime | None:
    """UTC time the current daily report was planned for; None when nothing is due."""
    local = local_now_for_user(user, now_utc)
    now_utc = local.astimezone(timezone.utc)
    parsed = parse_hhmm(getattr(user, "noc_daily_time", None))
    slot = _last_local_slot(local, *parsed) if parsed is not None else _last_cron_slot(env_daily_cron, now_utc)
    return _within_window(slot, now_utc)


def due_weekly_slot(user: Any, *, now_utc: datetime, env_weekly_cron: str) -> datetime | None:
    """UTC time the current weekly report was planned for; None when nothing is due."""
    local = local_now_for_user(user, now_utc)
    now_utc = local.astimezone(timezone.utc)
    dow = parse_cron_dow(getattr(user, "noc_weekly_dow", None))
    parsed = parse_hhmm(getattr(user, "noc_weekly_time", None))
    if dow is not None and parsed is not None:
        slot = _last_local_slot(local, *parsed, dow=dow)
    else:
        slot = _last_cron_slot(env_weekly_cron, now_utc)
    return _within_window(slot, now_utc)
