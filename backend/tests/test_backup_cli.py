import json
import os
import sqlite3
import types
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services.backup_telegram_privacy import encrypt_backup_bytes


def _load_cli():
    import importlib.util

    cli_path = Path(__file__).resolve().parents[2] / "scripts" / "backup-cli.py"
    spec = importlib.util.spec_from_file_location("backup_cli_restore", cli_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cli_restore_applies_sqlite_then_local_overlays(tmp_path, monkeypatch, capsys):
    module = _load_cli()
    order: list[str] = []
    az_root = tmp_path / "resolved-az"
    install_dir = tmp_path / "panel"
    (install_dir / "backend").mkdir(parents=True)
    (install_dir / "backend" / ".env").write_text(
        f"ANTIZAPRET_PATH={az_root}\n",
        encoding="utf-8",
    )
    payload = {
        "restored": ["db", "configs", "awg2"],
        "file_name": "panel.tar.gz",
        "configs": {"include-hosts.txt": "x\n"},
        "_files": {"awg2": b"ov"},
    }

    class Mgr:
        db_path = install_dir / "backend" / "data" / "adminpanel.db"
        env_path = install_dir / "backend" / ".env"

        def get_backup_path(self, name, *, allow_absolute_path=False):
            return Path(name)

        def load_restore_payload(self, name, *, allow_absolute_path=False):
            order.append("load")
            return payload

        def apply_restore_payload(self, data):
            order.append("sqlite")
            return {"file_name": data["file_name"], "restored": data["restored"]}

    monkeypatch.setattr(module, "_build_manager", lambda _install: Mgr())
    monkeypatch.setattr(module, "_service_control", lambda action, **kw: order.append(action))
    monkeypatch.setattr(
        module,
        "apply_backup_overlays",
        lambda data, mode, db=None, config_root=None: order.append(f"overlays:{mode}:{config_root}"),
    )
    args = types.SimpleNamespace(install_dir=str(install_dir), backup_name="panel.tar.gz")
    assert module.cmd_restore(args) == 0
    assert order == [
        "stop",
        "load",
        "sqlite",
        f"overlays:local:{az_root / 'config'}",
        "start",
    ]
    out = capsys.readouterr().out
    assert "panel.tar.gz" in out
    assert "HA" in out
    assert "Примен" in out


def test_cli_restore_prints_overlay_warnings(tmp_path, monkeypatch, capsys):
    module = _load_cli()
    install_dir = tmp_path / "panel"
    (install_dir / "backend").mkdir(parents=True)
    (install_dir / "backend" / ".env").write_text("ANTIZAPRET_PATH=/tmp/az\n", encoding="utf-8")

    class Mgr:
        db_path = install_dir / "backend" / "data" / "adminpanel.db"
        env_path = install_dir / "backend" / ".env"

        def get_backup_path(self, name, *, allow_absolute_path=False):
            return Path(name)

        def load_restore_payload(self, name, *, allow_absolute_path=False):
            return {"restored": ["db"], "file_name": name, "configs": {}, "_files": {}}

        def apply_restore_payload(self, data):
            return {"file_name": data["file_name"], "restored": data["restored"]}

    monkeypatch.setattr(module, "_build_manager", lambda _install: Mgr())
    monkeypatch.setattr(module, "_service_control", lambda action, **kw: None)
    monkeypatch.setattr(
        module,
        "apply_backup_overlays",
        lambda data, mode, db=None, config_root=None: ["Слой AWG 2.0 не восстановлен: boom"],
    )
    monkeypatch.setattr("app.services.client_portal.sync_portal_domain_after_restore", lambda **_kw: {})
    args = types.SimpleNamespace(install_dir=str(install_dir), backup_name="panel.tar.gz")

    assert module.cmd_restore(args) == 0
    assert "WARNING: Слой AWG 2.0 не восстановлен: boom" in capsys.readouterr().err


def test_cli_restore_sqlite_failure_still_starts(tmp_path, monkeypatch):
    module = _load_cli()
    order: list[str] = []

    class Mgr:
        def get_backup_path(self, name, *, allow_absolute_path=False):
            return Path(name)

        def load_restore_payload(self, name, *, allow_absolute_path=False):
            raise HTTPException(status_code=400, detail="нет архива")

        def apply_restore_payload(self, data):
            raise AssertionError("should not apply")

    monkeypatch.setattr(module, "_build_manager", lambda _install: Mgr())
    monkeypatch.setattr(module, "_service_control", lambda action, **kw: order.append(action))
    args = types.SimpleNamespace(install_dir=str(tmp_path), backup_name="missing.tar.gz")
    assert module.cmd_restore(args) == 1
    assert order == ["stop", "start"]


def test_cli_restore_allows_absolute_archive_path(tmp_path, monkeypatch):
    module = _load_cli()
    seen: list[tuple[str, bool]] = []

    class Mgr:
        db_path = tmp_path / "adminpanel.db"
        env_path = tmp_path / ".env"

        def get_backup_path(self, name, *, allow_absolute_path=False):
            return Path(name)

        def load_restore_payload(self, name, *, allow_absolute_path=False):
            seen.append((name, allow_absolute_path))
            return {"restored": ["db"], "file_name": name, "configs": {}, "_files": {}}

        def apply_restore_payload(self, data):
            return {"file_name": data["file_name"], "restored": data["restored"]}

    monkeypatch.setattr(module, "_build_manager", lambda _install: Mgr())
    monkeypatch.setattr(module, "_service_control", lambda action, **kw: None)
    monkeypatch.setattr(module, "apply_backup_overlays", lambda data, mode, db=None, config_root=None: None)
    monkeypatch.setattr(
        "app.services.client_portal.sync_portal_domain_after_restore",
        lambda **_kw: {},
    )
    archive = str(tmp_path / "elsewhere" / "adminpanelaz_1.tar.gz")
    args = types.SimpleNamespace(install_dir=str(tmp_path), backup_name=archive)

    assert module.cmd_restore(args) == 0
    assert seen == [(archive, True)]


def test_cli_restore_decrypts_encrypted_archive_from_env_password(tmp_path, monkeypatch):
    module = _load_cli()
    archive = tmp_path / "adminpanelaz_enc.tar.gz.enc"
    plain = b"\x1f\x8b" + b"payload"
    archive.write_bytes(encrypt_backup_bytes(plain, "pw"))
    seen: list[tuple[str, bytes]] = []

    class Mgr:
        db_path = tmp_path / "adminpanel.db"
        env_path = tmp_path / ".env"

        def get_backup_path(self, name, *, allow_absolute_path=False):
            return Path(name)

        def load_restore_payload(self, name, *, allow_absolute_path=False):
            path = Path(name)
            seen.append((str(path), path.read_bytes()))
            return {"restored": ["db"], "file_name": path.name, "configs": {}, "_files": {}}

        def apply_restore_payload(self, data):
            return {"file_name": data["file_name"], "restored": data["restored"]}

    monkeypatch.setattr(module, "_build_manager", lambda _install: Mgr())
    monkeypatch.setattr(module, "_service_control", lambda action, **kw: None)
    monkeypatch.setattr(module, "apply_backup_overlays", lambda data, mode, db=None, config_root=None: None)
    monkeypatch.setattr("app.services.client_portal.sync_portal_domain_after_restore", lambda **_kw: {})
    monkeypatch.setenv("BACKUP_PASSWORD", "pw")
    args = types.SimpleNamespace(install_dir=str(tmp_path), backup_name=str(archive))

    assert module.cmd_restore(args) == 0

    assert len(seen) == 1
    decrypted_path, decrypted = seen[0]
    assert decrypted_path.endswith(".tar.gz")
    assert decrypted == plain
    assert not Path(decrypted_path).exists()


def _panel_with_backups(tmp_path: Path) -> tuple[Path, Path]:
    backups = tmp_path / "backups"
    backups.mkdir()
    install = tmp_path / "panel"
    (install / "backend").mkdir(parents=True)
    (install / "backend" / ".env").write_text(f"BACKUP_ROOT={backups}\n", encoding="utf-8")
    return install, backups


def _write_archive(root: Path, name: str, mtime: int, meta: dict | None) -> None:
    archive = root / name
    archive.write_bytes(b"x" * 1024)
    if meta is not None:
        (root / name.replace(".tar.gz", ".json")).write_text(json.dumps(meta), encoding="utf-8")
    os.utime(archive, (mtime, mtime))


def test_cli_list_prints_archives_newest_first(tmp_path, capsys):
    module = _load_cli()
    install, backups = _panel_with_backups(tmp_path)
    _write_archive(
        backups,
        "adminpanelaz_old.tar.gz",
        1_700_000_000,
        {"created_at": "2023-11-14T22:13:20Z", "components": ["db", "env"]},
    )
    _write_archive(
        backups,
        "adminpanelaz_new.tar.gz",
        1_800_000_000,
        {"created_at": "2027-01-15T08:00:00Z", "components": ["db", "env", "configs"]},
    )

    assert module.main(["--install-dir", str(install), "list"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "adminpanelaz_new.tar.gz\t2027-01-15T08:00:00Z\t1024\tdb,env,configs",
        "adminpanelaz_old.tar.gz\t2023-11-14T22:13:20Z\t1024\tdb,env",
    ]


def test_cli_list_reports_error(tmp_path, monkeypatch, capsys):
    module = _load_cli()

    class Mgr:
        def list_backups(self):
            raise PermissionError("нет доступа")

    monkeypatch.setattr(module, "_build_manager", lambda _install: Mgr())
    assert module.main(["--install-dir", str(tmp_path), "list"]) == 1
    assert "ERROR: нет доступа" in capsys.readouterr().err


def _create_with(module, monkeypatch, tmp_path, *extra: str) -> dict:
    seen: dict = {}

    class Mgr:
        def list_backups(self):
            return [{}] * 5

        def create_backup(self, **kwargs):
            seen.update(kwargs)
            return {"file_path": "/backups/adminpanelaz_new.tar.gz"}

    monkeypatch.setattr(module, "_build_manager", lambda _install: Mgr())
    monkeypatch.setattr(module, "_service_control", lambda action, **kw: None)
    assert module.main(["--install-dir", str(tmp_path), "create", *extra]) == 0
    return seen


def test_cli_update_backup_survives_later_manual_rotation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_cli()
    install, _ = _panel_with_backups(tmp_path)
    backend = install / "backend"
    (backend / "data").mkdir()
    with sqlite3.connect(backend / "data" / "adminpanel.db") as db:
        db.execute("CREATE TABLE app_settings (key TEXT, value TEXT)")
        db.execute("INSERT INTO app_settings VALUES ('backup_retention', '1')")
    monkeypatch.setenv("DDNS_CONFIG", str(tmp_path / "absent-ddns"))
    with (backend / ".env").open("a", encoding="utf-8") as env:
        env.write(f"NODE_AGENT_MTLS_DIR={tmp_path / 'absent-mtls'}\n")
    args = ["--install-dir", str(install), "create", "--keep-running"]
    monkeypatch.setenv("APAZ_PRE_UPDATE_BACKUP", "1")
    assert module.main([*args, "--no-prune"]) == 0
    manager = module._build_manager(str(install))
    update = manager.list_backups()[0]["file_name"]
    monkeypatch.delenv("APAZ_PRE_UPDATE_BACKUP")
    assert module.main(args) == 0
    assert module.main(args) == 0
    archives = manager.list_backups()
    assert len(archives) == 2
    assert [row["file_name"] for row in archives if row["pinned"]] == [update]


def test_cli_create_no_prune_keeps_every_archive(tmp_path, monkeypatch, capsys):
    module = _load_cli()
    seen = _create_with(module, monkeypatch, tmp_path, "--no-prune")
    assert seen["retention"] == 6
    assert capsys.readouterr().out.strip() == "/backups/adminpanelaz_new.tar.gz"


@pytest.mark.parametrize(("stored", "expected"), [("30", 30), (None, 5), ("broken", 9), ("no-table", 9)])
def test_cli_create_keeps_as_many_archives_as_the_panel(tmp_path, monkeypatch, stored, expected):
    module = _load_cli()
    db_path = tmp_path / "adminpanel.db"
    conn = sqlite3.connect(db_path)
    if stored != "no-table":
        conn.execute("CREATE TABLE app_settings (key TEXT, value TEXT)")
        if stored is not None:
            conn.execute("INSERT INTO app_settings VALUES ('backup_retention', ?)", (stored,))
    conn.commit()
    conn.close()
    created: list[dict] = []
    manager = types.SimpleNamespace(
        db_path=db_path,
        list_backups=lambda: [{}] * 8,
        create_backup=lambda **kwargs: created.append(kwargs) or {"file_name": "a.tar.gz"},
    )
    monkeypatch.setattr(module, "_build_manager", lambda _install: manager)

    args = types.SimpleNamespace(
        install_dir=str(tmp_path), keep_running=True, no_prune=False, include_configs=False, include_awg2=False
    )
    assert module.cmd_create(args) == 0
    assert created[0]["retention"] == expected


def test_cli_decrypt_writes_private_file_and_never_overwrites(tmp_path, monkeypatch, capsys):
    module = _load_cli()
    source = tmp_path / "backup-1.2.3.4.tar.gz.enc"
    source.write_bytes(encrypt_backup_bytes(b"vpn archive", "secret"))
    target = tmp_path / "backup-1.2.3.4.tar.gz"

    monkeypatch.setenv("BACKUP_PASSWORD", "wrong")
    assert module.main(["decrypt", str(source)]) == 1
    assert not target.exists()

    monkeypatch.setenv("BACKUP_PASSWORD", "secret")
    assert module.main(["decrypt", str(source)]) == 0
    assert target.read_bytes() == b"vpn archive"
    assert target.stat().st_mode & 0o777 == 0o600

    target.write_bytes(b"mine")
    assert module.main(["decrypt", str(source)]) == 1
    assert target.read_bytes() == b"mine"
