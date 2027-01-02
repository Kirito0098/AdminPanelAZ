"""Lightweight NOC summary for scheduled Telegram reports (DB aggregates only)."""

from __future__ import annotations

import html
import logging
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, true
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    AlertRule,
    AmneziaWg2AccessPolicy,
    CidrDbRefreshLog,
    ConnectionCountSample,
    Node,
    NodeStatus,
    OpenVpnAccessPolicy,
    TrafficSessionState,
    User,
    UserTrafficSample,
    WgAccessPolicy,
)
from app.services.app_setting_store import _get_setting
from app.services.shared_helpers import as_utc as _as_utc
from app.services.shared_helpers import format_avg_peak as _format_resource_avg_peak
from app.services.feature_guards import get_feature_service
from app.services.feature_toggles import is_awg2_enabled
from app.services.node_compare_metrics import get_traffic_totals_by_node
from app.services.notify_time import _timezone_suffix, format_notify_when, resolve_notify_timezone
from app.services.protocols import protocol_badge, protocol_from_profile
from app.services.resource_metrics import get_latest_samples_by_node, get_resource_stats_by_node
from app.services.telegram import send_tg_message, send_tg_message_result, send_tg_photo
from app.services.traffic.collector import last_traffic_poll
from app.services.traffic_limit import human_bytes

logger = logging.getLogger(__name__)

NOC_REPORT_EVENT = "noc_report"
WEEKLY_REPORT_DAYS = 7
DAILY_REPORT_DAYS = 1
DAILY_TOP_CLIENTS_LIMIT = 3
WEEKLY_TOP_CLIENTS_LIMIT = 5
_CIDR_OK_STATUSES = frozenset({"ok", "success"})
_SESSION_PROTOCOLS = ("openvpn", "wireguard", "amneziawg2")


def _to_naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _connection_stats(
    db: Session, *, since: datetime, until: datetime
) -> tuple[dict[int, dict[str, float | int]], dict[str, int]]:
    """Average/peak connections per node and fleet-wide peaks; empty when the history is off."""
    samples = (
        db.query(
            ConnectionCountSample.node_id,
            ConnectionCountSample.openvpn_count,
            ConnectionCountSample.wireguard_count,
            ConnectionCountSample.amneziawg2_count,
        )
        .filter(
            ConnectionCountSample.created_at >= _to_naive_utc(since),
            ConnectionCountSample.created_at < _to_naive_utc(until),
        )
        .order_by(ConnectionCountSample.created_at.asc())
        .all()
    )
    counts_by_node: dict[int, list[tuple[int, ...]]] = defaultdict(list)
    current: dict[int, tuple[int, ...]] = {}
    fleet_peaks: dict[str, int] = {}
    for node_id, *raw in samples:
        counts = tuple(max(0, int(value or 0)) for value in raw)
        counts_by_node[node_id].append(counts)
        current[node_id] = counts
        for protocol, total in zip(_SESSION_PROTOCOLS, map(sum, zip(*current.values(), strict=True)), strict=True):
            fleet_peaks[protocol] = max(fleet_peaks.get(protocol, 0), total)

    by_node: dict[int, dict[str, float | int]] = {}
    for node_id, rows in counts_by_node.items():
        stats = by_node.setdefault(node_id, {})
        for protocol, values in zip(_SESSION_PROTOCOLS, zip(*rows, strict=True), strict=True):
            stats[protocol] = round(sum(values) / len(values), 1)
            stats[f"{protocol}_peak"] = max(values)
    return by_node, fleet_peaks


def _format_session_count(value: float | int | None) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.1f}"
    return str(int(value))


def build_noc_summary(db: Session) -> dict:
    """Aggregate NOC metrics from DB without live node adapter calls."""
    nodes = db.query(Node).order_by(Node.id.asc()).all()
    latest_metrics = get_latest_samples_by_node(db)
    traffic_totals = get_traffic_totals_by_node(db)
    awg2_enabled = is_awg2_enabled(db)

    node_lines: list[dict] = []
    nodes_online = 0
    total_traffic = 0
    for node in nodes:
        if node.status == NodeStatus.online:
            nodes_online += 1
        sample = latest_metrics.get(node.id)
        traffic = int(traffic_totals.get(node.id) or 0)
        total_traffic += traffic
        node_lines.append(
            {
                "node_id": node.id,
                "name": node.name,
                "status": node.status.value,
                "cpu_percent": round(sample.cpu_percent, 1) if sample else None,
                "memory_percent": round(sample.memory_percent, 1) if sample else None,
                "traffic_bytes": traffic,
            }
        )

    return {
        "timestamp": datetime.now(timezone.utc),
        "nodes_total": len(nodes),
        "nodes_online": nodes_online,
        "total_traffic_bytes": total_traffic,
        "awg2_enabled": awg2_enabled,
        "nodes": node_lines,
    }


def _period_bounds(*, period: str, now: datetime | None = None) -> tuple[datetime, datetime]:
    until = _as_utc(now) or datetime.now(timezone.utc)
    days = WEEKLY_REPORT_DAYS if period == "weekly" else DAILY_REPORT_DAYS
    return until - timedelta(days=days), until


def _localize_datetime(dt: datetime, tz_name: str | None) -> datetime:
    if not tz_name:
        return dt.astimezone(timezone.utc)
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return dt.astimezone(timezone.utc)
    return dt.astimezone(tz)


def _format_period_window(since: datetime, until: datetime, *, period: str, tz_name: str | None = None) -> str:
    if period == "daily":
        return "последние 24 ч"
    start_dt = _localize_datetime(since, tz_name)
    end_dt = _localize_datetime(until, tz_name)
    tz = start_dt.tzinfo
    suffix = _timezone_suffix(start_dt) if isinstance(tz, ZoneInfo) else "UTC"
    return f"{start_dt.strftime('%d.%m')} — {end_dt.strftime('%d.%m')} {suffix} (7 дн.)"


def _period_average_label(period: str) -> str:
    return "среднее за 7 дн." if period == "weekly" else "среднее за день"


def _period_peak_label(period: str) -> str:
    return "пик за 7 дн." if period == "weekly" else "пик за день"


def _traffic_by_node_period(db: Session, *, since: datetime, until: datetime) -> dict[int, int]:
    traffic_sum = func.coalesce(
        func.sum(UserTrafficSample.delta_received + UserTrafficSample.delta_sent),
        0,
    )
    rows = (
        db.query(UserTrafficSample.node_id, traffic_sum)
        .filter(
            UserTrafficSample.created_at >= since,
            UserTrafficSample.created_at < until,
        )
        .group_by(UserTrafficSample.node_id)
        .all()
    )
    return {int(node_id): int(total or 0) for node_id, total in rows}


def _enrich_summary_with_period_traffic(
    summary: dict,
    *,
    period_traffic_by_node: dict[int, int],
) -> None:
    period_total = 0
    for node in summary.get("nodes") or []:
        node_id = int(node.get("node_id") or 0)
        period_bytes = int(period_traffic_by_node.get(node_id) or 0)
        node["period_traffic_bytes"] = period_bytes
        period_total += period_bytes
    summary["period_traffic_bytes"] = period_total


def _traffic_total_period(db: Session, *, since: datetime, until: datetime) -> int:
    return sum(_traffic_by_node_period(db, since=since, until=until).values())


def _format_traffic_delta(current: int, previous: int) -> str | None:
    if previous <= 0 or current < 0:
        return None
    delta_pct = ((current - previous) / previous) * 100
    sign = "+" if delta_pct >= 0 else ""
    return f"{sign}{delta_pct:.0f}%"


def _format_lag_duration(seconds: int | None) -> str:
    if seconds is None:
        return "нет данных"
    value = max(0, int(seconds))
    if value < 60:
        return f"{value} сек назад"
    if value < 3600:
        return f"{value // 60} мин назад"
    hours = value // 3600
    minutes = (value % 3600) // 60
    if minutes:
        return f"{hours} ч {minutes} мин назад"
    return f"{hours} ч назад"


def _traffic_sync_status(db: Session) -> dict:
    settings = get_settings()
    last_sample = last_traffic_poll(db)
    lag_seconds = None
    if last_sample is not None:
        lag_seconds = max(0, int((datetime.utcnow() - last_sample).total_seconds()))
    stale_threshold = int(settings.traffic_db_stale_seconds or 600)
    collecting = get_feature_service().is_enabled("traffic_sync")
    stale = collecting and (lag_seconds is None or lag_seconds > stale_threshold)
    return {
        "lag_seconds": lag_seconds,
        "stale": stale,
        "stale_threshold_seconds": stale_threshold,
    }


def _traffic_limit_summary(db: Session, *, since: datetime, until: datetime) -> dict[str, int]:
    since_n = _to_naive_utc(since)
    until_n = _to_naive_utc(until)
    blocked_now = 0
    blocks_in_period = 0
    for model in (OpenVpnAccessPolicy, WgAccessPolicy, AmneziaWg2AccessPolicy):
        blocked_now += (
            db.query(model)
            .filter(
                model.block_reason == "traffic_limit",
                or_(model.is_temp_blocked.is_(True), model.is_permanent_blocked.is_(True)),
            )
            .count()
        )
        blocks_in_period += (
            db.query(model)
            .filter(
                model.block_reason == "traffic_limit",
                model.block_started_at.isnot(None),
                model.block_started_at >= since_n,
                model.block_started_at < until_n,
            )
            .count()
        )
    return {"blocked_now": blocked_now, "blocks_in_period": blocks_in_period}


def _enrich_summary_with_period_resource_averages(
    summary: dict,
    *,
    stats_by_node: dict[int, dict[str, float | None]],
) -> None:
    cpu_avgs: list[float] = []
    cpu_peaks: list[float] = []
    ram_avgs: list[float] = []
    ram_peaks: list[float] = []
    disk_avgs: list[float] = []
    disk_peaks: list[float] = []

    for node in summary.get("nodes") or []:
        node_id = int(node.get("node_id") or 0)
        stats = stats_by_node.get(node_id)
        # A latest sample outside the requested window is not a period average.
        node["cpu_percent"] = node["memory_percent"] = None
        if not stats:
            continue
        for avg_key, peak_key, node_avg_key, node_peak_key, avg_bucket, peak_bucket in (
            ("cpu_percent", "cpu_peak", "cpu_percent", "cpu_peak", cpu_avgs, cpu_peaks),
            ("memory_percent", "memory_peak", "memory_percent", "memory_peak", ram_avgs, ram_peaks),
            ("disk_percent", "disk_peak", "disk_percent", "disk_peak", disk_avgs, disk_peaks),
        ):
            avg_value = stats.get(avg_key)
            peak_value = stats.get(peak_key)
            if avg_value is not None:
                node[node_avg_key] = avg_value
                avg_bucket.append(float(avg_value))
            if peak_value is not None:
                node[node_peak_key] = peak_value
                peak_bucket.append(float(peak_value))

    def _fleet_avg(values: list[float]) -> float | None:
        return round(sum(values) / len(values), 1) if values else None

    def _fleet_peak(values: list[float]) -> float | None:
        return round(max(values), 1) if values else None

    summary["resource_fleet"] = {
        "cpu_avg": _fleet_avg(cpu_avgs),
        "cpu_peak": _fleet_peak(cpu_peaks),
        "memory_avg": _fleet_avg(ram_avgs),
        "memory_peak": _fleet_peak(ram_peaks),
        "disk_avg": _fleet_avg(disk_avgs),
        "disk_peak": _fleet_peak(disk_peaks),
    }


def _enrich_summary_with_connections(
    summary: dict,
    *,
    stats_by_node: dict[int, dict[str, float | int]],
    fleet_peaks: dict[str, int],
) -> None:
    """``None`` means the history has no samples: not the same as nobody connected."""
    for node in summary.get("nodes") or []:
        stats = stats_by_node.get(int(node.get("node_id") or 0), {})
        for protocol in _SESSION_PROTOCOLS:
            node[protocol] = stats.get(protocol)
            node[f"{protocol}_peak"] = stats.get(f"{protocol}_peak")
    for protocol in _SESSION_PROTOCOLS:
        summary[f"total_{protocol}"] = (
            round(sum(stats[protocol] for stats in stats_by_node.values()), 1) if stats_by_node else None
        )
        summary[f"total_{protocol}_peak"] = fleet_peaks.get(protocol)


def build_noc_report_data(
    db: Session,
    *,
    period: str,
    now: datetime | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    top_clients_limit: int | None = None,
) -> dict:
    """Snapshot metrics plus period-scoped traffic, top clients and incidents."""
    if since is None or until is None:
        since, until = _period_bounds(period=period, now=now)
    else:
        since = _as_utc(since) or datetime.now(timezone.utc)
        until = _as_utc(until) or datetime.now(timezone.utc)
    summary = build_noc_summary(db)
    period_traffic_by_node = _traffic_by_node_period(db, since=since, until=until)
    _enrich_summary_with_period_traffic(summary, period_traffic_by_node=period_traffic_by_node)

    period_seconds = (until - since).total_seconds()
    prev_until = since
    prev_since = since - timedelta(seconds=period_seconds)
    prev_traffic = _traffic_total_period(db, since=prev_since, until=prev_until)
    summary["traffic_prev_period_bytes"] = prev_traffic
    summary["traffic_delta_pct"] = _format_traffic_delta(
        int(summary.get("period_traffic_bytes") or 0),
        prev_traffic,
    )

    resource_stats_by_node = get_resource_stats_by_node(db, since=since, until=until)
    _enrich_summary_with_period_resource_averages(summary, stats_by_node=resource_stats_by_node)
    connections_by_node, fleet_peaks = _connection_stats(db, since=since, until=until)
    _enrich_summary_with_connections(summary, stats_by_node=connections_by_node, fleet_peaks=fleet_peaks)

    if top_clients_limit is None:
        top_clients_limit = (
            WEEKLY_TOP_CLIENTS_LIMIT if period == "weekly" else DAILY_TOP_CLIENTS_LIMIT
        )

    compare_label = "к прошлой неделе" if period == "weekly" else "к вчера"

    return {
        "period": period,
        "period_start": since,
        "period_end": until,
        "compare_label": compare_label,
        "summary": summary,
        "traffic_sync": _traffic_sync_status(db),
        "traffic_limit": _traffic_limit_summary(db, since=since, until=until),
        "top_clients": _top_clients(db, since=since, until=until, limit=top_clients_limit),
        "incidents": _weekly_incidents(db, since=since, until=until),
        "cidr_failures": _weekly_cidr_failures(db, since=since, until=until),
    }


def _format_incident_line(incident: dict, *, tz_name: str | None = None) -> str:
    triggered = incident.get("last_triggered_at")
    when = "—"
    if isinstance(triggered, datetime):
        local = _localize_datetime(triggered, tz_name)
        tz = local.tzinfo
        suffix = _timezone_suffix(local) if isinstance(tz, ZoneInfo) else "UTC"
        when = f"{local.strftime('%d.%m %H:%M')} {suffix}"
    name = html.escape(str(incident.get("name") or "Алерт"))
    return f"• {name} · {when}"


def format_noc_report_message(
    report_data: dict,
    *,
    client_timezone: str | None = None,
) -> str:
    period = str(report_data.get("period") or "daily")
    summary = report_data.get("summary") or report_data
    since = report_data.get("period_start")
    until = report_data.get("period_end")

    period_label = "еженедельная" if period == "weekly" else "ежедневная"
    traffic_window = "7 дн." if period == "weekly" else "24 ч"
    average_label = _period_average_label(period)
    peak_label = _period_peak_label(period)
    when = format_notify_when(client_timezone)

    lines = [
        f"📊 <b>NOC сводка ({period_label})</b>",
        f"🕐 {when}",
    ]
    if isinstance(since, datetime) and isinstance(until, datetime):
        lines.append(
            f"📅 Период: {_format_period_window(since, until, period=period, tz_name=client_timezone)}"
        )
    lines.append("")
    lines.append(f"Узлы: <b>{summary['nodes_online']}/{summary['nodes_total']}</b> online")
    awg2_enabled = bool(summary.get("awg2_enabled"))
    session_avg_parts = [
        f"{protocol_badge('openvpn')} <b>{_format_session_count(summary.get('total_openvpn'))}</b>",
        f"{protocol_badge('wireguard')} <b>{_format_session_count(summary.get('total_wireguard'))}</b>",
    ]
    session_peak_parts = [
        f"{protocol_badge('openvpn')} <b>{_format_session_count(summary.get('total_openvpn_peak'))}</b>",
        f"{protocol_badge('wireguard')} <b>{_format_session_count(summary.get('total_wireguard_peak'))}</b>",
    ]
    if awg2_enabled:
        session_avg_parts.append(
            f"{protocol_badge('amneziawg2')} <b>{_format_session_count(summary.get('total_amneziawg2'))}</b>"
        )
        session_peak_parts.append(
            f"{protocol_badge('amneziawg2')} <b>{_format_session_count(summary.get('total_amneziawg2_peak'))}</b>"
        )
    if summary.get("total_openvpn") is None:
        lines.append("Сессии: нет данных, история подключений не велась")
    else:
        lines.append(f"Сессии, {average_label}: {' · '.join(session_avg_parts)}")
        lines.append(f"Макс. одновременно, {peak_label}: {' · '.join(session_peak_parts)}")

    period_traffic_label = human_bytes(summary.get("period_traffic_bytes"))
    if period_traffic_label:
        traffic_line = f"Трафик за {traffic_window}: <b>{period_traffic_label}</b>"
        delta_pct = summary.get("traffic_delta_pct")
        compare_label = str(report_data.get("compare_label") or "к прошлому периоду")
        if delta_pct:
            traffic_line += f" ({delta_pct} {compare_label})"
        lines.append(traffic_line)

    cumulative_label = human_bytes(summary.get("total_traffic_bytes"))
    if cumulative_label and period == "weekly":
        lines.append(f"Накопительно: {cumulative_label}")

    resource_fleet = summary.get("resource_fleet") or {}
    resource_parts: list[str] = []
    cpu_label = _format_resource_avg_peak(resource_fleet.get("cpu_avg"), resource_fleet.get("cpu_peak"))
    if cpu_label:
        resource_parts.append(f"CPU {cpu_label}")
    ram_label = _format_resource_avg_peak(resource_fleet.get("memory_avg"), resource_fleet.get("memory_peak"))
    if ram_label:
        resource_parts.append(f"RAM {ram_label}")
    disk_label = _format_resource_avg_peak(resource_fleet.get("disk_avg"), resource_fleet.get("disk_peak"))
    if disk_label:
        resource_parts.append(f"Диск {disk_label}")
    if resource_parts:
        lines.append(f"Ресурсы (среднее / пик): {' · '.join(resource_parts)}")

    traffic_sync = report_data.get("traffic_sync") or {}
    lag_seconds = traffic_sync.get("lag_seconds")
    if traffic_sync.get("stale"):
        lines.append(
            f"⚠️ Сбор трафика устарел · последний сэмпл {_format_lag_duration(lag_seconds)}"
        )
    elif lag_seconds is not None:
        lines.append(f"📡 Сбор трафика · {_format_lag_duration(lag_seconds)}")

    traffic_limit = report_data.get("traffic_limit") or {}
    blocked_now = int(traffic_limit.get("blocked_now") or 0)
    blocks_in_period = int(traffic_limit.get("blocks_in_period") or 0)
    if blocked_now or blocks_in_period:
        limit_parts = []
        if blocked_now:
            limit_parts.append(f"<b>{blocked_now}</b> сейчас")
        if blocks_in_period:
            limit_parts.append(f"<b>{blocks_in_period}</b> за {traffic_window}")
        lines.append(f"🚫 Лимит трафика: {' · '.join(limit_parts)}")

    offline_nodes = [
        html.escape(str(node.get("name")))
        for node in summary.get("nodes") or []
        if node.get("status") != NodeStatus.online.value and node.get("name")
    ]
    if offline_nodes:
        lines.append(f"🔴 Офлайн: <b>{', '.join(offline_nodes)}</b>")

    incidents = report_data.get("incidents") or []
    if incidents:
        lines.append("")
        lines.append(f"⚠️ Алерты: <b>{len(incidents)}</b> срабатываний")
        for incident in incidents[:3]:
            lines.append(_format_incident_line(incident, tz_name=client_timezone))
        if len(incidents) > 3:
            lines.append(f"… и ещё {len(incidents) - 3}")

    cidr_failures = report_data.get("cidr_failures") or []
    if period == "weekly" or cidr_failures:
        if cidr_failures:
            lines.append(_format_cidr_failures_line(cidr_failures))
        elif period == "weekly":
            lines.append("🌐 CIDR: без ошибок")

    top_clients = report_data.get("top_clients") or []
    if top_clients:
        lines.append("")
        lines.append(f"<b>Топ клиентов ({traffic_window}):</b>")
        for idx, client in enumerate(top_clients, start=1):
            client_label = human_bytes(client.get("traffic_bytes")) or "0 Б"
            lines.append(f"{idx}. {html.escape(str(client.get('common_name') or '—'))} — {client_label}")

    nodes = summary.get("nodes") or []
    multi_node = int(summary.get("nodes_total") or 0) > 1
    lines.append("")
    for node in nodes:
        status_icon = "🟢" if node.get("status") == NodeStatus.online.value else "🔴"
        parts = [
            f"{protocol_badge('openvpn')} {_format_session_count(node.get('openvpn'))} (макс. {_format_session_count(node.get('openvpn_peak'))})",
            f"{protocol_badge('wireguard')} {_format_session_count(node.get('wireguard'))} (макс. {_format_session_count(node.get('wireguard_peak'))})",
        ]
        if awg2_enabled:
            parts.append(
                f"{protocol_badge('amneziawg2')} {_format_session_count(node.get('amneziawg2'))}"
                f" (макс. {_format_session_count(node.get('amneziawg2_peak'))})"
            )
        if node.get("cpu_percent") is not None:
            cpu_peak = node.get("cpu_peak")
            if cpu_peak is not None:
                parts.append(f"CPU {node['cpu_percent']}% (пик {cpu_peak:g}%)")
            else:
                parts.append(f"CPU {node['cpu_percent']}%")
        if node.get("memory_percent") is not None:
            ram_peak = node.get("memory_peak")
            if ram_peak is not None:
                parts.append(f"RAM {node['memory_percent']}% (пик {ram_peak:g}%)")
            else:
                parts.append(f"RAM {node['memory_percent']}%")
        if node.get("disk_percent") is not None:
            disk_peak = node.get("disk_peak")
            if disk_peak is not None:
                parts.append(f"Диск {node['disk_percent']}% (пик {disk_peak:g}%)")
            else:
                parts.append(f"Диск {node['disk_percent']}%")
        if multi_node:
            node_period = human_bytes(node.get("period_traffic_bytes"))
            if node_period:
                parts.append(f"{node_period}/{traffic_window}")
        lines.append(
            f"{status_icon} <b>{html.escape(str(node.get('name')))}</b>, {average_label} · {' · '.join(parts)}"
        )

    return "\n".join(lines)


def _top_clients(db: Session, *, since: datetime, until: datetime, limit: int) -> list[dict]:
    traffic_sum = func.coalesce(
        func.sum(UserTrafficSample.delta_received + UserTrafficSample.delta_sent),
        0,
    )
    rows = (
        db.query(UserTrafficSample.common_name, traffic_sum.label("total_bytes"))
        .filter(
            UserTrafficSample.created_at >= since,
            UserTrafficSample.created_at < until,
        )
        .group_by(UserTrafficSample.common_name)
        .order_by(traffic_sum.desc())
        .limit(max(1, int(limit or 10)))
        .all()
    )
    return [
        {"common_name": str(name or ""), "traffic_bytes": int(total or 0)}
        for name, total in rows
    ]


def _weekly_incidents(db: Session, *, since: datetime, until: datetime) -> list[dict]:
    from app.services.alert_rules import format_rule_condition

    rules = (
        db.query(AlertRule)
        .filter(AlertRule.last_triggered_at.isnot(None))
        .order_by(AlertRule.last_triggered_at.desc())
        .all()
    )
    incidents: list[dict] = []
    for rule in rules:
        triggered_at = _as_utc(rule.last_triggered_at)
        if triggered_at is None or triggered_at < since or triggered_at >= until:
            continue
        incidents.append(
            {
                "name": rule.name,
                "condition": format_rule_condition(rule),
                "last_triggered_at": triggered_at,
            }
        )
    return incidents


def _weekly_cidr_failures(db: Session, *, since: datetime, until: datetime) -> list[dict]:
    rows = (
        db.query(CidrDbRefreshLog)
        .filter(CidrDbRefreshLog.started_at >= since, CidrDbRefreshLog.started_at < until)
        .order_by(CidrDbRefreshLog.started_at.desc())
        .all()
    )
    failures: list[dict] = []
    for row in rows:
        status = str(row.status or "")
        if status in {"cleared", "running"}:
            continue
        if status in _CIDR_OK_STATUSES and int(row.providers_failed or 0) == 0:
            continue
        failures.append(
            {
                "started_at": _as_utc(row.started_at),
                "status": status,
                "providers_failed": int(row.providers_failed or 0),
                "error": row.error,
            }
        )
    return failures


def _format_cidr_failures_line(cidr_failures: list[dict]) -> str:
    errors = sum(1 for item in cidr_failures if str(item.get("status") or "") == "error")
    partials = sum(1 for item in cidr_failures if str(item.get("status") or "") == "partial")
    other = len(cidr_failures) - errors - partials

    parts: list[str] = []
    if errors:
        parts.append(f"{errors} ошибок")
    if partials:
        parts.append(f"{partials} частичных")
    if other:
        parts.append(f"{other} проблем")
    return f"🌐 CIDR: <b>{', '.join(parts)}</b> обновления"


def build_weekly_report_data(
    db: Session,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    top_clients_limit: int | None = None,
) -> dict:
    """Aggregate weekly image report payload (extends NOC summary)."""
    settings = get_settings()
    until = _as_utc(until) or datetime.now(timezone.utc)
    since = _as_utc(since) or (until - timedelta(days=WEEKLY_REPORT_DAYS))
    limit = top_clients_limit if top_clients_limit is not None else settings.noc_report_weekly_image_top_clients

    report = build_noc_report_data(
        db,
        period="weekly",
        since=since,
        until=until,
        top_clients_limit=limit,
    )
    features = get_feature_service()
    report["summary"]["openvpn_enabled"] = features.is_enabled("openvpn")
    report["summary"]["wireguard_enabled"] = features.is_enabled("wireguard") or features.is_enabled("amneziawg")
    return {
        "period": {"start": since, "end": until},
        "summary": report["summary"],
        "compare_label": report.get("compare_label"),
        "traffic_sync": report.get("traffic_sync"),
        "traffic_limit": report.get("traffic_limit"),
        "top_clients": report["top_clients"],
        "incidents": report["incidents"],
        "cidr_failures": report["cidr_failures"],
    }


def generate_weekly_image_bytes(db: Session, *, since: datetime | None = None, until: datetime | None = None) -> bytes:
    from app.services.noc_report_image import generate_weekly_image

    report_data = build_weekly_report_data(db, since=since, until=until)
    return generate_weekly_image(report_data)


def weekly_image_example() -> tuple[str, bytes | None]:
    """Local UI example only: no node, client, incident or delivery data from the installation."""
    end = datetime(2026, 12, 14, 9, tzinfo=timezone.utc)
    start = end - timedelta(days=7)
    gb = 1024**3
    summary = {
        "nodes_online": 1, "nodes_total": 2, "awg2_enabled": True,
        "period_traffic_bytes": 294 * gb, "total_traffic_bytes": 1750 * gb,
        "traffic_delta_pct": "+5%",
        "nodes": [
            {"node_id": 1, "name": "Север", "status": "online", "period_traffic_bytes": 214 * gb, "traffic_bytes": 1350 * gb},
            {"node_id": 2, "name": "Запад", "status": "offline", "period_traffic_bytes": 80 * gb, "traffic_bytes": 400 * gb},
        ],
    }
    _enrich_summary_with_period_resource_averages(summary, stats_by_node={
        1: {"cpu_percent": 32, "cpu_peak": 91, "memory_percent": 46, "memory_peak": 67, "disk_percent": 38, "disk_peak": 41},
        2: {"cpu_percent": 18, "cpu_peak": 42, "memory_percent": 30, "memory_peak": 39, "disk_percent": 24, "disk_peak": 27},
    })
    _enrich_summary_with_connections(summary, stats_by_node={
        1: {"openvpn": 8, "openvpn_peak": 14, "wireguard": 16, "wireguard_peak": 30, "amneziawg2": 4, "amneziawg2_peak": 7},
        2: {"openvpn": 2, "openvpn_peak": 4, "wireguard": 5, "wireguard_peak": 9, "amneziawg2": 1, "amneziawg2_peak": 3},
    }, fleet_peaks={"openvpn": 16, "wireguard": 36, "amneziawg2": 9})
    data = {
        "period": {"start": start, "end": end}, "summary": summary, "compare_label": "к прошлой неделе",
        "traffic_limit": {"blocks_in_period": 2, "blocked_now": 1},
        "incidents": [{"name": "Нагрузка CPU", "condition": "Север · CPU выше 90%", "last_triggered_at": end - timedelta(hours=5)}],
        "cidr_failures": [],
        "top_clients": [
            {"common_name": name, "traffic_bytes": amount * gb}
            for name, amount in (("Ноутбук", 92), ("Планшет", 64), ("Телефон", 38))
        ],
    }
    try:
        from app.services.noc_report_image import generate_weekly_image

        return "Демонстрационные данные", generate_weekly_image(data)
    except (ImportError, OSError, RuntimeError):
        logger.warning("Weekly example PNG unavailable; using text instead")
        return format_noc_report_message(
            {**data, "period": "weekly", "period_start": start, "period_end": end}, client_timezone="UTC"
        ), None


def send_weekly_image_report(
    db: Session,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    recipients: list[User] | None = None,
) -> dict:
    """Generate weekly NOC PNG and optionally deliver it to TG admins."""
    settings = get_settings()
    if not settings.noc_report_weekly_image_enabled:
        return {"status": "skipped", "reason": "image_disabled"}

    image_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            image_path = Path(tmp.name)
            tmp.write(generate_weekly_image_bytes(db, since=since, until=until))

        result: dict = {
            "status": "generated",
            "path": str(image_path),
            "sent": 0,
            "recipients": 0,
        }

        if not settings.noc_report_weekly_image_tg_enabled:
            result["status"] = "generated_no_tg"
            result["reason"] = "tg_delivery_disabled"
            return result

        if not get_feature_service().is_enabled("telegram"):
            result["status"] = "generated_no_tg"
            result["reason"] = "telegram_disabled"
            return result
        if _get_setting(db, "telegram_notify_enabled", "false") != "true":
            result["status"] = "generated_no_tg"
            result["reason"] = "notify_disabled"
            return result

        bot_token = _get_setting(db, "telegram_bot_token", "").strip()
        if not bot_token:
            result["status"] = "generated_no_tg"
            result["reason"] = "no_bot_token"
            return result

        target_users = recipients if recipients is not None else _notify_recipients(db)
        result["recipients"] = len(target_users)
        if not target_users:
            result["status"] = "generated_no_tg"
            result["reason"] = "no_recipients"
            return result

        when = format_notify_when(resolve_notify_timezone(users=target_users))
        caption = f"📊 <b>Недельный отчёт · 7 дней</b>\n🕐 {when}"
        filename = f"noc-weekly-{datetime.now(timezone.utc).strftime('%Y-%m-%d')}.png"
        sent = 0
        for user in target_users:
            try:
                if send_tg_photo(
                    bot_token,
                    user.telegram_id,
                    str(image_path),
                    caption=caption,
                    filename=filename,
                    run_async=False,
                ):
                    sent += 1
            except Exception as exc:
                logger.warning("NOC weekly image TG send failed for user %s: %s", user.id, exc)

        result["status"] = "sent" if sent else "generated_no_tg"
        result["sent"] = sent
        if not sent:
            result["reason"] = "send_failed"
        return result
    finally:
        if image_path is not None:
            try:
                image_path.unlink(missing_ok=True)
            except OSError:
                pass


def _notify_recipients(db: Session) -> list[User]:
    from app.services.telegram_recipients import resolve_notify_recipient_users

    users = resolve_notify_recipient_users(
        db,
        lambda key, default="": _get_setting(db, key, default),
    )
    return [
        user
        for user in users
        if user.provision_state != "pending_deletion"
        and user.has_tg_notify_event(NOC_REPORT_EVENT)
    ]


def send_noc_report(db: Session, *, period: str, recipients: list[User] | None = None) -> dict:
    """Build summary and deliver to admins with noc_report TG preference enabled."""
    if not get_feature_service().is_enabled("telegram"):
        return {"status": "skipped", "reason": "telegram_disabled"}
    if _get_setting(db, "telegram_notify_enabled", "false") != "true":
        return {"status": "skipped", "reason": "notify_disabled"}

    bot_token = _get_setting(db, "telegram_bot_token", "").strip()
    if not bot_token:
        return {"status": "skipped", "reason": "no_bot_token"}

    target_users = recipients if recipients is not None else _notify_recipients(db)
    if not target_users:
        return {"status": "skipped", "reason": "no_recipients"}

    report_data = build_noc_report_data(db, period=period)
    text = format_noc_report_message(
        report_data,
        client_timezone=resolve_notify_timezone(users=target_users),
    )
    sent = 0
    for user in target_users:
        try:
            if send_tg_message_result(bot_token, user.telegram_id, text)[0]:
                sent += 1
        except Exception as exc:
            logger.warning("NOC report TG send failed for user %s: %s", user.id, exc)

    return {"status": "sent", "period": period, "recipients": len(target_users), "sent": sent}


def send_noc_report_preview(
    db: Session,
    *,
    period: str,
    telegram_id: str,
    bot_token: str,
) -> bool:
    """Send a single NOC report message to one Telegram ID (manual preview)."""
    report_data = build_noc_report_data(db, period=period)
    recipient = (
        db.query(User)
        .filter(User.telegram_id == str(telegram_id).strip())
        .first()
    )
    text = format_noc_report_message(
        report_data,
        client_timezone=resolve_notify_timezone(user=recipient),
    )
    return send_tg_message(bot_token, telegram_id, text, run_async=False)


def send_weekly_image_preview(
    db: Session,
    *,
    telegram_id: str,
    bot_token: str,
) -> bool:
    """Generate and send weekly NOC PNG to one Telegram ID (manual preview)."""
    image_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            image_path = Path(tmp.name)
            tmp.write(generate_weekly_image_bytes(db))
        recipient = (
            db.query(User)
            .filter(User.telegram_id == str(telegram_id).strip())
            .first()
        )
        when = format_notify_when(resolve_notify_timezone(user=recipient))
        caption = f"📊 <b>Недельный отчёт · 7 дней (предпросмотр)</b>\n🕐 {when}"
        filename = f"noc-weekly-preview-{datetime.now(timezone.utc).strftime('%Y-%m-%d')}.png"
        return send_tg_photo(
            bot_token,
            telegram_id,
            str(image_path),
            caption=caption,
            filename=filename,
            run_async=False,
        )
    finally:
        if image_path is not None:
            try:
                image_path.unlink(missing_ok=True)
            except OSError:
                pass
