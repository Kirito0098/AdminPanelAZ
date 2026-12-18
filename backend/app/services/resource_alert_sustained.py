"""Sustained resource alert checks against metrics history in DB."""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import Enum

from sqlalchemy.orm import Session

from app.models import (
    PANEL_SAMPLE_SOURCE_FULL,
    PANEL_SAMPLE_SOURCE_HOST,
    NodeResourceSample,
    PanelResourceSample,
)
from app.services.shared_helpers import as_utc, utcnow_naive as _utcnow


class SustainedMetricSource(str, Enum):
    node_cpu = "node_cpu"
    node_ram = "node_ram"
    panel_host_cpu = "panel_host_cpu"
    panel_host_ram = "panel_host_ram"
    panel_backend_cpu = "panel_backend_cpu"


def _panel_sample_source(source: SustainedMetricSource) -> str:
    if source == SustainedMetricSource.panel_backend_cpu:
        return PANEL_SAMPLE_SOURCE_FULL
    return PANEL_SAMPLE_SOURCE_HOST


def _naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    normalized = as_utc(value)
    return normalized.replace(tzinfo=None) if normalized is not None else None


def _sample_value(sample: NodeResourceSample | PanelResourceSample, source: SustainedMetricSource) -> float:
    if source == SustainedMetricSource.node_cpu:
        return float(sample.cpu_percent)
    if source == SustainedMetricSource.node_ram:
        return float(sample.memory_percent)
    if source == SustainedMetricSource.panel_host_cpu:
        return float(sample.host_cpu_percent)
    if source == SustainedMetricSource.panel_host_ram:
        return float(sample.host_memory_percent)
    return float(sample.backend_cpu_percent)


def _load_samples(
    db: Session,
    *,
    source: SustainedMetricSource,
    node_id: int | None,
    cutoff: datetime,
) -> list[NodeResourceSample | PanelResourceSample]:
    if source in (SustainedMetricSource.node_cpu, SustainedMetricSource.node_ram):
        if node_id is None:
            return []
        model = NodeResourceSample
        base_filters = [NodeResourceSample.node_id == node_id]
    else:
        model = PanelResourceSample
        base_filters = [PanelResourceSample.source == _panel_sample_source(source)]
    rows = (
        db.query(model)
        .filter(*base_filters, model.created_at >= cutoff)
        .order_by(model.created_at.asc())
        .all()
    )
    # One sample before the window proves the metric was already high when the
    # window started, even if the real polling interval drifted past the configured one.
    previous = (
        db.query(model)
        .filter(*base_filters, model.created_at < cutoff)
        .order_by(model.created_at.desc())
        .first()
    )
    if previous is not None:
        rows.insert(0, previous)
    return rows


def is_sustained_high(
    db: Session,
    *,
    source: SustainedMetricSource,
    node_id: int | None,
    threshold: float,
    current_value: float,
    sustained_seconds: int,
    sample_interval_seconds: int,
) -> tuple[bool, str | None]:
    """Return True when metric stayed at/above threshold for the configured window."""
    if current_value < threshold:
        return False, None
    if sustained_seconds <= 0:
        return True, None

    effective_seconds = max(int(sustained_seconds), max(0, int(sample_interval_seconds or 0)))
    now = _utcnow()
    cutoff = now - timedelta(seconds=effective_seconds)
    samples = _load_samples(db, source=source, node_id=node_id, cutoff=cutoff)
    if len(samples) < 2:
        return False, None
    earliest = _naive_utc(samples[0].created_at)
    if earliest is None or earliest > cutoff:
        return False, None
    values = [_sample_value(sample, source) for sample in samples]
    if any(value < threshold for value in values):
        return False, None

    avg = sum(values) / len(values)
    minutes = effective_seconds / 60
    if minutes >= 1:
        window_label = f"{minutes:.0f} мин" if minutes == int(minutes) else f"{minutes:.1f} мин"
    else:
        window_label = f"{effective_seconds} сек"
    return True, f"средн. {avg:.1f}% за {window_label} ({len(values)} замеров)"


def format_alert_details(
    current_value: float,
    threshold: float,
    sustained_detail: str | None,
) -> str:
    base = f"{current_value:.1f}% (порог {threshold:.0f}%)"
    if sustained_detail:
        return f"{base}, {sustained_detail}"
    return base
