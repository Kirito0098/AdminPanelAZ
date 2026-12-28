"""Node agent update: git pull result fields and skipping redundant restart steps."""

from __future__ import annotations

import subprocess
from pathlib import Path

from app.services import node_update


def test_git_pull_reports_not_updated_when_up_to_date(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    calls: list[list[str]] = []

    def fake_git_run(args, _cwd, *, timeout=120.0):
        calls.append(args)
        if args[:1] == ["fetch"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[:1] == ["symbolic-ref"]:
            return subprocess.CompletedProcess(args, 0, "main\n", "")
        if args[:3] == ["rev-parse", "--abbrev-ref", "@{upstream}"]:
            return subprocess.CompletedProcess(args, 1, "", "")
        if args == ["rev-parse", "origin/main"]:
            return subprocess.CompletedProcess(args, 0, "a" * 40, "")
        if args == ["rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(args, 0, "a" * 40, "")
        if args[:1] == ["merge"]:
            return subprocess.CompletedProcess(args, 0, "Already up to date.", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(node_update, "_git_run", fake_git_run)
    result = node_update.git_pull(repo)
    assert result["success"] is True
    assert result["updated"] is False


def test_apply_node_update_skips_pip_and_restart_when_up_to_date(monkeypatch):
    steps: list[str] = []
    # An agent started by another test leaves its commit here.
    monkeypatch.setattr(node_update, "_running_commit", "")
    monkeypatch.setattr(node_update, "missing_mtls_files_for_restart", lambda: [])
    monkeypatch.setattr(
        node_update,
        "git_pull",
        lambda *_args: steps.append("pull") or {"success": True, "updated": False, "output": "", "error": None},
    )
    monkeypatch.setattr(node_update, "_pip_install", lambda _root: steps.append("pip") or {"skipped": True})
    monkeypatch.setattr(node_update, "schedule_agent_restart", lambda _root: steps.append("restart"))
    monkeypatch.setattr(
        "app.services.systemd_refresh.refresh_installed_systemd_units",
        lambda *_a, **_k: steps.append("refresh") or {"success": True},
    )

    result = node_update.apply_node_update(agent_version="1.18.1", repo_root=Path("/tmp/repo"))

    assert result["success"] is True
    assert result["updated"] is False
    assert result["restarting"] is False
    assert steps == ["pull"]
