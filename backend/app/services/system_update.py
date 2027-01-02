"""Git-based self-update for AdminPanelAZ controller (UI «Обновления»)."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import stat
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from app.services.node_update import (
    git_pull,
    install_target_requirements,
    mark_update_pending,
    missing_mtls_files_for_restart,
    pending_update_path,
    resolve_repo_root,
    schedule_restart,
    systemd_restart,
    systemd_unit_installed,
)
from app.services.systemd_refresh import refresh_installed_systemd_units

SYSTEMD_UNIT = "adminpanelaz"
ProgressCallback = Callable[[int, str], None] | None

PIP_TIMEOUT = 300.0
NPM_INSTALL_TIMEOUT = 600.0
NPM_BUILD_TIMEOUT = 900.0
# Скрипт сам ждёт свежую сборку до 4 минут, а без связи с GitHub выходит сразу (FRONTEND_ARTIFACT_ATTEMPTS × FRONTEND_ARTIFACT_RETRY_DELAY).
FRONTEND_ARTIFACT_TIMEOUT = 300.0
# Проверка ассета до изменений: один HEAD-запрос, без скачивания.
FRONTEND_ARTIFACT_PROBE_TIMEOUT = 10.0
FRONTEND_BUILDS_CHANNEL = "frontend-builds"
# Ниже этого RAM+swap vite обычно падает с JavaScript heap out of memory (2 GiB).
FRONTEND_MIN_TOTAL_KB = 2 * 1024 * 1024
LOW_MEMORY_BUILD_ERROR = (
    "На сервере мало RAM/swap: локальная сборка интерфейса может упасть (JavaScript heap out of memory). "
    "Дождитесь готовой сборки из GitHub или разрешите локальную сборку осознанно."
)
# Тот же минимум, что NODE_MIN_MAJOR в scripts/node-runtime.sh.
NODE_MIN_MAJOR = 22
NODE_VERSION_TIMEOUT = 10.0
RESTART_DELAY_SECONDS = 2.0
UPDATE_INCOMPLETE_ERROR = (
    "Установка обновления не завершена. В разделе «Обновление» нажмите «Завершить обновление» "
    "или выполните sudo adminpanelaz --update на сервере."
)


def _noop_progress(_percent: int, _stage: str) -> None:
    return None


def ensure_backend_data_dirs(repo_root: Path) -> None:
    backend_data = repo_root / "backend" / "data"
    for relative in ("", "cidr", "cidr/list", "cidr/staging"):
        (backend_data / relative).mkdir(parents=True, exist_ok=True)


def _run_command(
    args: list[str],
    *,
    cwd: Path,
    timeout: float,
    label: str,
) -> dict[str, Any]:
    try:
        result = subprocess.run(
            args,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        success = result.returncode == 0
        return {
            "success": success,
            "returncode": result.returncode,
            "output": output,
            "error": None if success else output or f"{label} failed (exit {result.returncode})",
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "returncode": None, "output": "", "error": f"Таймаут: {label}"}
    except OSError as exc:
        return {"success": False, "returncode": None, "output": "", "error": str(exc)}


def local_build_node_error() -> str | None:
    """Почему интерфейс нельзя собрать на сервере: нет npm, нет Node.js или он старый. None — можно.

    Node.js ставит только обновление из терминала: здесь менять пакеты системы нельзя.
    """
    hint = "Выполните на сервере: sudo ./install.sh --update — Node.js установится сам"
    if shutil.which("npm") is None or shutil.which("node") is None:
        return f"Для сборки интерфейса нужен Node.js {NODE_MIN_MAJOR}+ с npm, на сервере его нет. {hint}"
    result = _run_command(["node", "-v"], cwd=Path("/"), timeout=NODE_VERSION_TIMEOUT, label="node -v")
    version = str(result.get("output") or "").strip()
    major = version.removeprefix("v").split(".", 1)[0]
    if result["success"] and major.isdigit() and int(major) >= NODE_MIN_MAJOR:
        return None
    return f"Для сборки интерфейса нужен Node.js {NODE_MIN_MAJOR}+, на сервере {version or 'неизвестная версия'}. {hint}"


def _node_error_result(error: str) -> dict[str, Any]:
    return {"success": False, "skipped": False, "returncode": None, "output": "", "error": error}


def install_backend_requirements(repo_root: Path) -> dict[str, Any]:
    venv_pip = repo_root / "backend" / ".venv" / "bin" / "pip"
    requirements = repo_root / "backend" / "requirements.txt"
    if not venv_pip.is_file() or not requirements.is_file():
        return {"skipped": True, "success": True, "output": "backend/.venv или requirements.txt не найдены"}
    result = _run_command(
        [str(venv_pip), "install", "-q", "-r", str(requirements)],
        cwd=repo_root,
        timeout=PIP_TIMEOUT,
        label="pip install",
    )
    result["skipped"] = False
    return result


def install_frontend_requirements(repo_root: Path) -> dict[str, Any]:
    frontend_dir = repo_root / "frontend"
    package_json = frontend_dir / "package.json"
    if not package_json.is_file():
        return {"skipped": True, "success": True, "output": "frontend/package.json не найден"}
    reused = frontend_build_reused(repo_root)
    if reused:
        return {"skipped": True, "success": True, "output": f"{reused} — npm ci пропущен"}
    node_error = local_build_node_error()
    if node_error:
        return _node_error_result(node_error)
    result = _run_command(
        ["npm", "ci"],
        cwd=frontend_dir,
        timeout=NPM_INSTALL_TIMEOUT,
        label="npm ci",
    )
    result["skipped"] = False
    return result


def build_frontend(repo_root: Path, *, force: bool = False, allow_low_memory: bool = False) -> dict[str, Any]:
    """Собрать интерфейс на сервере; без allow_low_memory отказ, если RAM+swap меньше порога."""
    frontend_dir = repo_root / "frontend"
    package_json = frontend_dir / "package.json"
    if not package_json.is_file():
        return {"skipped": True, "success": True, "output": "frontend/package.json не найден"}
    if not force:
        reused = frontend_build_reused(repo_root)
        if reused:
            return {"skipped": True, "success": True, "output": f"{reused} — npm run build:all пропущен"}
    memory = local_build_memory()
    if memory["risky"] and not allow_low_memory:
        return {
            "success": False,
            "skipped": False,
            "returncode": None,
            "output": "",
            "error": LOW_MEMORY_BUILD_ERROR,
            "memory": memory,
        }
    node_error = local_build_node_error()
    if node_error:
        return _node_error_result(node_error)
    result = _run_command(
        ["npm", "run", "build:all"],
        cwd=frontend_dir,
        timeout=NPM_BUILD_TIMEOUT,
        label="npm run build:all",
    )
    # Собрали на месте — метка CI больше не описывает dist.
    (frontend_dir / "dist" / ".build-info.json").unlink(missing_ok=True)
    result["skipped"] = False
    return result


def install_frontend_artifact(repo_root: Path, *, reuse_local: bool = True) -> dict[str, Any]:
    """Готовый интерфейс из GitHub (канал frontend-builds) без npm на сервере.

    Коды scripts/panel-frontend-deploy.sh: 0 — поставлено, 3 — сборки нет,
    4 — канал недоступен, 1 — не прошло проверку. reuse_local=False — переустановить,
    даже если dist уже помечен текущим коммитом (кнопка «Переустановить интерфейс»).
    """
    script = repo_root / "scripts" / "panel-frontend-deploy.sh"
    if not script.is_file():
        return {"skipped": True, "success": False, "returncode": None, "output": "scripts/panel-frontend-deploy.sh не найден"}
    head = _git_head(repo_root)
    if not head:
        return {"skipped": True, "success": False, "returncode": None, "output": "не удалось определить коммит HEAD"}
    if reuse_local:
        reused = frontend_build_reused(repo_root)
        if reused:
            return {"skipped": True, "success": True, "returncode": 0, "output": f"{reused} — загрузка пропущена"}
    result = _run_command(
        ["bash", str(script), "--commit", head, "--dir", str(repo_root), "--no-restart"],
        cwd=repo_root,
        timeout=FRONTEND_ARTIFACT_TIMEOUT,
        label="panel-frontend-deploy.sh",
    )
    result["skipped"] = False
    code = result.get("returncode")
    if code == 0:
        result["output"] = result.get("output") or f"готовый интерфейс поставлен из GitHub (коммит {head[:12]})"
        result["error"] = None
    elif code in (3, 4):
        result["success"] = False
        result["error"] = f"готовой сборки нет (код {code})"
    else:
        result["success"] = False
        result["error"] = f"готовая сборка не прошла проверку (код {code})"
    return result


def _git_head(repo_root: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-c", f"safe.directory={repo_root}", "-C", str(repo_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def frontend_build_reused(repo_root: Path) -> str | None:
    """Интерфейс уже собран для текущего коммита сборкой из CI (frontend/dist/.build-info.json)."""
    frontend_dist = repo_root / "frontend" / "dist"
    if not (frontend_dist / "index.html").is_file():
        return None
    try:
        info = json.loads((frontend_dist / ".build-info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    commit = info.get("commit") if isinstance(info, dict) else None
    head = _git_head(repo_root)
    if not isinstance(commit, str) or not commit or commit != head:
        return None
    return f"интерфейс уже собран для коммита {commit[:12]} (.build-info.json)"


# ---- Предпроверка перед обновлением: готовый интерфейс и запас RAM ----


def _origin_url(repo_root: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return (result.stdout or "").strip() or None


def _github_repo(repo_root: Path) -> str | None:
    """OWNER/REPO из origin, только github.com: у зеркал канала сборок нет."""
    url = _origin_url(repo_root)
    if not url:
        return None
    for prefix in ("https://github.com/", "ssh://git@github.com/", "git@github.com:"):
        if url.startswith(prefix):
            url = url.removeprefix(prefix)
            break
    else:
        return None
    url = url.removesuffix(".git").rstrip("/")
    return url if url.count("/") == 1 and all(part for part in url.split("/")) else None


def _http_status(url: str, *, timeout: float = FRONTEND_ARTIFACT_PROBE_TIMEOUT) -> int | None:
    """HTTP-код HEAD-запроса; None — сеть/канал недоступны."""
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(getattr(response, "status", response.getcode()))
    except urllib.error.HTTPError as exc:
        return int(exc.code)
    except (urllib.error.URLError, OSError, ValueError):
        return None


def frontend_artifact_status(repo_root: Path, commit: str) -> dict[str, Any]:
    """Готовый интерфейс канала frontend-builds: ready | missing | unavailable | unmanaged."""
    repo = _github_repo(repo_root)
    if not repo:
        return {"status": "unmanaged", "ready": False, "reason": "origin не на github.com — готовых сборок нет"}
    base = (
        f"https://github.com/{repo}/releases/download/{FRONTEND_BUILDS_CHANNEL}"
        f"/adminpanelaz-frontend-{commit}.tar.gz"
    )
    code = _http_status(base)
    if code == 404:
        return {"status": "missing", "ready": False, "reason": f"готовой сборки для {commit[:12]} нет на GitHub"}
    if code is None or not 200 <= code < 300:
        return {"status": "unavailable", "ready": False, "reason": "GitHub-канал сборок интерфейса недоступен"}
    sha_code = _http_status(f"{base}.sha256")
    if sha_code is None or not 200 <= sha_code < 300:
        return {"status": "missing", "ready": False, "reason": f"у сборки для {commit[:12]} нет .sha256"}
    return {"status": "ready", "ready": True, "reason": f"готовая сборка для {commit[:12]} есть на GitHub"}


def local_build_memory(
    meminfo: Path = Path("/proc/meminfo"),
    swaps: Path = Path("/proc/swaps"),
) -> dict[str, Any]:
    """RAM+swap сервера: risky=True, когда локальная сборка vite может упасть по памяти."""
    try:
        mem_total = 0
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                mem_total = int(line.split()[1])
                break
    except (OSError, ValueError, IndexError):
        return {"risky": False, "mem_total_kb": None, "swap_total_kb": None}
    swap_total = 0
    try:
        for line in swaps.read_text(encoding="utf-8").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 3:
                swap_total += int(parts[2])
    except (OSError, ValueError):
        swap_total = 0
    return {
        "risky": (mem_total + swap_total) < FRONTEND_MIN_TOTAL_KB,
        "mem_total_kb": mem_total,
        "swap_total_kb": swap_total,
    }


def update_frontend_preflight(
    repo_root: Path,
    *,
    allow_local_build: bool = False,
    fetch: bool = True,
) -> dict[str, Any]:
    """Проверка до git pull: есть ли готовый интерфейс для целевого коммита.

    blocked=True — обновление начинать нельзя: на диске ещё ничего не изменено.
    unmanaged (origin не на GitHub) сам по себе не блокирует: там сборка на сервере — единственный путь.
    """
    frontend = repo_root / "frontend"
    if not (frontend / "package.json").is_file() or not (frontend / "dist").is_dir():
        return {"blocked": False, "reason": "интерфейс здесь не собирается"}

    from app.services.node_update import fetch_remote, resolve_update_ref, rev_parse

    if not _origin_url(repo_root):
        return {
            "blocked": False,
            "reason": "origin не настроен — проверка канала пропущена",
            "artifact": {"status": "unmanaged", "ready": False, "reason": "origin не настроен"},
        }
    if fetch and not fetch_remote(repo_root):
        return {"blocked": True, "reason": "git fetch не удался — обновление не начато"}
    ref, ref_error = resolve_update_ref(repo_root)
    if ref is None:
        return {"blocked": True, "reason": ref_error or "не удалось определить ветку обновления"}
    target = rev_parse(repo_root, ref)
    if not target:
        return {"blocked": True, "reason": f"не удалось определить коммит {ref}"}
    if target == _git_head(repo_root):
        reused = frontend_build_reused(repo_root)
        if reused:
            return {"blocked": False, "ready": True, "reason": reused, "commit": target}

    artifact = frontend_artifact_status(repo_root, target)
    memory = local_build_memory()
    result: dict[str, Any] = {
        "blocked": False,
        "commit": target,
        "artifact": artifact,
        "local_build_risky": memory["risky"],
        "memory": memory,
        "reason": artifact["reason"],
    }
    if artifact["ready"]:
        return result
    if artifact["status"] == "unmanaged" or allow_local_build:
        # Собирать придётся здесь: без Node.js панель осталась бы на новом коде со старым интерфейсом.
        node_error = local_build_node_error()
        if node_error:
            result["blocked"] = True
            result["reason"] = node_error
        return result
    result["blocked"] = True
    if memory["risky"]:
        result["reason"] = f"{artifact['reason']}; на сервере мало RAM/swap — сборка может упасть"
    return result


def update_incomplete(repo_root: Path) -> bool:
    """The code was switched to a new commit, but dependencies or the interface were not updated."""
    return pending_update_path(repo_root).is_file()


def cached_update_status(repo_root: Path, check: Callable[[Path], dict], *, force: bool) -> dict:
    """Share one check across workers, including simultaneous forced requests.

    Lock the cache file itself, never replace its inode. No DB transaction spans Git or HTTP.
    A worker that died mid-write leaves an invalid cache, not a held lock.
    """
    requested = time.time_ns()
    path = repo_root / ".git" / "adminpanelaz-update-status.json"
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError as exc:
        return {"updates_available": False, "error": f"Не удалось открыть кеш проверки обновлений: {exc}"}
    metadata = os.fstat(fd)
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or metadata.st_uid != os.geteuid():
        os.close(fd)
        return {"updates_available": False, "error": "Недопустимый файл кеша проверки обновлений"}
    with os.fdopen(fd, "r+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            cached = json.load(handle)
        except ValueError:
            cached = None
        if isinstance(cached, dict) and isinstance(cached.get("payload"), dict):
            payload = cached["payload"]
            checked = cached.get("checked_ns")
            ttl = 60 if payload.get("error") else 600
            if (
                isinstance(checked, int)
                and 0 <= time.time_ns() - checked < ttl * 1_000_000_000
                and (not force or checked >= requested)
                and payload.get("update_incomplete") == update_incomplete(repo_root)
                and cached.get("head") == _git_head(repo_root)
            ):
                return payload

        payload = check(repo_root)
        head = _git_head(repo_root)
        # A concurrent installer may have moved HEAD during the artifact probe.
        if payload.get("local_hash") and not (head or "").startswith(payload["local_hash"]):
            return {"updates_available": False, "error": "Версия панели изменилась во время проверки. Повторите проверку."}
        handle.seek(0)
        handle.truncate()
        json.dump({"checked_ns": time.time_ns(), "head": head, "payload": payload}, handle)
        return payload


def _restart_log_path(repo_root: Path) -> Path:
    state = os.environ.get("ADMINPANELAZ_STATE_DIR")
    if state:
        return Path(state) / "logs" / "update-restart.log"
    return repo_root / ".runtime" / "logs" / "update-restart.log"


def _systemd_unit_installed(unit: str = SYSTEMD_UNIT) -> bool:
    return systemd_unit_installed(unit)


def restart_controller(repo_root: Path) -> dict[str, Any]:
    """Restart controller after update via systemd."""
    return systemd_restart(SYSTEMD_UNIT, _restart_log_path(repo_root))


def schedule_controller_restart(repo_root: Path, *, delay_seconds: float = RESTART_DELAY_SECONDS) -> None:
    schedule_restart(SYSTEMD_UNIT, _restart_log_path(repo_root), delay_seconds)


def _restart_local_agents(repo_root: Path) -> list[str]:
    """Agents on this server run from the same code; returns what the administrator has to finish."""
    warnings = []
    for unit in ("adminpanelaz-node", "adminpanelaz-proxy"):
        active = _run_command(["systemctl", "is-active", "--quiet", unit], cwd=repo_root, timeout=10.0, label=unit)
        if not active["success"]:
            continue
        if unit == "adminpanelaz-node" and missing_mtls_files_for_restart():
            warnings.append("агент узла не перезапущен: нет его сертификатов mTLS")
            continue
        result = systemd_restart(unit, _restart_log_path(repo_root))
        if not result["success"]:
            warnings.append(f"{unit} не перезапустился")
    return warnings


def _require_step(
    *,
    label: str,
    result: dict[str, Any],
    output_parts: list[str],
    errors: list[str],
) -> bool:
    if result.get("skipped"):
        if result.get("output"):
            output_parts.append(f"[{label}] {result['output']}")
        return True
    if result.get("output"):
        output_parts.append(f"[{label}]\n{result['output']}")
    if result.get("success"):
        return True
    errors.append(result.get("error") or f"Ошибка: {label}")
    return False


def apply_controller_update(
    *,
    repo_root: Path | None = None,
    progress: ProgressCallback = None,
    allow_local_build: bool = False,
) -> dict[str, Any]:
    """Pull main, refresh deps, rebuild frontend, schedule panel restart.

    allow_local_build=False — без готового интерфейса обновление не начинается (кроме зеркал без канала).
    """
    repo_root = repo_root or resolve_repo_root()
    report = progress or _noop_progress
    output_parts: list[str] = []
    errors: list[str] = []
    detail: dict[str, Any] = {}
    restarting = False

    if not repo_root:
        return {
            "success": False,
            "message": "Обновление не выполнено",
            "errors": ["Репозиторий AdminPanelAZ не найден"],
            "output": "",
            "restarting": False,
            "detail": detail,
        }

    report(5, "Обновление: проверка готового интерфейса…")
    preflight = update_frontend_preflight(repo_root, allow_local_build=allow_local_build)
    detail["preflight"] = preflight
    if preflight.get("blocked"):
        reason = str(preflight.get("reason") or "проверка сборки интерфейса не пройдена")
        errors.append(reason)
        output_parts.append(f"[preflight] {reason}")
        return {
            "success": False,
            "message": "Обновление не начато",
            "errors": errors,
            "output": "\n\n".join(output_parts).strip(),
            "restarting": False,
            "detail": detail,
        }
    output_parts.append(f"[preflight] {preflight.get('reason') or 'проверка пройдена'}")

    report(10, "Обновление: git fetch / pull…")


    def prepare(target: str) -> str | None:
        from app.services.backup_operations import create_update_backup

        report(12, "Обновление: резервная копия…")
        try:
            backup = create_update_backup()
        except Exception as exc:  # noqa: BLE001 - any reason cancels the update before the code is switched
            return f"Резервная копия не создана, обновление не начато: {getattr(exc, 'detail', None) or exc}"
        output_parts.append(f"[backup] {backup}")
        report(20, "Обновление: зависимости новой версии…")
        return install_target_requirements(repo_root, target)

    pull = git_pull(repo_root, prepare)
    detail["git_pull"] = pull
    if pull.get("output"):
        output_parts.append(f"[git pull]\n{pull['output']}")
    if not pull.get("success"):
        errors.append(pull.get("error") or "Ошибка git pull")
        return {
            "success": False,
            "message": "Обновление не выполнено",
            "errors": errors,
            "output": "\n\n".join(output_parts).strip(),
            "restarting": False,
            "detail": detail,
        }
    mark_update_pending(repo_root)

    report(25, "Обновление: каталоги данных…")
    ensure_backend_data_dirs(repo_root)
    output_parts.append("[data dirs] backend/data/cidr подготовлены")

    report(35, "Обновление: pip install…")
    pip_result = install_backend_requirements(repo_root)
    detail["pip"] = pip_result
    if not _require_step(label="pip install", result=pip_result, output_parts=output_parts, errors=errors):
        return {
            "success": False,
            "message": "Обновление не выполнено",
            "errors": errors,
            "output": "\n\n".join(output_parts).strip(),
            "restarting": False,
            "detail": detail,
        }

    report(50, "Обновление: готовый интерфейс из GitHub…")
    artifact = install_frontend_artifact(repo_root)
    detail["frontend_artifact"] = artifact
    if artifact.get("success"):
        output_parts.append(f"[frontend] {artifact.get('output') or 'интерфейс уже собран'}")
    else:
        # Канала нет (нет сборки, не GitHub, нет сети) — прежняя сборка на сервере.
        if artifact.get("output") or artifact.get("error"):
            output_parts.append(f"[frontend] {artifact.get('output') or artifact.get('error')}")
        if not allow_local_build and (preflight.get("artifact") or {}).get("status") != "unmanaged":
            reason = str(artifact.get("error") or artifact.get("output") or "готового интерфейса нет")
            errors.append(f"{reason}; сборка на сервере не разрешена")
            return {
                "success": False,
                "message": "Обновление не выполнено",
                "errors": errors,
                "output": "\n\n".join(output_parts).strip(),
                "restarting": False,
                "detail": detail,
            }
        report(55, "Обновление: npm ci…")
        npm_install = install_frontend_requirements(repo_root)
        detail["npm_install"] = npm_install
        if not _require_step(label="npm ci", result=npm_install, output_parts=output_parts, errors=errors):
            return {
                "success": False,
                "message": "Обновление не выполнено",
                "errors": errors,
                "output": "\n\n".join(output_parts).strip(),
                "restarting": False,
                "detail": detail,
            }

        report(70, "Обновление: сборка frontend…")
        npm_build = build_frontend(repo_root, allow_low_memory=allow_local_build)
        detail["npm_build"] = npm_build
        if not _require_step(label="npm run build:all", result=npm_build, output_parts=output_parts, errors=errors):
            return {
                "success": False,
                "message": "Обновление не выполнено",
                "errors": errors,
                "output": "\n\n".join(output_parts).strip(),
                "restarting": False,
                "detail": detail,
            }

    pending_update_path(repo_root).unlink(missing_ok=True)

    # Rewrite units before restart: a unit with legacy ExecStart=…/start.sh no longer boots.
    # Soft-fail: pull/build already succeeded; units on systemd-exec-*.sh restart fine without refresh.
    report(85, "Обновление: systemd units…")
    systemd_refresh = refresh_installed_systemd_units(repo_root, panel=True, node=True)
    detail["systemd_refresh"] = systemd_refresh
    if systemd_refresh.get("output"):
        output_parts.append(f"[systemd]\n{systemd_refresh['output']}")
    warnings: list[str] = []
    if not systemd_refresh.get("success"):
        warnings.append("файлы служб systemd не обновлены, проверьте «Настройки сервера»")
        warn = systemd_refresh.get("error") or "Ошибка обновления systemd units"
        output_parts.append(
            f"[systemd] Предупреждение: {warn}. "
            "Перезапуск всё равно запланирован."
        )

    report(90, "Обновление: перезапуск панели…")
    warnings.extend(_restart_local_agents(repo_root))
    schedule_controller_restart(repo_root)
    restarting = True
    output_parts.append("[restart] Перезапуск adminpanelaz запланирован через несколько секунд")

    report(100, "Обновление завершено")
    return {
        "success": True,
        "message": "Обновление применено, панель перезапускается"
        + (f". Внимание: {'; '.join(warnings)}" if warnings else ""),
        "errors": [],
        "output": "\n\n".join(output_parts).strip(),
        "restarting": restarting,
        "detail": detail,
    }


def apply_controller_rebuild(
    *,
    repo_root: Path | None = None,
    progress: ProgressCallback = None,
    allow_local_build: bool = False,
) -> dict[str, Any]:
    """Переустановить интерфейс (готовый архив из GitHub, иначе npm run build:all) и перезапустить панель.

    allow_local_build=False — на сервере с малым RAM/swap сборка не начинается: понятный отказ
    вместо падения vite по памяти.
    """
    repo_root = repo_root or resolve_repo_root()
    report = progress or _noop_progress
    output_parts: list[str] = []
    errors: list[str] = []
    detail: dict[str, Any] = {}
    restarting = False

    if not repo_root:
        return {
            "success": False,
            "message": "Пересборка не выполнена",
            "errors": ["Репозиторий AdminPanelAZ не найден"],
            "output": "",
            "restarting": False,
            "detail": detail,
        }

    # A console update may have failed between enqueue and acquisition of update_lock.
    if update_incomplete(repo_root):
        return {
            "success": False,
            "message": "Пересборка не выполнена",
            "errors": [UPDATE_INCOMPLETE_ERROR],
            "output": "",
            "restarting": False,
            "detail": detail,
        }

    report(15, "Переустановка: готовый интерфейс из GitHub…")
    artifact = install_frontend_artifact(repo_root, reuse_local=False)
    detail["frontend_artifact"] = artifact
    if artifact.get("success"):
        output_parts.append(f"[frontend] {artifact.get('output') or 'интерфейс переустановлен из GitHub'}")
    else:
        if artifact.get("output") or artifact.get("error"):
            output_parts.append(f"[frontend] {artifact.get('output') or artifact.get('error')} — сборка на сервере")
        report(30, "Переустановка: сборка frontend…")
        npm_build = build_frontend(repo_root, force=True, allow_low_memory=allow_local_build)
        detail["npm_build"] = npm_build
        if not _require_step(label="npm run build:all", result=npm_build, output_parts=output_parts, errors=errors):
            return {
                "success": False,
                "message": "Пересборка не выполнена",
                "errors": errors,
                "output": "\n\n".join(output_parts).strip(),
                "restarting": False,
                "detail": detail,
            }

    report(90, "Пересборка: перезапуск панели…")
    schedule_controller_restart(repo_root)
    restarting = True
    output_parts.append("[restart] Перезапуск adminpanelaz запланирован через несколько секунд")

    report(100, "Переустановка завершена")
    return {
        "success": True,
        "message": "Интерфейс переустановлен, панель перезапускается",
        "errors": [],
        "output": "\n\n".join(output_parts).strip(),
        "restarting": restarting,
        "detail": detail,
    }
