"""Panel process metrics persistence and history queries."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, Integer
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import PANEL_SAMPLE_SOURCE_FULL, PANEL_SAMPLE_SOURCE_HOST, PanelResourceSample
from app.services.panel_resource_collector import collect_panel_metrics
from app.services.shared_helpers import utcnow_naive as _utcnow

settings = get_settings()

VALID_PERIODS = frozenset({"1d", "7d", "30d"})
PERIOD_DELTAS = {
    "1d": timedelta(days=1),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
BUCKET_SECONDS = {
    "1d": 300,
    "7d": 1800,
    "30d": 7200,
}


def metrics_to_sample_fields(metrics: dict[str, Any]) -> dict[str, Any]:
    return {
        "backend_cpu_percent": float(metrics.get("backend_cpu_percent") or 0),
        "backend_memory_mb": int(metrics.get("backend_memory_mb") or 0),
        "backend_workers": int(metrics.get("backend_workers") or 0),
        "nginx_memory_mb": metrics.get("nginx_memory_mb"),
        "watchdog_memory_mb": metrics.get("watchdog_memory_mb"),
        "frontend_dev_memory_mb": metrics.get("frontend_dev_memory_mb"),
        "total_panel_memory_mb": int(metrics.get("total_panel_memory_mb") or 0),
        "local_node_memory_mb": int(metrics.get("local_node_memory_mb") or 0),
        "node_agent_memory_mb": int(metrics.get("node_agent_memory_mb") or 0),
        "managed_vpn_memory_mb": int(metrics.get("managed_vpn_memory_mb") or 0),
        "local_vpn_core_memory_mb": int(metrics.get("managed_vpn_memory_mb") or metrics.get("local_vpn_core_memory_mb") or 0),
        "legacy_antizapret_memory_mb": int(metrics.get("legacy_antizapret_memory_mb") or 0),
        "total_stack_memory_mb": int(metrics.get("total_stack_memory_mb") or 0),
        "host_cpu_percent": float(metrics.get("host_cpu_percent") or 0),
        "host_memory_percent": float(metrics.get("host_memory_percent") or 0),
        "host_memory_used_mb": int(metrics.get("host_memory_used_mb") or 0),
        "host_memory_total_mb": int(metrics.get("host_memory_total_mb") or 0),
        "host_disk_percent": float(metrics.get("host_disk_percent") or 0),
        "host_load_1": metrics.get("host_load_1"),
    }


def persist_sample(db: Session, metrics: dict[str, Any] | None = None) -> PanelResourceSample:
    payload = metrics if metrics is not None else collect_panel_metrics()
    sample = PanelResourceSample(
        source=PANEL_SAMPLE_SOURCE_FULL,
        **metrics_to_sample_fields(payload),
    )
    db.add(sample)
    db.commit()
    db.refresh(sample)
    return sample


def persist_host_snapshot(
    db: Session,
    *,
    cpu_percent: float,
    memory_percent: float,
) -> PanelResourceSample:
    """Store host CPU/RAM snapshot for sustained resource alerts."""
    sample = PanelResourceSample(
        source=PANEL_SAMPLE_SOURCE_HOST,
        host_cpu_percent=float(cpu_percent),
        host_memory_percent=float(memory_percent),
    )
    db.add(sample)
    db.commit()
    db.refresh(sample)
    return sample


def purge_old_samples(db: Session) -> int:
    cutoff = _utcnow() - timedelta(days=settings.panel_resource_metrics_retention_days)
    deleted = (
        db.query(PanelResourceSample)
        .filter(PanelResourceSample.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    if deleted:
        db.commit()
    return deleted


def query_history(db: Session, period: str) -> tuple[list[dict[str, Any]], int]:
    if period not in VALID_PERIODS:
        raise ValueError(f"Invalid period: {period}")

    since = _utcnow() - PERIOD_DELTAS[period]
    bucket_seconds = BUCKET_SECONDS[period]
    # Бакетинг в SQL (см. resource_metrics.query_history): два писателя пишут
    # по замеру каждые несколько секунд, и 30 дней дают сотни тысяч строк.
    epoch = func.cast(func.strftime("%s", PanelResourceSample.created_at), Integer)
    bucket = epoch - epoch % bucket_seconds
    rows = (
        db.query(
            bucket.label("bucket"),
            func.max(PanelResourceSample.created_at).label("ts"),
            func.avg(PanelResourceSample.backend_cpu_percent).label("backend_cpu_percent"),
            func.sum(PanelResourceSample.backend_memory_mb).label("backend_memory_sum"),
            func.sum(PanelResourceSample.backend_workers).label("backend_workers_sum"),
            func.avg(PanelResourceSample.nginx_memory_mb).label("nginx_memory_mb"),
            func.avg(PanelResourceSample.watchdog_memory_mb).label("watchdog_memory_mb"),
            func.avg(PanelResourceSample.frontend_dev_memory_mb).label("frontend_dev_memory_mb"),
            func.sum(PanelResourceSample.total_panel_memory_mb).label("total_panel_memory_sum"),
            func.sum(PanelResourceSample.local_node_memory_mb).label("local_node_memory_sum"),
            func.sum(PanelResourceSample.node_agent_memory_mb).label("node_agent_memory_sum"),
            func.sum(PanelResourceSample.managed_vpn_memory_mb).label("managed_vpn_memory_sum"),
            func.sum(PanelResourceSample.legacy_antizapret_memory_mb).label("legacy_antizapret_memory_sum"),
            func.sum(PanelResourceSample.total_stack_memory_mb).label("total_stack_memory_sum"),
            func.avg(PanelResourceSample.host_cpu_percent).label("host_cpu_percent"),
            func.avg(PanelResourceSample.host_memory_percent).label("host_memory_percent"),
            func.sum(PanelResourceSample.host_memory_used_mb).label("host_memory_used_sum"),
            func.avg(PanelResourceSample.host_disk_percent).label("host_disk_percent"),
            func.avg(PanelResourceSample.host_load_1).label("host_load_1"),
            func.count().label("cnt"),
        )
        .filter(
            PanelResourceSample.created_at >= since,
            PanelResourceSample.source == PANEL_SAMPLE_SOURCE_FULL,
        )
        .group_by(bucket)
        .order_by(bucket)
        .all()
    )
    if not rows:
        return [], 0

    latest_values = (
        db.query(
            PanelResourceSample.created_at,
            PanelResourceSample.host_memory_total_mb,
        )
        .filter(
            PanelResourceSample.source == PANEL_SAMPLE_SOURCE_FULL,
            PanelResourceSample.created_at.in_([row.ts for row in rows]),
        )
        .all()
    )
    latest_by_ts: dict[datetime, int | None] = {}
    for created_at, host_memory_total_mb in latest_values:
        latest_by_ts.setdefault(created_at, host_memory_total_mb)

    points: list[dict[str, Any]] = []
    raw_count = 0
    for row in rows:
        raw_count += row.cnt
        points.append(
            {
                "timestamp": row.ts,
                "backend_cpu_percent": round(row.backend_cpu_percent or 0, 1),
                "backend_memory_mb": int((row.backend_memory_sum or 0) / row.cnt),
                "backend_workers": int((row.backend_workers_sum or 0) / row.cnt),
                "nginx_memory_mb": int(row.nginx_memory_mb) if row.nginx_memory_mb is not None else None,
                "watchdog_memory_mb": (
                    int(row.watchdog_memory_mb) if row.watchdog_memory_mb is not None else None
                ),
                "frontend_dev_memory_mb": (
                    int(row.frontend_dev_memory_mb) if row.frontend_dev_memory_mb is not None else None
                ),
                "total_panel_memory_mb": int((row.total_panel_memory_sum or 0) / row.cnt),
                "local_node_memory_mb": int((row.local_node_memory_sum or 0) / row.cnt),
                "node_agent_memory_mb": int((row.node_agent_memory_sum or 0) / row.cnt),
                "managed_vpn_memory_mb": int((row.managed_vpn_memory_sum or 0) / row.cnt),
                "local_vpn_core_memory_mb": int((row.managed_vpn_memory_sum or 0) / row.cnt),
                "legacy_antizapret_memory_mb": int((row.legacy_antizapret_memory_sum or 0) / row.cnt),
                "total_stack_memory_mb": int((row.total_stack_memory_sum or 0) / row.cnt),
                "host_cpu_percent": round(row.host_cpu_percent or 0, 1),
                "host_memory_percent": round(row.host_memory_percent or 0, 1),
                "host_memory_used_mb": int((row.host_memory_used_sum or 0) / row.cnt),
                "host_memory_total_mb": latest_by_ts.get(row.ts),
                "host_disk_percent": round(row.host_disk_percent or 0, 1),
                "host_load_1": round(row.host_load_1, 2) if row.host_load_1 is not None else None,
            }
        )
    return points, raw_count
