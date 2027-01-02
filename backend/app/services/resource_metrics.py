"""Node resource metrics persistence and history queries."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, Integer
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import NodeResourceSample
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


def _bytes_to_mb(value: int | float | None) -> int:
    if not value:
        return 0
    return int(value) // (1024 * 1024)


def metrics_to_sample_fields(metrics: dict[str, Any]) -> dict[str, Any]:
    # Both columns are NOT NULL. A partial response must not invent an idle
    # processor or a completely empty disk and close an active alert.
    for key in ("cpu_percent", "disk_percent"):
        value = metrics.get(key)
        if type(value) not in (int, float) or not 0 <= value <= 100:
            raise ValueError(f"Missing or invalid {key}")
    load = metrics.get("load_average") or {}
    return {
        "cpu_percent": float(metrics["cpu_percent"]),
        "memory_percent": float(metrics.get("memory_percent") or 0),
        "memory_used_mb": _bytes_to_mb(metrics.get("memory_used")),
        "memory_total_mb": _bytes_to_mb(metrics.get("memory_total")),
        "disk_percent": float(metrics["disk_percent"]),
        "load_1": load.get("load_1m"),
        "load_5": load.get("load_5m"),
        "load_15": load.get("load_15m"),
    }


def persist_sample(db: Session, node_id: int, metrics: dict[str, Any]) -> NodeResourceSample:
    sample = NodeResourceSample(node_id=node_id, **metrics_to_sample_fields(metrics))
    db.add(sample)
    db.commit()
    db.refresh(sample)
    return sample


def get_latest_samples_by_node(db: Session) -> dict[int, NodeResourceSample]:
    subq = (
        db.query(
            NodeResourceSample.node_id,
            func.max(NodeResourceSample.created_at).label("max_created"),
        )
        .group_by(NodeResourceSample.node_id)
        .subquery()
    )
    samples = (
        db.query(NodeResourceSample)
        .join(
            subq,
            (NodeResourceSample.node_id == subq.c.node_id)
            & (NodeResourceSample.created_at == subq.c.max_created),
        )
        .all()
    )
    return {sample.node_id: sample for sample in samples}


def get_resource_stats_by_node(
    db: Session,
    *,
    since: datetime,
    until: datetime,
) -> dict[int, dict[str, float | None]]:
    """Average and peak CPU/RAM/disk per node over [since, until)."""
    since_dt = since.replace(tzinfo=None) if since.tzinfo else since
    until_dt = until.replace(tzinfo=None) if until.tzinfo else until
    rows = (
        db.query(
            NodeResourceSample.node_id,
            func.avg(NodeResourceSample.cpu_percent),
            func.max(NodeResourceSample.cpu_percent),
            func.avg(NodeResourceSample.memory_percent),
            func.max(NodeResourceSample.memory_percent),
            func.avg(NodeResourceSample.disk_percent),
            func.max(NodeResourceSample.disk_percent),
        )
        .filter(
            NodeResourceSample.created_at >= since_dt,
            NodeResourceSample.created_at < until_dt,
        )
        .group_by(NodeResourceSample.node_id)
        .all()
    )
    return {
        int(node_id): {
            "cpu_percent": round(float(cpu_avg), 1) if cpu_avg is not None else None,
            "cpu_peak": round(float(cpu_peak), 1) if cpu_peak is not None else None,
            "memory_percent": round(float(mem_avg), 1) if mem_avg is not None else None,
            "memory_peak": round(float(mem_peak), 1) if mem_peak is not None else None,
            "disk_percent": round(float(disk_avg), 1) if disk_avg is not None else None,
            "disk_peak": round(float(disk_peak), 1) if disk_peak is not None else None,
        }
        for node_id, cpu_avg, cpu_peak, mem_avg, mem_peak, disk_avg, disk_peak in rows
    }


def purge_old_samples(db: Session) -> int:
    cutoff = _utcnow() - timedelta(days=settings.resource_metrics_retention_days)
    deleted = (
        db.query(NodeResourceSample)
        .filter(NodeResourceSample.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    if deleted:
        db.commit()
    return deleted


def history_gaps(timestamps: list[datetime], bucket_seconds: int, *, interval_seconds: int = 60) -> list[datetime]:
    """Starts of the buckets nobody filled (until now), so a chart breaks the line instead of joining the ends."""
    buckets = sorted({int(ts.replace(tzinfo=timezone.utc).timestamp()) // bucket_seconds for ts in timestamps})
    if not buckets:
        return []
    # A poll a little late leaves one empty minute; that is not an outage.
    shortest = max(1, math.ceil(3 * interval_seconds / bucket_seconds))
    current = int(datetime.now(timezone.utc).timestamp()) // bucket_seconds
    gaps: list[datetime] = []
    for previous, following in zip(buckets, [*buckets[1:], max(current, buckets[-1] + 1)], strict=True):
        if following - previous - 1 >= shortest:
            gaps.extend(
                datetime.fromtimestamp(bucket * bucket_seconds, timezone.utc).replace(tzinfo=None)
                for bucket in range(previous + 1, following)
            )
    return gaps


def query_history(db: Session, node_id: int, period: str) -> tuple[list[dict[str, Any]], int]:
    if period not in VALID_PERIODS:
        raise ValueError(f"Invalid period: {period}")

    since = _utcnow() - PERIOD_DELTAS[period]
    bucket_seconds = BUCKET_SECONDS[period]
    # Бакетинг в SQL: на 30 днях при интервале 60 с это 43 200 строк вместо 288
    # точек, и грузить их все в ORM-объекты на 1 ГБ RAM нельзя.
    epoch = func.cast(func.strftime("%s", NodeResourceSample.created_at), Integer)
    bucket = epoch - epoch % bucket_seconds
    rows = (
        db.query(
            bucket.label("bucket"),
            func.max(NodeResourceSample.created_at).label("ts"),
            func.avg(NodeResourceSample.cpu_percent).label("cpu_percent"),
            func.avg(NodeResourceSample.memory_percent).label("memory_percent"),
            func.sum(NodeResourceSample.memory_used_mb).label("memory_used_sum"),
            func.count().label("cnt"),
            func.avg(NodeResourceSample.disk_percent).label("disk_percent"),
            func.avg(NodeResourceSample.load_1).label("load_1"),
            func.avg(NodeResourceSample.load_5).label("load_5"),
            func.avg(NodeResourceSample.load_15).label("load_15"),
        )
        .filter(
            NodeResourceSample.node_id == node_id,
            NodeResourceSample.created_at >= since,
        )
        .group_by(bucket)
        .order_by(bucket)
        .all()
    )
    if not rows:
        return [], 0

    # memory_total_mb — из последнего замера бакета (как в старой агрегации).
    latest_values = (
        db.query(
            NodeResourceSample.created_at,
            NodeResourceSample.memory_total_mb,
        )
        .filter(
            NodeResourceSample.node_id == node_id,
            NodeResourceSample.created_at.in_([row.ts for row in rows]),
        )
        .all()
    )
    latest_by_ts: dict[datetime, int | None] = {}
    for created_at, memory_total_mb in latest_values:
        latest_by_ts.setdefault(created_at, memory_total_mb)

    points: list[dict[str, Any]] = []
    raw_count = 0
    for row in rows:
        raw_count += row.cnt
        points.append(
            {
                "timestamp": row.ts,
                "cpu_percent": round(row.cpu_percent or 0, 1),
                "memory_percent": round(row.memory_percent or 0, 1),
                "memory_used_mb": int((row.memory_used_sum or 0) / row.cnt),
                "memory_total_mb": latest_by_ts.get(row.ts),
                "disk_percent": round(row.disk_percent or 0, 1),
                "load_1": round(row.load_1, 2) if row.load_1 is not None else None,
                "load_5": round(row.load_5, 2) if row.load_5 is not None else None,
                "load_15": round(row.load_15, 2) if row.load_15 is not None else None,
            }
        )
    return points, raw_count
