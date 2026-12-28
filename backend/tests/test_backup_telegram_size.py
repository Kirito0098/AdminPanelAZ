"""Backup archives bigger than the Telegram upload limit are not read, not sent, and the failure is recorded."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AppSetting
from app.routers import backups as backups_router
from app.services import backup_operations
from app.services import backup_scheduler, backup_telegram_privacy as privacy
from app.services.admin_notify import admin_notify_service
from app.services.app_setting_store import _get_setting

TEST_LIMIT = 100


@pytest.fixture()
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    try:
        yield sessionmaker(bind=engine)
    finally:
        engine.dispose()


class FakeManager:
    def __init__(self, archive: Path):
        self._archive = archive

    def create_backup(self, **_kwargs):
        return {"file_name": self._archive.name}

    def get_backup_path(self, _name):
        return self._archive


class _Features:
    def is_enabled(self, _name):
        return True


@pytest.fixture()
def small_limit(monkeypatch):
    monkeypatch.setattr(privacy, "TELEGRAM_UPLOAD_LIMIT_BYTES", TEST_LIMIT, raising=False)


@pytest.fixture()
def no_reads(monkeypatch):
    def _fail(*_a, **_k):
        raise AssertionError("архив не должен читаться в память")

    monkeypatch.setattr(privacy, "encrypt_backup_bytes", _fail)
    monkeypatch.setattr(Path, "read_bytes", _fail)


def _run_scheduler(monkeypatch, tmp_path, session_factory, archive, send, *, last_error=""):
    db = session_factory()
    settings = {
        "backup_auto_enabled": "true",
        "backup_telegram_enabled": "true",
        "backup_awg2_enabled": "false",
        "backup_az_enabled": "false",
        "telegram_bot_token": "tok",
        backup_scheduler._LAST_ERROR_KEY: last_error,
    }
    for key, value in settings.items():
        db.add(AppSetting(key=key, value=value))
    db.commit()
    db.close()

    notices: list[dict] = []
    monkeypatch.setattr(backup_scheduler, "SessionLocal", session_factory)
    monkeypatch.setattr(backup_scheduler, "BackupManager", lambda **_kw: FakeManager(archive))
    monkeypatch.setattr(backup_scheduler, "collect_backup_config_contents", lambda _db, _node, _failures: None)
    monkeypatch.setattr(backup_scheduler, "get_setting_chat_ids", lambda _get: ["101"])
    monkeypatch.setattr(backup_scheduler, "_is_backups_enabled", lambda: True)
    monkeypatch.setattr("app.services.feature_guards.get_feature_service", lambda: _Features())
    monkeypatch.setattr(backup_scheduler, "send_tg_document", send)
    monkeypatch.setattr(admin_notify_service, "send_settings_change", lambda _db, **kw: notices.append(kw))

    backup_scheduler._run_auto_backup_once(
        app_root=tmp_path,
        backup_root=tmp_path / "backups",
        db_path=tmp_path / "panel.db",
        env_path=tmp_path / ".env",
        cidr_db_path=None,
    )
    check = session_factory()
    try:
        return _get_setting(check, backup_scheduler._LAST_ERROR_KEY, ""), notices
    finally:
        check.close()


@pytest.mark.parametrize(
    ("plain_size", "password"),
    [
        (TEST_LIMIT + 1, None),
        (TEST_LIMIT - 1, "backup-pass"),
    ],
)
def test_scheduler_oversize_archive_not_read_nor_sent_and_error_recorded(
    monkeypatch, tmp_path, session_factory, small_limit, no_reads, plain_size, password
):
    archive = tmp_path / "panel.tar.gz"
    with archive.open("wb") as fh:
        fh.truncate(plain_size)
    if password is not None:
        monkeypatch.setattr(privacy, "get_backup_password", lambda _db: password)
    sent: list[str] = []

    error, notices = _run_scheduler(
        monkeypatch, tmp_path, session_factory, archive, lambda *_a, **_k: sent.append("x") or True
    )

    assert sent == []
    assert error
    assert [n["settings_key"] for n in notices] == ["settings_backup_telegram_failed"]


@pytest.mark.parametrize(
    ("send_ok", "last_error", "expect_notice"),
    [
        (False, "", True),
        (True, "старая ошибка", False),
    ],
)
def test_scheduler_send_outcome_records_or_clears_error(
    monkeypatch, tmp_path, session_factory, send_ok, last_error, expect_notice
):
    archive = tmp_path / "panel.tar.gz"
    archive.write_bytes(b"panel")
    calls: list[dict] = []

    def send(_token, _chat_id, _path, **kwargs):
        calls.append(kwargs)
        return send_ok

    error, notices = _run_scheduler(
        monkeypatch, tmp_path, session_factory, archive, send, last_error=last_error
    )

    if expect_notice:
        assert error
        assert [n["settings_key"] for n in notices] == ["settings_backup_telegram_failed"]
    else:
        assert error == ""
        assert notices == []
    assert [c["run_async"] for c in calls] == [False]


def test_unreadable_backup_password_is_recorded_instead_of_an_unencrypted_send(monkeypatch, tmp_path, session_factory):
    archive = tmp_path / "panel.tar.gz"
    archive.write_bytes(b"panel")
    sent: list[str] = []

    def unreadable(_db):
        raise ValueError("InvalidToken")

    monkeypatch.setattr(privacy, "get_backup_password", unreadable)

    error, _ = _run_scheduler(
        monkeypatch, tmp_path, session_factory, archive, lambda *_a, **_k: sent.append("x") or True
    )

    assert error
    assert sent == []


def test_manual_send_oversize_returns_error_without_sending(
    monkeypatch, tmp_path, session_factory, small_limit, no_reads
):
    archive = tmp_path / "panel.tar.gz"
    with archive.open("wb") as fh:
        fh.truncate(TEST_LIMIT + 1)
    sent: list[str] = []
    monkeypatch.setattr(backup_operations, "_get_backup_manager", lambda: FakeManager(archive))
    monkeypatch.setattr(backup_operations, "_telegram_credentials", lambda _db: ("tok", ["101"]))
    monkeypatch.setattr(backup_operations, "send_tg_document", lambda *_a, **_k: sent.append("x") or True)

    with pytest.raises(HTTPException) as exc_info:
        backups_router._create_backup_with_optional_telegram(
            session_factory(),
            include_configs=False,
            include_antizapret_backup=False,
            include_awg2_backup=False,
            send_to_telegram=True,
            panel_caption_prefix="Бэкап AdminPanelAZ",
            az_caption_prefix="Бэкап AntiZapret",
        )

    assert sent == []
    assert exc_info.value.status_code == 400


def test_encrypted_size_estimate_is_an_upper_bound():
    for plain_size in (0, 1, 1000, 123_457):
        encrypted = privacy.encrypt_backup_bytes(b"x" * plain_size, "backup-pass")
        assert privacy.telegram_payload_size(plain_size, encrypted=True) >= len(encrypted)
        assert privacy.telegram_payload_size(plain_size, encrypted=False) == plain_size
