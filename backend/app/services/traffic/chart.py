"""Traffic time-series chart data (ported from AdminAntizapret)."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import UserTrafficSample, UserTrafficStatProtocol
from app.services.chart_timezone import (
    local_bucket_start_as_utc_iso,
    naive_utc_to_local,
    resolve_chart_timezone,
)
from app.services.traffic.sample_query import created_at_not_indexed
from app.services.traffic.period import (
    TrafficPeriodError,
    TrafficPeriodWindow,
    chart_bucket_for_range,
    chart_bucket_for_window,
    normalize_chart_range,
    normalize_retention_days,
    resolve_traffic_period,
    validate_chart_range,
)

_EMPTY_BUCKET = {"vpn": 0, "antizapret": 0, "openvpn": 0, "wireguard": 0, "amneziawg2": 0}
_BUCKET_STRFTIME = {"hour": "%Y-%m-%d %H", "day": "%Y-%m-%d", "month": "%Y-%m"}


def traffic_client_name_variants(db: Session, scope_ids: list[int], client: str) -> list[str]:
    """Exact spellings of ``client`` stored in the scope (the table folds case variants).

    Resolved from the small per-client stats table so the sample query can keep an
    exact ``IN`` match on the covering (node_id, common_name, ...) index.
    """
    rows = (
        db.query(UserTrafficStatProtocol.common_name)
        .filter(
            UserTrafficStatProtocol.node_id.in_(scope_ids),
            func.lower(UserTrafficStatProtocol.common_name) == client.lower(),
        )
        .distinct()
        .all()
    )
    return sorted({client, *(name for (name,) in rows if name)})


def _protocol_expression():
    normalized = func.lower(func.trim(UserTrafficSample.protocol_type))
    return case(
        (normalized.like("openvpn%"), "openvpn"),
        (normalized.in_(("wireguard", "amneziawg2")), normalized),
        else_="openvpn",
    )


def _offset_minutes(tz, dt):
    return int(dt.replace(tzinfo=timezone.utc).astimezone(tz).utcoffset().total_seconds() // 60)


def _offset_segments(tz, start, end):
    segments = []
    seg_start = start
    seg_off = _offset_minutes(tz, start)
    cursor = start
    step = timedelta(hours=1) if end - start <= timedelta(days=90) else timedelta(days=1)
    while cursor < end:
        probe = min(cursor + step, end)
        off = _offset_minutes(tz, probe)
        if off != seg_off:
            lo, hi = cursor, probe
            while hi - lo > timedelta(seconds=1):
                mid = lo + (hi - lo) / 2
                if _offset_minutes(tz, mid) == seg_off:
                    lo = mid
                else:
                    hi = mid
            segments.append((seg_start, hi, seg_off))
            seg_start = hi
            seg_off = off
        cursor = probe
    segments.append((seg_start, end, seg_off))
    return segments


def _group_raw_samples(samples, bucket, protocol_filter, tz):
    grouped: dict = {}
    for item in samples:
        dt = item.created_at
        if not dt:
            continue
        local_dt = naive_utc_to_local(dt, tz)

        if bucket == "minute5":
            minute = (local_dt.minute // 5) * 5
            bucket_key = local_dt.strftime("%Y-%m-%d %H") + f":{minute:02d}"
            label = local_dt.strftime("%H") + f":{minute:02d}"
        elif bucket == "hour":
            bucket_key = local_dt.strftime("%Y-%m-%d %H")
            label = local_dt.strftime("%d.%m %H:00")
        elif bucket == "day":
            bucket_key = local_dt.strftime("%Y-%m-%d")
            label = local_dt.strftime("%d.%m")
        else:
            bucket_key = local_dt.strftime("%Y-%m")
            label = local_dt.strftime("%Y-%m")

        total_delta = int(item.delta_received or 0) + int(item.delta_sent or 0)
        net = "antizapret" if item.network_type == "antizapret" else "vpn"
        protocol = (item.protocol_type or "openvpn").strip().lower()
        if protocol.startswith("openvpn"):
            protocol = "openvpn"
        elif protocol not in ("wireguard", "amneziawg2"):
            protocol = "openvpn"

        if protocol_filter != "all" and protocol != protocol_filter:
            continue

        entry = grouped.setdefault(bucket_key, dict(_EMPTY_BUCKET))
        entry["label"] = label
        entry.setdefault("timestamp", local_bucket_start_as_utc_iso(local_dt, bucket))
        entry[net] += total_delta
        entry[protocol] += total_delta
    return grouped


def _aggregate_rows(base_query, bucket, protocol_filter, tz):
    bounds = base_query.with_entities(
        func.min(UserTrafficSample.created_at),
        func.max(UserTrafficSample.created_at),
    ).one()
    min_created, max_created = bounds
    if min_created is None or max_created is None:
        return []

    tz_info = ZoneInfo(tz)
    strftime_format = _BUCKET_STRFTIME[bucket]
    protocol = _protocol_expression()
    network = func.coalesce(UserTrafficSample.network_type, "")
    delta = func.coalesce(UserTrafficSample.delta_received, 0) + func.coalesce(
        UserTrafficSample.delta_sent, 0
    )
    rows = []
    segments = _offset_segments(tz_info, min_created, max_created)
    last_start, _last_end, last_offset = segments[-1]
    segments[-1] = (last_start, max_created + timedelta(seconds=1), last_offset)
    for seg_start, seg_end, offset in segments:
        shift = f"+{offset} minutes" if offset >= 0 else f"-{-offset} minutes"
        bucket_key = func.strftime(strftime_format, UserTrafficSample.created_at, shift)
        query = (
            base_query.with_entities(
                bucket_key.label("bucket_key"),
                protocol.label("protocol"),
                func.sum(case((network != "antizapret", delta), else_=0)).label("vpn_bytes"),
                func.sum(case((network == "antizapret", delta), else_=0)).label("antizapret_bytes"),
            )
            .filter(
                created_at_not_indexed() >= seg_start,
                created_at_not_indexed() < seg_end,
            )
            .group_by(bucket_key, protocol)
        )
        if protocol_filter != "all":
            query = query.filter(protocol == protocol_filter)
        rows.extend(query.all())
    return rows


def _group_aggregated_rows(rows, bucket, tz):
    tz_info = ZoneInfo(tz)
    strftime_format = _BUCKET_STRFTIME[bucket]
    grouped: dict = {}
    for row in rows:
        local_dt = datetime.strptime(row.bucket_key, strftime_format)
        if bucket == "hour":
            label = local_dt.strftime("%d.%m %H:00")
        elif bucket == "day":
            label = local_dt.strftime("%d.%m")
        else:
            label = local_dt.strftime("%Y-%m")

        vpn = int(row.vpn_bytes or 0)
        antizapret = int(row.antizapret_bytes or 0)
        entry = grouped.setdefault(row.bucket_key, dict(_EMPTY_BUCKET))
        entry["label"] = label
        entry.setdefault(
            "timestamp",
            local_bucket_start_as_utc_iso(local_dt.replace(tzinfo=tz_info), bucket),
        )
        entry["vpn"] += vpn
        entry["antizapret"] += antizapret
        entry[row.protocol] += vpn + antizapret
    return grouped


def _chart_response(grouped, *, client, response_range, bucket, protocol_filter, tz, retention_days):
    ordered_keys = sorted(grouped.keys())
    labels = [grouped[k].get("label", k) for k in ordered_keys]
    timestamps = [grouped[k].get("timestamp") for k in ordered_keys]
    vpn_bytes = [int(grouped[k].get("vpn", 0)) for k in ordered_keys]
    antizapret_bytes = [int(grouped[k].get("antizapret", 0)) for k in ordered_keys]
    openvpn_bytes = [int(grouped[k].get("openvpn", 0)) for k in ordered_keys]
    wireguard_bytes = [int(grouped[k].get("wireguard", 0)) for k in ordered_keys]
    amneziawg2_bytes = [int(grouped[k].get("amneziawg2", 0)) for k in ordered_keys]

    total_vpn = sum(vpn_bytes)
    total_antizapret = sum(antizapret_bytes)

    return {
        "client": client,
        "range": response_range,
        "bucket": bucket,
        "protocol_filter": protocol_filter,
        "timezone": tz,
        "labels": labels,
        "timestamps": timestamps,
        "vpn_bytes": vpn_bytes,
        "antizapret_bytes": antizapret_bytes,
        "openvpn_bytes": openvpn_bytes,
        "wireguard_bytes": wireguard_bytes,
        "amneziawg2_bytes": amneziawg2_bytes,
        "total_vpn": total_vpn,
        "total_antizapret": total_antizapret,
        "total": total_vpn + total_antizapret,
        "retention_days": retention_days,
    }


def fetch_traffic_chart(
    db: Session,
    node_ids: int | list[int],
    client: str,
    range_key: str = "7d",
    protocol_filter: str = "all",
    tz_name: str | None = None,
    *,
    period_window: TrafficPeriodWindow | None = None,
) -> dict:
    scope_ids = [node_ids] if isinstance(node_ids, int) else list(node_ids)
    client = (client or "").strip()
    range_key = normalize_chart_range(range_key)
    protocol_filter = (protocol_filter or "all").strip().lower()
    tz = resolve_chart_timezone(explicit=tz_name)

    if not client:
        return {"error": "Параметр client обязателен"}

    if protocol_filter not in ("all", "openvpn", "wireguard", "amneziawg2"):
        protocol_filter = "all"

    retention_days = (
        period_window.retention_days
        if period_window is not None
        else normalize_retention_days(get_settings().traffic_sample_retention_days)
    )
    if period_window is None:
        try:
            validate_chart_range(range_key, retention_days)
        except TrafficPeriodError as exc:
            return {"error": str(exc)}

    now = datetime.utcnow()
    since_dt = None
    until_dt = None
    bucket = "day"
    response_range = range_key

    if period_window is not None and period_window.mode == "custom":
        since_dt = period_window.since_utc
        until_dt = period_window.until_utc
        bucket = chart_bucket_for_window(period_window)
        response_range = "custom"
    else:
        bucket = chart_bucket_for_range(range_key)
        if range_key == "1h":
            since_dt = now - timedelta(hours=1)
        elif range_key != "all":
            window = resolve_traffic_period(
                period=range_key, from_s=None, to_s=None, retention_days=retention_days, tz_name=tz, now=now,
            )
            since_dt, until_dt = window.since_utc, window.until_utc

    base_query = db.query(UserTrafficSample).filter(
        UserTrafficSample.node_id.in_(scope_ids),
        UserTrafficSample.common_name.in_(traffic_client_name_variants(db, scope_ids, client)),
    )
    if since_dt is not None:
        base_query = base_query.filter(created_at_not_indexed() >= since_dt)
    if until_dt is not None:
        base_query = base_query.filter(created_at_not_indexed() < until_dt)

    if bucket == "minute5":
        samples = base_query.order_by(UserTrafficSample.created_at.asc()).all()
        grouped = _group_raw_samples(samples, bucket, protocol_filter, tz)
    else:
        grouped = _group_aggregated_rows(
            _aggregate_rows(base_query, bucket, protocol_filter, tz),
            bucket,
            tz,
        )

    return _chart_response(
        grouped,
        client=client,
        response_range=response_range,
        bucket=bucket,
        protocol_filter=protocol_filter,
        tz=tz,
        retention_days=retention_days,
    )
