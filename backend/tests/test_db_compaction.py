"""Место после чистки истории возвращается диску, а данные при этом не страдают."""

from __future__ import annotations

import shutil
import sqlite3
from collections import namedtuple
from pathlib import Path

import pytest

from app import database
from app.services import db_compaction


@pytest.fixture
def old_db(tmp_path: Path, monkeypatch) -> Path:
    """База прежних версий: auto_vacuum=0, WAL, почти всё место — удалённые строки."""
    path = tmp_path / "adminpanel.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    _fill_and_purge(conn)
    conn.close()
    monkeypatch.setattr(db_compaction, "MIN_FREE_BYTES", 100_000)
    monkeypatch.setattr(db_compaction, "DISK_MARGIN_BYTES", 0)
    return path


def _fill_and_purge(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY, body TEXT)")
    conn.executemany("INSERT INTO t (body) VALUES (?)", (("x" * 1000,) for _ in range(20_000)))
    conn.commit()
    conn.execute("DELETE FROM t WHERE id % 20000 > 500")
    conn.commit()


def _state(path: Path) -> tuple[int, int, int]:
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        rows = conn.execute("SELECT count(*) FROM t").fetchone()[0]
        return rows, conn.execute("PRAGMA auto_vacuum").fetchone()[0], conn.execute("PRAGMA page_count").fetchone()[0]
    finally:
        conn.close()


def test_old_database_is_compacted_once_then_released_in_portions(old_db):
    rows, _mode, pages = _state(old_db)

    assert db_compaction.compact_database(old_db) == "compacted"
    assert db_compaction.compact_database(old_db) == "nothing"
    compact_rows, mode, compact_pages = _state(old_db)
    assert (compact_rows, mode) == (rows, 2)
    assert compact_pages < pages / 4

    conn = sqlite3.connect(old_db)
    _fill_and_purge(conn)
    conn.close()
    assert db_compaction.compact_database(old_db) == "released"
    assert _state(old_db)[2] < pages


@pytest.mark.parametrize("reason", ["time", "restore", "disk"])
def test_compaction_refuses_without_touching_the_file(old_db, monkeypatch, reason):
    before = _state(old_db)
    kwargs: dict = {}
    if reason == "time":
        kwargs["build_seconds"] = -1
    elif reason == "restore":
        kwargs["should_stop"] = lambda: True
    else:
        usage = namedtuple("usage", "total used free")
        monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage(1, 1, 0))

    assert db_compaction.compact_database(old_db, **kwargs) == ("no_space" if reason == "disk" else "stopped")
    assert _state(old_db) == before


def test_new_database_is_created_with_incremental_vacuum(tmp_path):
    path = tmp_path / "new.db"
    for _start in range(2):
        conn = sqlite3.connect(path)
        database.apply_sqlite_connection_pragmas(conn.cursor())
        conn.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER)")
        conn.commit()
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        conn.close()
    assert _state(path)[1] == 2
