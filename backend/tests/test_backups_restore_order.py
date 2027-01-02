import sqlite3
from datetime import datetime
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.routers import backups as backups_mod
from app.schemas import BackupRestoreRequest
from app.services import backup_operations
from app.services.background_gate import resume_background_work
from app.services.process_identity import current_process_owner


@pytest.fixture(autouse=True)
def _release_background_pause(monkeypatch):
    monkeypatch.setattr(backup_operations, "resolve_restore_node", lambda *_a: MagicMock(id=1))
    yield
    resume_background_work()


def test_restore_panel_disposes_engines_before_applying_files(monkeypatch, tmp_path):
    order: list[str] = []
    db = tmp_path / "adminpanel.db"
    env = tmp_path / ".env"
    sqlite3.connect(db).close()
    env.write_text("", encoding="utf-8")
    archive = tmp_path / "panel.tar.gz"
    archive.write_bytes(b"plain-backup")

    class FakeManager:
        db_path = db
        env_path = env
        backup_root = tmp_path / "backups"

        def get_backup_path(self, file_name: str):
            return archive

        def load_restore_payload(self, file_name: str) -> dict:
            order.append("load")
            return {
                "restored": ["db"],
                "file_name": file_name,
                "configs": {"include-hosts.txt": "x"},
                "_files": {"awg2": b"ov"},
            }

        def apply_restore_payload(self, payload: dict) -> dict:
            order.append("apply")
            return payload

    monkeypatch.setattr(
        backup_operations,
        "apply_backup_overlays",
        lambda payload, mode, **_kw: order.append(
            f"overlays:{mode}:{len(payload.get('configs') or {})}:{int(bool((payload.get('_files') or {}).get('awg2')))}"
        ),
    )
    monkeypatch.setattr(backup_operations, "_dispose_db_engines", lambda: order.append("dispose"))
    monkeypatch.setattr(
        backup_operations,
        "_schedule_panel_restart_after_restore",
        lambda: order.append("restart"),
    )

    result = backups_mod._restore_panel_and_restart(FakeManager(), "panel.tar.gz", MagicMock())
    assert result["file_name"] == "panel.tar.gz"
    assert result["portal_reprovision_needed"] is False
    assert order == ["load", "overlays:adapter:1:1", "dispose", "apply", "restart"]


def test_restore_backup_surfaces_overlay_warnings_after_db_restore(monkeypatch, tmp_path):
    order: list[str] = []
    manager = _gate_manager(tmp_path, order)
    manager.load_restore_payload = lambda file_name: order.append("load") or {
        "restored": ["db", "configs", "awg2"],
        "file_name": file_name,
        "configs": {"include-hosts.txt": "x"},
        "_files": {"awg2": b"ov"},
    }
    adapter = MagicMock()
    adapter.read_config_file.return_value = "old"
    adapter.get_awg2_health.return_value = {"installed": False}
    adapter.write_config_file.side_effect = RuntimeError("node offline")
    adapter.restore_awg2_backup.return_value = {"success": False, "errors": ["awg-quick failed"]}
    monkeypatch.setattr("app.services.backup_overlays.get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(backup_operations, "_dispose_db_engines", lambda: order.append("dispose"))
    monkeypatch.setattr(backup_operations, "_schedule_panel_restart_after_restore", lambda: order.append("restart"))
    monkeypatch.setattr(backup_operations, "pause_background_work", lambda db_path, timeout: order.append("pause"))
    monkeypatch.setattr(backup_operations, "resume_background_work", lambda: order.append("resume"))
    monkeypatch.setattr(backup_operations, "_get_backup_manager", lambda: manager)
    monkeypatch.setattr(backup_operations, "_record_backup_restore_side_effects", lambda **kwargs: order.append("audit"))

    response = backups_mod.restore_backup(
        BackupRestoreRequest(file_name="panel.tar.gz"),
        MagicMock(),
        MagicMock(),
        MagicMock(id=1, username="admin"),
    )

    assert order == ["load", "pause", "dispose", "apply", "restart", "audit"]
    assert response.message == backups_mod.RESTORE_RESTART_MESSAGE
    assert response.detail["restart_scheduled"] is True
    assert response.detail["file_name"] == "panel.tar.gz"
    warnings = response.detail["warnings"]
    assert any("AntiZapret" in warning and "node offline" in warning for warning in warnings)
    assert any("AWG 2.0" in warning and "awg-quick failed" in warning for warning in warnings)


def test_restore_response_has_no_warnings_for_full_success():
    snapshot_id = "20260926_101010_000001"
    response = backups_mod._restore_response({"restored": ["db"], "file_name": "panel.tar.gz", "snapshot_id": snapshot_id})

    assert response.message == backups_mod.RESTORE_RESTART_MESSAGE
    assert response.detail["warnings"] == []
    assert response.detail["snapshot_id"] == snapshot_id


def test_skip_node_layers_refuses_vpn_only_before_restart(tmp_path, monkeypatch):
    order = []
    manager = _gate_manager(tmp_path, order)
    _patch_restore_side_effects(monkeypatch, order)
    manager.load_restore_payload = lambda _name: {
        "restored": ["configs", "awg2"], "configs": {"include-hosts.txt": "x"}, "_files": {"awg2": b"x"},
    }
    with pytest.raises(HTTPException) as exc:
        backups_mod._restore_panel_and_restart(manager, "panel.tar.gz", MagicMock(), skip_node_layers=True)
    assert exc.value.status_code == 400
    assert not order


def test_record_backup_restore_side_effects_uses_fresh_session(monkeypatch):
    """After dispose+replace, request-scoped db is stale — open SessionLocal."""
    fake_db = MagicMock()
    closed: list[bool] = []

    class FakeSessionLocal:
        def __call__(self):
            return fake_db

    fake_db.close = lambda: closed.append(True)

    calls: list[str] = []

    monkeypatch.setattr("app.database.SessionLocal", FakeSessionLocal())
    monkeypatch.setattr(backup_operations.settings, "audit_log_enabled", True)
    monkeypatch.setattr(
        backup_operations,
        "log_action",
        lambda db, **kwargs: calls.append(f"log:{kwargs['details']}") or None,
    )
    monkeypatch.setattr(
        backup_operations.admin_notify_service,
        "send_settings_change",
        lambda db, **kwargs: calls.append(f"notify:{kwargs['subject_name']}"),
    )
    monkeypatch.setattr(
        backup_operations.ip_restriction_service,
        "get_client_ip",
        lambda request: "127.0.0.1",
    )
    monkeypatch.setattr(
        backup_operations,
        "get_client_timezone_from_request",
        lambda request: "UTC",
    )

    backups_mod._record_backup_restore_side_effects(
        admin=MagicMock(id=7, username="ops"),
        request=MagicMock(),
        file_name="panel.tar.gz",
        details="upload:panel.tar.gz",
    )

    assert calls == ["log:upload:panel.tar.gz", "notify:panel.tar.gz"]
    assert closed == [True]


def test_pre_restore_rollback_skips_overlays_and_restarts(monkeypatch, tmp_path):
    """A copy holds only DB, CIDR and .env: node overlays must not be re-applied."""
    order: list[str] = []
    db = tmp_path / "adminpanel.db"
    env = tmp_path / ".env"
    sqlite3.connect(db).close()
    env.write_text("", encoding="utf-8")

    class FakeManager:
        db_path = db
        env_path = env
        backup_root = tmp_path / "backups"

        def load_pre_restore_payload(self, snapshot_id: str) -> dict:
            order.append(f"load:{snapshot_id}")
            return {"restored": ["db", "env"], "file_name": snapshot_id, "configs": {}, "_files": {}}

        def apply_restore_payload(self, payload: dict) -> dict:
            order.append("apply")
            return payload

    monkeypatch.setattr(backup_operations, "_get_backup_manager", lambda: FakeManager())
    monkeypatch.setattr(backup_operations, "apply_backup_overlays", lambda *a, **k: order.append("overlays"))
    monkeypatch.setattr(backup_operations, "_dispose_db_engines", lambda: order.append("dispose"))
    monkeypatch.setattr(backup_operations, "_schedule_panel_restart_after_restore", lambda: order.append("restart"))
    monkeypatch.setattr(
        backup_operations,
        "_record_backup_restore_side_effects",
        lambda **kwargs: order.append(f"audit:{kwargs['details']}"),
    )

    response = backups_mod.rollback_to_pre_restore_snapshot(
        "20260926_101010_000000", MagicMock(), MagicMock(), MagicMock(id=1, username="admin")
    )

    assert order == [
        "load:20260926_101010_000000",
        "dispose",
        "apply",
        "restart",
        "audit:pre-restore:20260926_101010_000000",
    ]
    assert response.message == backups_mod.RESTORE_RESTART_MESSAGE
    assert response.detail["restart_scheduled"] is True


def test_pre_restore_list_and_delete_use_the_manager(monkeypatch):
    calls: list[str] = []

    class FakeManager:
        def list_pre_restore_snapshots(self):
            return [
                {
                    "snapshot_id": "20260926_101010_000000",
                    "created_at": "2026-09-26T10:10:10Z",
                    "size_bytes": 5,
                    "components": ["db"],
                }
            ]

        def delete_pre_restore_snapshot(self, snapshot_id: str) -> None:
            calls.append(snapshot_id)

    monkeypatch.setattr(backups_mod, "_get_backup_manager", lambda: FakeManager())

    [entry] = backups_mod.list_pre_restore_snapshots(MagicMock())
    assert entry.snapshot_id == "20260926_101010_000000"
    backups_mod.delete_pre_restore_snapshot("20260926_101010_000000", MagicMock())
    assert calls == ["20260926_101010_000000"]


def _gate_manager(tmp_path, order, *, apply_error=None):
    db = tmp_path / "adminpanel.db"
    env = tmp_path / ".env"
    archive = tmp_path / "panel.tar.gz"
    sqlite3.connect(db).close()
    env.write_text("", encoding="utf-8")
    archive.write_bytes(b"plain-backup")

    class FakeManager:
        db_path = db
        env_path = env
        backup_root = tmp_path / "backups"

        def get_backup_path(self, file_name: str):
            return archive

        def load_restore_payload(self, file_name: str) -> dict:
            order.append("load")
            return {
                "restored": ["db", "configs"],
                "file_name": file_name,
                "configs": {"include-hosts.txt": "x"},
                "_files": {},
            }

        def apply_restore_payload(self, payload: dict) -> dict:
            order.append("apply")
            if apply_error is not None:
                raise apply_error
            return payload

    return FakeManager()


def _patch_restore_side_effects(monkeypatch, order):
    monkeypatch.setattr(backup_operations, "apply_backup_overlays", lambda *a, **k: order.append("overlays"))
    monkeypatch.setattr(backup_operations, "_dispose_db_engines", lambda: order.append("dispose"))
    monkeypatch.setattr(backup_operations, "_schedule_panel_restart_after_restore", lambda: order.append("restart"))


def test_restore_pauses_background_work_before_touching_nodes_and_keeps_it_until_restart(monkeypatch, tmp_path):
    order: list[str] = []
    manager = _gate_manager(tmp_path, order)
    _patch_restore_side_effects(monkeypatch, order)
    monkeypatch.setattr(
        backup_operations, "pause_background_work", lambda db_path, timeout: order.append(f"pause:{db_path.name}")
    )
    monkeypatch.setattr(backup_operations, "resume_background_work", lambda: order.append("resume"))

    backups_mod._restore_panel_and_restart(manager, "panel.tar.gz", MagicMock())

    assert order == ["load", "pause:adminpanel.db", "overlays", "dispose", "apply", "restart"]


@pytest.mark.parametrize("rollback", [False, True])
def test_restore_refused_while_new_panel_address_awaits_confirmation(monkeypatch, tmp_path, rollback):
    from app.services import publication_watchdog as watch

    order: list[str] = []
    manager = _gate_manager(tmp_path, order)
    monkeypatch.setattr(backup_operations, "_get_backup_manager", lambda: manager)
    monkeypatch.setattr(watch, "STATE", tmp_path)
    watch.save({"operation_id": "waiting"}, "pending")
    with pytest.raises(HTTPException) as exc:
        if rollback:
            backup_operations.rollback_to_pre_restore_snapshot("20260926_101010_000000", MagicMock(), MagicMock())
        else:
            backup_operations.restore_backup(MagicMock(), BackupRestoreRequest(file_name="panel.tar.gz"), MagicMock())
    assert exc.value.status_code == 409
    assert order == []


def test_restore_is_refused_when_background_work_does_not_finish(monkeypatch, tmp_path):
    order: list[str] = []
    manager = _gate_manager(tmp_path, order)
    _patch_restore_side_effects(monkeypatch, order)

    def busy(db_path, timeout):
        order.append("pause")
        raise TimeoutError

    monkeypatch.setattr(backup_operations, "pause_background_work", busy)
    monkeypatch.setattr(backup_operations, "resume_background_work", lambda: order.append("resume"))

    with pytest.raises(HTTPException) as exc:
        backups_mod._restore_panel_and_restart(manager, "panel.tar.gz", MagicMock())

    assert exc.value.status_code == 409
    assert "не изменены" in exc.value.detail
    assert order == ["load", "pause"]


@pytest.mark.parametrize(
    ("owner", "status", "refused"),
    [(current_process_owner(), "running", True), ("1:0", "running", False), (current_process_owner(), "completed", False)],
)
def test_restore_waits_for_a_running_task_but_not_for_a_dead_one(monkeypatch, tmp_path, owner, status, refused):
    order: list[str] = []
    manager = _gate_manager(tmp_path, order)
    _patch_restore_side_effects(monkeypatch, order)
    monkeypatch.setattr(backup_operations, "pause_background_work", lambda db_path, timeout: None)
    with sqlite3.connect(manager.db_path) as conn:
        conn.execute("CREATE TABLE background_task (owner TEXT, status TEXT, created_at DATETIME)")
        conn.execute("INSERT INTO background_task VALUES (?, ?, ?)", (owner, status, str(datetime.utcnow())))
    conn.close()

    if refused:
        with pytest.raises(HTTPException) as exc:
            backups_mod._restore_panel_and_restart(manager, "panel.tar.gz", MagicMock())
        assert exc.value.status_code == 409
        assert order == ["load"]
    else:
        backups_mod._restore_panel_and_restart(manager, "panel.tar.gz", MagicMock())
        assert "restart" in order


def test_failed_restore_resumes_background_work(monkeypatch, tmp_path):
    order: list[str] = []
    manager = _gate_manager(tmp_path, order, apply_error=OSError("disk"))
    _patch_restore_side_effects(monkeypatch, order)
    monkeypatch.setattr(backup_operations, "pause_background_work", lambda db_path, timeout: order.append("pause"))
    monkeypatch.setattr(backup_operations, "resume_background_work", lambda: order.append("resume"))

    with pytest.raises(OSError):
        backups_mod._restore_panel_and_restart(manager, "panel.tar.gz", MagicMock())

    assert order == ["load", "pause", "overlays", "dispose", "apply", "resume"]


@pytest.mark.parametrize(
    "outcome, resumed",
    [({"success": True}, False), ({"success": False, "error": "unit failed"}, True), (OSError("boom"), True)],
)
def test_failed_restart_after_restore_resumes_background_work(monkeypatch, outcome, resumed):
    calls: list[str] = []

    def restart(_root):
        calls.append("restart")
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    class _ImmediateTimer:
        def __init__(self, _delay, fn):
            self.fn = fn
            self.daemon = False

        def start(self):
            self.fn()

    monkeypatch.setattr(backup_operations, "restart_controller", restart)
    monkeypatch.setattr(backup_operations, "_dispose_db_engines", lambda: None)
    monkeypatch.setattr(backup_operations, "resume_background_work", lambda: calls.append("resume"))
    monkeypatch.setattr(backup_operations.threading, "Timer", _ImmediateTimer)

    backups_mod._schedule_panel_restart_after_restore()

    # Успешный перезапуск завершает процесс, пауза уходит вместе с ним.
    assert calls == (["restart", "resume"] if resumed else ["restart"])


def test_pre_restore_rollback_pauses_background_work(monkeypatch, tmp_path):
    order: list[str] = []
    manager = _gate_manager(tmp_path, order)
    manager.load_pre_restore_payload = lambda snapshot_id: order.append("load") or {
        "restored": ["db"],
        "file_name": snapshot_id,
        "configs": {},
        "_files": {},
    }
    _patch_restore_side_effects(monkeypatch, order)
    monkeypatch.setattr(backup_operations, "pause_background_work", lambda db_path, timeout: order.append("pause"))
    monkeypatch.setattr(backup_operations, "resume_background_work", lambda: order.append("resume"))
    monkeypatch.setattr(backup_operations, "_get_backup_manager", lambda: manager)
    monkeypatch.setattr(backup_operations, "_record_backup_restore_side_effects", lambda **kwargs: order.append("audit"))

    backups_mod.rollback_to_pre_restore_snapshot("snap", MagicMock(), MagicMock(), MagicMock(id=1, username="a"))

    assert order == ["load", "pause", "dispose", "apply", "restart", "audit"]
