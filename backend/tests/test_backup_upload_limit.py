"""Лимит загрузки бэкапа согласован с nginx и проверяется до чтения тела (core-02-F4)."""

from __future__ import annotations

import io
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from app.routers import backups as backups_mod

TOO_LARGE = "Размер архива превышает 200 МБ"
REPO_ROOT = Path(__file__).resolve().parents[2]


class _NoReadAllowed(io.BytesIO):
    def read(self, size: int = -1) -> bytes:
        raise AssertionError("тело загрузки прочитали, хотя размер известен заранее")


class _ChunkRecorder(io.BytesIO):
    def __init__(self, data: bytes):
        super().__init__(data)
        self.read_sizes: list[int] = []

    def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        return super().read(size)


@pytest.fixture(autouse=True)
def _quiet_notifications(monkeypatch):
    monkeypatch.setattr(
        backups_mod.admin_notify_service,
        "send_settings_change",
        lambda *args, **kwargs: None,
    )


def _manager(root: Path):
    from app.services.backup_manager import BackupManager

    root.mkdir(parents=True, exist_ok=True)
    db = root / "adminpanel.db"
    sqlite3.connect(db).close()
    env = root / ".env"
    env.write_text("SECRET_KEY=x\n", encoding="utf-8")
    return BackupManager(app_root=root, backup_root=root / "backups", db_path=db, env_path=env)


def _upload(monkeypatch, manager, file: UploadFile, headers: dict[str, str] | None = None):
    monkeypatch.setattr(backups_mod, "_get_backup_manager", lambda: manager)
    return backups_mod.upload_backup(
        SimpleNamespace(headers=headers or {}),
        file=file,
        restore=False,
        password=None,
        db=MagicMock(),
        admin=MagicMock(username="admin"),
    )


def test_declared_file_size_over_limit_is_rejected_without_reading(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    file = UploadFile(
        _NoReadAllowed(),
        filename="adminpanelaz_big.tar.gz",
        size=backups_mod.MAX_BACKUP_UPLOAD_BYTES + 1,
    )

    with pytest.raises(HTTPException) as exc:
        _upload(monkeypatch, manager, file)

    assert exc.value.status_code == 413
    assert exc.value.detail == TOO_LARGE
    assert manager.list_backups() == []


def test_content_length_over_limit_is_rejected_without_reading(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    file = UploadFile(_NoReadAllowed(), filename="adminpanelaz_big.tar.gz")
    headers = {"content-length": str(backups_mod.MAX_BACKUP_UPLOAD_BYTES + 5 * 1024 * 1024)}

    with pytest.raises(HTTPException) as exc:
        _upload(monkeypatch, manager, file, headers=headers)

    assert exc.value.status_code == 413
    assert exc.value.detail == TOO_LARGE


def test_upload_streams_archive_to_disk_in_bounded_chunks(tmp_path, monkeypatch):
    source = _manager(tmp_path / "src")
    created = source.create_backup()
    data = (source.backup_root / created["file_name"]).read_bytes()
    manager = _manager(tmp_path / "panel")
    stream = _ChunkRecorder(data)

    entry = _upload(monkeypatch, manager, UploadFile(stream, filename=created["file_name"]))

    assert stream.read_sizes
    assert all(size and size > 0 for size in stream.read_sizes), stream.read_sizes
    assert max(stream.read_sizes) <= 1024 * 1024
    assert (manager.backup_root / entry.file_name).read_bytes() == data


def test_panel_nginx_template_accepts_the_backup_upload_limit():
    template = REPO_ROOT / "deploy" / "nginx" / "adminpanelaz.conf.template"
    template_text = template.read_text(encoding="utf-8")
    common_text = (REPO_ROOT / "scripts" / "nginx-common.sh").read_text(encoding="utf-8")
    subpath_text = (REPO_ROOT / "deploy" / "nginx" / "adminpanelaz-subpath.conf.template").read_text(
        encoding="utf-8"
    )
    combined = template_text + common_text + subpath_text
    sizes = [int(value) for value in re.findall(r"client_max_body_size\s+(\d+)m;", combined)]

    assert sizes, "в шаблоне панели нет client_max_body_size"
    assert max(sizes) * 1024 * 1024 >= backups_mod.MAX_BACKUP_UPLOAD_BYTES
    assert re.search(r"client_max_body_size\s+16m;", template_text), "лимит по умолчанию должен быть небольшим"
    assert "location = __ACCESS_PATH__/api/backups/upload" in subpath_text
    assert '"backups/upload:210m"' in common_text


def test_upload_is_written_to_the_action_log(tmp_path, monkeypatch):
    source = _manager(tmp_path / "src")
    created = source.create_backup()
    data = (source.backup_root / created["file_name"]).read_bytes()
    manager = _manager(tmp_path / "panel")
    audited: list[tuple] = []
    monkeypatch.setattr(
        backups_mod,
        "audit_admin_action",
        lambda db, actor, action, details=None, **_kw: audited.append((actor.username, action, details)),
        raising=False,
    )

    entry = _upload(monkeypatch, manager, UploadFile(io.BytesIO(data), filename=created["file_name"]))

    assert audited == [("admin", "settings_backup_upload", f"file={entry.file_name}")]
