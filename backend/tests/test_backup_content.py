import shutil
import sqlite3
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services.backup_manager import BACKUP_TRAFFIC_SAMPLE_DAYS, BackupManager
from app.services.traffic_limit import TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED

CIDR_MEMBER = "data/cidr/cidr.db"
DB_MEMBER = "data/adminpanel.db"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _stamp(days_ago: float) -> str:
    return (_utcnow() - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S.%f")


def _make_live_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE user_traffic_sample(id INTEGER PRIMARY KEY, common_name TEXT, created_at DATETIME)")
    conn.execute("CREATE INDEX ix_sample_created ON user_traffic_sample(created_at)")
    conn.execute("CREATE TABLE user_traffic_stat_protocol(id INTEGER PRIMARY KEY, common_name TEXT, total INTEGER)")
    conn.executemany(
        "INSERT INTO user_traffic_sample(common_name, created_at) VALUES (?, ?)",
        [("old-90", _stamp(90)), ("old-40", _stamp(40)), ("new-30", _stamp(30)), ("new-1", _stamp(1))],
    )
    conn.executemany(
        "INSERT INTO user_traffic_stat_protocol(common_name, total) VALUES (?, ?)",
        [("alice", 111), ("bob", 222)],
    )
    conn.commit()
    conn.close()


def _manager(tmp_path: Path, **kwargs) -> BackupManager:
    db = tmp_path / "adminpanel.db"
    _make_live_db(db)
    env = tmp_path / ".env"
    env.write_text("X=1\n", encoding="utf-8")
    return BackupManager(
        app_root=tmp_path,
        backup_root=tmp_path / "backups",
        db_path=db,
        env_path=env,
        **kwargs,
    )


def _make_cidr_db(path: Path, value: int) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t(x INTEGER)")
    conn.execute("INSERT INTO t VALUES (?)", (value,))
    conn.commit()
    conn.close()


def _member_bytes(archive: Path, member: str) -> bytes:
    with tarfile.open(archive, "r:gz") as tar:
        extracted = tar.extractfile(member)
        assert extracted is not None
        return extracted.read()


def _archived_db(tmp_path: Path, archive: Path) -> sqlite3.Connection:
    copy = tmp_path / "archived-copy.db"
    copy.write_bytes(_member_bytes(archive, DB_MEMBER))
    return sqlite3.connect(copy)


def _legacy_archive_with_cidr(src: Path, cidr: Path, dest_name: str) -> Path:
    """Rebuild a pre-2.27.2 archive: the same members plus data/cidr/cidr.db."""
    dest = src.with_name(dest_name)
    with tarfile.open(src, "r:gz") as old, tarfile.open(dest, "w:gz") as new:
        for member in old.getmembers():
            new.addfile(member, old.extractfile(member))
        new.add(cidr, arcname=CIDR_MEMBER)
    return dest


def test_trim_window_is_derived_from_longest_traffic_limit_period():
    assert BACKUP_TRAFFIC_SAMPLE_DAYS == max(TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED) + 1


def test_new_archive_has_no_cidr_db_and_metadata_does_not_list_it(tmp_path: Path):
    cidr = tmp_path / "cidr.db"
    _make_cidr_db(cidr, 7)
    mgr = _manager(tmp_path, cidr_db_path=cidr)

    created = mgr.create_backup()

    archive = tmp_path / "backups" / created["file_name"]
    with tarfile.open(archive, "r:gz") as tar:
        assert CIDR_MEMBER not in tar.getnames()
    assert "cidr_db" not in created["components"]
    assert "CIDR_DB" not in created["summary"]
    assert "cidr_db" not in mgr.inspect_backup_archive(archive)["components"]


def test_restoring_new_archive_leaves_live_cidr_db_untouched(tmp_path: Path):
    cidr = tmp_path / "cidr.db"
    _make_cidr_db(cidr, 7)
    mgr = _manager(tmp_path, cidr_db_path=cidr)
    created = mgr.create_backup()
    before = cidr.read_bytes()

    applied = mgr.restore_backup(created["file_name"])

    assert cidr.read_bytes() == before
    assert "cidr_db" not in applied["restored"]
    assert not (Path(applied["pre_restore_snapshot"]) / "cidr.db").exists()


def test_archived_db_drops_old_samples_but_keeps_recent_and_stat_rows(tmp_path: Path):
    mgr = _manager(tmp_path)
    created = mgr.create_backup()

    archived = _archived_db(tmp_path, tmp_path / "backups" / created["file_name"])
    names = [r[0] for r in archived.execute("SELECT common_name FROM user_traffic_sample ORDER BY id")]
    stats = archived.execute("SELECT common_name, total FROM user_traffic_stat_protocol ORDER BY id").fetchall()
    archived.close()

    assert names == ["new-30", "new-1"]
    assert stats == [("alice", 111), ("bob", 222)]


def test_archived_db_is_compact_and_self_contained(tmp_path: Path):
    mgr = _manager(tmp_path)
    conn = sqlite3.connect(mgr.db_path)
    conn.executemany(
        "INSERT INTO user_traffic_sample(common_name, created_at) VALUES (?, ?)",
        [("bulk-" + "x" * 200, _stamp(60))] * 3000,
    )
    conn.commit()
    conn.close()

    created = mgr.create_backup()

    archived = _archived_db(tmp_path, tmp_path / "backups" / created["file_name"])
    free_pages = archived.execute("PRAGMA freelist_count").fetchone()[0]
    mode = archived.execute("PRAGMA journal_mode").fetchone()[0]
    archived.close()
    assert free_pages == 0
    assert mode == "delete"
    assert not (tmp_path / "archived-copy.db-wal").exists()


def test_live_db_is_not_modified_by_backup(tmp_path: Path):
    mgr = _manager(tmp_path)
    mgr.create_backup()

    live = sqlite3.connect(mgr.db_path)
    names = [r[0] for r in live.execute("SELECT common_name FROM user_traffic_sample ORDER BY id")]
    live.close()
    assert names == ["old-90", "old-40", "new-30", "new-1"]


def test_pre_restore_snapshot_keeps_full_live_samples(tmp_path: Path):
    mgr = _manager(tmp_path)
    created = mgr.create_backup()

    applied = mgr.restore_backup(created["file_name"])

    snapshot_db = sqlite3.connect(Path(applied["pre_restore_snapshot"]) / "adminpanel.db")
    count = snapshot_db.execute("SELECT COUNT(*) FROM user_traffic_sample").fetchone()[0]
    snapshot_db.close()
    assert count == 4


def test_backup_of_database_without_traffic_table_still_works(tmp_path: Path):
    db = tmp_path / "adminpanel.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t(x INTEGER)")
    conn.execute("INSERT INTO t VALUES (5)")
    conn.commit()
    conn.close()
    env = tmp_path / ".env"
    env.write_text("X=1\n", encoding="utf-8")
    mgr = BackupManager(app_root=tmp_path, backup_root=tmp_path / "backups", db_path=db, env_path=env)

    created = mgr.create_backup()

    archived = _archived_db(tmp_path, tmp_path / "backups" / created["file_name"])
    assert archived.execute("SELECT x FROM t").fetchall() == [(5,)]
    archived.close()


def test_legacy_archive_with_cidr_db_still_restores_it_and_is_inspectable(tmp_path: Path):
    cidr = tmp_path / "cidr.db"
    _make_cidr_db(cidr, 7)
    mgr = _manager(tmp_path, cidr_db_path=cidr)
    created = mgr.create_backup()
    legacy = _legacy_archive_with_cidr(tmp_path / "backups" / created["file_name"], cidr, "adminpanelaz_legacy.tar.gz")
    cidr.unlink()
    assert "cidr_db" in mgr.inspect_backup_archive(legacy)["components"]

    applied = mgr.restore_backup(legacy.name)

    assert "cidr_db" in applied["restored"]
    assert sqlite3.connect(cidr).execute("SELECT x FROM t").fetchall() == [(7,)]


def test_pre_restore_copy_of_legacy_restore_keeps_live_cidr_apart_from_panel_db(tmp_path: Path):
    cidr_dir = tmp_path / "cidr"
    cidr_dir.mkdir()
    cidr = cidr_dir / "adminpanel.db"
    _make_cidr_db(cidr, 7)
    mgr = _manager(tmp_path, cidr_db_path=cidr)
    created = mgr.create_backup()
    legacy = _legacy_archive_with_cidr(tmp_path / "backups" / created["file_name"], cidr, "adminpanelaz_legacy.tar.gz")

    applied = mgr.restore_backup(legacy.name)

    snapshot = Path(applied["pre_restore_snapshot"])
    assert {".env", "adminpanel.db", "cidr.db"} <= {p.name for p in snapshot.iterdir()}
    assert sqlite3.connect(snapshot / "cidr.db").execute("SELECT x FROM t").fetchall() == [(7,)]
    assert sqlite3.connect(snapshot / "adminpanel.db").execute("SELECT COUNT(*) FROM user_traffic_sample").fetchone() == (4,)


def test_backup_refused_with_clear_error_when_disk_cannot_fit_temp_copy(tmp_path: Path, monkeypatch):
    mgr = _manager(tmp_path)
    real_usage = shutil.disk_usage
    monkeypatch.setattr(
        "app.services.backup_manager.shutil.disk_usage",
        lambda path: real_usage(path)._replace(free=1024),
    )

    with pytest.raises(HTTPException) as exc:
        mgr.create_backup()

    assert exc.value.status_code == 507
    root = tmp_path / "backups"
    assert list(root.iterdir()) == []


def test_temp_files_removed_when_archiving_fails(tmp_path: Path, monkeypatch):
    mgr = _manager(tmp_path)

    def boom(self, name, *args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tarfile.TarFile, "addfile", boom)
    with pytest.raises(OSError):
        mgr.create_backup()

    assert list((tmp_path / "backups").iterdir()) == []


def test_temp_files_removed_when_trim_fails(tmp_path: Path, monkeypatch):
    mgr = _manager(tmp_path)
    monkeypatch.setattr(
        "app.services.backup_manager.BACKUP_TRAFFIC_SAMPLE_DAYS",
        "not-a-number",
    )
    with pytest.raises(TypeError):
        mgr.create_backup()

    assert list((tmp_path / "backups").iterdir()) == []
