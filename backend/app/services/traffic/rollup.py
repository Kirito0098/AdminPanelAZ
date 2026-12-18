"""Roll per-minute traffic samples older than the raw window into 15-minute buckets.

The rollup happens in place: one row per (node, client, network, protocol, bucket) keeps the
summed deltas and ``created_at`` = bucket start, so every reader of ``user_traffic_sample``
returns the same numbers for windows aligned to 15 minutes.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import UserTrafficSample
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.background_gate import sleep_unless_paused
from app.services.shared_helpers import utcnow_naive

logger = logging.getLogger(__name__)

BUCKET_MINUTES = 15
MIN_RAW_DAYS = 2
WATERMARK_KEY = "traffic_rollup_watermark"
_BATCH_SPAN = timedelta(hours=3)
_BATCH_PAUSE_SECONDS = 0.05
_DELETE_CHUNK = 500


def raw_window_days() -> int:
    return max(MIN_RAW_DAYS, int(get_settings().traffic_sample_raw_days))


def bucket_start(moment: datetime) -> datetime:
    return moment.replace(minute=moment.minute - moment.minute % BUCKET_MINUTES, second=0, microsecond=0)


def _chunks(items: Sequence[int]) -> Iterator[Sequence[int]]:
    for offset in range(0, len(items), _DELETE_CHUNK):
        yield items[offset : offset + _DELETE_CHUNK]


def _resume_point(db: Session) -> datetime | None:
    watermark = _get_setting(db, WATERMARK_KEY)
    if watermark:
        return datetime.fromisoformat(watermark)
    oldest = db.scalar(select(func.min(UserTrafficSample.created_at)))
    return bucket_start(oldest) if oldest is not None else None


def _node_ids(db: Session, start: datetime, end: datetime) -> list[int]:
    return list(
        db.scalars(
            select(UserTrafficSample.node_id)
            .where(UserTrafficSample.created_at >= start, UserTrafficSample.created_at < end)
            .distinct()
        )
    )


def _rollup_node_span(db: Session, node_id: int, start: datetime, end: datetime) -> int:
    """Merge one node's samples in ``[start, end)`` (both 15-minute aligned); one commit."""
    rows = db.execute(
        select(
            UserTrafficSample.id,
            UserTrafficSample.common_name,
            UserTrafficSample.network_type,
            UserTrafficSample.protocol_type,
            UserTrafficSample.delta_received,
            UserTrafficSample.delta_sent,
            UserTrafficSample.created_at,
        )
        .where(
            UserTrafficSample.node_id == node_id,
            UserTrafficSample.created_at >= start,
            UserTrafficSample.created_at < end,
        )
        .order_by(UserTrafficSample.id)
    ).all()
    groups: dict[tuple, list] = defaultdict(list)
    for row in rows:
        groups[(row.common_name, row.network_type, row.protocol_type, bucket_start(row.created_at))].append(row)

    merged: list[dict] = []
    redundant_ids: list[int] = []
    for (_name, _network, _protocol, bucket), members in groups.items():
        if len(members) == 1 and members[0].created_at == bucket:
            continue
        keeper, *rest = members
        merged.append(
            {
                "id": keeper.id,
                "delta_received": sum(int(m.delta_received or 0) for m in members),
                "delta_sent": sum(int(m.delta_sent or 0) for m in members),
                "created_at": bucket,
            }
        )
        redundant_ids.extend(m.id for m in rest)
    if not merged:
        return 0

    db.execute(update(UserTrafficSample), merged)
    for chunk in _chunks(redundant_ids):
        db.execute(delete(UserTrafficSample).where(UserTrafficSample.id.in_(chunk)))
    db.commit()
    return len(redundant_ids)


def rollup_old_samples(db: Session, *, now: datetime | None = None) -> int:
    """Roll samples older than the raw window up; returns how many rows were merged away.

    Works in 3-hour spans per node, one short transaction each, and moves a watermark in
    ``app_settings`` after every span, so an interrupted run resumes where it stopped and a
    finished range is never read again. Stops early while a backup restore waits for the step.
    """
    now = now or utcnow_naive()
    cutoff = bucket_start(now - timedelta(days=raw_window_days()))
    start = _resume_point(db)
    removed = 0
    while start is not None and start < cutoff:
        end = min(start + _BATCH_SPAN, cutoff)
        for node_id in _node_ids(db, start, end):
            removed += _rollup_node_span(db, node_id, start, end)
            if not sleep_unless_paused(_BATCH_PAUSE_SECONDS):
                return removed
        _set_setting(db, WATERMARK_KEY, end.isoformat(), commit=True)
        start = end
    if removed:
        logger.info("Traffic rollup merged %s per-minute samples into 15-minute buckets", removed)
    return removed
