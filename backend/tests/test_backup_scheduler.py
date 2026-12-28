import asyncio
import contextlib
import inspect
import sqlite3
from datetime import datetime
from pathlib import Path

from unittest.mock import MagicMock

import pytest

from app.services import backup_scheduler, lifespan_workers
from app.services.backup_manager import BackupManager
from app.services.backup_scheduler import collect_backup_config_contents, run_backup_scheduler_loop
from app.services.cron_schedule import cron_matches_now


def test_scheduler_loop_accepts_cidr_db_path():
    params = inspect.signature(run_backup_scheduler_loop).parameters
    assert "cidr_db_path" in params


def test_lifespan_passes_cidr_db_path_into_scheduler(tmp_path, monkeypatch):
    calls: list[dict] = []

    async def fake_loop(**kwargs):
        calls.append(kwargs)

    def run_until_backup(coro):
        with contextlib.suppress(StopIteration):
            if coro.cr_frame.f_locals["name"] == "backup_scheduler":
                coro.send(None)
        coro.close()
        return MagicMock()

    monkeypatch.setattr(lifespan_workers, "run_backup_scheduler_loop", fake_loop)
    monkeypatch.setattr(lifespan_workers, "resolve_cidr_db_path", lambda: tmp_path / "cidr.db")

    lifespan_workers.spawn_background_tasks(
        app_root=tmp_path, db_path=tmp_path / "panel.db", env_path=tmp_path / ".env", create_task=run_until_backup
    )

    assert [call["cidr_db_path"] for call in calls] == [tmp_path / "cidr.db"]


def test_cli_build_manager_sets_cidr_db_path(tmp_path: Path, monkeypatch):
    install = tmp_path / "panel"
    backend = install / "backend"
    (backend / "data" / "cidr").mkdir(parents=True)
    (backend / ".env").write_text("BACKUP_ROOT=" + str(tmp_path / "backups") + "\n", encoding="utf-8")
    sqlite3.connect(backend / "data" / "adminpanel.db").close()
    sqlite3.connect(backend / "data" / "cidr" / "cidr.db").close()

    import importlib.util

    cli_path = Path(__file__).resolve().parents[2] / "scripts" / "backup-cli.py"
    spec = importlib.util.spec_from_file_location("backup_cli_under_test", cli_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    manager = module._build_manager(str(install))
    assert manager.cidr_db_path is not None
    assert manager.cidr_db_path == (backend / "data" / "cidr" / "cidr.db").resolve()


def test_collect_backup_config_contents_reads_adapter(monkeypatch):
    adapter = MagicMock()
    adapter.read_config_file.side_effect = lambda name: f"{name}-data"
    monkeypatch.setattr(backup_scheduler, "get_adapter_for_node", lambda _node: adapter)
    contents = collect_backup_config_contents(MagicMock(), MagicMock())
    assert contents is not None
    assert contents["include-hosts.txt"] == "include-hosts.txt-data"
    assert set(contents) == set(BackupManager.CONFIG_FILES)


def test_cli_include_configs_reads_antizapret_path_env(tmp_path: Path, monkeypatch):
    config_dir = tmp_path / "az" / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "include-hosts.txt").write_text("foo.example\n", encoding="utf-8")
    monkeypatch.setenv("ANTIZAPRET_PATH", str(tmp_path / "az"))

    import importlib.util

    cli_path = Path(__file__).resolve().parents[2] / "scripts" / "backup-cli.py"
    spec = importlib.util.spec_from_file_location("backup_cli_configs", cli_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    contents = module._load_config_contents(True)
    assert contents is not None
    assert contents["include-hosts.txt"] == "foo.example\n"
    assert module._load_config_contents(False) is None


def test_cli_include_configs_reads_antizapret_path_from_install_env(tmp_path: Path, monkeypatch):
    install_dir = tmp_path / "panel"
    config_dir = install_dir / "antizapret" / "config"
    config_dir.mkdir(parents=True)
    (install_dir / "backend").mkdir(parents=True)
    (install_dir / "backend" / ".env").write_text(
        f"ANTIZAPRET_PATH={install_dir / 'antizapret'}\n",
        encoding="utf-8",
    )
    (config_dir / "include-hosts.txt").write_text("bar.example\n", encoding="utf-8")

    import importlib.util

    cli_path = Path(__file__).resolve().parents[2] / "scripts" / "backup-cli.py"
    spec = importlib.util.spec_from_file_location("backup_cli_configs_install_env", cli_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.delenv("ANTIZAPRET_PATH", raising=False)

    contents = module._load_config_contents(True, install_dir=str(install_dir))
    assert contents is not None
    assert contents["include-hosts.txt"] == "bar.example\n"


def test_collect_awg2_backup_archive_skips_when_layer_missing(monkeypatch):
    adapter = MagicMock()
    adapter.get_awg2_health.return_value = {"installed": False}
    monkeypatch.setattr(backup_scheduler, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(
        backup_scheduler,
        "get_feature_service",
        lambda: MagicMock(is_enabled=lambda key: key == "awg2"),
    )
    assert backup_scheduler.collect_awg2_backup_archive(MagicMock(), MagicMock()) is None
    adapter.export_awg2_backup.assert_not_called()


def test_collect_awg2_backup_archive_exports_when_installed(monkeypatch):
    adapter = MagicMock()
    adapter.get_awg2_health.return_value = {"installed": True}
    adapter.export_awg2_backup.return_value = b"awg2-bytes"
    monkeypatch.setattr(backup_scheduler, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(
        backup_scheduler,
        "get_feature_service",
        lambda: MagicMock(is_enabled=lambda key: key == "awg2"),
    )
    assert backup_scheduler.collect_awg2_backup_archive(MagicMock(), MagicMock()) == b"awg2-bytes"


def test_cli_include_awg2_exports_overlay(tmp_path: Path, monkeypatch):
    import importlib.util

    cli_path = Path(__file__).resolve().parents[2] / "scripts" / "backup-cli.py"
    spec = importlib.util.spec_from_file_location("backup_cli_awg2", cli_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class FakeService:
        def export_narrow_backup(self):
            return b"cli-awg2"

    monkeypatch.setattr("app.services.awg2.Awg2Service", FakeService)
    assert module._load_awg2_archive(True) == b"cli-awg2"
    assert module._load_awg2_archive(False) is None


def test_collect_awg2_backup_archive_reports_export_failure(monkeypatch):
    adapter = MagicMock()
    adapter.get_awg2_health.return_value = {"installed": True}
    adapter.export_awg2_backup.side_effect = RuntimeError("node down")
    monkeypatch.setattr(backup_scheduler, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(
        backup_scheduler,
        "get_feature_service",
        lambda: MagicMock(is_enabled=lambda key: key == "awg2"),
    )
    failures: list[str] = []

    assert backup_scheduler.collect_awg2_backup_archive(MagicMock(), MagicMock(), failures) is None
    assert len(failures) == 1
    assert "node down" in failures[0]


def test_auto_backup_notifies_when_awg2_layer_is_skipped(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.database import Base
    from app.models import AppSetting, Node
    from app.services.admin_notify import admin_notify_service

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)  # as in app.database
    db = factory()
    for key, value in {
        "backup_auto_enabled": "true",
        "backup_awg2_enabled": "true",
        "backup_az_enabled": "true",
    }.items():
        db.add(AppSetting(key=key, value=value))
    db.add(Node(name="n", host="127.0.0.1", port=9100, api_key_hash="", api_key_encrypted=""))
    db.commit()
    db.close()

    archive = tmp_path / "panel.tar.gz"
    archive.write_bytes(b"panel")
    manager = MagicMock()
    manager.create_backup.return_value = {"file_name": archive.name}
    notices: list[dict] = []

    def _collect(_db, _node, failures=None):
        failures.append("RuntimeError: node down")
        return b"partial-awg2"

    monkeypatch.setattr(backup_scheduler, "SessionLocal", factory)
    monkeypatch.setattr(backup_scheduler, "BackupManager", lambda **_kw: manager)
    monkeypatch.setattr(backup_scheduler, "collect_backup_config_contents", lambda _db, _node, _failures: None)
    monkeypatch.setattr(backup_scheduler, "collect_awg2_backup_archive", _collect)
    monkeypatch.setattr(backup_scheduler, "_is_backups_enabled", lambda: True)
    adapter = MagicMock()
    adapter.create_antizapret_backup.side_effect = RuntimeError("client.sh failed")
    monkeypatch.setattr(backup_scheduler, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(admin_notify_service, "send_settings_change", lambda _db, **kw: notices.append(kw))

    backup_scheduler._run_auto_backup_once(
        app_root=tmp_path,
        backup_root=tmp_path / "backups",
        db_path=tmp_path / "panel.db",
        env_path=tmp_path / ".env",
        cidr_db_path=None,
    )

    assert manager.create_backup.call_args.kwargs["awg2_archive"] == b"partial-awg2"
    assert [n["settings_key"] for n in notices] == ["settings_backup_incomplete"]
    assert "node down" in notices[0]["details"]
    assert "client.sh failed" in notices[0]["details"]
    db = factory()
    assert backup_scheduler._should_run("backup_auto_last_run", 7, db) is False
    db.close()
    engine.dispose()


def test_crashed_background_loop_is_restarted_and_reported_once(monkeypatch):
    runs: list[int] = []
    reported: list[str] = []

    async def loop():
        runs.append(1)
        if len(runs) < 3:
            raise RuntimeError("database is locked")

    monkeypatch.setattr(lifespan_workers, "WORKER_RESTART_SECONDS", 0)
    monkeypatch.setattr(lifespan_workers, "_notify_worker_failure", lambda name, _error: reported.append(name))

    asyncio.run(lifespan_workers._supervise("node_health", loop))

    assert len(runs) == 3
    assert reported == ["node_health"]


@pytest.mark.parametrize(
    ("cron", "matches"),
    [
        ("0 4 * * *", True),
        ("*/20 4 * * *", True),
        ("0 1-5 * * 6,7", True),
        ("0 4 * * 0", True),
        ("0 4 * * 1-5", False),
        ("*/7,5 4 * * *", True),
        ("5-10 4 * * *", False),
        ("0 4 * * SUN", False),
        ("*/0 4 * * *", False),
    ],
)
def test_cron_fields(cron, matches):
    # 4 January 2026 is a Sunday.
    assert cron_matches_now(cron, datetime(2026, 1, 4, 4, 0)) is matches
