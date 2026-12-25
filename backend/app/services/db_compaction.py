"""Return disk space freed by the retention purge: SQLite keeps deleted pages inside the file.

Databases created before ``auto_vacuum=INCREMENTAL`` need one full ``VACUUM``; afterwards free
pages go back in small portions. Everything runs at night: other writers wait while it works.

A disk too slow for the automatic limit: stop the panel, then from ``backend/`` run
``.venv/bin/python -m app.services.db_compaction``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sqlite3
import time
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from app.database import SessionLocal, resolve_main_db_path
from app.models import BackgroundTask
from app.services.background_gate import background_pause_requested, run_long_background_step, sleep_unless_paused

logger = logging.getLogger(__name__)

NIGHT_HOURS = range(2, 6)
CHECK_INTERVAL_SECONDS = 1800
MIN_FREE_BYTES = 100 * 1024 * 1024
MIN_FREE_SHARE = 0.25
DISK_MARGIN_BYTES = 200 * 1024 * 1024
# Writers give up after busy_timeout (30 s). VACUUM first builds a copy (can be interrupted), then
# writes it back (cannot), so the first half gets well under half of that.
VACUUM_BUILD_SECONDS = 12.0
_INCREMENTAL_PAGES = 2000
_INCREMENTAL_PAUSE_SECONDS = 0.05
_AUTO_VACUUM_INCREMENTAL = 2


def _pragma(conn: sqlite3.Connection, name: str) -> int:
    return int(conn.execute(f"PRAGMA {name}").fetchone()[0])


def _sqlite_temp_dir() -> Path:
    """Where SQLite puts the VACUUM copy: the same order of places as in its unix VFS."""
    system_dirs = ("/var/tmp", "/usr/tmp", "/tmp")  # nosec B108 -- только проверка свободного места, файлов здесь не создаём
    for raw in (os.environ.get("SQLITE_TMPDIR"), os.environ.get("TMPDIR"), *system_dirs):
        if raw and os.path.isdir(raw) and os.access(raw, os.W_OK | os.X_OK):
            return Path(raw)
    return Path(".")


def _missing_disk_space(db_path: Path, compact_bytes: int) -> str | None:
    """VACUUM writes one compact copy to the temp directory and one to the WAL."""
    temp_dir = _sqlite_temp_dir()
    need = compact_bytes + DISK_MARGIN_BYTES
    if db_path.parent.stat().st_dev == temp_dir.stat().st_dev:
        targets = [(db_path.parent, need + compact_bytes)]
    else:
        targets = [(db_path.parent, need), (temp_dir, need)]
    for directory, required in targets:
        if shutil.disk_usage(directory).free < required:
            return f"{directory}: need {required // (1024 * 1024)} MB free"
    return None


def _release_free_pages(conn: sqlite3.Connection) -> int:
    released = 0
    # Keep a reserve: the next day's rows would only grow the file again.
    while (free := _pragma(conn, "freelist_count")) > max(_INCREMENTAL_PAGES, _pragma(conn, "page_count") // 20):
        # fetchall: the pragma frees one page per step.
        conn.execute(f"PRAGMA incremental_vacuum({_INCREMENTAL_PAGES})").fetchall()
        left = _pragma(conn, "freelist_count")
        if left >= free:
            break
        released += free - left
        if not sleep_unless_paused(_INCREMENTAL_PAUSE_SECONDS):
            break
    return released


def compact_database(
    db_path: Path,
    *,
    build_seconds: float | None = VACUUM_BUILD_SECONDS,
    should_stop: Callable[[], bool] = background_pause_requested,
) -> str:
    """Shrink the file when it is worth it; returns what happened. Never leaves a half-done file."""
    conn = sqlite3.connect(db_path, isolation_level=None, timeout=5)
    try:
        page_size = _pragma(conn, "page_size")
        free, pages = _pragma(conn, "freelist_count"), _pragma(conn, "page_count")
        if _pragma(conn, "auto_vacuum") == _AUTO_VACUUM_INCREMENTAL:
            released = _release_free_pages(conn)
            if not released:
                return "nothing"
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            logger.info("Database compaction: released %d MB", released * page_size // (1024 * 1024))
            return "released"
        if free * page_size < MIN_FREE_BYTES or free < pages * MIN_FREE_SHARE:
            return "nothing"
        missing = _missing_disk_space(db_path, (pages - free) * page_size)
        if missing:
            logger.warning("Database compaction skipped: not enough disk space (%s)", missing)
            return "no_space"

        started = time.monotonic()
        next_check = started

        def _interrupt() -> int:
            nonlocal next_check
            now = time.monotonic()
            if build_seconds is not None and now - started > build_seconds:
                return 1
            if now < next_check:
                return 0
            next_check = now + 0.5
            return int(should_stop())

        conn.execute(f"PRAGMA auto_vacuum={_AUTO_VACUUM_INCREMENTAL}")
        conn.set_progress_handler(_interrupt, 1000)
        try:
            conn.execute("VACUUM")
        except sqlite3.OperationalError as exc:
            logger.warning("Database compaction stopped after %.1f s, file unchanged: %s", time.monotonic() - started, exc)
            return "stopped"
        finally:
            conn.set_progress_handler(None, 0)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        logger.info(
            "Database compacted in %.1f s: %d MB -> %d MB",
            time.monotonic() - started,
            pages * page_size // (1024 * 1024),
            _pragma(conn, "page_count") * page_size // (1024 * 1024),
        )
        return "compacted"
    finally:
        conn.close()


def _has_active_tasks() -> bool:
    with SessionLocal() as db:
        return (
            db.query(BackgroundTask.id).filter(BackgroundTask.status.in_(("queued", "running"))).first() is not None
        )


def run_nightly_compaction() -> str:
    if SessionLocal.kw["bind"].dialect.name != "sqlite":
        return "nothing"
    if _has_active_tasks():
        return "busy"
    return compact_database(resolve_main_db_path())


async def run_db_compaction_loop() -> None:
    """One attempt per night; a running background task only postpones it to the next check."""
    done_on: date | None = None
    while True:
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
        now = datetime.now()
        if now.hour not in NIGHT_HOURS or done_on == now.date():
            continue
        try:
            result = await run_long_background_step(run_nightly_compaction)
            if result not in (None, "busy"):
                done_on = now.date()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - a failed attempt must not stop the loop
            done_on = now.date()
            logger.warning("Database compaction failed: %s", exc)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    print(compact_database(resolve_main_db_path(), build_seconds=None, should_stop=lambda: False))
