"""CIDR database pipeline API (download, antifilter, generate)."""

import logging
import os
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.cidr_database import get_cidr_db
from app.config import get_settings
from app.database import get_db
from app.schemas import CidrDbScheduleResponse, CidrDbScheduleUpdate, RouteBudgetInfo
from app.services.action_log import log_action
from app.services.admin_notify import admin_notify_service
from app.services.background_tasks import assert_heavy_apply_idle
from app.services.cidr.cidr_scheduler import compute_next_run_at, get_last_cron_run_at, remember_build_options
from app.services.cidr.cidr_tasks import (
    CIDR_TASK_CANCELLED_MESSAGE,
    assert_pipeline_idle,
    find_active_pipeline_task,
    get_cidr_task,
    is_cancel_requested,
    serialize_cidr_task,
    start_cidr_task,
    start_pipeline_task,
)
from app.services.cidr.constants import IP_FILES
from app.services.cidr.task_summary import summarize_last_compile, summarize_last_deploy
from app.services.cidr.pipeline.db_pipeline import estimate_cidr_matches_from_db
from app.services.cidr.pipeline.db_service import CidrDbUpdaterService
from app.models import Node, ProviderMeta, User
from app.services.cidr import snapshot_status
from app.services.cidr.cidr_scheduler import retry_time
from app.services.cidr.pipeline.orchestrator import (
    run_apply,
    run_compile,
    run_deploy,
    run_ingest,
    run_multi_deploy,
    run_rollback,
)
from app.services.cidr.pipeline.deploy import list_compile_artifacts
from app.services.cidr.pipeline.deploy_preview import compute_deploy_preview
from app.services.cidr.pipeline.file_pipeline import list_runtime_backups
from app.services.cidr.route_budget import build_route_budget_payload
from app.services.env_file import CIDR_SCHEDULE_ENV_PREFIXES, EnvFileService, adopt_env_file_settings
from app.services.node_manager import get_active_adapter, get_active_node, get_adapter_for_node
from app.services.node_sync.groups import require_ha_primary_for_config_ops
from app.services.notify_time import get_client_timezone_from_request

_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/routing/cidr-db", tags=["cidr-db"])


class CidrDbRefreshRequest(BaseModel):
    selected_files: list[str] | None = None
    dry_run: bool = False
    retry_failed_mode: str | None = None


class CidrDbGenerateRequest(BaseModel):
    action: str = "generate"
    dry_run: bool = False
    regions: list[str] | None = None
    region_scopes: list[str] | None = None
    include_non_geo_fallback: bool = False
    exclude_ru_cidrs: bool = False
    strict_geo_filter: bool = False
    filter_by_antifilter: bool = False
    apply_after: bool = False
    sync_after: bool = True
    deploy_after: bool = True
    target_node_id: int | None = None
    dpi_priority_files: list[str] | None = None
    dpi_mandatory_files: list[str] | None = None
    dpi_priority_min_budget: int | None = None

    @field_validator("dpi_priority_files", "dpi_mandatory_files")
    @classmethod
    def _validate_dpi_file_names(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        unknown = [name for name in value if name not in IP_FILES]
        if unknown:
            raise ValueError(f"неизвестные CIDR-файлы: {', '.join(unknown)}")
        return value

    @field_validator("dpi_priority_min_budget")
    @classmethod
    def _validate_dpi_min_budget(cls, value: int | None) -> int | None:
        if value is not None and value < 0:
            raise ValueError("dpi_priority_min_budget не может быть меньше 0")
        return value


class CidrDbDeployRequest(BaseModel):
    target_node_id: int | None = None
    target_node_ids: list[int] | None = None
    all_online: bool = False
    sync_after: bool = True
    apply_after: bool = False
    selected_files: list[str] | None = None


class CidrDbClearRequest(BaseModel):
    selected_files: list[str] | None = None


class CidrDbDeployPreviewRequest(BaseModel):
    target_node_id: int | None = None
    target_node_ids: list[int] | None = None
    all_online: bool = False
    selected_files: list[str] | None = None


class CidrDbRollbackRequest(BaseModel):
    backup_stamp: str
    selected_files: list[str] | None = None
    redeploy_after: bool = True
    target_node_id: int | None = None
    target_node_ids: list[int] | None = None
    all_online: bool = False
    sync_after: bool = True
    apply_after: bool = False


class CidrCustomProviderRequest(BaseModel):
    cidrs: list[str] | None = None
    cidrs_text: str | None = None
    asns: list[str] | None = None


class CidrManualEntriesRemoveRequest(BaseModel):
    cidrs: list[str] = []
    asns: list[int] = []


class CidrDpiAnalyzeRequest(BaseModel):
    dpi_log_text: str


def _require_known_provider(provider_key: str) -> None:
    if provider_key not in IP_FILES:
        raise HTTPException(status_code=404, detail=f"Неизвестный провайдер: {provider_key}")


def _svc(db: Session, cidr_db: Session) -> CidrDbUpdaterService:
    return CidrDbUpdaterService(db=db, cidr_db=cidr_db)


def _enrich_providers(status: dict) -> dict:
    providers = {}
    for key, info in (status.get("providers") or {}).items():
        meta = IP_FILES.get(key, {})
        providers[key] = {
            **info,
            "name": meta.get("name", key),
            "category": meta.get("category", ""),
            "tags": meta.get("tags", []),
        }
    status["providers"] = providers
    return status


def _deploy_target_label(payload: CidrDbDeployRequest) -> str:
    if payload.all_online:
        return "all_online"
    if payload.target_node_ids:
        return ",".join(str(node_id) for node_id in payload.target_node_ids)
    if payload.target_node_id is not None:
        return str(payload.target_node_id)
    return "active"


def _parse_refresh_time(value: str) -> tuple[int, int]:
    match = _TIME_RE.match(value.strip())
    if not match:
        raise HTTPException(status_code=400, detail="Некорректное время (ожидается ЧЧ:ММ)")
    return int(match.group(1)), int(match.group(2))


def _build_schedule_response(db: Session) -> CidrDbScheduleResponse:
    cfg = get_settings()
    hour = max(0, min(23, int(cfg.cidr_db_refresh_hour)))
    minute = max(0, min(59, int(cfg.cidr_db_refresh_minute)))
    interval_days = max(1, int(cfg.cidr_db_refresh_interval_days or 1))
    last_run = get_last_cron_run_at(db)
    next_run = compute_next_run_at(
        enabled=bool(cfg.cidr_db_refresh_enabled),
        hour=hour,
        minute=minute,
        interval_days=interval_days,
        last_run=last_run,
    )
    return CidrDbScheduleResponse(
        source=getattr(cfg, "cidr_db_refresh_source", "server"),
        retry=getattr(cfg, "cidr_db_refresh_retry", False),
        notify=getattr(cfg, "cidr_db_refresh_notify", False),
        retry_at=retry_time(db, cfg),
        enabled=bool(cfg.cidr_db_refresh_enabled),
        hour=hour,
        minute=minute,
        interval_days=interval_days,
        refresh_time=f"{hour:02d}:{minute:02d}",
        last_run_at=last_run,
        next_run_at=next_run,
        timezone="UTC",
    )


@router.get("/schedule", response_model=CidrDbScheduleResponse)
def get_cidr_db_schedule(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    adopt_env_file_settings(CIDR_SCHEDULE_ENV_PREFIXES, _ENV_FILE)
    return _build_schedule_response(db)


@router.patch("/schedule", response_model=CidrDbScheduleResponse)
def update_cidr_db_schedule(
    payload: CidrDbScheduleUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    require_ha_primary_for_config_ops(db)
    env_service = EnvFileService(_ENV_FILE)
    cfg = get_settings()

    enabled = cfg.cidr_db_refresh_enabled if payload.enabled is None else payload.enabled
    hour = cfg.cidr_db_refresh_hour
    minute = cfg.cidr_db_refresh_minute
    if payload.refresh_time is not None:
        hour, minute = _parse_refresh_time(payload.refresh_time)
    if payload.hour is not None:
        hour = payload.hour
    if payload.minute is not None:
        minute = payload.minute
    interval_days = (
        cfg.cidr_db_refresh_interval_days
        if payload.interval_days is None
        else payload.interval_days
    )

    hour = max(0, min(23, int(hour)))
    minute = max(0, min(59, int(minute)))
    interval_days = max(1, min(90, int(interval_days)))

    env_service.set_env_value("CIDR_DB_REFRESH_ENABLED", "true" if enabled else "false")
    env_service.set_env_value("CIDR_DB_REFRESH_HOUR", str(hour))
    env_service.set_env_value("CIDR_DB_REFRESH_MINUTE", str(minute))
    env_service.set_env_value("CIDR_DB_REFRESH_INTERVAL_DAYS", str(interval_days))
    os.environ["CIDR_DB_REFRESH_ENABLED"] = "true" if enabled else "false"
    os.environ["CIDR_DB_REFRESH_HOUR"] = str(hour)
    os.environ["CIDR_DB_REFRESH_MINUTE"] = str(minute)
    os.environ["CIDR_DB_REFRESH_INTERVAL_DAYS"] = str(interval_days)
    for field in ("source", "retry", "notify"):
        value = getattr(payload, field)
        if value is not None:
            key = "CIDR_DB_REFRESH_" + field.upper()
            env_service.set_env_value(key, str(value).lower())
            os.environ[key] = str(value).lower()
    if not enabled or payload.retry is False or payload.source == "server":
        from app.services.app_setting_store import _set_setting

        _set_setting(db, snapshot_status.RETRY, "", commit=True)
    get_settings.cache_clear()

    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="settings_cidr_db_schedule_update",
        details=(
            f"enabled={'вкл' if enabled else 'выкл'} "
            f"time={hour:02d}:{minute:02d} UTC interval={interval_days}d"
        ),
        client_timezone=get_client_timezone_from_request(request),
    )
    log_action(
        db,
        action="cidr_db_schedule_update",
        user_id=admin.id,
        username=admin.username,
        details=(
            f"enabled={'true' if enabled else 'false'} "
            f"time={hour:02d}:{minute:02d} interval={interval_days}d"
        ),
    )
    return _build_schedule_response(db)


@router.get("/status")
def cidr_db_status(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
    cidr_db: Session = Depends(get_cidr_db),
):
    svc = _svc(db, cidr_db)
    status_data = _enrich_providers(svc.get_db_status())
    history = svc.get_refresh_history(limit=5)
    return {
        "success": True,
        "last_refresh_started": status_data.get("last_refresh_started"),
        "last_refresh_finished": status_data.get("last_refresh_finished"),
        "last_refresh_status": status_data.get("last_refresh_status"),
        "last_refresh_triggered_by": status_data.get("last_refresh_triggered_by"),
        "total_cidrs": status_data.get("total_cidrs"),
        "providers": status_data.get("providers"),
        "alerts": status_data.get("alerts", []),
        "history": history,
        "last_compile_at": summarize_last_compile(),
        "last_deploy": summarize_last_deploy(),
        "compile_artifacts": list_compile_artifacts(),
        "runtime_backups": list_runtime_backups()[:10],
        "active_task": find_active_pipeline_task(),
    }


@router.get("/status/summary")
def cidr_db_status_summary(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Lightweight status for pipeline polling (avoids heavy ASN/history queries under SQLite load)."""
    total_cidrs = int(db.query(func.coalesce(func.sum(ProviderMeta.cidr_count), 0)).scalar() or 0)
    return {
        "success": True,
        "total_cidrs": total_cidrs,
        "active_task": find_active_pipeline_task(),
    }


@router.get("/tasks/{task_id}")
def cidr_task_status(task_id: str, _: User = Depends(require_admin)):
    task = get_cidr_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    return {"success": True, "task": serialize_cidr_task(task)}


@router.post("/refresh", status_code=status.HTTP_202_ACCEPTED)
def cidr_db_refresh(
    payload: CidrDbRefreshRequest,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
    cidr_db: Session = Depends(get_cidr_db),
):
    svc = _svc(db, cidr_db)
    require_ha_primary_for_config_ops(db)
    selected_files = payload.selected_files
    if payload.retry_failed_mode in {"last", "selected"}:
        failed = svc.get_last_failed_providers()
        if payload.retry_failed_mode == "last":
            selected_files = failed or []
        else:
            selected_set = set(selected_files or [])
            selected_files = [name for name in failed if name in selected_set]
        if not selected_files:
            raise HTTPException(status_code=400, detail="Нет failed-провайдеров для повтора")

    triggered_by = f"manual:{user.username}"
    task_type = "cidr_db_refresh_dry_run" if payload.dry_run else "cidr_db_refresh"
    message = "Dry-run CIDR БД запущен в фоне" if payload.dry_run else "Обновление CIDR БД запущено в фоне"

    task_id, active = start_pipeline_task(task_type, message)
    if active:
        return {
            "success": True,
            "queued": True,
            "already_running": True,
            "task_id": active["task_id"],
            "message": "Обновление CIDR БД уже выполняется",
        }

    def _runner(progress_callback):
        from app.database import SessionLocal

        inner_db = SessionLocal()
        try:
            return run_ingest(
                inner_db,
                triggered_by=triggered_by,
                selected_files=selected_files,
                progress_callback=progress_callback,
                dry_run=payload.dry_run,
            )
        finally:
            inner_db.close()

    start_cidr_task(task_id, _runner)
    log_action(
        db,
        action="settings_cidr_db_refresh_queued",
        user_id=user.id,
        username=user.username,
        details=f"dry_run={payload.dry_run} selected={len(selected_files or [])}",
    )
    return {
        "success": True,
        "queued": True,
        "task_id": task_id,
            "message": message,
        }


@router.get("/snapshot/info")
def cidr_snapshot_info(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return snapshot_status.snapshot_info(db)


@router.post("/snapshot/check")
def cidr_snapshot_check(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    require_ha_primary_for_config_ops(db)
    log_action(db, action="settings_cidr_db_snapshot_check", user_id=user.id, username=user.username)
    return snapshot_status.check_snapshot(db)


@router.post("/snapshot/download", status_code=status.HTTP_202_ACCEPTED)
def cidr_db_snapshot_download(
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    require_ha_primary_for_config_ops(db)
    triggered_by = f"snapshot:{user.username}"
    message = "Загрузка готовой CIDR БД с GitHub запущена в фоне"

    task_id, active = start_pipeline_task("cidr_db_snapshot", message)
    if active:
        return {
            "success": True,
            "queued": True,
            "already_running": True,
            "task_id": active["task_id"],
            "message": "Обновление CIDR БД уже выполняется",
        }

    def _runner(progress_callback):
        from app.database import SessionLocal
        inner_db = SessionLocal()
        try:
            return snapshot_status.fetch_snapshot(
                inner_db, triggered_by=triggered_by, progress_callback=progress_callback
            )
        finally:
            inner_db.close()

    start_cidr_task(task_id, _runner)
    log_action(
        db,
        action="settings_cidr_db_snapshot_queued",
        user_id=user.id,
        username=user.username,
    )
    return {"success": True, "queued": True, "task_id": task_id, "message": message}


@router.post("/generate", status_code=status.HTTP_202_ACCEPTED)
def cidr_db_generate(
    payload: CidrDbGenerateRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    selected_files = payload.regions
    region_scopes = payload.region_scopes or ["all"]
    action = payload.action.strip().lower()
    dry_run = payload.dry_run

    require_ha_primary_for_config_ops(db)

    common_kwargs = dict(
        selected_files=selected_files,
        region_scopes=region_scopes,
        include_non_geo_fallback=payload.include_non_geo_fallback,
        exclude_ru_cidrs=payload.exclude_ru_cidrs,
        strict_geo_filter=payload.strict_geo_filter,
        filter_by_antifilter=payload.filter_by_antifilter,
        total_cidr_limit=None,
        dpi_priority_files=payload.dpi_priority_files,
        dpi_mandatory_files=payload.dpi_mandatory_files,
        dpi_priority_min_budget=payload.dpi_priority_min_budget or 0,
    )

    if action in {"estimate", "estimate_dry_run"} or dry_run:
        task_id, active = start_pipeline_task("cidr_estimate_from_db", "Dry-run генерации из БД запущен")
        if active:
            return {
                "success": True,
                "queued": True,
                "already_running": True,
                "task_id": active["task_id"],
                "message": "Оценка CIDR из БД уже выполняется",
            }

        def _estimate_runner(progress_callback):
            return estimate_cidr_matches_from_db(progress_callback=progress_callback, **common_kwargs)

        start_cidr_task(task_id, _estimate_runner)
        log_action(
            db,
            action="settings_cidr_db_generate_queued",
            user_id=_.id,
            username=_.username,
            details=f"action=estimate dry_run={dry_run}",
        )
        return {"success": True, "queued": True, "task_id": task_id, "message": "Dry-run генерации из БД запущен"}
    # The compile is long and its apply step would fail on a busy node: reject
    # before the task exists instead of failing after a 10-minute compile.
    if payload.apply_after:
        assert_heavy_apply_idle(db)

    task_id, active = start_pipeline_task("cidr_generate_from_db", "Генерация CIDR-файлов из БД запущена")
    if active:
        return {
            "success": True,
            "queued": True,
            "already_running": True,
            "task_id": active["task_id"],
            "message": "Генерация CIDR-файлов из БД уже выполняется",
        }

    def _generate_runner(progress_callback):
        from app.database import SessionLocal

        result = run_compile(progress_callback=progress_callback, **common_kwargs)
        if not (result.get("success") or result.get("updated")):
            return result
        if is_cancel_requested(task_id):
            return {"success": False, "cancelled": True, "message": CIDR_TASK_CANCELLED_MESSAGE}

        inner_db = SessionLocal()
        try:
            remember_build_options(inner_db, common_kwargs)
            if payload.target_node_id is not None:
                node = inner_db.query(Node).filter(Node.id == payload.target_node_id).first()
                if not node:
                    result["deploy"] = {
                        "pushed": [],
                        "failed": [{"file": "*", "error": f"Узел {payload.target_node_id} не найден"}],
                    }
                    return result
                adapter = get_adapter_for_node(node)
            else:
                node = get_active_node(inner_db)
                adapter = get_active_adapter(inner_db)

            if payload.deploy_after:
                deploy_result = run_deploy(
                    adapter,
                    files=result.get("updated"),
                    db=inner_db,
                    node=node,
                )
                result["deploy"] = {
                    "pushed": deploy_result.get("pushed", []),
                    "failed": deploy_result.get("failed", []),
                }
                if deploy_result.get("sync") is not None:
                    result["sync"] = deploy_result["sync"]
                deploy_warnings = list(deploy_result.get("warnings") or [])
                if deploy_warnings:
                    existing_warnings = list(result.get("warnings") or [])
                    result["warnings"] = [
                        *existing_warnings,
                        *[w for w in deploy_warnings if w not in existing_warnings],
                    ]

            if payload.sync_after and not is_cancel_requested(task_id):
                apply_result = run_apply(
                    adapter,
                    sync_after=not payload.deploy_after,
                    apply_after=payload.apply_after,
                    ensure_openvpn_multihome=node.openvpn_multihome,
                )
                result.update(apply_result)
        finally:
            inner_db.close()
        return result

    start_cidr_task(task_id, _generate_runner)
    log_action(
        db,
        action="settings_cidr_db_generate_queued",
        user_id=_.id,
        username=_.username,
        details=(
            f"action={action} deploy_after={payload.deploy_after} "
            f"target_node_id={payload.target_node_id}"
        ),
    )
    return {"success": True, "queued": True, "task_id": task_id, "message": "Генерация CIDR-файлов из БД запущена"}


@router.post("/deploy/preview")
def cidr_deploy_preview(
    payload: CidrDbDeployPreviewRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    result = compute_deploy_preview(
        db,
        target_node_ids=payload.target_node_ids,
        all_online=payload.all_online,
        target_node_id=payload.target_node_id,
        selected_files=payload.selected_files,
    )
    return {"success": result.get("success", False), **result}


@router.post("/rollback", status_code=status.HTTP_202_ACCEPTED)
def cidr_db_rollback(
    payload: CidrDbRollbackRequest,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    require_ha_primary_for_config_ops(db)
    triggered_by = f"manual:{user.username}"
    task_id, active = start_pipeline_task("cidr_rollback", "Откат CIDR из runtime_backups запущен")
    if active:
        return {
            "success": True,
            "queued": True,
            "already_running": True,
            "task_id": active["task_id"],
            "message": "Откат CIDR уже выполняется",
        }

    def _rollback_runner(progress_callback):
        from app.database import SessionLocal

        inner_db = SessionLocal()
        try:
            return run_rollback(
                inner_db,
                payload.backup_stamp,
                selected_files=payload.selected_files,
                redeploy_after=payload.redeploy_after,
                target_node_ids=payload.target_node_ids,
                all_online=payload.all_online,
                target_node_id=payload.target_node_id,
                sync_after=payload.sync_after,
                apply_after=payload.apply_after,
                triggered_by=triggered_by,
                progress_callback=progress_callback,
            )
        finally:
            inner_db.close()

    start_cidr_task(task_id, _rollback_runner)
    log_action(
        db,
        action="settings_cidr_rollback_queued",
        user_id=user.id,
        username=user.username,
        details=payload.backup_stamp,
    )
    return {
        "success": True,
        "queued": True,
        "task_id": task_id,
        "message": "Откат CIDR из runtime_backups запущен",
    }


@router.post("/providers/{provider_key}/custom")
def cidr_custom_provider_entries(
    provider_key: str,
    payload: CidrCustomProviderRequest,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
    cidr_db: Session = Depends(get_cidr_db),
):
    require_ha_primary_for_config_ops(db)
    assert_pipeline_idle()
    result = _svc(db, cidr_db).add_custom_provider_entries(
        provider_key,
        cidrs=payload.cidrs,
        cidrs_text=payload.cidrs_text,
        asns=payload.asns,
        triggered_by=f"manual:{user.username}",
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("message", "Ошибка добавления"))
    log_action(
        db,
        action="settings_cidr_custom_provider",
        user_id=user.id,
        username=user.username,
        details=f"{provider_key}: +{result.get('cidrs_added', 0)} cidr, +{result.get('asns_added', 0)} asn",
    )
    return result


@router.get("/providers/{provider_key}/custom")
def cidr_manual_entries(
    provider_key: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
    cidr_db: Session = Depends(get_cidr_db),
):
    _require_known_provider(provider_key)
    return _svc(db, cidr_db).get_manual_entries(provider_key)


@router.post("/providers/{provider_key}/custom/remove")
def cidr_manual_entries_remove(
    provider_key: str,
    payload: CidrManualEntriesRemoveRequest,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
    cidr_db: Session = Depends(get_cidr_db),
):
    require_ha_primary_for_config_ops(db)
    _require_known_provider(provider_key)
    assert_pipeline_idle()
    result = _svc(db, cidr_db).remove_manual_entries(provider_key, cidrs=payload.cidrs, asns=payload.asns)
    log_action(
        db,
        action="settings_cidr_custom_provider",
        user_id=user.id,
        username=user.username,
        details=f"{provider_key}: -{result['cidrs_removed']} cidr, -{result['asns_removed']} asn",
    )
    return result


@router.post("/deploy", status_code=status.HTTP_202_ACCEPTED)
def cidr_db_deploy(
    payload: CidrDbDeployRequest,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    require_ha_primary_for_config_ops(db)
    triggered_by = f"manual:{user.username}"
    task_id, active = start_pipeline_task("cidr_deploy", "Развёртывание CIDR-файлов на узел запущено")
    if active:
        return {
            "success": True,
            "queued": True,
            "already_running": True,
            "task_id": active["task_id"],
            "message": "Развёртывание CIDR уже выполняется",
        }

    def _deploy_runner(progress_callback):
        from app.database import SessionLocal

        # Deploy reports no progress, so check the cancel flag before it starts.
        if is_cancel_requested(task_id):
            return {"success": False, "cancelled": True, "message": CIDR_TASK_CANCELLED_MESSAGE}

        inner_db = SessionLocal()
        try:
            result = run_multi_deploy(
                inner_db,
                target_node_ids=payload.target_node_ids,
                all_online=payload.all_online,
                target_node_id=payload.target_node_id,
                files=payload.selected_files,
                sync_after=payload.sync_after,
                apply_after=payload.apply_after,
                triggered_by=triggered_by,
            )
            if payload.target_node_id is not None and not payload.target_node_ids and not payload.all_online:
                result["target_node_id"] = payload.target_node_id
            return result
        finally:
            inner_db.close()

    start_cidr_task(task_id, _deploy_runner)
    log_action(
        db,
        action="settings_cidr_deploy",
        user_id=user.id,
        username=user.username,
        details=_deploy_target_label(payload),
    )
    return {
        "success": True,
        "queued": True,
        "task_id": task_id,
        "message": "Развёртывание CIDR-файлов на узел запущено",
    }


@router.post("/clear")
def cidr_db_clear(
    payload: CidrDbClearRequest,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
    cidr_db: Session = Depends(get_cidr_db),
):
    require_ha_primary_for_config_ops(db)
    assert_pipeline_idle()
    result = _svc(db, cidr_db).clear_provider_data(
        selected_files=payload.selected_files,
        triggered_by=f"manual:{user.username}",
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("message", "Ошибка очистки"))
    log_action(
        db,
        action="settings_cidr_db_clear",
        user_id=user.id,
        username=user.username,
        details=f"selected={len(payload.selected_files or [])}",
    )
    return result


@router.get("/antifilter/status")
def antifilter_status(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
    cidr_db: Session = Depends(get_cidr_db),
):
    return {"success": True, **_svc(db, cidr_db).get_antifilter_status()}


@router.post("/antifilter/refresh", status_code=status.HTTP_202_ACCEPTED)
def antifilter_refresh(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    require_ha_primary_for_config_ops(db)
    task_id, active = start_pipeline_task("antifilter_refresh", "Обновление антифильтра запущено в фоне")
    if active:
        return {
            "success": True,
            "queued": True,
            "already_running": True,
            "task_id": active["task_id"],
            "message": "Обновление антифильтра уже выполняется (~3–5 минут)",
        }

    triggered_by = f"manual:{user.username}"

    def _runner(progress_callback):
        from app.database import SessionLocal

        inner_db = SessionLocal()
        svc = CidrDbUpdaterService(db=inner_db)
        try:
            return svc.refresh_antifilter(
                triggered_by=triggered_by,
                progress_callback=progress_callback,
            )
        finally:
            svc.close()
            inner_db.close()

    start_cidr_task(task_id, _runner)
    log_action(
        db,
        action="settings_cidr_antifilter_refresh_queued",
        user_id=user.id,
        username=user.username,
        details=f"task_id={task_id}",
    )
    return {
        "success": True,
        "queued": True,
        "task_id": task_id,
        "message": "Обновление антифильтра запущено в фоне (~1–3 минуты)",
    }


@router.get("/route-budget", response_model=RouteBudgetInfo)
def route_budget(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    try:
        adapter = get_active_adapter(db)
    except Exception as exc:  # node offline - fall back to estimate/artifacts
        logger.warning("route budget: active node adapter unavailable: %s", exc)
        adapter = None
    return RouteBudgetInfo(**build_route_budget_payload(adapter=adapter))


@router.post("/analyze-dpi")
def analyze_dpi_log_endpoint(
    payload: CidrDpiAnalyzeRequest,
    _: User = Depends(require_admin),
):
    from app.services.cidr.pipeline.dpi import analyze_dpi_log

    result = analyze_dpi_log(payload.dpi_log_text)
    for provider in result.get("providers") or []:
        file_name = provider.get("file")
        if not file_name:
            continue
        meta = IP_FILES.get(file_name, {})
        provider["name"] = meta.get("name", file_name)
        provider["category"] = meta.get("category", "")
    for recommendation in result.get("recommendations") or []:
        file_name = recommendation.get("file")
        if not file_name:
            continue
        meta = IP_FILES.get(file_name, {})
        recommendation["name"] = meta.get("name", file_name)
        recommendation["category"] = meta.get("category", "")
    return result
