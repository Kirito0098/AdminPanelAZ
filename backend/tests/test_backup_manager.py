from pathlib import Path

import sqlite3
import tarfile

from app.services.backup_manager import BackupManager, backup_meta_path


def _manager(tmp_path: Path, **kwargs) -> BackupManager:
    db = tmp_path / "adminpanel.db"
    sqlite3.connect(db).close()
    env = tmp_path / ".env"
    env.write_text("X=1\n", encoding="utf-8")
    return BackupManager(
        app_root=tmp_path,
        backup_root=tmp_path / "backups",
        db_path=db,
        env_path=env,
        **kwargs,
    )


def test_create_backup_writes_json_sidecar_not_tar_json(tmp_path: Path):
    result = _manager(tmp_path).create_backup()
    archive = tmp_path / "backups" / result["file_name"]
    canonical = backup_meta_path(archive)
    assert canonical.is_file()
    assert canonical.name.endswith(".json")
    assert not canonical.name.endswith(".tar.json")
    assert not archive.with_suffix(".json").exists()


def test_create_backup_honors_retention(tmp_path: Path):
    mgr = _manager(tmp_path)
    created = [mgr.create_backup(retention=3)["file_name"] for _ in range(5)]
    leftover = sorted(p.name for p in (tmp_path / "backups").glob("*.tar.gz"))
    assert len(leftover) == 3
    assert set(leftover) == set(created[-3:])
    leftover_meta = list((tmp_path / "backups").glob("*.json"))
    assert len(leftover_meta) == 3
    assert not list((tmp_path / "backups").glob("*.tar.json"))


def test_update_backup_is_pinned_before_rotation(tmp_path, monkeypatch):
    from app.services import backup_operations

    mgr = _manager(tmp_path)
    monkeypatch.setattr(backup_operations, "_get_backup_manager", lambda: mgr)
    monkeypatch.setattr(backup_operations, "_get_setting", lambda *_args: "1")
    previous = mgr.create_backup()["file_name"]
    update = backup_operations.create_update_backup()
    assert {row["file_name"]: row["pinned"] for row in mgr.list_backups()} == {previous: False, update: True}
    latest = mgr.create_backup(retention=1)["file_name"]
    assert {row["file_name"] for row in mgr.list_backups()} == {update, latest}


def test_create_backup_captures_wal_committed_rows(tmp_path: Path):
    db = tmp_path / "adminpanel.db"
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("CREATE TABLE t(x INTEGER)")
    conn.execute("INSERT INTO t VALUES (42)")
    conn.commit()
    env = tmp_path / ".env"
    env.write_text("X=1\n", encoding="utf-8")
    mgr = BackupManager(
        app_root=tmp_path,
        backup_root=tmp_path / "backups",
        db_path=db,
        env_path=env,
    )
    result = mgr.create_backup()
    restored = tmp_path / "restored.db"
    mgr.db_path = restored
    mgr.restore_backup(result["file_name"])
    conn.close()
    rows = sqlite3.connect(restored).execute("SELECT x FROM t").fetchall()
    assert rows == [(42,)]


def test_restore_backup_returns_config_contents(tmp_path: Path):
    mgr = _manager(tmp_path)
    created = mgr.create_backup(
        include_configs=True,
        config_contents={"include-hosts.txt": "example.com\n"},
    )
    restored = mgr.restore_backup(created["file_name"])
    assert "configs" in restored["restored"]
    assert restored["configs"]["include-hosts.txt"] == "example.com\n"


def test_create_backup_packs_awg2_overlay(tmp_path: Path):
    result = _manager(tmp_path).create_backup(awg2_archive=b"narrow-awg2-bytes")
    with tarfile.open(tmp_path / "backups" / result["file_name"], "r:gz") as tar:
        extracted = tar.extractfile(BackupManager.AWG2_ARCHIVE_MEMBER)
        assert extracted is not None
        assert extracted.read() == b"narrow-awg2-bytes"
    assert "awg2" in result["components"]


def test_load_restore_payload_keeps_awg2_bytes_without_writing_live_files(tmp_path: Path):
    mgr = _manager(tmp_path)
    created = mgr.create_backup(awg2_archive=b"overlay-payload")
    payload = mgr.load_restore_payload(created["file_name"])
    assert "awg2" in payload["restored"]
    assert payload["_files"]["awg2"] == b"overlay-payload"
    assert not (tmp_path / "az-awg2-backup.tar.gz").exists()
    applied = mgr.apply_restore_payload(payload)
    assert "awg2" in applied["restored"]
    assert not (tmp_path / "az-awg2-backup.tar.gz").exists()


def test_load_restore_payload_does_not_write_db_until_apply(tmp_path: Path):
    mgr = _manager(tmp_path)
    conn = sqlite3.connect(mgr.db_path)
    conn.execute("CREATE TABLE t(x INTEGER)")
    conn.execute("INSERT INTO t VALUES (9)")
    conn.commit()
    conn.close()
    created = mgr.create_backup()
    archive = tmp_path / "backups" / created["file_name"]
    with tarfile.open(archive, "r:gz") as tar:
        extracted = tar.extractfile("data/adminpanel.db")
        assert extracted is not None
        archived_db = extracted.read()
    mgr.db_path.write_bytes(b"CHANGED-LIVE-DB")
    payload = mgr.load_restore_payload(created["file_name"])
    assert mgr.db_path.read_bytes() == b"CHANGED-LIVE-DB"
    applied = mgr.apply_restore_payload(payload)
    assert "db" in applied["restored"]
    assert mgr.db_path.read_bytes() == archived_db
    rows = sqlite3.connect(mgr.db_path).execute("SELECT x FROM t").fetchall()
    assert rows == [(9,)]


def _db_with_row(path: Path, value: int) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS t(x INTEGER)")
    conn.execute("DELETE FROM t")
    conn.execute("INSERT INTO t VALUES (?)", (value,))
    conn.commit()
    conn.close()


def _archive_with_db(tmp_path: Path, db_bytes: bytes, name: str = "adminpanelaz_bad.tar.gz") -> str:
    backups = tmp_path / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    member = tmp_path / "member.db"
    member.write_bytes(db_bytes)
    with tarfile.open(backups / name, "w:gz") as tar:
        tar.add(member, arcname="data/adminpanel.db")
    member.unlink()
    return name


def test_restore_rejects_archive_db_that_is_not_sqlite(tmp_path: Path):
    import pytest
    from fastapi import HTTPException

    mgr = _manager(tmp_path)
    _db_with_row(mgr.db_path, 1)
    live_before = mgr.db_path.read_bytes()
    name = _archive_with_db(tmp_path, b"not a database at all")

    with pytest.raises(HTTPException) as exc:
        mgr.load_restore_payload(name)

    assert exc.value.status_code == 400
    assert mgr.db_path.read_bytes() == live_before


def test_restore_rejects_truncated_archive_db(tmp_path: Path):
    import pytest
    from fastapi import HTTPException

    mgr = _manager(tmp_path)
    source = tmp_path / "source.db"
    conn = sqlite3.connect(source)
    conn.execute("CREATE TABLE big(x TEXT)")
    conn.executemany("INSERT INTO big VALUES (?)", [("y" * 500,) for _ in range(400)])
    conn.commit()
    conn.close()
    data = source.read_bytes()
    name = _archive_with_db(tmp_path, data[: len(data) // 2])

    with pytest.raises(HTTPException) as exc:
        mgr.load_restore_payload(name)
    assert exc.value.status_code == 400


def test_compare_restore_counts_does_not_apply_or_leave_staged_files(tmp_path: Path):
    mgr = _manager(tmp_path)
    with sqlite3.connect(mgr.db_path) as db:
        db.executescript("CREATE TABLE users(id); INSERT INTO users VALUES (1); CREATE TABLE nodes(id);")
    archive = mgr.create_backup()["file_name"]
    with sqlite3.connect(mgr.db_path) as db:
        db.executescript("INSERT INTO users VALUES (2); CREATE TABLE vpn_configs(id);")
    assert mgr.compare_restore_counts(archive, None) == {
        "current": {"users": 2, "nodes": 0, "vpn_configs": 0},
        "archive": {"users": 1, "nodes": 0},
    }
    assert db.execute("SELECT COUNT(*) FROM users").fetchone() == (2,)
    assert mgr.list_pre_restore_snapshots() == []
    assert not list(tmp_path.glob(f"{mgr.STAGING_PREFIX}*"))


def test_restore_keeps_pre_restore_copy_of_live_files(tmp_path: Path):
    mgr = _manager(tmp_path)
    _db_with_row(mgr.db_path, 1)
    created = mgr.create_backup()
    _db_with_row(mgr.db_path, 2)
    mgr.env_path.write_text("X=live\n", encoding="utf-8")

    applied = mgr.restore_backup(created["file_name"])

    snapshot = Path(applied["pre_restore_snapshot"])
    assert applied["snapshot_id"] == snapshot.name == mgr.list_pre_restore_snapshots()[0]["snapshot_id"]
    assert snapshot.is_dir()
    assert sqlite3.connect(snapshot / "adminpanel.db").execute("SELECT x FROM t").fetchall() == [(2,)]
    assert (snapshot / ".env").read_text(encoding="utf-8") == "X=live\n"
    assert sqlite3.connect(mgr.db_path).execute("SELECT x FROM t").fetchall() == [(1,)]
    assert (snapshot.stat().st_mode & 0o777) == 0o700
    assert ((snapshot / ".env").stat().st_mode & 0o777) == 0o600


def test_restore_keeps_only_recent_pre_restore_copies(tmp_path: Path):
    mgr = _manager(tmp_path)
    created = mgr.create_backup()
    for _ in range(BackupManager.PRE_RESTORE_KEEP + 2):
        mgr.restore_backup(created["file_name"])
    snapshots = [p for p in (tmp_path / "backups" / BackupManager.PRE_RESTORE_DIR).iterdir() if p.is_dir()]
    assert len(snapshots) == BackupManager.PRE_RESTORE_KEEP


def test_restored_files_are_owner_only_and_old_wal_is_dropped(tmp_path: Path):
    mgr = _manager(tmp_path)
    _db_with_row(mgr.db_path, 1)
    created = mgr.create_backup()
    Path(f"{mgr.db_path}-wal").write_bytes(b"stale wal of the replaced database")

    mgr.restore_backup(created["file_name"])

    assert not Path(f"{mgr.db_path}-wal").exists()
    assert (mgr.db_path.stat().st_mode & 0o777) == 0o600
    assert (mgr.env_path.stat().st_mode & 0o777) == 0o600
    assert sqlite3.connect(mgr.db_path).execute("SELECT x FROM t").fetchall() == [(1,)]


def test_restore_rolls_back_replaced_files_when_a_later_write_fails(tmp_path: Path, monkeypatch):
    import os

    import pytest

    mgr = _manager(tmp_path)
    _db_with_row(mgr.db_path, 1)
    created = mgr.create_backup()
    _db_with_row(mgr.db_path, 2)
    mgr.env_path.write_text("X=live\n", encoding="utf-8")
    real_replace = os.replace

    def failing_replace(src, dst):
        if Path(dst) == mgr.env_path:
            raise OSError("disk full")
        return real_replace(src, dst)

    monkeypatch.setattr("app.services.backup_manager.os.replace", failing_replace)

    with pytest.raises(OSError):
        mgr.restore_backup(created["file_name"])

    assert sqlite3.connect(mgr.db_path).execute("SELECT x FROM t").fetchall() == [(2,)]
    assert mgr.env_path.read_text(encoding="utf-8") == "X=live\n"
    assert not list(mgr.env_path.parent.glob(".*.tmp"))


def test_restore_rejects_archive_db_failing_integrity_check(tmp_path: Path):
    import pytest
    from fastapi import HTTPException

    mgr = _manager(tmp_path)
    source = tmp_path / "source.db"
    conn = sqlite3.connect(source)
    conn.execute("PRAGMA page_size=1024")
    conn.execute("CREATE TABLE big(x TEXT)")
    conn.execute("CREATE INDEX ix ON big(x)")
    conn.executemany("INSERT INTO big VALUES (?)", [(f"v{i:05d}" * 20,) for i in range(300)])
    conn.commit()
    conn.close()
    data = bytearray(source.read_bytes())
    offset = (len(data) // 1024 - 1) * 1024 + 600
    data[offset : offset + 50] = b"Z" * 50
    name = _archive_with_db(tmp_path, bytes(data))

    with pytest.raises(HTTPException) as exc:
        mgr.load_restore_payload(name)
    assert exc.value.status_code == 400


def test_restore_rolls_back_nothing_when_first_write_fails(tmp_path: Path, monkeypatch):
    import os

    import pytest

    mgr = _manager(tmp_path)
    _db_with_row(mgr.db_path, 1)
    created = mgr.create_backup()
    _db_with_row(mgr.db_path, 2)
    live_env = mgr.env_path.read_bytes()
    real_replace = os.replace

    def failing_replace(src, dst):
        if Path(dst) == mgr.db_path:
            raise OSError("disk full")
        return real_replace(src, dst)

    monkeypatch.setattr("app.services.backup_manager.os.replace", failing_replace)

    with pytest.raises(OSError):
        mgr.restore_backup(created["file_name"])

    assert sqlite3.connect(mgr.db_path).execute("SELECT x FROM t").fetchall() == [(2,)]
    assert mgr.env_path.read_bytes() == live_env
    assert not list(mgr.db_path.parent.glob(".*.tmp"))


def test_pre_restore_copy_includes_uncheckpointed_wal_rows(tmp_path: Path):
    mgr = _manager(tmp_path)
    _db_with_row(mgr.db_path, 1)
    created = mgr.create_backup()
    live = sqlite3.connect(mgr.db_path)
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("PRAGMA wal_autocheckpoint=0")
    live.execute("INSERT INTO t VALUES (99)")
    live.commit()
    assert Path(f"{mgr.db_path}-wal").stat().st_size > 0
    try:
        applied = mgr.restore_backup(created["file_name"])
    finally:
        live.close()

    snapshot_db = Path(applied["pre_restore_snapshot"]) / "adminpanel.db"
    rows = sqlite3.connect(snapshot_db).execute("SELECT x FROM t ORDER BY x").fetchall()
    assert rows == [(1,), (99,)]


def test_archive_validation_leaves_no_temp_files(tmp_path: Path, monkeypatch):
    import tempfile

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    source = tmp_path / "wal.db"
    conn = sqlite3.connect(source)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t(x INTEGER)")
    conn.commit()
    conn.close()

    mgr = _manager(tmp_path)
    mgr.load_restore_payload(_archive_with_db(tmp_path, source.read_bytes(), name="adminpanelaz_wal.tar.gz"))

    assert list(scratch.iterdir()) == []


def test_restore_refused_before_side_effects_when_disk_is_too_full(tmp_path: Path, monkeypatch):
    import shutil as shutil_mod

    import pytest
    from fastapi import HTTPException

    mgr = _manager(tmp_path)
    _db_with_row(mgr.db_path, 1)
    created = mgr.create_backup()
    real_usage = shutil_mod.disk_usage
    monkeypatch.setattr(
        "app.services.backup_manager.shutil.disk_usage",
        lambda path: real_usage(path)._replace(free=1024),
    )

    with pytest.raises(HTTPException) as exc:
        mgr.load_restore_payload(created["file_name"])

    assert exc.value.status_code == 507
    assert not (tmp_path / "backups" / BackupManager.PRE_RESTORE_DIR).exists()


def test_failed_backup_leaves_no_partial_archive_and_keeps_good_ones(tmp_path: Path, monkeypatch):
    import pytest

    mgr = _manager(tmp_path)
    good = {mgr.create_backup(retention=2)["file_name"] for _ in range(2)}

    def disk_full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(mgr, "_add_trimmed_db_snapshot", disk_full)
    with pytest.raises(OSError):
        mgr.create_backup(retention=2)

    root = tmp_path / "backups"
    assert {p.name for p in root.glob("*.tar.gz")} == good
    assert sorted(p.name for p in root.iterdir()) == sorted(
        [*good, *(backup_meta_path(root / name).name for name in good)]
    )


def test_retention_counts_only_archives_with_metadata(tmp_path: Path):
    import os

    mgr = _manager(tmp_path)
    root = tmp_path / "backups"
    first = mgr.create_backup(retention=5)["file_name"]
    second = mgr.create_backup(retention=5)["file_name"]
    os.utime(root / first, (1000, 1000))
    os.utime(root / second, (3000, 3000))
    stale_partial = root / "adminpanelaz_00000000_000000_000000.tar.gz"
    stale_partial.write_bytes(b"")
    os.utime(stale_partial, (500, 500))
    newer_partial = root / "adminpanelaz_00000000_000000_000001.tar.gz"
    newer_partial.write_bytes(b"")
    os.utime(newer_partial, (4000, 4000))

    third = mgr.create_backup(retention=2)["file_name"]

    left = {p.name for p in root.glob("*.tar.gz")}
    assert {second, third} <= left
    assert first not in left
    assert stale_partial.name not in left


def test_restore_does_not_load_the_database_into_memory(tmp_path: Path):
    import tracemalloc

    mgr = _manager(tmp_path)
    mgr.db_path.unlink()
    conn = sqlite3.connect(mgr.db_path)
    conn.execute("CREATE TABLE t(x BLOB)")
    conn.executemany("INSERT INTO t VALUES (zeroblob(?))", [(1024 * 1024,)] * 30)
    conn.commit()
    conn.close()
    name = mgr.create_backup()["file_name"]

    tracemalloc.start()
    try:
        applied = mgr.restore_backup(name)
        mgr.apply_restore_payload(mgr.load_pre_restore_payload(Path(applied["pre_restore_snapshot"]).name))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert peak < 10 * 1024 * 1024
    assert not list(mgr.db_path.parent.glob(f"{BackupManager.STAGING_PREFIX}*"))


def test_abandoned_restore_payload_leaves_no_database_copy(tmp_path: Path):
    mgr = _manager(tmp_path)
    payload = mgr.load_restore_payload(mgr.create_backup()["file_name"])
    assert list(mgr.db_path.parent.glob(f"{BackupManager.STAGING_PREFIX}*"))

    del payload

    assert not list(mgr.db_path.parent.glob(f"{BackupManager.STAGING_PREFIX}*"))


def test_restored_db_does_not_treat_a_shorter_cidr_list_file_as_user_edits(tmp_path: Path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.cidr_models import CidrBase
    from app.database import Base
    from app.services.app_setting_store import _set_setting
    from app.services.cidr.pipeline import constants, manual_entries

    own = ["10.1.0.0/24", "10.3.0.0/24", "10.5.0.0/24"]
    monkeypatch.setattr(constants, "LIST_DIR", str(tmp_path))
    list_file = tmp_path / manual_entries.CUSTOM_PROVIDER_KEY
    list_file.write_text("\n".join(own), encoding="utf-8")
    mgr = _manager(tmp_path)
    engine = create_engine(f"sqlite:///{mgr.db_path}")
    Base.metadata.create_all(engine)
    CidrBase.metadata.create_all(engine)
    with Session(engine) as db:
        manual_entries.store_manual_cidrs(db, manual_entries.CUSTOM_PROVIDER_KEY, own)
        _set_setting(db, manual_entries.CUSTOM_LIST_SEEN_KEY, list_file.read_text(encoding="utf-8"), commit=True)
    engine.dispose()
    archive = mgr.create_backup()["file_name"]
    # A later build cut the file to the route limit.
    list_file.write_text(own[0], encoding="utf-8")

    mgr.restore_backup(archive)

    with Session(engine) as db:
        assert manual_entries.sync_custom_list(db, db) == own
    engine.dispose()


def test_restore_on_another_server_keeps_its_own_address_and_brings_certificates(tmp_path: Path):
    old, new = tmp_path / "old", tmp_path / "new"
    for root in (old, new):
        root.mkdir()
    source = _manager(old, mtls_dir=old / "mtls", ddns_config=old / "ddns.env")
    source.env_path.write_text("SECRET_KEY=archived\nBACKEND_PORT=8000\nDOMAIN=old.example.com\n", encoding="utf-8")
    for name in ("ca.crt", "ca.key", "panel.crt", "panel.key", "agent.key", "nodes/3/agent.key"):
        path = old / "mtls" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
    (old / "ddns.env").write_text("TOKEN=t\n", encoding="utf-8")
    node = {"id": 3, "name": "berlin", "host": "10.0.0.3", "port": 9100, "is_local": False}
    archive = Path(source.create_backup(node=node)["file_path"])

    target = _manager(new, mtls_dir=new / "mtls", ddns_config=new / "ddns.env")
    target.env_path.write_text("SECRET_KEY=fresh\nBACKEND_PORT=9443\n", encoding="utf-8")
    payload = target.load_restore_payload(str(archive), allow_absolute_path=True)
    result = target.apply_restore_payload(payload)

    assert payload["node"] == node
    assert target.env_path.read_text(encoding="utf-8").split() == ["SECRET_KEY=archived", "BACKEND_PORT=9443"]
    assert result["kept_env_keys"] == ["BACKEND_PORT", "DOMAIN"]
    restored = {p.relative_to(new / "mtls").as_posix() for p in (new / "mtls").rglob("*") if p.is_file()}
    # agent.key belongs to the agent of the old server itself
    assert restored == {"ca.crt", "ca.key", "panel.crt", "panel.key", "nodes/3/agent.key"}
    assert (new / "mtls" / "ca.key").stat().st_mode & 0o777 == 0o600
    assert (new / "ddns.env").read_text(encoding="utf-8") == "TOKEN=t\n"

    (new / "mtls" / "ca.crt").write_text("own", encoding="utf-8")
    (new / "ddns.env").write_text("TOKEN=own\n", encoding="utf-8")
    result = target.apply_restore_payload(target.load_restore_payload(str(archive), allow_absolute_path=True))
    assert (new / "mtls" / "ca.crt").read_text(encoding="utf-8") == "own"
    assert (new / "ddns.env").read_text(encoding="utf-8") == "TOKEN=own\n"
    assert result["warnings"]


def test_pinned_archive_stays_outside_rotation(tmp_path):
    import pytest
    from fastapi import HTTPException

    mgr = _manager(tmp_path)
    name = mgr.create_backup(pinned=True, comment="keep")["file_name"]
    mgr.create_backup(retention=1)
    mgr.create_backup(retention=1)
    assert len(mgr.list_backups()) == 2
    assert next(item for item in mgr.list_backups() if item["file_name"] == name)["comment"] == "keep"
    with pytest.raises(HTTPException) as error:
        mgr.delete_backup(name)
    assert error.value.status_code == 409
    mgr.label_archive(name, "", False)
    mgr.delete_backup(name)
    assert len(mgr.list_backups()) == 1
