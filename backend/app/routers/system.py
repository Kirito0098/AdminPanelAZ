import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import SessionLocal, get_db
from app.models import User
from app.schemas import (
    LatestChangelogResponse,
    MessageResponse,
    ServerConfigApplyRequest,
    SystemRebuildRequest,
    SystemUpdateRequest,
)
from app.services.action_log import log_action
from app.services import server_config
from app.services.background_tasks import background_task_service
from app.services.changelog_remote import build_changelog_response, fetch_remote_changelog_content
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.system_update import schedule_controller_restart
from app.services.task_conflicts import conflict_response, panel_ops_lock

router = APIRouter(prefix="/system", tags=["system"])
APP_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = APP_ROOT.parent
_CHANGELOG_CACHE: dict = {"content": None, "source": None, "expires": 0.0}
# git fetch идёт до 30 с и на вкладке обновлений делался на каждый запрос.
_UPDATE_STATUS_CACHE: dict = {"payload": None, "expires": 0.0}
_UPDATE_STATUS_TTL_SECONDS = 600.0


def _cached_git_update_status(repo_root: Path, *, force: bool = False) -> dict:
    now = time.monotonic()
    if (
        not force
        and _UPDATE_STATUS_CACHE["payload"] is not None
        and now < _UPDATE_STATUS_CACHE["expires"]
    ):
        return _UPDATE_STATUS_CACHE["payload"]
    payload = _git_update_status(repo_root)
    _UPDATE_STATUS_CACHE["payload"] = payload
    _UPDATE_STATUS_CACHE["expires"] = now + _UPDATE_STATUS_TTL_SECONDS
    return payload


def _repo_root() -> Path:
    from app.services.node_update import resolve_repo_root

    return resolve_repo_root(PROJECT_ROOT) or PROJECT_ROOT


def _git_update_status(repo_root: Path) -> dict:
    from app.services.node_update import resolve_update_ref

    try:
        subprocess.run(["git", "fetch", "origin"], cwd=repo_root, capture_output=True, timeout=30, check=False)
        ref, ref_error = resolve_update_ref(repo_root)
        if ref is None:
            return {"error": ref_error, "updates_available": False}
        local = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True, text=True, check=False, timeout=30
        )
        remote = subprocess.run(
            ["git", "rev-parse", ref], cwd=repo_root, capture_output=True, text=True, check=False, timeout=30
        )
        local_hash = local.stdout.strip()
        remote_hash = remote.stdout.strip()
        behind = 0
        if local_hash and remote_hash and local_hash != remote_hash:
            count = subprocess.run(
                ["git", "rev-list", "--count", f"{local_hash}..{remote_hash}"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            behind = int(count.stdout.strip() or "0")
        payload = {
            "local_hash": local_hash[:8] if local_hash else None,
            "remote_hash": remote_hash[:8] if remote_hash else None,
            "updates_available": behind > 0,
            "commits_behind": behind,
        }
        if behind > 0:
            # Предпроверка до нажатия «Применить»: есть ли готовый интерфейс и хватит ли RAM на сборку.
            from app.services.system_update import update_frontend_preflight

            try:
                preflight = update_frontend_preflight(repo_root, fetch=False)
            except Exception as exc:  # noqa: BLE001 - статус обновлений не должен падать из-за проверки
                preflight = {"blocked": False, "reason": str(exc)}
            artifact = preflight.get("artifact") or {}
            payload["frontend_artifact_ready"] = bool(artifact.get("ready"))
            payload["frontend_artifact_status"] = artifact.get("status")
            payload["frontend_artifact_reason"] = preflight.get("reason")
            payload["local_build_risky"] = bool(preflight.get("local_build_risky"))
        return payload
    except Exception as exc:
        return {"error": str(exc), "updates_available": False}


@router.get("/updates")
def check_updates(force: bool = False, _: User = Depends(require_admin)):
    return _cached_git_update_status(_repo_root(), force=force)


@router.get("/latest-changelog", response_model=LatestChangelogResponse)
def latest_changelog(_: User = Depends(require_admin)):
    now = time.monotonic()
    repo_root = _repo_root()
    status_payload = _cached_git_update_status(repo_root)
    updates_available = bool(status_payload.get("updates_available"))

    content = _CHANGELOG_CACHE["content"]
    source = _CHANGELOG_CACHE["source"]
    if content is None or now >= _CHANGELOG_CACHE["expires"]:
        try:
            content, source = fetch_remote_changelog_content(repo_root)
            _CHANGELOG_CACHE["content"] = content
            _CHANGELOG_CACHE["source"] = source
            _CHANGELOG_CACHE["expires"] = now + 600
        except Exception as exc:
            return LatestChangelogResponse(success=False, message=f"Не удалось загрузить CHANGELOG: {exc}")

    payload = build_changelog_response(content, updates_available=updates_available, source=source or "")
    return LatestChangelogResponse(**payload)


# Update and rebuild restart the panel and with it the server-config script mid-write, so none of them overlap.
def _busy_conflict() -> JSONResponse | None:
    return conflict_response()


@router.post("/update", status_code=status.HTTP_202_ACCEPTED)
def apply_update(
    payload: SystemUpdateRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    allow_local_build = bool(payload.allow_local_build) if payload else False

    def _callable(progress_updater=None):
        return background_task_service.task_update_system(
            progress_updater,
            allow_local_build=allow_local_build,
        )

    with panel_ops_lock(db):
        if conflict := _busy_conflict():
            return conflict
        task = background_task_service.enqueue_background_task(
            "update_system",
            _callable,
            created_by_username=user.username,
            queued_message="Обновление системы поставлено в очередь",
        )

    log_action(
        db,
        action="system_update_queued",
        user_id=user.id,
        username=user.username,
        details=f"task_id={task.id}",
    )

    return background_task_service.build_accepted_payload(task, "Обновление системы запущено в фоне.")


@router.get("/update/server-config")
def server_config_preview(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        return server_config.preview(db)
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": f"Не удалось проверить сервер: {exc}"},
        )


@router.post("/update/server-config", status_code=status.HTTP_202_ACCEPTED)
def server_config_apply(
    payload: ServerConfigApplyRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        steps = server_config.validate_steps(payload.steps)
    except ValueError as exc:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(exc)})
    user_id, username = user.id, user.username
    steps_label = ",".join(steps)

    def _callable(progress_updater=None):
        result = server_config.apply(steps, progress_updater)
        errors = sum(row["status"] == "ошибка" for row in result["rows"])
        with SessionLocal() as log_db:
            log_action(
                log_db,
                action="server_config_done",
                user_id=user_id,
                username=username,
                details=f"errors={errors} steps={steps_label}",
            )
        return result

    with panel_ops_lock(db):
        if conflict := _busy_conflict():
            return conflict
        task = background_task_service.enqueue_background_task(
            "server_config",
            _callable,
            created_by_username=username,
            queued_message="Обновление настроек сервера поставлено в очередь",
        )
    log_action(
        db,
        action="server_config_queued",
        user_id=user_id,
        username=username,
        details=f"task_id={task.id} steps={steps_label}",
    )
    return background_task_service.build_accepted_payload(task, "Настройки сервера обновляются в фоне.")


@router.get("/rebuild/preflight")
def rebuild_preflight(_: User = Depends(require_admin)):
    from app.services.system_update import local_build_memory

    memory = local_build_memory()
    return {
        "local_build_risky": bool(memory["risky"]),
        "mem_total_kb": memory["mem_total_kb"],
        "swap_total_kb": memory["swap_total_kb"],
    }


@router.post("/rebuild", status_code=status.HTTP_202_ACCEPTED)
def rebuild_panel(
    payload: SystemRebuildRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    if not get_feature_service().is_enabled("panel_ops"):
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={
                "detail": module_disabled_message("panel_ops"),
                "success": False,
                "message": module_disabled_message("panel_ops"),
            },
        )
    allow_local_build = bool(payload.allow_local_build) if payload else False

    def _callable(progress_updater=None):
        return background_task_service.task_rebuild_frontend(
            progress_updater,
            allow_local_build=allow_local_build,
        )

    with panel_ops_lock(db):
        if conflict := _busy_conflict():
            return conflict
        task = background_task_service.enqueue_background_task(
            "rebuild_frontend",
            _callable,
            created_by_username=user.username,
            queued_message="Пересборка frontend поставлена в очередь",
        )

    log_action(
        db,
        action="system_rebuild_queued",
        user_id=user.id,
        username=user.username,
        details=f"task_id={task.id}",
    )

    return background_task_service.build_accepted_payload(task, "Пересборка frontend запущена в фоне.")


@router.post("/restart", response_model=MessageResponse)
def restart_panel(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    with panel_ops_lock(db):
        if conflict := _busy_conflict():
            return conflict
        schedule_controller_restart(_repo_root())
    log_action(
        db,
        action="system_restart",
        user_id=user.id,
        username=user.username,
        details="scheduled",
    )
    return MessageResponse(message="Перезапуск панели запланирован через несколько секунд")
