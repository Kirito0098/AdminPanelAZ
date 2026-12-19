"""CSV staging and native SQLite bulk import for provider CIDR ingest."""

from __future__ import annotations

import csv
import logging
import os
import re
import sqlite3
import time
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.cidr_database import resolve_cidr_db_path
from app.database import apply_sqlite_connection_pragmas
from app.config import get_settings
from app.paths import resolve_backend_path

logger = logging.getLogger(__name__)

INSERT_SQL = """
INSERT INTO provider_cidr (provider_key, cidr, region_scope, country_codes, refreshed_at)
VALUES (?, ?, ?, ?, ?)
"""

ProgressCallback = Callable[[int, str], None] | None


def get_sqlite_db_path() -> Path:
    return resolve_cidr_db_path()


def get_staging_dir() -> Path:
    settings = get_settings()
    staging = resolve_backend_path(settings.cidr_db_staging_dir)
    staging.mkdir(parents=True, exist_ok=True)
    return staging


def _safe_staging_name(provider_key: str) -> str:
    safe = re.sub(r"[^\w.\-]+", "_", str(provider_key or "").strip())
    return safe or "provider"


def staging_csv_path(provider_key: str) -> Path:
    return get_staging_dir() / f"{_safe_staging_name(provider_key)}.csv"


def staging_csv_tmp_path(provider_key: str) -> Path:
    return get_staging_dir() / f"{_safe_staging_name(provider_key)}.csv.tmp"


def write_provider_cidr_csv(
    provider_key: str,
    cidr_items: Iterable[dict[str, Any]],
    *,
    refreshed_at: datetime | None = None,
) -> tuple[Path, int]:
    """Write deduplicated CIDR rows to staging CSV atomically. Returns (path, row_count)."""
    when = refreshed_at or datetime.now(timezone.utc)
    refreshed_iso = when.isoformat()
    tmp_path = staging_csv_tmp_path(provider_key)
    final_path = staging_csv_path(provider_key)
    tmp_path.parent.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    count = 0

    try:
        with tmp_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            for item in cidr_items:
                cidr = str(item.get("cidr") or "").strip()
                if not cidr or cidr in seen:
                    continue
                seen.add(cidr)
                countries = item.get("countries")
                country_codes = ",".join(countries) if countries else ""
                region = item.get("region")
                writer.writerow([
                    provider_key,
                    cidr,
                    region if region else None,
                    country_codes or None,
                    refreshed_iso,
                ])
                count += 1
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    os.replace(tmp_path, final_path)
    return final_path, count


def _sqlite_connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=30)
    apply_sqlite_connection_pragmas(conn.cursor())
    return conn


def _commit_with_retry(conn: sqlite3.Connection) -> None:
    for attempt in range(5):
        try:
            conn.commit()
            return
        except sqlite3.OperationalError as exc:
            if "database is locked" not in str(exc).lower() or attempt == 4:
                raise
            time.sleep(0.1 * (attempt + 1))


def import_provider_cidr_csv(
    db_path: Path,
    provider_key: str,
    csv_path: Path,
    *,
    total_rows: int | None = None,
    progress_callback: ProgressCallback = None,
    keep_csv: bool | None = None,
) -> int:
    """Replace provider CIDR rows via native SQLite bulk import from CSV.

    The replacement (DELETE + inserts) is one transaction: a crash mid-import
    leaves the previous pool intact. ``CIDR_DB_CSV_IMPORT_CHUNK_ROWS`` only
    controls progress-reporting granularity.
    """
    settings = get_settings()
    batch_size = max(1, int(settings.cidr_db_csv_import_batch))
    chunk_rows = max(0, int(settings.cidr_db_csv_import_chunk_rows))
    keep = settings.cidr_db_keep_staging_csv if keep_csv is None else keep_csv

    if not csv_path.is_file():
        raise FileNotFoundError(f"Staging CSV not found: {csv_path}")

    def _emit(rel_pct: int, stage: str) -> None:
        if progress_callback is None:
            return
        try:
            progress_callback(max(0, min(100, int(rel_pct))), stage)
        except Exception:  # noqa: BLE001 - progress reporting must not abort the CSV transaction
            logger.debug("CIDR import progress callback failed")

    label = provider_key
    imported = 0
    rows_since_emit = 0
    progress_stride = chunk_rows if chunk_rows > 0 else batch_size

    conn = _sqlite_connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM provider_cidr WHERE provider_key = ?", (provider_key,))

        batch: list[tuple[str, ...]] = []
        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            for row in reader:
                if len(row) < 5:
                    continue
                provider_value, cidr_value, region_value, countries_value, refreshed_value = row[:5]
                # csv.writer writes an empty field for None; the DB must keep NULL,
                # because the compile path reads a non-NULL value as "has geo".
                batch.append((
                    provider_value,
                    cidr_value,
                    region_value or None,
                    countries_value or None,
                    refreshed_value,
                ))
                if len(batch) < batch_size:
                    continue
                conn.executemany(INSERT_SQL, batch)
                imported += len(batch)
                rows_since_emit += len(batch)
                batch = []

                if total_rows and rows_since_emit >= progress_stride:
                    rows_since_emit = 0
                    rel_pct = 40 + int((imported / total_rows) * 58)
                    _emit(rel_pct, f"{label}: импорт в БД ({imported}/{total_rows})…")

            if batch:
                conn.executemany(INSERT_SQL, batch)
                imported += len(batch)

        _commit_with_retry(conn)
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()

    if total_rows:
        _emit(98, f"{label}: импорт в БД ({imported}/{total_rows})…")
    else:
        _emit(98, f"{label}: импорт в БД ({imported} CIDR)…")

    if not keep:
        try:
            csv_path.unlink(missing_ok=True)
            staging_csv_tmp_path(provider_key).unlink(missing_ok=True)
        except OSError as exc:
            logger.debug("Failed to remove staging CSV for %s: %s", provider_key, exc)

    return imported


def cleanup_staging_csv(provider_key: str | None = None) -> None:
    """Remove stale staging files (.tmp always; .csv when provider_key set or full cleanup)."""
    staging = get_staging_dir()
    if not staging.is_dir():
        return

    if provider_key is not None:
        staging_csv_path(provider_key).unlink(missing_ok=True)
        staging_csv_tmp_path(provider_key).unlink(missing_ok=True)
        return

    for path in staging.glob("*.csv.tmp"):
        try:
            path.unlink()
        except OSError:
            pass
