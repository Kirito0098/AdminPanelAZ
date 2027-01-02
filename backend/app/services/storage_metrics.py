"""Daily snapshots for the filesystem containing the panel SQLite database."""

from __future__ import annotations

import json
import math
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.services.app_setting_store import _get_setting, _set_setting

_HISTORY = "storage_daily_v1"
SCHEDULE_KEY = "storage_schedule_v1"


def schedule_state(db: Session) -> dict:
    return json.loads(_get_setting(db, SCHEDULE_KEY) or "{}")


def database_path(db: Session) -> Path | None:
    path = db.get_bind().url.database
    return Path(path) if path and path != ":memory:" else None


def disk_sample(db: Session, now: datetime) -> dict:
    path = database_path(db)
    sample = dict(at=now.isoformat(), disk_total=None, disk_free=None, database=None)
    if path:
        try:
            disk = shutil.disk_usage(path.parent)
            sample.update(disk_total=disk.total, disk_free=disk.free)
            sample["database"] = path.stat().st_size
        except OSError:
            pass  # An unreadable file or mount is unknown, never zero.
    return sample


def _category_bytes(db: Session, groups: dict) -> dict:
    # dbstat is an optional SQLite build feature. Count table pages, not indexes
    # or unallocated pages. Never estimate disk bytes from the row count.
    try:
        sizes = dict(db.execute(text("SELECT name, pgsize FROM dbstat WHERE aggregate=TRUE")).all())
    except OperationalError as exc:
        if "no such table: dbstat" in str(exc) or "no such column: aggregate" in str(exc):
            return {}
        raise
    return {
        key: sum(sizes[m.__tablename__] for m in models)
        for key, (_, models) in groups.items()
        if all(m.__tablename__ in sizes for m in models)
    }


def _history(db: Session, now: datetime) -> list:
    earliest = (now.date() - timedelta(days=89)).isoformat()
    rows = json.loads(_get_setting(db, _HISTORY) or "[]")
    return [row for row in rows if earliest <= row["at"][:10] <= now.date().isoformat()]


def collect_daily(db: Session, now: datetime, sample: dict, groups: dict) -> None:
    rows = _history(db, now)
    if not sample["disk_total"] or (rows and rows[-1]["at"][:10] == sample["at"][:10]):
        return
    rows.append({**sample, "categories": _category_bytes(db, groups)})
    _set_setting(db, _HISTORY, json.dumps(rows), commit=True)


def disk_report(db: Session, now: datetime) -> dict:
    rows = _history(db, now)
    sample = disk_sample(db, now)
    result = {
        **sample, "at": now, "daily": rows, "next_run": schedule_state(db).get("next_run"),
        "growth_bytes_per_day": None, "forecast_days": None, "growth_days": None,
    }
    if not sample["disk_total"]:
        return result
    if not sample["disk_free"]:
        result["forecast_days"] = 0
    # Compare like-sized filesystems only; gaps are elapsed time, not zero samples.
    first = None
    for row in reversed(rows):
        elapsed = now - datetime.fromisoformat(row["at"])
        if elapsed > timedelta(days=30) or row["disk_total"] != sample["disk_total"]:
            break
        if elapsed >= timedelta(days=1):
            first = row
    if first:
        days = (now - datetime.fromisoformat(first["at"])).total_seconds() / 86400
        growth = (first["disk_free"] - sample["disk_free"]) / days
        result.update(growth_days=round(days, 1), growth_bytes_per_day=growth)
        if growth > 0:
            result["forecast_days"] = math.ceil(sample["disk_free"] / growth)
    return result
