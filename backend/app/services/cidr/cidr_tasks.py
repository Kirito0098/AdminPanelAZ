"""Thin wrapper over BackgroundTaskService for CIDR pipeline tasks."""

import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import HTTPException

from app.cidr_database import resolve_cidr_db_path
from app.services.antizapret_settings import setup_file_lock
from app.services.background_tasks import background_task_service
from app.services.expected_node import work_node_id

CIDR_TASK_RETENTION = timedelta(hours=2)

ACTIVE_PIPELINE_TASK_TYPES = (
    "cidr_db_refresh",
    "cidr_db_refresh_dry_run",
    "cidr_db_snapshot",
    "antifilter_refresh",
    "cidr_generate_from_db",
    "cidr_estimate_from_db",
    "cidr_deploy",
    "cidr_rollback",
)

# These write to the node the admin has open; the rest only touch the shared CIDR database.
_NODE_TASK_TYPES = {"cidr_generate_from_db", "cidr_deploy", "cidr_rollback"}

CIDR_TASK_CANCELLED_MESSAGE = "Операция отменена: превышено время выполнения"

# Serializes "pipeline is idle" check with task creation: two tabs can otherwise
# both pass the check and start two pipelines. The file lock covers other panel processes.
_PIPELINE_LOCK = threading.Lock()

# Cooperative cancel flags: a stale task keeps writing until the runner notices.
_CANCEL_LOCK = threading.Lock()
_CANCEL_REQUESTED: set[str] = set()


class CidrTaskCancelled(BaseException):
    """Cooperative cancel signal.

    Derives from BaseException on purpose: the pipeline wraps progress callbacks
    in ``except Exception`` guards, which must not swallow a cancel request.
    """


CIDR_TASK_STALE_SECONDS: dict[str, int] = {
    "antifilter_refresh": 720,
    "cidr_db_refresh": 3600,
    "cidr_db_refresh_dry_run": 3600,
    "cidr_db_snapshot": 900,
    "cidr_generate_from_db": 1800,
    "cidr_estimate_from_db": 900,
    "cidr_deploy": 1800,
    "cidr_rollback": 1800,
}

def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def create_cidr_task(task_type: str, message: str, *, subject_key: str | None = None) -> str:
    return background_task_service.create_queued_task(task_type, message, subject_key=subject_key)


def update_cidr_task(task_id: str, **fields: Any) -> None:
    background_task_service.update_background_task(task_id, **fields)


def get_cidr_task(task_id: str) -> dict[str, Any] | None:
    task = background_task_service.get_task(task_id)
    return background_task_service.serialize_background_task(task) if task else None


def find_any_active_pipeline_task() -> dict[str, Any] | None:
    return find_active_pipeline_task()


def find_active_pipeline_task(*, exclude_task_type: str | None = None) -> dict[str, Any] | None:
    """Return any unfinished CIDR pipeline task, optionally skipping one type."""
    for task_type in ACTIVE_PIPELINE_TASK_TYPES:
        if exclude_task_type and task_type == exclude_task_type:
            continue
        task = find_active_cidr_task(task_type)
        if task:
            return task
    return None


def _pipeline_busy_error(active: dict[str, Any]) -> HTTPException:
    task_type = str(active.get("task_type") or "unknown")
    return HTTPException(
        status_code=409,
        detail=f"Другая операция с CIDR уже выполняется: {task_type}",
    )


def assert_pipeline_idle() -> None:
    """Reject the call with 409 when any CIDR pipeline task is still running."""
    active = find_active_pipeline_task()
    if active:
        raise _pipeline_busy_error(active)


def start_pipeline_task(
    task_type: str,
    message: str,
) -> tuple[str | None, dict[str, Any] | None]:
    """Atomically check the pipeline and create the task.

    Returns ``(task_id, active_task)``. ``active_task`` is the running task of
    the same type (callers keep answering ``queued: true`` with its id); a task
    of another type, or one started for another node, raises 409. Holding ``_PIPELINE_LOCK`` makes the
    check-then-create pair race-free.
    """
    node_id = work_node_id() if task_type in _NODE_TASK_TYPES else None
    subject_key = f"node:{node_id}" if node_id is not None else None
    with _PIPELINE_LOCK, setup_file_lock(resolve_cidr_db_path().with_name("cidr-pipeline")):
        active = find_active_pipeline_task(exclude_task_type=task_type)
        if active:
            raise _pipeline_busy_error(active)
        same_type = find_active_cidr_task(task_type)
        if same_type:
            if subject_key and not background_task_service.find_active_task(task_type, subject_key):
                raise _pipeline_busy_error(same_type)
            return None, same_type
        return create_cidr_task(task_type, message, subject_key=subject_key), None


def request_cancel(task_id: str) -> None:
    """Ask the runner of ``task_id`` to stop at its next checkpoint."""
    with _CANCEL_LOCK:
        _CANCEL_REQUESTED.add(str(task_id))


def is_cancel_requested(task_id: str) -> bool:
    with _CANCEL_LOCK:
        return str(task_id) in _CANCEL_REQUESTED


def clear_cancel(task_id: str) -> None:
    with _CANCEL_LOCK:
        _CANCEL_REQUESTED.discard(str(task_id))


def _parse_task_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _task_age_seconds(task: dict[str, Any]) -> float | None:
    started = _parse_task_datetime(task.get("started_at")) or _parse_task_datetime(task.get("created_at"))
    if not started:
        return None
    return max(0.0, (_now_utc() - started).total_seconds())


def fail_stale_cidr_task(task: dict[str, Any], *, max_age_seconds: int) -> bool:
    """Mark an active task as failed if it exceeded max_age_seconds."""
    status = str(task.get("status") or "")
    if status not in {"queued", "running"}:
        return False
    age = _task_age_seconds(task)
    if age is None or age <= max_age_seconds:
        return False
    task_id = str(task.get("task_id") or task.get("id") or "")
    if not task_id:
        return False
    request_cancel(task_id)
    update_cidr_task(
        task_id,
        status="failed",
        progress_percent=100,
        progress_stage="Задача прервана по таймауту",
        message="Задача прервана по таймауту",
        error="Превышено время выполнения",
        finished_at=_now_utc(),
    )
    return True


def find_active_cidr_task(task_type: str) -> dict[str, Any] | None:
    task = background_task_service.find_active_task(task_type)
    if not task:
        return None
    serialized = background_task_service.serialize_background_task(task)
    if fail_stale_cidr_task(
        serialized,
        max_age_seconds=CIDR_TASK_STALE_SECONDS.get(task_type, 3600),
    ):
        return None
    return serialized


def find_last_completed_cidr_task(task_type: str) -> dict[str, Any] | None:
    task = background_task_service.find_last_completed_task(task_type)
    return background_task_service.serialize_background_task(task) if task else None


def serialize_cidr_task(task: dict[str, Any]) -> dict[str, Any]:
    return background_task_service.serialize_background_task(task)


def _cancellable_progress(task_id: str, progress_callback: Callable) -> Callable:
    """Abort the runner with ``CidrTaskCancelled`` once cancel is requested.

    Only the runner thread raises: heartbeat threads inside the ingest loop may
    call the same callback and must not die with an unhandled exception.
    """
    owner = threading.get_ident()

    def _callback(percent: int, stage: str) -> None:
        # Another panel process cancels a stale task only by closing its row.
        task = None if is_cancel_requested(task_id) else background_task_service.get_task(task_id)
        if task is not None and task.status == "failed":
            request_cancel(task_id)
        if is_cancel_requested(task_id) and threading.get_ident() == owner:
            raise CidrTaskCancelled(task_id)
        progress_callback(percent, stage)

    return _callback


def _guarded_runner(task_id: str, runner: Callable) -> Callable:
    """Make ``runner`` stop at the next progress checkpoint after a cancel."""

    def _run(progress_callback: Callable) -> dict[str, Any]:
        try:
            return runner(_cancellable_progress(task_id, progress_callback)) or {}
        except CidrTaskCancelled:
            update_cidr_task(
                task_id,
                status="failed",
                progress_percent=100,
                progress_stage="Операция отменена",
                message=CIDR_TASK_CANCELLED_MESSAGE,
                error=CIDR_TASK_CANCELLED_MESSAGE,
                finished_at=_now_utc(),
            )
            return {
                "success": False,
                "cancelled": True,
                "message": CIDR_TASK_CANCELLED_MESSAGE,
            }
        finally:
            clear_cancel(task_id)

    return _run


def run_cidr_task_inline(task_id: str, runner: Callable) -> dict[str, Any]:
    """Run a claimed task in the calling thread, with the same cancel rules as a queued one."""
    update_cidr_task(task_id, status="running", progress_percent=1, started_at=_now_utc())

    def _progress(percent: int, stage: str) -> None:
        update_cidr_task(task_id, progress_percent=max(0, min(99, int(percent))), progress_stage=str(stage))

    try:
        result = _guarded_runner(task_id, runner)(_progress)
    except Exception as exc:
        update_cidr_task(
            task_id,
            status="failed",
            progress_percent=100,
            progress_stage="Операция завершилась с ошибкой",
            message="Операция завершилась с ошибкой",
            error=str(exc),
            finished_at=_now_utc(),
        )
        raise
    if not result.get("cancelled"):
        ok = bool(result.get("success"))
        message = str(result.get("message") or ("Операция завершена" if ok else "Операция завершилась с ошибкой"))
        update_cidr_task(
            task_id,
            status="completed" if ok else "failed",
            progress_percent=100,
            progress_stage="Операция завершена" if ok else "Операция завершилась с ошибкой",
            message=message,
            error=None if ok else message,
            finished_at=_now_utc(),
        )
    return result


def start_cidr_task(task_id: str, runner: Callable) -> None:
    runner = _guarded_runner(task_id, runner)

    background_task_service.start_cidr_runner(task_id, runner)
