"""Panel update pulls the checked-out branch from its upstream, never another branch."""

from __future__ import annotations

import json
import multiprocessing
import subprocess
from pathlib import Path

import pytest

from app.services import node_update
from app.services.node_update import check_git_updates, git_pull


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
def repos(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    upstream = tmp_path / "upstream"
    _git(tmp_path, "clone", "-q", str(origin), str(upstream))
    _commit(upstream, "base")
    _git(upstream, "push", "-q", "origin", "HEAD:main")
    _git(upstream, "checkout", "-q", "-b", "release/9.9.9")
    _commit(upstream, "release-work")
    _git(upstream, "push", "-q", "origin", "release/9.9.9")

    panel = tmp_path / "panel"
    _git(tmp_path, "clone", "-q", str(origin), str(panel))
    _git(panel, "checkout", "-q", "-b", "release/9.9.9", "--track", "origin/release/9.9.9")
    return upstream, panel


def test_release_branch_is_not_reset_to_main(repos):
    upstream, panel = repos
    before = _git(panel, "rev-parse", "HEAD")
    _git(upstream, "checkout", "-q", "main")
    _commit(upstream, "hotfix")
    _git(upstream, "push", "-q", "origin", "main")

    result = git_pull(panel)

    assert result["success"] is True
    assert _git(panel, "rev-parse", "--abbrev-ref", "HEAD") == "release/9.9.9"
    assert _git(panel, "rev-parse", "HEAD") == before


def test_release_branch_fast_forwards_from_its_upstream(repos):
    upstream, panel = repos
    new_head = _commit(upstream, "more-release-work")
    _git(upstream, "push", "-q", "origin", "release/9.9.9")

    result = git_pull(panel)

    assert result["success"] is True
    assert _git(panel, "rev-parse", "HEAD") == new_head


def test_rewritten_upstream_resets_to_the_same_branch(repos):
    upstream, panel = repos
    _git(upstream, "reset", "-q", "--hard", "HEAD~1")
    rewritten = _commit(upstream, "rewritten-release")
    _git(upstream, "push", "-q", "-f", "origin", "release/9.9.9")

    result = git_pull(panel)

    assert result["success"] is True
    assert result["method"] == "reset"
    assert "origin/release/9.9.9" in result["output"]
    assert _git(panel, "rev-parse", "HEAD") == rewritten


UNPUSHED_MESSAGE = "В локальной ветке есть коммиты, которых нет на сервере git"


def test_diverged_with_unpushed_local_commit_is_refused(repos):
    upstream, panel = repos
    local = _commit(panel, "local-work")
    _commit(upstream, "more-release-work")
    _git(upstream, "push", "-q", "origin", "release/9.9.9")

    result = git_pull(panel)

    assert result["success"] is False
    assert UNPUSHED_MESSAGE in result["error"]
    assert set(result) == {"success", "output", "error", "method"}
    assert _git(panel, "rev-parse", "HEAD") == local


def test_rewritten_upstream_with_unpushed_local_commit_is_refused(repos):
    upstream, panel = repos
    local = _commit(panel, "local-work")
    _git(upstream, "reset", "-q", "--hard", "HEAD~1")
    _commit(upstream, "rewritten-release")
    _git(upstream, "push", "-q", "-f", "origin", "release/9.9.9")

    result = git_pull(panel)

    assert result["success"] is False
    assert UNPUSHED_MESSAGE in result["error"]
    assert _git(panel, "rev-parse", "HEAD") == local


def test_rewritten_upstream_resets_when_local_commits_are_on_a_remote_branch(repos):
    upstream, panel = repos
    _git(upstream, "push", "-q", "origin", "release/9.9.9:backup")
    _git(upstream, "reset", "-q", "--hard", "HEAD~1")
    rewritten = _commit(upstream, "rewritten-release")
    _git(upstream, "push", "-q", "-f", "origin", "release/9.9.9")

    result = git_pull(panel)

    assert result["success"] is True
    assert result["method"] == "reset"
    assert _git(panel, "rev-parse", "HEAD") == rewritten


def test_branch_without_upstream_is_refused(repos):
    _upstream, panel = repos
    _git(panel, "checkout", "-q", "-b", "local-only")
    before = _git(panel, "rev-parse", "HEAD")

    result = git_pull(panel)

    assert result["success"] is False
    assert "local-only" in result["error"]
    assert _git(panel, "rev-parse", "HEAD") == before


def test_detached_head_is_refused(repos):
    _upstream, panel = repos
    _git(panel, "checkout", "-q", "--detach")
    before = _git(panel, "rev-parse", "HEAD")

    result = git_pull(panel)

    assert result["success"] is False
    assert _git(panel, "rev-parse", "HEAD") == before


def test_mode_only_dirty_tree_fast_forwards(repos):
    """install.sh chmods scripts; a mode-only diff must not block the panel update."""
    upstream, panel = repos
    (panel / "release-work").chmod(0o755)
    (upstream / "release-work").chmod(0o755)
    _git(upstream, "add", "release-work")
    _git(upstream, "commit", "-q", "-m", "make executable")
    _git(upstream, "push", "-q", "origin", "release/9.9.9")
    new_head = _git(upstream, "rev-parse", "HEAD")

    result = git_pull(panel)

    assert result["success"] is True, result
    assert _git(panel, "rev-parse", "HEAD") == new_head


def test_update_check_compares_with_the_branch_upstream(repos):
    upstream, panel = repos
    _git(upstream, "checkout", "-q", "main")
    _commit(upstream, "hotfix")
    _git(upstream, "push", "-q", "origin", "main")

    status = check_git_updates(panel)

    assert status["updates_available"] is False
    assert status["commits_behind"] == 0


def test_panel_update_status_compares_with_the_branch_upstream(repos):
    from app.routers.system import _git_update_status

    upstream, panel = repos
    _git(upstream, "checkout", "-q", "main")
    _commit(upstream, "hotfix")
    _git(upstream, "push", "-q", "origin", "main")

    assert _git_update_status(panel)["updates_available"] is False

    _git(upstream, "checkout", "-q", "release/9.9.9")
    _commit(upstream, "more-release-work")
    _git(upstream, "push", "-q", "origin", "release/9.9.9")

    status = _git_update_status(panel)
    assert status["updates_available"] is True
    assert status["commits_behind"] == 1


def test_panel_update_status_reports_unreachable_origin(repos, tmp_path):
    from app.routers.system import _git_update_status

    _upstream, panel = repos
    _git(panel, "remote", "set-url", "origin", str(tmp_path / "missing.git"))

    status = _git_update_status(panel)

    assert status["error"]
    assert status["updates_available"] is False


def _publish(upstream: Path, name: str) -> str:
    tip = _commit(upstream, name)
    _git(upstream, "push", "-q", "origin", "release/9.9.9")
    return tip


def _read_update_route(panel, barrier, results, changelog):
    from app.routers import system

    system._repo_root = lambda: panel
    barrier.wait(timeout=30)
    if changelog:
        response = system.latest_changelog()
        results.put((response.success, response.version))
    else:
        status = system.check_updates()
        results.put((status["updates_available"], status["remote_hash"]))


def test_status_and_changelog_share_fetch_across_workers(repos, tmp_path, monkeypatch):
    from app.routers import system

    upstream, panel = repos
    (upstream / "CHANGELOG.md").write_text("## [9.9.9]\n### Release\n- New feature\n", encoding="utf-8")
    _git(upstream, "add", "CHANGELOG.md")
    tip = _publish(upstream, "next")
    trace = tmp_path / "git-events"
    monkeypatch.setenv("GIT_TRACE2_EVENT", str(trace))
    ctx = multiprocessing.get_context("spawn")
    barrier, results = ctx.Barrier(2), ctx.Queue()
    workers = [
        ctx.Process(target=_read_update_route, args=(panel, barrier, results, changelog))
        for changelog in (True, False)
    ]
    for worker in workers:
        worker.start()
    try:
        for worker in workers:
            worker.join(timeout=45)
            assert worker.exitcode == 0
        assert {results.get(timeout=5) for _ in workers} == {(True, "9.9.9"), (True, tip[:12])}
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join()
        results.close()

    events = [json.loads(line) for line in trace.read_text().splitlines()]
    assert sum(e["event"] == "cmd_name" and e.get("name") == "fetch" for e in events) == 1
    _git(panel, "merge", "--ff-only", tip)
    assert system._cached_git_update_status(panel)["updates_available"] is False
    next_tip = _publish(upstream, "newer")
    assert system._cached_git_update_status(panel)["remote_hash"] == tip[:12]
    assert system._cached_git_update_status(panel, force=True)["remote_hash"] == next_tip[:12]
    marker = node_update.pending_update_path(panel)
    marker.parent.mkdir(exist_ok=True)
    marker.touch()
    assert system._cached_git_update_status(panel)["update_incomplete"] is True
    marker.unlink()
    assert system._cached_git_update_status(panel)["update_incomplete"] is False
    assert _git(panel, "status", "--porcelain") == ""


def test_failed_preparation_leaves_the_old_code(repos):
    upstream, panel = repos
    before = _git(panel, "rev-parse", "HEAD")
    tip = _publish(upstream, "next")
    asked: list[str] = []

    result = git_pull(panel, lambda target: asked.append(target) or "pip не прошёл")

    assert result["success"] is False
    assert result["error"] == "pip не прошёл"
    assert asked == [tip]
    assert _git(panel, "rev-parse", "HEAD") == before
    assert node_update.return_command(panel) is None


def test_switch_cut_short_is_undone_and_the_update_goes_on(repos):
    upstream, panel = repos
    before = _git(panel, "rev-parse", "HEAD")
    (upstream / "base").write_text("changed", encoding="utf-8")
    _git(upstream, "add", "-A")
    tip = _publish(upstream, "added")
    _git(panel, "fetch", "-q", "origin")
    # The state a killed git leaves behind.
    (panel / ".git" / "adminpanelaz-switching").write_text(tip, encoding="utf-8")
    (panel / ".git" / "index.lock").touch()
    (panel / "base").write_text("ha", encoding="utf-8")
    (panel / "added").write_text("a", encoding="utf-8")

    result = git_pull(panel)

    assert result["success"] is True, result
    assert _git(panel, "rev-parse", "HEAD") == tip
    assert _git(panel, "status", "--porcelain") == ""
    assert before in (node_update.return_command(panel) or "")


def test_edits_of_the_administrator_are_kept_and_named(repos):
    upstream, panel = repos
    (upstream / "base").write_text("changed", encoding="utf-8")
    _git(upstream, "add", "-A")
    _publish(upstream, "added")
    (panel / "base").write_text("mine", encoding="utf-8")

    result = git_pull(panel)

    assert result["success"] is False
    assert "base" in result["error"] and "stash" in result["error"]
    assert (panel / "base").read_text(encoding="utf-8") == "mine"


def test_agent_on_older_code_than_the_disk_is_updated_again(repos, monkeypatch):
    upstream, panel = repos
    node_update.remember_running_commit(panel)
    monkeypatch.setattr(node_update, "missing_mtls_files_for_restart", lambda: [])
    monkeypatch.setattr(
        "app.services.systemd_refresh.refresh_installed_systemd_units", lambda *_a, **_k: {"success": True}
    )
    restarts: list[Path] = []
    monkeypatch.setattr(node_update, "schedule_agent_restart", restarts.append)
    try:
        assert node_update.apply_node_update(repo_root=panel)["restarting"] is False
        _publish(upstream, "next")
        assert git_pull(panel)["success"] is True  # the panel next to the agent moved the shared code
        assert node_update.check_agent_updates(repo_root=panel)["agent"]["updates_available"] is True
        assert node_update.apply_node_update(repo_root=panel)["restarting"] is True
        assert restarts == [panel]
    finally:
        node_update.remember_running_commit(None)


def test_second_update_is_refused_while_the_first_runs(repos):
    _upstream, panel = repos
    with node_update.update_lock(panel), pytest.raises(RuntimeError):
        with node_update.update_lock(panel):
            pass
