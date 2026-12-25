"""Helpers for traffic-based client access limits (ported from AdminAntizapret 1.9.0)."""

from datetime import datetime, timedelta, timezone

from app.services.shared_helpers import as_utc

AMNEZIAWG2_PROTOCOL = frozenset({"amneziawg2"})

TRAFFIC_LIMIT_EXCEEDED_MESSAGE = (
    "Клиент отключён по превышению лимита трафика. "
    "Для разблокировки увеличьте лимит, снимите его или очистите статистику трафика."
)
TRAFFIC_LIMIT_EXCEEDED_CODE = "traffic_limit_exceeded"

TRAFFIC_LIMIT_UNITS = {
    "b": 1,
    "kb": 1024,
    "mb": 1024**2,
    "gb": 1024**3,
    "tb": 1024**4,
}

TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED = (1, 7, 30)

# Distinct counting windows aggregated by one query (each window is one SQL CASE branch).
CONSUMED_SINCE_CHUNK = 100


class TrafficLimitExceededError(ValueError):
    error_code = TRAFFIC_LIMIT_EXCEEDED_CODE

    def __init__(self, message=TRAFFIC_LIMIT_EXCEEDED_MESSAGE):
        super().__init__(message)


def _as_utc(dt: datetime | None) -> datetime | None:
    # Aware datetimes stay as-is here (all stored values are naive UTC).
    return as_utc(dt, convert_aware=False)


def normalize_client_name(name: str | None) -> str:
    """Same client-name normalization as ``get_client_consumed_traffic_bytes``."""
    return (name or "").strip().lower()


def normalize_traffic_since(since: datetime) -> datetime:
    """Naive UTC start of a counting window (as compared with stored timestamps)."""
    return _as_utc(since).replace(tzinfo=None)


def consumed_bytes_by_names(
    db,
    *,
    names_since,
    normalize_identity=None,
) -> dict[str, dict[datetime, int]]:
    """Traffic for many clients and many counting windows in a fixed number of queries.

    ``names_since`` pairs every client name with the start of its window (a user's
    ``traffic_counter_reset_at``). Returns ``{normalized_name: {since: bytes}}`` where
    ``since`` is the naive UTC window start; missing names/windows mean zero. The
    values equal ``get_client_consumed_traffic_bytes(since=...)`` summed over all nodes
    for that name.
    """
    from sqlalchemy import case, func

    from app.models import UserTrafficSample, UserTrafficStatProtocol

    normalize_identity = normalize_identity or normalize_client_name
    sinces_by_key: dict[str, set[datetime]] = {}
    for name, since in names_since:
        key = normalize_identity(name)
        if not key or since is None:
            continue
        sinces_by_key.setdefault(key, set()).add(normalize_traffic_since(since))
    if not sinces_by_key:
        return {}

    stored_by_key: dict[str, set[str]] = {}
    node_ids: set[int] = set()
    for stored_node_id, stored_name in db.query(
        UserTrafficStatProtocol.node_id, UserTrafficStatProtocol.common_name
    ).distinct():
        if not (stored_name or "").strip():
            continue
        key = normalize_identity(stored_name)
        if key in sinces_by_key:
            stored_by_key.setdefault(key, set()).add(stored_name)
            node_ids.add(stored_node_id)
    if not stored_by_key:
        return {}

    totals: dict[str, dict[datetime, int]] = {
        key: dict.fromkeys(sinces, 0)
        for key, sinces in sinces_by_key.items()
        if key in stored_by_key
    }
    all_sinces = sorted({since for sinces in sinces_by_key.values() for since in sinces})
    model = UserTrafficSample
    total_expr = func.coalesce(model.delta_received, 0) + func.coalesce(model.delta_sent, 0)

    # One conditional SUM column per window; SQLite limits expression depth, so a page
    # with hundreds of distinct windows is split into a few queries, not one per user.
    for start in range(0, len(all_sinces), CONSUMED_SINCE_CHUNK):
        chunk = all_sinces[start : start + CONSUMED_SINCE_CHUNK]
        chunk_set = set(chunk)
        stored_names = [
            name
            for key, sinces in sinces_by_key.items()
            if sinces & chunk_set
            for name in stored_by_key.get(key, ())
        ]
        if not stored_names:
            continue
        columns = [model.common_name]
        columns.extend(
            func.coalesce(func.sum(case((model.created_at >= since, total_expr), else_=0)), 0).label(
                f"since_{index}"
            )
            for index, since in enumerate(chunk)
        )
        rows = (
            db.query(*columns)
            # Always name the nodes: samples are indexed by (node_id, common_name, ...).
            .filter(model.node_id.in_(sorted(node_ids)), model.common_name.in_(sorted(stored_names)))
            .group_by(model.common_name)
            .all()
        )
        for row in rows:
            per_since = totals.get(normalize_identity(row[0]))
            if per_since is None:
                continue
            for index, since in enumerate(chunk):
                if since in per_since:
                    per_since[since] += int(row[index + 1] or 0)
    return totals


def normalize_traffic_limit_unit(unit: str | None) -> str:
    normalized = (unit or "mb").strip().lower()
    if normalized in ("byte", "bytes"):
        return "b"
    return normalized


def parse_traffic_limit_bytes(value, unit="mb") -> int:
    try:
        amount = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Некорректное значение лимита трафика.") from exc

    if amount <= 0:
        raise ValueError("Лимит трафика должен быть больше 0.")

    normalized_unit = normalize_traffic_limit_unit(unit)
    multiplier = TRAFFIC_LIMIT_UNITS.get(normalized_unit)
    if multiplier is None:
        raise ValueError("Единица лимита трафика должна быть одной из: B, KB, MB, GB, TB.")

    limit_bytes = int(amount * multiplier)
    if limit_bytes < 1:
        raise ValueError("Лимит трафика должен быть не меньше 1 байта.")
    return limit_bytes


def parse_traffic_limit_period_days(value) -> int | None:
    if value is None:
        return None

    raw = str(value).strip()
    if not raw:
        return None

    try:
        period_days = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("Период лимита трафика должен быть 1, 7 или 30 дней.") from exc

    if period_days not in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED:
        raise ValueError("Период лимита трафика должен быть 1, 7 или 30 дней.")
    return period_days


def format_traffic_limit_period_label(period_days: int | None) -> str:
    if period_days == 1:
        return "за сутки (календарный день)"
    if period_days == 7:
        return "за неделю (пн–вс)"
    if period_days == 30:
        return "за месяц"
    if period_days in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED:
        return f"{period_days} дн."
    if period_days is None:
        return "всё время"
    return f"{period_days} дн."


def get_traffic_limit_period_start(period_days: int, now=None):
    start, _end = get_traffic_limit_period_bounds(period_days, now=now)
    return start


def get_traffic_limit_period_bounds(period_days: int, now=None):
    if period_days not in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED:
        return None, None

    now = _as_utc(now) or datetime.now(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    if period_days == 1:
        return day_start, day_start + timedelta(days=1)

    if period_days == 7:
        week_start = day_start - timedelta(days=now.weekday())
        return week_start, week_start + timedelta(days=7)

    month_start = day_start.replace(day=1)
    if month_start.month == 12:
        month_end = month_start.replace(year=month_start.year + 1, month=1)
    else:
        month_end = month_start.replace(month=month_start.month + 1)
    return month_start, month_end


def get_traffic_limit_period_unblock_at(period_days: int, now=None):
    _period_start, period_end = get_traffic_limit_period_bounds(period_days, now=now)
    return period_end


_WEEKDAY_RU = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


def format_traffic_limit_unblock_at(period_days: int | None, now=None):
    if period_days not in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED:
        return None, None

    unblock_at = get_traffic_limit_period_unblock_at(period_days, now=now)
    if unblock_at is None:
        return None, None

    formatted_at = unblock_at.strftime("%Y-%m-%d %H:%M:%S")
    display_date = unblock_at.strftime("%d.%m.%Y")
    display_time = unblock_at.strftime("%H:%M")

    if period_days == 1:
        label = f"Авторазблокировка: {display_date} {display_time} UTC"
    elif period_days == 7:
        weekday = _WEEKDAY_RU[unblock_at.weekday()]
        label = f"Авторазблокировка: {display_date} {display_time} UTC ({weekday})"
    else:
        label = f"Авторазблокировка: {display_date} {display_time} UTC"

    return formatted_at, label


def human_bytes(
    value: int | float | None,
    *,
    units: tuple[str, ...] = ("B", "KB", "MB", "GB", "TB"),
    digits: int = 1,
    small_digits: int | None = None,
) -> str | None:
    """Bytes to a human label; ``small_digits`` overrides ``digits`` below 10 units."""
    if value is None:
        return None
    amount = float(value)
    idx = 0
    while amount >= 1024 and idx < len(units) - 1:
        amount /= 1024
        idx += 1
    if idx == 0:
        return f"{amount:.0f} {units[idx]}"
    precision = digits if small_digits is None or amount >= 10 else small_digits
    return f"{amount:.{precision}f} {units[idx]}"


def resolve_traffic_limit_state(*, traffic_limit_bytes, traffic_limit_period_days=None, consumed_bytes):
    limit = int(traffic_limit_bytes) if traffic_limit_bytes is not None else None
    consumed = max(int(consumed_bytes or 0), 0)
    period_days = (
        int(traffic_limit_period_days)
        if traffic_limit_period_days in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED
        else None
    )
    if limit is None or limit < 1:
        return {
            "traffic_limit_bytes": None,
            "traffic_limit_period_days": None,
            "traffic_limit_period_label": None,
            "traffic_limit_unblock_at": None,
            "traffic_limit_unblock_label": None,
            "traffic_consumed_bytes": consumed,
            "traffic_bytes_left": None,
            "traffic_limit_exceeded": False,
            "traffic_limit_human": None,
        }

    exceeded = consumed >= limit
    unblock_at, unblock_label = (
        format_traffic_limit_unblock_at(period_days) if period_days else (None, None)
    )
    return {
        "traffic_limit_bytes": limit,
        "traffic_limit_period_days": period_days,
        "traffic_limit_period_label": format_traffic_limit_period_label(period_days),
        "traffic_limit_unblock_at": unblock_at,
        "traffic_limit_unblock_label": unblock_label,
        "traffic_consumed_bytes": consumed,
        "traffic_bytes_left": 0 if exceeded else max(limit - consumed, 0),
        "traffic_limit_exceeded": exceeded,
        "traffic_limit_human": human_bytes(limit),
    }


def get_client_consumed_traffic_bytes(
    db,
    *,
    client_name: str,
    node_id: int | None = None,
    period_days: int | None = None,
    since: datetime | None = None,
    protocol_types: set[str] | frozenset[str] | None = None,
    normalize_identity=None,
):
    from sqlalchemy import func

    from app.models import UserTrafficSample, UserTrafficStatProtocol
    from app.services.traffic.sample_query import created_at_not_indexed

    normalize_identity = normalize_identity or (lambda name: (name or "").strip().lower())
    target = normalize_identity(client_name)
    if not target:
        return 0

    allowed_protocols = None
    if protocol_types is not None:
        allowed_protocols = {str(p).strip().lower() for p in protocol_types if str(p).strip()}
        if not allowed_protocols:
            return 0

    # Totals hold every (node, name) the collector ever sampled and are tiny,
    # unlike user_traffic_sample (~1M rows).
    names_query = db.query(UserTrafficStatProtocol.node_id, UserTrafficStatProtocol.common_name).distinct()
    if node_id is not None:
        names_query = names_query.filter(UserTrafficStatProtocol.node_id == node_id)
    stored = [
        (stored_node_id, stored_name)
        for stored_node_id, stored_name in names_query.all()
        if (stored_name or "").strip() and normalize_identity(stored_name) == target
    ]
    if not stored:
        return 0
    matched = sorted({stored_name for _node, stored_name in stored})
    # Always name the nodes: samples are indexed by (node_id, common_name, ...).
    matched_nodes = sorted({stored_node_id for stored_node_id, _name in stored})

    if since is not None:
        # Пользовательский лимит считает от traffic_counter_reset_at: только creada_at >= since,
        # без ограничения по концу периода и без разбивки на календарные окна.
        since_dt = _as_utc(since).replace(tzinfo=None)
        model = UserTrafficSample
        total_expr = func.coalesce(model.delta_received, 0) + func.coalesce(model.delta_sent, 0)
        query = db.query(func.coalesce(func.sum(total_expr), 0)).filter(
            model.common_name.in_(matched),
            model.node_id.in_(matched_nodes),
            created_at_not_indexed() >= since_dt,
        )
    elif period_days in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED:
        now = datetime.now(timezone.utc)
        period_start, period_end = get_traffic_limit_period_bounds(period_days, now=now)
        since_dt = _as_utc(period_start).replace(tzinfo=None)
        until_dt = _as_utc(period_end).replace(tzinfo=None)
        model = UserTrafficSample
        total_expr = func.coalesce(model.delta_received, 0) + func.coalesce(model.delta_sent, 0)
        query = db.query(func.coalesce(func.sum(total_expr), 0)).filter(
            model.common_name.in_(matched),
            model.node_id.in_(matched_nodes),
            created_at_not_indexed() >= since_dt,
            created_at_not_indexed() < until_dt,
        )
    else:
        model = UserTrafficStatProtocol
        total_expr = func.coalesce(model.total_received, 0) + func.coalesce(model.total_sent, 0)
        query = db.query(func.coalesce(func.sum(total_expr), 0)).filter(model.common_name.in_(matched))
        if node_id is not None:
            query = query.filter(model.node_id == node_id)
    if allowed_protocols is not None:
        query = query.filter(model.protocol_type.in_(sorted(allowed_protocols)))
    return int(query.scalar() or 0)


def get_client_traffic_by_protocol(
    db,
    *,
    client_names: list[str] | set[str],
    node_id: int | None = None,
    days: int | None = None,
    normalize_identity=None,
) -> dict[str, dict[str, int]]:
    """Per-protocol bytes for many clients in one query.

    ``days`` is a rolling window ending now; ``None`` means all time (totals table).
    Returns ``{normalized_name: {protocol_type: bytes}}``.
    """
    from sqlalchemy import func

    from app.models import UserTrafficSample, UserTrafficStatProtocol

    normalize_identity = normalize_identity or (lambda name: (name or "").strip().lower())
    targets = {
        normalize_identity(name)
        for name in client_names
        if normalize_identity(name)
    }
    if not targets:
        return {}

    if days is not None:
        since_dt = datetime.now(timezone.utc) - timedelta(days=max(int(days), 1))
        since_dt = _as_utc(since_dt).replace(tzinfo=None)
        model = UserTrafficSample
        total_expr = func.coalesce(model.delta_received, 0) + func.coalesce(model.delta_sent, 0)
        query = db.query(model.common_name, model.protocol_type, func.sum(total_expr)).filter(
            model.created_at >= since_dt
        )
    else:
        model = UserTrafficStatProtocol
        total_expr = func.coalesce(model.total_received, 0) + func.coalesce(model.total_sent, 0)
        query = db.query(model.common_name, model.protocol_type, func.sum(total_expr))

    if node_id is not None:
        query = query.filter(model.node_id == node_id)

    result: dict[str, dict[str, int]] = {}
    for stored_name, protocol_type, total in query.group_by(
        model.common_name, model.protocol_type
    ).all():
        key = normalize_identity(stored_name)
        if key not in targets:
            continue
        protocol = (protocol_type or "").strip().lower()
        entry = result.setdefault(key, {})
        entry[protocol] = entry.get(protocol, 0) + int(total or 0)
    return result
