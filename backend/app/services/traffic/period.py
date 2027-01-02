"""Parse and validate traffic overview/chart period windows."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from app.services.notify_time import _normalize_timezone_name

DEFAULT_RETENTION_DAYS = 90
_PRESET_DAYS: dict[str, int] = {"1d": 1, "7d": 7, "30d": 30, "90d": 90}
# range_key -> chart bucket: the only preset-to-step table for /traffic/chart.
_CHART_BUCKET_BY_RANGE: dict[str, str] = {
    "1h": "minute5",
    "1d": "hour",
    "7d": "day",
    "30d": "day",
    "90d": "day",
    "retained": "day",
    "all": "month",
}
_CHART_RANGE_DAYS: dict[str, int | None] = {"1h": 0, **_PRESET_DAYS, "all": None, "retained": None}
_DEFAULT_CHART_RANGE = "7d"


class TrafficPeriodError(Exception):
    def __init__(self, message: str, retention_days: int) -> None:
        super().__init__(message)
        self.retention_days = retention_days


@dataclass(frozen=True)
class TrafficPeriodWindow:
    mode: Literal["preset", "custom"]
    period: str | None
    from_date: date | None
    to_date: date | None
    since_utc: datetime
    until_utc: datetime
    retention_days: int


def normalize_retention_days(retention_days: int | None) -> int:
    """0/empty means the default, matching the purge job and traffic-limit checks."""
    return max(1, int(retention_days or DEFAULT_RETENTION_DAYS))


def _error(message: str, retention_days: int) -> TrafficPeriodError:
    return TrafficPeriodError(message, retention_days)


def _retention_error(retention_days: int) -> TrafficPeriodError:
    return _error(
        f"Данные трафика хранятся только {retention_days} дн. "
        "(Настройки → Обслуживание VPN).",
        retention_days,
    )


def _resolve_tz(tz_name: str) -> ZoneInfo:
    normalized = _normalize_timezone_name(tz_name) or "UTC"
    return ZoneInfo(normalized)


def _to_naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _local_today(now: datetime, tz: ZoneInfo) -> date:
    return _to_naive_utc(now).replace(tzinfo=timezone.utc).astimezone(tz).date()


def _local_day_start_utc_naive(d: date, tz: ZoneInfo) -> datetime:
    local_start = datetime(d.year, d.month, d.day, tzinfo=tz)
    return local_start.astimezone(timezone.utc).replace(tzinfo=None)


def _parse_iso_date(raw: str | None) -> date | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def resolve_traffic_period(
    *,
    period: str | None,
    from_s: str | None,
    to_s: str | None,
    retention_days: int | None,
    tz_name: str,
    now: datetime | None = None,
) -> TrafficPeriodWindow:
    retention_days = normalize_retention_days(retention_days)

    tz = _resolve_tz(tz_name)
    instant = now if now is not None else datetime.now(timezone.utc)
    until_naive = _to_naive_utc(instant)

    from_stripped = (from_s or "").strip()
    to_stripped = (to_s or "").strip()
    from_parsed = _parse_iso_date(from_s)
    to_parsed = _parse_iso_date(to_s)

    if from_stripped or to_stripped:
        if not from_stripped or not to_stripped:
            raise _error(
                "Укажите обе даты периода (от и до).",
                retention_days,
            )
        if from_parsed is None or to_parsed is None:
            raise _error(
                "Некорректный формат даты (ожидается ГГГГ-ММ-ДД).",
                retention_days,
            )

        today = _local_today(instant, tz)
        if from_parsed > to_parsed:
            raise _error('Дата «от» не может быть позже даты «до».', retention_days)
        if from_parsed > today or to_parsed > today:
            raise _error("Нельзя выбрать дату в будущем.", retention_days)

        earliest = today - timedelta(days=retention_days)
        if from_parsed < earliest or to_parsed < earliest:
            raise _retention_error(retention_days)
        if (to_parsed - from_parsed).days > retention_days:
            raise _retention_error(retention_days)

        since_utc = _local_day_start_utc_naive(from_parsed, tz)
        until_utc = _local_day_start_utc_naive(to_parsed + timedelta(days=1), tz)
        return TrafficPeriodWindow(
            mode="custom",
            period=None,
            from_date=from_parsed,
            to_date=to_parsed,
            since_utc=since_utc,
            until_utc=until_utc,
            retention_days=retention_days,
        )

    preset = (period or "30d").strip().lower()
    if preset not in _PRESET_DAYS and preset != "retained":
        raise _error(
            f"Неизвестный период: {preset}. Допустимо: 1d, 7d, 30d, 90d, retained.",
            retention_days,
        )
    days = retention_days if preset == "retained" else _PRESET_DAYS[preset]
    if days > retention_days:
        raise _retention_error(retention_days)
    since_utc = until_naive - timedelta(days=days)
    return TrafficPeriodWindow(
        mode="preset",
        period=preset,
        from_date=None,
        to_date=None,
        since_utc=since_utc,
        until_utc=until_naive,
        retention_days=retention_days,
    )


def normalize_chart_range(range_key: str | None) -> str:
    key = (range_key or _DEFAULT_CHART_RANGE).strip().lower()
    if key == "24h":
        key = "1d"
    return key if key in _CHART_BUCKET_BY_RANGE else _DEFAULT_CHART_RANGE


def chart_bucket_for_range(range_key: str) -> str:
    return _CHART_BUCKET_BY_RANGE[range_key]


def validate_chart_range(range_key: str, retention_days: int | None) -> None:
    """Chart presets must not reach deeper than the stored window (same 400 as overview)."""
    retention_days = normalize_retention_days(retention_days)
    days = _CHART_RANGE_DAYS[normalize_chart_range(range_key)]
    if days is not None and days > retention_days:
        raise _retention_error(retention_days)


def chart_bucket_for_window(window: TrafficPeriodWindow) -> str:
    assert window.mode == "custom"
    assert window.from_date is not None and window.to_date is not None
    # Custom is already capped by retention; keep day resolution for long windows
    # instead of collapsing half a year of days into 2–3 monthly points.
    span_days = (window.to_date - window.from_date).days + 1
    if span_days <= 2:
        return "hour"
    return "day"
