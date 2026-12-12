"""Предпроверка обновления до git pull: готовый интерфейс из GitHub и запас RAM.

Сервер на 1 GB RAM не собирает vite, поэтому обновление из панели не должно начинаться,
если готовой сборки нет и пользователь не разрешил сборку на сервере.
"""

from pathlib import Path

import pytest

from app.services import node_update, system_update

HEAD = "1" * 40
TARGET = "2" * 40


def _frontend_repo(tmp_path: Path) -> Path:
    frontend = tmp_path / "frontend"
    (frontend / "dist").mkdir(parents=True)
    (frontend / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
    (frontend / "package.json").write_text("{}", encoding="utf-8")
    return tmp_path


@pytest.fixture
def update_repo(tmp_path: Path, monkeypatch) -> Path:
    repo = _frontend_repo(tmp_path)
    monkeypatch.setattr(system_update, "_origin_url", lambda _repo: "https://github.com/owner/repo.git")
    monkeypatch.setattr(system_update, "_github_repo", lambda _repo: "owner/repo")
    monkeypatch.setattr(system_update, "_git_head", lambda _repo: HEAD)
    monkeypatch.setattr(node_update, "fetch_remote", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(node_update, "resolve_update_ref", lambda _repo: ("origin/main", None))
    monkeypatch.setattr(node_update, "rev_parse", lambda _repo, _ref: TARGET)
    return repo


def _memory(monkeypatch, *, risky: bool) -> None:
    monkeypatch.setattr(
        system_update,
        "local_build_memory",
        lambda *args, **kwargs: {"risky": risky, "mem_total_kb": 1, "swap_total_kb": 0},
    )


def _artifact(monkeypatch, status: str, ready: bool) -> None:
    reason = f"готовой сборки для {TARGET[:12]} нет на GitHub" if status == "missing" else f"artifact {status}"
    monkeypatch.setattr(
        system_update,
        "frontend_artifact_status",
        lambda *args, **kwargs: {"status": status, "ready": ready, "reason": reason},
    )


def test_local_build_memory_marks_one_gigabyte_server_risky(tmp_path: Path):
    meminfo = tmp_path / "meminfo"
    swaps = tmp_path / "swaps"
    meminfo.write_text("MemTotal:        900000 kB\nMemFree: 1 kB\n", encoding="utf-8")
    swaps.write_text("Filename Type Size Used Priority\n/swap.img file 100000 0 -2\n", encoding="utf-8")
    result = system_update.local_build_memory(meminfo, swaps)
    assert result["risky"] is True
    assert result["swap_total_kb"] == 100000

    meminfo.write_text("MemTotal:       8192000 kB\n", encoding="utf-8")
    assert system_update.local_build_memory(meminfo, swaps)["risky"] is False


def test_local_build_memory_without_proc_is_not_risky(tmp_path: Path):
    result = system_update.local_build_memory(tmp_path / "missing", tmp_path / "missing")
    assert result["risky"] is False
    assert result["mem_total_kb"] is None


def test_artifact_status_ready_missing_unavailable(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(system_update, "_github_repo", lambda _repo: "owner/repo")
    monkeypatch.setattr(system_update, "_http_status", lambda _url: 200)
    assert system_update.frontend_artifact_status(tmp_path, TARGET)["status"] == "ready"

    monkeypatch.setattr(system_update, "_http_status", lambda _url: 404)
    assert system_update.frontend_artifact_status(tmp_path, TARGET)["status"] == "missing"

    monkeypatch.setattr(system_update, "_http_status", lambda _url: None)
    assert system_update.frontend_artifact_status(tmp_path, TARGET)["status"] == "unavailable"

    monkeypatch.setattr(system_update, "_github_repo", lambda _repo: None)
    assert system_update.frontend_artifact_status(tmp_path, TARGET)["status"] == "unmanaged"


def test_preflight_blocks_when_artifact_missing_on_low_memory(update_repo, monkeypatch):
    _artifact(monkeypatch, "missing", False)
    _memory(monkeypatch, risky=True)

    result = system_update.update_frontend_preflight(update_repo)

    assert result["blocked"] is True
    assert "нет на GitHub" in result["reason"]
    assert "мало RAM" in result["reason"]


def test_preflight_allows_explicit_local_build(update_repo, monkeypatch):
    _artifact(monkeypatch, "missing", False)
    _memory(monkeypatch, risky=True)

    result = system_update.update_frontend_preflight(update_repo, allow_local_build=True)

    assert result["blocked"] is False


def test_preflight_does_not_block_non_github_mirror(update_repo, monkeypatch):
    monkeypatch.setattr(system_update, "_github_repo", lambda _repo: None)
    _memory(monkeypatch, risky=True)

    result = system_update.update_frontend_preflight(update_repo)

    assert result["blocked"] is False
    assert result["artifact"]["status"] == "unmanaged"


def test_update_aborts_before_pull_when_preflight_blocks(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        system_update,
        "update_frontend_preflight",
        lambda *_args, **_kwargs: {"blocked": True, "reason": "готовой сборки нет"},
    )

    def fail_pull(_repo):
        raise AssertionError("git pull не должен вызываться после отказа предпроверки")

    monkeypatch.setattr(system_update, "git_pull", fail_pull)

    result = system_update.apply_controller_update(repo_root=tmp_path)

    assert result["success"] is False
    assert result["message"] == "Обновление не начато"
    assert result["restarting"] is False
    assert "готовой сборки нет" in result["errors"][0]
    assert result["detail"]["preflight"]["blocked"] is True


def test_update_without_fallback_permission_does_not_run_npm(tmp_path: Path, monkeypatch):
    repo = _frontend_repo(tmp_path)
    commands: list[list[str]] = []

    def fake_run(args, *, cwd, timeout, label):
        commands.append(args)
        return {"success": True, "output": "", "error": None}

    monkeypatch.setattr(
        system_update,
        "update_frontend_preflight",
        lambda *_args, **_kwargs: {"blocked": False, "reason": "готовой сборки нет"},
    )
    monkeypatch.setattr(system_update, "git_pull", lambda _repo: {"success": True, "output": "pull", "error": None})
    monkeypatch.setattr(
        system_update,
        "install_frontend_artifact",
        lambda *_args, **_kwargs: {"success": False, "error": "готовой сборки нет (код 3)"},
    )
    monkeypatch.setattr(system_update, "_run_command", fake_run)

    result = system_update.apply_controller_update(repo_root=repo)

    assert result["success"] is False
    assert "сборка на сервере не разрешена" in result["errors"][0]
    assert commands == []


def test_update_with_permission_builds_on_server(tmp_path: Path, monkeypatch):
    repo = _frontend_repo(tmp_path)
    commands: list[list[str]] = []

    def fake_run(args, *, cwd, timeout, label):
        commands.append(args)
        return {"success": True, "output": "", "error": None}

    monkeypatch.setattr(
        system_update,
        "update_frontend_preflight",
        lambda *_args, **_kwargs: {"blocked": False, "reason": "готовой сборки нет"},
    )
    monkeypatch.setattr(system_update, "git_pull", lambda _repo: {"success": True, "output": "pull", "error": None})
    monkeypatch.setattr(
        system_update,
        "install_frontend_artifact",
        lambda *_args, **_kwargs: {"success": False, "error": "готовой сборки нет (код 3)"},
    )
    monkeypatch.setattr(system_update, "_run_command", fake_run)
    monkeypatch.setattr(
        system_update,
        "refresh_installed_systemd_units",
        lambda *_args, **_kwargs: {"success": True, "output": ""},
    )
    monkeypatch.setattr(system_update, "schedule_controller_restart", lambda _repo: None)

    result = system_update.apply_controller_update(repo_root=repo, allow_local_build=True)

    assert result["success"] is True
    assert commands == [["npm", "ci"], ["npm", "run", "build:all"]]
