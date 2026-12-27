"""Загруженный .enc-архив остаётся зашифрованным на диске (core-02-F2)."""

from __future__ import annotations

import io
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from app.routers import backups as backups_mod
from app.services import backup_operations
from app.services.background_gate import resume_background_work
from app.services.backup_manager import BackupManager, backup_meta_path
from app.services.backup_telegram_privacy import (
    ENCRYPTED_MAGIC,
    decrypt_backup_bytes,
    encrypt_backup_bytes,
)

PASSWORD = "s3cret-pw"


@pytest.fixture(autouse=True)
def _release_background_pause():
    yield
    resume_background_work()


@pytest.fixture(autouse=True)
def _quiet_notifications(monkeypatch):
    monkeypatch.setattr(
        backups_mod.admin_notify_service,
        "send_settings_change",
        lambda *args, **kwargs: None,
    )


def _manager(root: Path) -> BackupManager:
    root.mkdir(parents=True, exist_ok=True)
    db = root / "adminpanel.db"
    sqlite3.connect(db).close()
    env = root / ".env"
    env.write_text("SECRET_KEY=x\n", encoding="utf-8")
    return BackupManager(app_root=root, backup_root=root / "backups", db_path=db, env_path=env)


def _encrypted_archive(tmp_path: Path) -> bytes:
    source = _manager(tmp_path / "src")
    created = source.create_backup()
    plain = (source.backup_root / created["file_name"]).read_bytes()
    return encrypt_backup_bytes(plain, PASSWORD)


def _upload(
    manager: BackupManager,
    monkeypatch,
    data: bytes,
    name: str = "adminpanelaz_from_pc.tar.gz.enc",
    *,
    password: str | None = PASSWORD,
    restore: bool = False,
):
    monkeypatch.setattr(backups_mod, "_get_backup_manager", lambda: manager)
    return backups_mod.upload_backup(
        SimpleNamespace(headers={}),
        file=UploadFile(io.BytesIO(data), filename=name),
        restore=restore,
        password=password,
        db=MagicMock(),
        admin=MagicMock(username="admin"),
    )


def test_encrypted_upload_is_stored_encrypted(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")

    entry = _upload(manager, monkeypatch, encrypted)

    stored = manager.backup_root / entry.file_name
    assert stored.name.endswith(".tar.gz.enc")
    assert stored.read_bytes() == encrypted
    assert stored.read_bytes().startswith(ENCRYPTED_MAGIC)
    assert decrypt_backup_bytes(stored.read_bytes(), PASSWORD)[:2] == b"\x1f\x8b"
    assert os.stat(stored).st_mode & 0o077 == 0
    assert backup_meta_path(stored).is_file()


def test_list_backups_shows_uploaded_encrypted_archive(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")
    entry = _upload(manager, monkeypatch, encrypted)

    listed = manager.list_backups()

    assert [item["file_name"] for item in listed] == [entry.file_name]
    assert listed[0]["components"] == ["db", "env"]


def test_encrypted_upload_without_password_is_rejected(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")

    with pytest.raises(HTTPException) as exc:
        _upload(manager, monkeypatch, encrypted, password=None)

    assert exc.value.status_code == 400
    assert manager.list_backups() == []


def test_encrypted_upload_with_wrong_password_is_rejected(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")

    with pytest.raises(HTTPException) as exc:
        _upload(manager, monkeypatch, encrypted, password="nope")

    assert exc.value.status_code == 400
    assert manager.list_backups() == []


def _restore(manager: BackupManager, monkeypatch, file_name: str, *, password: str | None):
    applied: list[dict] = []
    monkeypatch.setattr(backup_operations, "apply_backup_overlays", lambda payload, mode, db=None: None)
    monkeypatch.setattr(
        backup_operations,
        "_apply_local_restore_and_restart",
        lambda mgr, payload: applied.append(payload) or {
            "restored": payload["restored"],
            "file_name": payload["file_name"],
        },
    )
    result = backups_mod._restore_panel_and_restart(manager, file_name, MagicMock(), password=password)
    return result, applied


def test_restore_of_stored_encrypted_archive_keeps_file_encrypted(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")
    entry = _upload(manager, monkeypatch, encrypted)

    result, applied = _restore(manager, monkeypatch, entry.file_name, password=PASSWORD)

    assert applied and "db" in applied[0]["restored"] and "env" in applied[0]["restored"]
    assert result["file_name"] == entry.file_name
    stored = manager.backup_root / entry.file_name
    assert stored.read_bytes() == encrypted


def test_restore_of_encrypted_archive_needs_password(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")
    entry = _upload(manager, monkeypatch, encrypted)

    with pytest.raises(HTTPException) as exc:
        _restore(manager, monkeypatch, entry.file_name, password=None)

    assert exc.value.status_code == 400


def test_restore_of_encrypted_archive_rejects_wrong_password(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")
    entry = _upload(manager, monkeypatch, encrypted)

    with pytest.raises(HTTPException) as exc:
        _restore(manager, monkeypatch, entry.file_name, password="nope")

    assert exc.value.status_code == 400


def test_download_media_type_follows_archive_suffix(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")
    encrypted_entry = _upload(manager, monkeypatch, encrypted)
    plain_entry = manager.create_backup()
    monkeypatch.setattr(backups_mod, "_get_backup_manager", lambda: manager)

    encrypted_response = backups_mod.download_backup(encrypted_entry.file_name, _=MagicMock())
    plain_response = backups_mod.download_backup(plain_entry["file_name"], _=MagicMock())

    assert encrypted_response.media_type == "application/octet-stream"
    assert plain_response.media_type == "application/gzip"


def test_delete_removes_encrypted_archive_with_metadata(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")
    entry = _upload(manager, monkeypatch, encrypted)
    stored = manager.backup_root / entry.file_name

    manager.delete_backup(entry.file_name)

    assert not stored.exists()
    assert not backup_meta_path(stored).exists()
    assert manager.list_backups() == []


def test_retention_counts_encrypted_archives(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")
    root = manager.backup_root
    oldest = manager.create_backup(retention=5)["file_name"]
    os.utime(root / oldest, (1000, 1000))
    encrypted_entry = _upload(manager, monkeypatch, encrypted, name="adminpanelaz_enc.tar.gz.enc")
    os.utime(root / encrypted_entry.file_name, (2000, 2000))

    newest = manager.create_backup(retention=2)["file_name"]

    left = {path.name for path in root.iterdir() if path.is_file()}
    assert encrypted_entry.file_name in left
    assert newest in left
    assert oldest not in left


def test_upload_and_restore_uses_the_given_password(tmp_path, monkeypatch):
    encrypted = _encrypted_archive(tmp_path)
    manager = _manager(tmp_path / "panel")
    restore = MagicMock(return_value={"message": "ok"})
    monkeypatch.setattr(backups_mod, "_restore_panel_and_restart", restore)
    monkeypatch.setattr(backups_mod, "_record_backup_restore_side_effects", MagicMock())
    monkeypatch.setattr(backups_mod, "_restore_response", lambda _r: SimpleNamespace(message="ok", detail=None))

    _upload(manager, monkeypatch, encrypted, restore=True)

    assert restore.call_args.kwargs["password"] == PASSWORD
