"""Controller update soft-fails systemd refresh and still schedules restart."""

from pathlib import Path
from unittest.mock import MagicMock

from app.services import system_update


def test_apply_controller_update_continues_when_systemd_refresh_fails(tmp_path: Path, monkeypatch):
    (tmp_path / "backend" / "data").mkdir(parents=True)
    (tmp_path / "frontend").mkdir(parents=True)
    (tmp_path / "frontend" / "package.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(system_update, "resolve_repo_root", lambda: tmp_path)
    monkeypatch.setattr(
        system_update,
        "git_pull",
        lambda *_args: {"success": True, "output": "Already up to date.", "error": None},
    )
    monkeypatch.setattr(
        system_update,
        "install_backend_requirements",
        lambda _root: {"success": True, "skipped": True, "output": "skip", "error": None},
    )
    monkeypatch.setattr(
        system_update,
        "install_frontend_requirements",
        lambda _root: {"success": True, "skipped": True, "output": "skip", "error": None},
    )
    monkeypatch.setattr(
        system_update,
        "build_frontend",
        lambda _root, **_kwargs: {"success": True, "skipped": False, "output": "built", "error": None},
    )
    monkeypatch.setattr(
        system_update,
        "refresh_installed_systemd_units",
        lambda _root, panel=True, node=True: {
            "success": False,
            "skipped": False,
            "output": "Run as root",
            "error": "Run as root",
        },
    )
    restart = MagicMock()
    monkeypatch.setattr(system_update, "schedule_controller_restart", restart)
    monkeypatch.setattr(system_update, "_restart_local_agents", lambda _root: [])

    system_update.mark_update_pending(tmp_path)

    result = system_update.apply_controller_update(repo_root=tmp_path, allow_local_build=True)

    assert result["success"] is True
    assert result["restarting"] is True
    assert result["errors"] == []
    assert "Предупреждение" in result["output"]
    assert "Run as root" in result["output"]
    restart.assert_called_once_with(tmp_path)
    assert system_update.update_incomplete(tmp_path) is False


def test_agents_beside_the_panel_are_restarted_unless_it_would_break_them(tmp_path: Path, monkeypatch):
    restarted: list[str] = []
    monkeypatch.setattr(system_update, "_run_command", lambda args, **_kwargs: {"success": True})
    monkeypatch.setattr(
        system_update, "systemd_restart", lambda unit, _log: restarted.append(unit) or {"success": True}
    )
    monkeypatch.setattr(system_update, "missing_mtls_files_for_restart", lambda: ["/etc/adminpanelaz/mtls/agent.key"])

    warnings = system_update._restart_local_agents(tmp_path)

    assert restarted == ["adminpanelaz-proxy"]
    assert len(warnings) == 1


def test_nightly_restart_waits_for_an_unfinished_update(tmp_path: Path, monkeypatch):
    from app.services import nightly_idle_restart_worker as worker

    system_update.mark_update_pending(tmp_path)
    commands: list[list[str]] = []
    monkeypatch.setattr(worker, "_is_nightly_idle_restart_enabled", lambda: True)
    monkeypatch.setattr(worker, "cron_matches_now", lambda *_args: True)
    monkeypatch.setattr(worker, "_already_ran_this_minute", lambda *_args: False)
    monkeypatch.setattr(worker, "_set_setting", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(worker.active_web_session_service, "cleanup_stale_for_nightly", lambda _db: None)
    monkeypatch.setattr(worker.active_web_session_service, "count_active_sessions", lambda _db: 0)
    monkeypatch.setattr(worker.subprocess, "run", lambda args, **_kwargs: commands.append(args))
    monkeypatch.setattr(worker, "resolve_repo_root", lambda: tmp_path)
    active_tasks = [False]
    monkeypatch.setattr(worker, "has_active_tasks", lambda: active_tasks[0])

    assert worker.run_nightly_idle_restart_once()["status"] == "skipped"
    assert commands == []

    (tmp_path / ".runtime" / "update-pending").unlink()
    active_tasks[0] = True
    assert worker.run_nightly_idle_restart_once()["status"] == "skipped"
    assert commands == []

    active_tasks[0] = False
    assert worker.run_nightly_idle_restart_once()["status"] == "restarted"
    assert len(commands) == 1
