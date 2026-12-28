"""Git-based updates for node agent on VPN nodes."""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SYSTEMD_UNIT = "adminpanelaz-node"

DEFAULT_GIT_BRANCH = "main"
GIT_TIMEOUT = 120.0
UPDATE_MIN_FREE_MB = 300
_OID_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")

NODE_UPDATE_FETCH_TIMEOUT_SECONDS = 60
NODE_UPDATE_PIP_TIMEOUT_SECONDS = 300
NODE_UPDATE_SYSTEMD_REFRESH_TIMEOUT_SECONDS = 60
NODE_UPDATE_MARGIN_SECONDS = 30


def node_update_agent_timeout_seconds() -> float:
    budget = (
        NODE_UPDATE_FETCH_TIMEOUT_SECONDS
        + 10 + 10 + 30 + 30 + 30  # refs, target rev-parse, verify-commit, HEAD before
        + 120 + 30 + 15 + 10 + 15 + 120  # merge, HEAD after, status, reflog, unpushed, reset
        + 2 * NODE_UPDATE_PIP_TIMEOUT_SECONDS  # before and after the switch
        + NODE_UPDATE_SYSTEMD_REFRESH_TIMEOUT_SECONDS
    )
    return float(budget + NODE_UPDATE_MARGIN_SECONDS)


def check_updates_agent_timeout_seconds() -> float:
    budget = 60 + 10 + 10 + 10 + 10 + 15 + 15
    return float(budget + NODE_UPDATE_MARGIN_SECONDS)


def resolve_repo_root(start: Path | None = None) -> Path | None:
    start = start or Path(__file__).resolve().parents[2]
    for candidate in (start, start.parent):
        if (candidate / ".git").is_dir():
            return candidate
    return None


def _git_run(args: list[str], cwd: Path, *, timeout: float = GIT_TIMEOUT) -> subprocess.CompletedProcess[str]:
    # install.sh chmods scripts that are 644 in git; ignore mode-only dirt so a
    # panel update from such an installation can still fast-forward.
    return subprocess.run(
        # safe.directory: a copy cloned by an ordinary user works under sudo but not in the service.
        ["git", "-c", "core.fileMode=false", "-c", f"safe.directory={cwd}", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def fetch_remote(repo_path: Path, remote: str = "origin", *, timeout: float = 60.0) -> bool:
    """Fetch remote refs so a freshly published release becomes visible."""
    result = _git_run(["fetch", "--quiet", remote], repo_path, timeout=timeout)
    return result.returncode == 0


def ahead_count(repo_path: Path, ref: str, *, timeout: float = 30.0) -> int:
    """How many commits ``ref`` is ahead of the checked-out HEAD (0 on any failure)."""
    result = _git_run(["rev-list", "--count", f"HEAD..{ref}"], repo_path, timeout=timeout)
    if result.returncode != 0:
        return 0
    try:
        return int((result.stdout or "").strip() or "0")
    except ValueError:
        return 0


def rev_parse(repo_path: Path, ref: str, *, timeout: float = 30.0) -> str:
    """Full commit SHA of ``ref`` ("" on any failure)."""
    result = _git_run(["rev-parse", ref], repo_path, timeout=timeout)
    return (result.stdout or "").strip() if result.returncode == 0 else ""


def _require_signed_commits(repo_path: Path) -> bool:
    raw = os.environ.get("ADMINPANELAZ_REQUIRE_SIGNED_COMMITS", "").strip().lower()
    if raw:
        return raw in {"1", "true", "yes", "on"}
    result = _git_run(["config", "--bool", "--get", "adminpanelaz.requireSignedCommits"], repo_path, timeout=10.0)
    return result.returncode == 0 and result.stdout.strip() == "true"


def _verify_update_commit(repo_path: Path, target: str) -> str | None:
    if not _require_signed_commits(repo_path):
        return None
    result = _git_run(["verify-commit", target], repo_path, timeout=30.0)
    if result.returncode == 0:
        return None
    return (
        f"Коммит {target} не подписан или подпись не проверена — обновление отменено "
        "(ADMINPANELAZ_REQUIRE_SIGNED_COMMITS)"
    )


def resolve_update_ref(repo_path: Path) -> tuple[str | None, str | None]:
    """Remote-tracking ref the checked-out branch updates from, or why there is none.

    The upstream of the current branch; ``origin/main`` for ``main`` without one. A release branch
    must never be moved to another branch's history.
    """
    head = _git_run(["symbolic-ref", "--quiet", "--short", "HEAD"], repo_path, timeout=10.0)
    branch = head.stdout.strip() if head.returncode == 0 else ""
    if not branch:
        return None, "Рабочая копия не на ветке (detached HEAD): обновите вручную"
    upstream = _git_run(
        ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"],
        repo_path,
        timeout=10.0,
    )
    ref = upstream.stdout.strip() if upstream.returncode == 0 else ""
    if ref:
        return ref, None
    if branch == DEFAULT_GIT_BRANCH:
        return f"origin/{DEFAULT_GIT_BRANCH}", None
    return None, (
        f"У ветки {branch} нет upstream: обновите вручную "
        f"или привяжите её (git branch -u origin/{branch})"
    )


def check_git_updates(repo_path: Path) -> dict[str, Any]:
    if not repo_path.is_dir():
        return {"path": str(repo_path), "error": "Каталог не найден", "updates_available": False}
    if not (repo_path / ".git").is_dir():
        return {"path": str(repo_path), "error": "Не git-репозиторий", "updates_available": False}

    try:
        fetch = _git_run(["fetch", "origin"], repo_path, timeout=60.0)
        if fetch.returncode != 0:
            return {
                "path": str(repo_path),
                "error": (fetch.stderr or fetch.stdout or "git fetch failed").strip(),
                "updates_available": False,
            }

        ref, ref_error = resolve_update_ref(repo_path)
        if ref is None:
            return {"path": str(repo_path), "error": ref_error, "updates_available": False}
        local = _git_run(["rev-parse", "HEAD"], repo_path, timeout=10.0)
        remote = _git_run(["rev-parse", ref], repo_path, timeout=10.0)
        local_hash = local.stdout.strip()
        remote_hash = remote.stdout.strip()

        if not local_hash or not remote_hash:
            return {
                "path": str(repo_path),
                "error": "Не удалось определить git hash",
                "updates_available": False,
            }

        behind = 0
        ahead = 0
        if local_hash != remote_hash:
            behind_count = _git_run(
                ["rev-list", "--count", f"{local_hash}..{remote_hash}"],
                repo_path,
                timeout=15.0,
            )
            ahead_count = _git_run(
                ["rev-list", "--count", f"{remote_hash}..{local_hash}"],
                repo_path,
                timeout=15.0,
            )
            behind = int(behind_count.stdout.strip() or "0")
            ahead = int(ahead_count.stdout.strip() or "0")

        diverged = ahead > 0 and behind > 0

        return {
            "path": str(repo_path),
            "local_hash": local_hash[:12],
            "remote_hash": remote_hash[:12],
            "updates_available": behind > 0 or diverged,
            "commits_behind": behind,
            "commits_ahead": ahead,
            "diverged": diverged,
        }
    except subprocess.TimeoutExpired:
        return {"path": str(repo_path), "error": "Таймаут git", "updates_available": False}
    except OSError as exc:
        return {"path": str(repo_path), "error": str(exc), "updates_available": False}


def _working_tree_clean(repo_path: Path) -> bool:
    status = _git_run(["status", "--porcelain"], repo_path, timeout=15.0)
    return status.returncode == 0 and not status.stdout.strip()


def _seen_upstream_tips(repo_path: Path, ref: str) -> list[str]:
    """Every tip of ``refs/remotes/<ref>`` recorded in its reflog, old values included.

    A fresh clone has no reflog for the ref; the first fetch after a force-push records the
    pre-rewrite tip only as the old value of its entry.
    """
    log_path = _git_run(["rev-parse", "--git-path", f"logs/refs/remotes/{ref}"], repo_path, timeout=10.0)
    if log_path.returncode != 0 or not log_path.stdout.strip():
        return []
    try:
        lines = (repo_path / log_path.stdout.strip()).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    tips: set[str] = set()
    for line in lines:
        for oid in line.split()[:2]:
            if _OID_RE.fullmatch(oid) and oid.strip("0"):
                tips.add(oid)
    return sorted(tips)


def _unpushed_commit_count(repo_path: Path, ref: str) -> int | None:
    """Commits of HEAD that are on no remote branch and were never on ``ref`` (None if git failed).

    Commits dropped from ``ref`` by a force-push were on the server, so they do not count.
    """
    seen_tips = _seen_upstream_tips(repo_path, ref)
    count = _git_run(["rev-list", "--count", "HEAD", "--not", "--remotes", *seen_tips], repo_path, timeout=15.0)
    if count.returncode != 0:
        return None
    try:
        return int(count.stdout.strip())
    except ValueError:
        return None


def _unpushed_commits_error(count: int | None, ref: str) -> str:
    return (
        f"В локальной ветке есть коммиты, которых нет на сервере git: {count if count is not None else '?'} "
        f"(история расходится с {ref}) — синхронизируйте вручную"
    )


def _state_file(repo_path: Path, name: str) -> Path:
    # Shared with the console update (scripts/adminpanel-menu.sh); inside .git so that the tree stays clean.
    return repo_path / ".git" / f"adminpanelaz-{name}"


def _read_oid(path: Path) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return value if _OID_RE.fullmatch(value) else ""


@contextmanager
def update_lock(repo_path: Path) -> Iterator[None]:
    """One update at a time: the panel, its agent and the console menu share the code."""
    if not (repo_path / ".git").is_dir():
        yield
        return
    with _state_file(repo_path, "update.lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(
                "На сервере уже идёт другое обновление: дождитесь его окончания и повторите"
            ) from None
        yield


def pending_update_path(repo_root: Path) -> Path:
    # The console update sets and clears the same file: panel_update_mark_switched in scripts/adminpanel-menu.sh.
    return repo_root / ".runtime" / "update-pending"


def mark_update_pending(repo_root: Path) -> None:
    marker = pending_update_path(repo_root)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(f"{rev_parse(repo_root, 'HEAD')}\n", encoding="utf-8")


def return_command(repo_root: Path) -> str | None:
    """Console command that brings back the version from before the last update."""
    previous = _read_oid(_state_file(repo_root, "previous"))
    if not previous or previous == rev_parse(repo_root, "HEAD"):
        return None
    return (
        f"sudo git -C {repo_root} reset --keep {previous} "
        f"&& sudo {repo_root}/scripts/adminpanel-menu.sh --after-pull && sudo systemctl restart adminpanelaz"
    )


def _git_running() -> bool:
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            if comm.read_text().strip() == "git":
                return True
        except OSError:
            continue
    return False


def _restore_interrupted_switch(repo_path: Path) -> str | None:
    """Bring back the files of HEAD after a switch cut short by a full disk or a killed process.

    The marker is set only over a clean tree and only the files the update itself changes are
    touched, so edits made by the administrator stay.
    """
    index_lock = repo_path / ".git" / "index.lock"
    if index_lock.exists() and not _git_running():
        index_lock.unlink(missing_ok=True)
    marker = _state_file(repo_path, "switching")
    if not marker.is_file():
        return None
    target = _read_oid(marker)
    if target and rev_parse(repo_path, "HEAD") != target:
        def changed(diff_filter: str) -> list[str]:
            args = ["diff", "--no-renames", f"--diff-filter={diff_filter}", "--name-only", "-z", "HEAD", target]
            return [name for name in _git_run(args, repo_path, timeout=30.0).stdout.split("\0") if name]

        for name in changed("A"):
            (repo_path / name).unlink(missing_ok=True)
        files = changed("a")
        if files:
            restored = _git_run(["--literal-pathspecs", "checkout", "--quiet", "HEAD", "--", *files], repo_path)
            if restored.returncode != 0:
                return (
                    "Смена кода оборвалась, и прежние файлы не вернулись: проверьте свободное место на диске "
                    "и повторите обновление. Панель пока не перезапускайте."
                )
    marker.unlink(missing_ok=True)
    return None


def _free_space_error(repo_path: Path) -> str | None:
    free_mb = shutil.disk_usage(repo_path).free // (1024 * 1024)
    if free_mb >= UPDATE_MIN_FREE_MB:
        return None
    return (
        f"Мало места на диске: свободно {free_mb} МБ, для обновления нужно {UPDATE_MIN_FREE_MB} МБ. "
        "Ничего не изменено."
    )


def _local_edits_error(repo_path: Path) -> str | None:
    status = _git_run(["status", "--porcelain"], repo_path, timeout=15.0)
    files = [line[3:] for line in (status.stdout or "").splitlines() if line.strip()]
    if status.returncode != 0 or not files:
        return None
    shown = ", ".join(files[:5]) + (f" и ещё {len(files) - 5}" if len(files) > 5 else "")
    return (
        f"Обновление не выполнено: на сервере изменены файлы программы: {shown}. "
        f"Отложите правки командой sudo git -C {repo_path} stash и повторите обновление; "
        f"вернуть их: sudo git -C {repo_path} stash pop"
    )


def git_pull(repo_path: Path, prepare: Callable[[str], str | None] | None = None) -> dict[str, Any]:
    """Move the working copy to its upstream.

    ``prepare(target)`` runs before the code is switched, only when there is something new;
    the error it returns cancels the update with the old code untouched.
    """
    if not repo_path.is_dir() or not (repo_path / ".git").is_dir():
        return {"success": False, "output": "", "error": "Не git-репозиторий"}

    try:
        restore_error = _restore_interrupted_switch(repo_path)
        if restore_error:
            return {"success": False, "output": "", "error": restore_error}
        fetch = _git_run(["fetch", "origin"], repo_path, timeout=60.0)
        if fetch.returncode != 0:
            output = ((fetch.stdout or "") + (fetch.stderr or "")).strip()
            return {"success": False, "output": output, "error": output or "git fetch failed"}

        ref, ref_error = resolve_update_ref(repo_path)
        if ref is None:
            return {"success": False, "output": "", "error": ref_error}

        target = rev_parse(repo_path, ref)
        if not target:
            return {"success": False, "output": "", "error": f"Не удалось определить коммит {ref}", "method": "fast-forward"}
        signature_error = _verify_update_commit(repo_path, target)
        if signature_error:
            return {"success": False, "output": "", "error": signature_error, "method": "fast-forward"}

        before = rev_parse(repo_path, "HEAD")
        if ahead_count(repo_path, target) > 0:
            refusal = _free_space_error(repo_path) or (prepare(target) if prepare else None)
            if refusal:
                return {"success": False, "output": "", "error": refusal, "method": "fast-forward"}
            if _working_tree_clean(repo_path):
                _state_file(repo_path, "switching").write_text(f"{target}\n", encoding="utf-8")
        result = _switch_code(repo_path, ref, target, before)
        if result["success"] and result["updated"] and before and not pending_update_path(repo_path).is_file():
            # An unfinished update keeps the last version that worked.
            _state_file(repo_path, "previous").write_text(f"{before}\n", encoding="utf-8")
        restore_error = _restore_interrupted_switch(repo_path)
        if restore_error:
            result["error"] = restore_error
        return result
    except subprocess.TimeoutExpired:
        return {"success": False, "output": "", "error": _restore_after_failure(repo_path) or "Таймаут git pull"}
    except OSError as exc:
        return {"success": False, "output": "", "error": str(exc)}


def _restore_after_failure(repo_path: Path) -> str | None:
    try:
        return _restore_interrupted_switch(repo_path)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Таймаут git pull, прежние файлы не проверены: {exc}"


def _switch_code(repo_path: Path, ref: str, target: str, before: str) -> dict[str, Any]:
    switching = _state_file(repo_path, "switching").is_file()
    result = _git_run(["merge", "--ff-only", target], repo_path)
    output = ((result.stdout or "") + (result.stderr or "")).strip()
    if result.returncode == 0:
        after = rev_parse(repo_path, "HEAD")
        updated = (not before) or (before != after)
        combined = "\n".join(part for part in (output, f"Коммит: {target}") if part)
        return {
            "success": True,
            "output": combined,
            "error": None,
            "method": "fast-forward",
            "updated": updated,
        }

    # After force-push on origin the node copy may diverge while the tree is still clean.
    if _working_tree_clean(repo_path):
        unpushed = _unpushed_commit_count(repo_path, ref)
        if unpushed != 0:
            return {
                "success": False,
                "output": output,
                "error": _unpushed_commits_error(unpushed, ref),
                "method": "fast-forward",
            }
        reset = _git_run(["reset", "--hard", target], repo_path)
        reset_output = ((reset.stdout or "") + (reset.stderr or "")).strip()
        if reset.returncode == 0:
            combined = "\n".join(
                part
                for part in (
                    output,
                    f"История переписана: reset --hard {ref}",
                    f"Коммит: {target}",
                    reset_output,
                )
                if part
            )
            return {
                "success": True,
                "output": combined.strip(),
                "error": None,
                "method": "reset",
                "updated": (not before) or (before != target),
            }
        output = "\n".join(part for part in (output, reset_output) if part).strip()

    return {
        "success": False,
        "output": output,
        "error": (None if switching else _local_edits_error(repo_path)) or output or "git pull failed",
        "method": "fast-forward",
    }


def _pip_install(repo_root: Path) -> dict[str, Any]:
    venv_pip = repo_root / "backend" / ".venv" / "bin" / "pip"
    req = repo_root / "backend" / "requirements.txt"
    if not venv_pip.is_file() or not req.is_file():
        return {"skipped": True, "output": ""}
    return _run_pip(venv_pip, req)


def install_target_requirements(repo_root: Path, target: str) -> str | None:
    """Install the packages of ``target`` before its code: a failed pip leaves the old version whole."""
    venv_pip = repo_root / "backend" / ".venv" / "bin" / "pip"
    requirements = _git_run(["show", f"{target}:backend/requirements.txt"], repo_root, timeout=30.0)
    if not venv_pip.is_file() or requirements.returncode != 0:
        return None
    with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8") as handle:
        handle.write(requirements.stdout)
        handle.flush()
        result = _run_pip(venv_pip, Path(handle.name))
    if result["success"]:
        return None
    return (
        "Не удалось установить зависимости новой версии (pip install), обновление не начато, код прежний. "
        f"Проверьте сеть до PyPI и свободное место, затем повторите. {result['output'][-500:]}"
    ).strip()


def _run_pip(venv_pip: Path, req: Path) -> dict[str, Any]:
    try:
        result = subprocess.run(
            [str(venv_pip), "install", "-q", "-r", str(req)],
            capture_output=True,
            text=True,
            timeout=300.0,
            check=False,
        )
        output = (result.stdout or "") + (result.stderr or "")
        return {"skipped": False, "success": result.returncode == 0, "output": output.strip()}
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"skipped": False, "success": False, "output": str(exc)}


def _restart_log_path(repo_root: Path) -> Path:
    state = os.environ.get("NODE_AGENT_STATE_DIR")
    if state:
        return Path(state) / "logs" / "update-restart.log"
    return repo_root / ".runtime" / "node" / "logs" / "update-restart.log"


def append_restart_log(log_path: Path, message: str) -> None:
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}] {message}\n")
    except OSError:
        pass


def systemd_unit_installed(unit: str) -> bool:
    try:
        result = subprocess.run(
            ["systemctl", "cat", unit],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def systemd_restart(unit: str, log_path: Path) -> dict[str, Any]:
    """Restart a systemd unit, report the result and append it to ``log_path``."""
    if not systemd_unit_installed(unit):
        message = f"Unit {unit} не установлен — systemctl restart недоступен"
        append_restart_log(log_path, message)
        return {"method": "none", "success": False, "output": "", "error": message}

    try:
        result = subprocess.run(
            ["systemctl", "restart", unit],
            capture_output=True,
            text=True,
            timeout=180.0,
            check=False,
        )
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        success = result.returncode == 0
        append_restart_log(
            log_path,
            f"systemctl restart {unit}: rc={result.returncode}"
            + (f" — {output}" if output else ""),
        )
        return {
            "method": "systemd",
            "success": success,
            "output": output,
            "error": None if success else output or f"systemctl restart {unit} failed",
        }
    except (subprocess.TimeoutExpired, OSError) as exc:
        append_restart_log(log_path, f"systemctl restart {unit}: {exc}")
        return {"method": "systemd", "success": False, "output": "", "error": str(exc)}


def schedule_restart(
    unit: str,
    log_path: Path,
    delay_seconds: float,
    guard: Callable[[], AbstractContextManager[None]] = nullcontext,
) -> None:
    def _restart() -> None:
        with guard():
            systemd_restart(unit, log_path)

    timer = threading.Timer(delay_seconds, _restart)
    timer.daemon = True
    timer.start()



# Set by the node agent: systemd kills the scripts of a running operation together with the agent.
agent_restart_guard: Callable[[], AbstractContextManager[None]] = nullcontext


def schedule_agent_restart(repo_root: Path, *, delay_seconds: float = 1.5) -> None:
    schedule_restart(SYSTEMD_UNIT, _restart_log_path(repo_root), delay_seconds, agent_restart_guard)


# The commit this agent process was started from: the code on disk may already be newer.
_running_commit = ""


def remember_running_commit(repo_root: Path | None) -> None:
    global _running_commit
    _running_commit = rev_parse(repo_root, "HEAD") if repo_root else ""


def _runs_older_code(repo_root: Path) -> bool:
    return bool(_running_commit) and rev_parse(repo_root, "HEAD") not in ("", _running_commit)


def check_agent_updates(*, repo_root: Path | None = None) -> dict[str, Any]:
    repo_root = repo_root or resolve_repo_root()
    if not repo_root:
        return {"agent": {"error": "Репозиторий панели не найден", "updates_available": False}}
    status = check_git_updates(repo_root)
    if not status.get("error") and _runs_older_code(repo_root):
        # The new code is on disk, but the agent still runs the old one: an update restarts it.
        status["updates_available"] = True
        status["local_hash"] = _running_commit[:12]
        status["commits_behind"] = max(1, status["commits_behind"] + _commits_since_start(repo_root))
    return {"agent": status}


def _commits_since_start(repo_root: Path) -> int:
    result = _git_run(["rev-list", "--count", f"{_running_commit}..HEAD"], repo_root, timeout=15.0)
    text = (result.stdout or "").strip()
    return int(text) if result.returncode == 0 and text.isdigit() else 0


def missing_mtls_files_for_restart() -> list[str]:
    from app.services.node_agent_env import missing_mtls_files, resolve_node_agent_env_file

    return missing_mtls_files(resolve_node_agent_env_file())


def _pull_and_restart(
    repo_root: Path, detail: dict[str, Any], messages: list[str], errors: list[str]
) -> tuple[bool, bool]:
    """Returns (updated, restarting)."""
    from app.services.systemd_refresh import refresh_installed_systemd_units

    pull = git_pull(repo_root, lambda target: install_target_requirements(repo_root, target))
    detail["agent_pull"] = pull
    if not pull["success"]:
        errors.append(pull.get("error") or "Ошибка git pull node agent")
        return False, False
    switched = pull.get("updated", True)
    if switched and (repo_root / "frontend" / "dist").is_dir():
        # A panel on this server shares the code: its interface is still to be updated.
        mark_update_pending(repo_root)
    if not switched and not _runs_older_code(repo_root):
        messages.append("Node agent уже на актуальной версии")
        return False, False
    pip = _pip_install(repo_root)
    detail["pip"] = pip
    if pip.get("success") is False:
        # The new code may need a package that is not installed yet: restarting here
        # loops the unit on a failed import until the agent is offline.
        errors.append(
            "Обновление node agent отменено: не удалось установить зависимости backend/requirements.txt "
            "(pip install). Работающий агент не тронут — проверьте сеть до PyPI и свободное место, "
            "затем повторите обновление."
        )
        return True, False
    # Rewrite unit before restart: a unit with legacy ExecStart=…/start_node_agent.sh no longer boots.
    systemd_refresh = refresh_installed_systemd_units(repo_root, panel=False, node=True)
    detail["systemd_refresh"] = systemd_refresh
    if not systemd_refresh.get("success"):
        messages.append(
            "Предупреждение systemd: " + (systemd_refresh.get("error") or "не удалось обновить unit node")
        )
    messages.append("Node agent обновлён, перезапуск через несколько секунд")
    schedule_agent_restart(repo_root)
    return True, True


def apply_node_update(
    *,
    agent_version: str | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    from app.services.node_health import NODE_AGENT_VERSION

    agent_version = agent_version or NODE_AGENT_VERSION
    repo_root = repo_root or resolve_repo_root()

    before = {"agent_version": agent_version}
    detail: dict[str, Any] = {}
    messages: list[str] = []
    errors: list[str] = []
    restarting = False
    updated = False

    missing_mtls = missing_mtls_files_for_restart()
    if not repo_root:
        errors.append("Репозиторий панели (node agent) не найден")
    elif missing_mtls:
        errors.append(
            "Обновление node agent отменено: mTLS включён (NODE_AGENT_MTLS_ENABLED=true), сертификатов нет: "
            + ", ".join(missing_mtls)
            + ". После перезапуска агент без них не запустится. Верните файлы в /etc/adminpanelaz/mtls "
            "или выключите mTLS в backend/node_agent.env, затем повторите обновление. Работающий агент не тронут."
        )
    else:
        try:
            with update_lock(repo_root):
                updated, restarting = _pull_and_restart(repo_root, detail, messages, errors)
        except RuntimeError as exc:
            errors.append(str(exc))

    after_agent_version = before["agent_version"]
    if not errors and updated:
        after_agent_version = agent_version

    success = not errors
    message = "; ".join(messages) if messages else ("Обновление не выполнено" if errors else "Нечего обновлять")

    return {
        "success": success,
        "updated": updated,
        "message": message,
        "errors": errors,
        "restarting": restarting,
        "before": before,
        "after": {"agent_version": after_agent_version},
        "detail": detail,
    }
