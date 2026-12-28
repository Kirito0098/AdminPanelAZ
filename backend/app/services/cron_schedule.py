"""Shared 5-field cron matching (minute, hour, dom, month, dow)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def cron_weekday_value(now: datetime) -> int:
    """Cron day-of-week: Sunday=0, Monday=1, ... Saturday=6."""
    return (now.weekday() + 1) % 7


def _cron_part_matches(part: str, value: int) -> bool:
    span, _, step_raw = part.partition("/")
    step = int(step_raw) if step_raw else 1
    if span == "*":
        return value % step == 0
    first, _, last = span.partition("-")
    start = int(first)
    end = int(last) if last else (value if step_raw else start)
    return start <= value <= end and (value - start) % step == 0


def cron_field_matches(field: str, value: int) -> bool:
    """``*``, numbers, ranges ``1-5``, steps ``*/5`` and comma lists."""
    try:
        return any(_cron_part_matches(part.strip(), value) for part in (field or "").split(","))
    except (ValueError, ZeroDivisionError):
        logger.warning("Unsupported cron field %r: the schedule never fires", field)
        return False


def cron_matches_now(cron_expr: str, now: datetime | None = None) -> bool:
    """Match standard 5-field cron for the minute of ``now``, in the zone ``now`` is given in."""
    now = now or datetime.now(timezone.utc)
    parts = (cron_expr or "").strip().split()
    if len(parts) != 5:
        return False
    minute, hour, dom, month, dow = parts
    checks = (
        (minute, now.minute),
        (hour, now.hour),
        (dom, now.day),
        (month, now.month),
    )
    weekday = cron_weekday_value(now)
    # Sunday is both 0 and 7.
    return all(cron_field_matches(field, value) for field, value in checks) and (
        cron_field_matches(dow, weekday) or (weekday == 0 and "7" in dow and cron_field_matches(dow, 7))
    )
