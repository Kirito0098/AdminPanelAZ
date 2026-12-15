"""Security fixes for ops: backup KDF, temp files, env parsing, signed updates."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import logging
import os
import sqlite3
import subprocess
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from app.services.backup_manager import BackupManager
from app.services.backup_telegram_privacy import (
    decrypt_backup_bytes,
    decrypted_backup_archive,
    encrypt_backup_bytes,
    is_encrypted_backup_bytes,
)
from app.services.crypto import encrypt_bytes


def _load_backup_cli():
    cli_path = Path(__file__).resolve().parents[2] / "scripts" / "backup-cli.py"
    spec = importlib.util.spec_from_file_location("backup_cli_ops_security", cli_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_new_backup_archive_uses_salted_pbkdf2_and_unique_salt():
    first = encrypt_backup_bytes(b"payload", "pw")
    second = encrypt_backup_bytes(b"payload", "pw")

    assert first.startswith(b"APAZBK2\n")
    assert second.startswith(b"APAZBK2\n")
    assert first != second

    _, iterations_raw, salt_b64, token = first.split(b"\n", 3)
    iterations = int(iterations_raw)
    salt = base64.urlsafe_b64decode(salt_b64)
    assert len(salt) == 16
    assert iterations >= 210_000
    derived = base64.urlsafe_b64encode(hashlib.pbkdf2_hmac("sha256", b"pw", salt, iterations, dklen=32))
    assert Fernet(derived).decrypt(token) == b"payload"
    assert decrypt_backup_bytes(first, "pw") == b"payload"


def test_legacy_apazbk1_archive_still_decrypts_with_warning(caplog):
    legacy = b"APAZBK1\n" + encrypt_bytes(b"legacy-payload", "old-pw")

    assert is_encrypted_backup_bytes(legacy)
    with caplog.at_level(logging.WARNING):
        assert decrypt_backup_bytes(legacy, "old-pw") == b"legacy-payload"
    assert "APAZBK1" in caplog.text or "KDF" in caplog.text


def test_new_backup_archive_wrong_password_raises_russian_error():
    encrypted = encrypt_backup_bytes(b"payload", "pw")
    with pytest.raises(ValueError, match="Неверный пароль бэкапа"):
        decrypt_backup_bytes(encrypted, "wrong")


def test_decrypted_backup_archive_never_stores_plaintext_file(tmp_path):
    archive = tmp_path / "adminpanelaz.tar.gz.enc"
    archive.write_bytes(encrypt_backup_bytes(b"secret-plain", "pw"))

    with decrypted_backup_archive(archive, "pw") as plain_path:
        assert plain_path.is_file()
        assert plain_path.is_symlink()
        assert os.readlink(plain_path).startswith(f"/proc/{os.getpid()}/fd/")
        assert plain_path.read_bytes() == b"secret-plain"
        assert [entry.name for entry in plain_path.parent.iterdir()] == [plain_path.name]
    assert not plain_path.exists()
    assert not plain_path.parent.exists()


def test_sqlite_snapshot_does_not_create_temp_file(tmp_path, monkeypatch):
    db = tmp_path / "adminpanel.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t(x INTEGER)")
    conn.execute("INSERT INTO t VALUES (42)")
    conn.commit()
    conn.close()
    env = tmp_path / ".env"
    env.write_text("X=1\n", encoding="utf-8")
    mgr = BackupManager(
        app_root=tmp_path,
        backup_root=tmp_path / "backups",
        db_path=db,
        env_path=env,
    )

    import tempfile

    real_mkstemp = tempfile.mkstemp
    prefixes: list[str] = []

    def tracking_mkstemp(*args, **kwargs):
        prefixes.append(str(kwargs.get("prefix") or ""))
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr("app.services.backup_manager.tempfile.mkstemp", tracking_mkstemp)
    created = mgr.create_backup()
    assert not [prefix for prefix in prefixes if prefix.startswith("adminpanelaz-bak-")]
    restored_db = tmp_path / "restored.db"
    payload = mgr.load_restore_payload(created["file_name"])
    mgr.db_path = restored_db
    mgr.apply_restore_payload(payload)
    rows = sqlite3.connect(restored_db).execute("SELECT x FROM t").fetchall()
    assert rows == [(42,)]


def test_backup_cli_env_value_last_assignment_wins(tmp_path):
    module = _load_backup_cli()
    env = tmp_path / ".env"
    env.write_text("BACKUP_ROOT=/first\nBACKUP_ROOT=/second\n", encoding="utf-8")

    assert module._env_value(env, "BACKUP_ROOT", "/default") == "/second"


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _commit(repo: Path, name: str) -> str:
    (repo / name).write_text(name, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def git_repos(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    upstream = tmp_path / "upstream"
    _git(tmp_path, "clone", "-q", str(origin), str(upstream))
    _commit(upstream, "base")
    _git(upstream, "push", "-q", "origin", "HEAD:main")
    panel = tmp_path / "panel"
    _git(tmp_path, "clone", "-q", str(origin), str(panel))
    return upstream, panel


def test_git_pull_reports_full_commit_sha(git_repos):
    from app.services.node_update import git_pull

    upstream, panel = git_repos
    new_head = _commit(upstream, "next")
    _git(upstream, "push", "-q", "origin", "HEAD:main")

    result = git_pull(panel)

    assert result["success"] is True
    assert new_head in result["output"]


def test_git_pull_requires_signed_commit_when_enabled(git_repos, monkeypatch):
    from app.services.node_update import git_pull

    upstream, panel = git_repos
    before = _git(panel, "rev-parse", "HEAD")
    _commit(upstream, "unsigned")
    _git(upstream, "push", "-q", "origin", "HEAD:main")
    monkeypatch.setenv("ADMINPANELAZ_REQUIRE_SIGNED_COMMITS", "1")

    result = git_pull(panel)

    assert result["success"] is False
    assert "подпис" in (result["error"] or "")
    assert _git(panel, "rev-parse", "HEAD") == before


def test_git_pull_requires_signed_commit_from_git_config(git_repos):
    from app.services.node_update import git_pull

    upstream, panel = git_repos
    before = _git(panel, "rev-parse", "HEAD")
    _commit(upstream, "unsigned")
    _git(upstream, "push", "-q", "origin", "HEAD:main")
    _git(panel, "config", "adminpanelaz.requireSignedCommits", "true")

    result = git_pull(panel)

    assert result["success"] is False
    assert "подпис" in (result["error"] or "")
    assert _git(panel, "rev-parse", "HEAD") == before
