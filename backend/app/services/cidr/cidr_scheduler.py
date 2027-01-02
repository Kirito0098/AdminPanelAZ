"""Scheduled CIDR DB refresh worker (time-of-day + interval days)."""

import asyncio
import inspect
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import SessionLocal
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.cidr import snapshot_status
from app.services.cidr.cidr_tasks import run_cidr_task_inline, start_pipeline_task
from app.services.cidr.pipeline.db_pipeline import update_cidr_files_from_db
from app.services.cidr.pipeline.db_service import CidrDbUpdaterService
from app.services.cidr.pipeline.deploy import compute_artifact_stamp
from app.services.cidr.pipeline.orchestrator import run_compile, run_ingest, run_multi_deploy
from app.services.env_file import CIDR_SCHEDULE_ENV_PREFIXES, adopt_env_file_settings
from app.services.background_gate import run_long_background_step

logger = logging.getLogger(__name__)

LAST_RUN_SETTING_KEY = "cidr_db_refresh_last_run"
LAST_BUILD_OPTIONS_KEY = "cidr_last_build_options"
# The loop wakes at HH:MM:00 and a run is stamped a few seconds later; without slack the
# slot N days later is those seconds short and the refresh slips by a whole day.
_INTERVAL_SLACK = timedelta(hours=1)


def _seconds_until_next_run(hour: int, minute: int) -> float:
    now = datetime.now(timezone.utc)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def get_last_cron_run_at(db: Session) -> datetime | None:
    raw = _get_setting(db, LAST_RUN_SETTING_KEY, "")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _should_run_interval(db: Session, interval_days: int) -> bool:
    days = max(1, int(interval_days or 1))
    last = get_last_cron_run_at(db)
    if last is None:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - last >= timedelta(days=days) - _INTERVAL_SLACK


def mark_cron_run(db: Session, when: datetime | None = None) -> None:
    stamp = (when or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    _set_setting(db, LAST_RUN_SETTING_KEY, stamp)


def compute_next_run_at(
    *,
    enabled: bool,
    hour: int,
    minute: int,
    interval_days: int,
    last_run: datetime | None,
    now: datetime | None = None,
) -> datetime | None:
    """Next wall-clock slot (UTC) when the scheduler may attempt a run."""
    if not enabled:
        return None
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    days = max(1, int(interval_days or 1))

    candidate = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= current:
        candidate += timedelta(days=1)

    if last_run is not None:
        lr = last_run if last_run.tzinfo else last_run.replace(tzinfo=timezone.utc)
        earliest = lr + timedelta(days=days) - _INTERVAL_SLACK
        while candidate < earliest:
            candidate += timedelta(days=1)
    return candidate


def _resolve_cron_deploy_kwargs(settings: Settings) -> dict[str, Any]:
    target = settings.cidr_db_deploy_target
    if target == "all_online":
        return {"all_online": True}
    if target == "node_ids":
        node_ids = settings.cidr_db_deploy_target_node_id_list
        if not node_ids:
            return {}
        return {"target_node_ids": node_ids}
    return {}


def _summarize_compile_result(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "success": bool(result.get("success")),
        "message": result.get("message"),
        "updated": result.get("updated") or [],
        "failed": result.get("failed") or [],
        "skipped": result.get("skipped") or [],
    }


def _summarize_deploy_result(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "success": bool(result.get("success")),
        "message": result.get("message"),
        "artifact_stamp": result.get("artifact_stamp"),
        "nodes_deployed": result.get("nodes_deployed", 0),
        "nodes_failed": result.get("nodes_failed", 0),
        "nodes_skipped": result.get("nodes_skipped", 0),
        "per_node": result.get("per_node") or [],
    }


def remember_build_options(db: Session, options: dict[str, Any]) -> None:
    """Keep the settings of the last manual build: the nightly build repeats them."""
    _set_setting(db, LAST_BUILD_OPTIONS_KEY, json.dumps(options, ensure_ascii=False), commit=True)


def _last_build_options(db: Session) -> dict[str, Any]:
    try:
        saved = json.loads(_get_setting(db, LAST_BUILD_OPTIONS_KEY, "") or "{}")
    except ValueError:
        return {}
    known = inspect.signature(update_cidr_files_from_db).parameters
    return {key: value for key, value in saved.items() if key in known} if isinstance(saved, dict) else {}


def run_nightly_cidr_pipeline(db: Session, settings: Settings) -> dict[str, Any]:
    """Run ingest and optionally compile + deploy for the scheduled cron.

    Claims the pipeline like a manual run does: otherwise a manual start or edit at night
    would work on the same pool and files in parallel.
    """
    summary: dict[str, Any] = {"refresh": None, "compile": None, "deploy": None}
    try:
        task_id, active = start_pipeline_task("cidr_db_refresh", "Плановое обновление CIDR")
    except HTTPException as exc:
        task_id, active = None, {"task_type": exc.detail}
    if active or task_id is None:
        logger.info("CIDR DB scheduler: skipped, pipeline busy with %s", (active or {}).get("task_type"))
        summary["skipped"] = "active_task"
        return summary

    def _runner(progress_callback) -> dict[str, Any]:
        _run_claimed_pipeline(db, settings, summary, progress_callback)
        refresh = summary["refresh"] or {}
        return {"success": refresh.get("status") in ("ok", "partial"), "message": refresh.get("message")}

    if run_cidr_task_inline(task_id, _runner).get("cancelled"):
        summary["skipped"] = "cancelled"
    return summary


def _run_claimed_pipeline(db: Session, settings: Settings, summary: dict[str, Any], progress_callback) -> None:
    svc = CidrDbUpdaterService(db=db)
    try:
        _run_pipeline_stages(db, svc, settings, summary, progress_callback)
    finally:
        svc.close()


def _run_pipeline_stages(
    db: Session, svc: CidrDbUpdaterService, settings: Settings, summary: dict[str, Any], progress_callback
) -> None:
    logger.info("CIDR DB scheduler: starting scheduled refresh")
    if getattr(settings, "cidr_db_refresh_source", "server") == "github":
        refresh_result = snapshot_status.fetch_snapshot(
            db, triggered_by="snapshot:cron", progress_callback=progress_callback
        )
        if getattr(settings, "cidr_db_refresh_notify", False):
            from app.services.cidr.cidr_notify import maybe_notify_ingest_partial

            maybe_notify_ingest_partial(db, refresh_result, triggered_by="snapshot:cron")
    else:
        refresh_result = run_ingest(db, triggered_by="cron", progress_callback=progress_callback)
    summary["refresh"] = refresh_result
    log_id = refresh_result.get("log_id")

    logger.info(
        "CIDR DB scheduler: refresh done status=%s updated=%d failed=%d",
        refresh_result.get("status"),
        refresh_result.get("providers_updated", 0),
        refresh_result.get("providers_failed", 0),
    )

    if not settings.cidr_db_compile_after_refresh:
        return

    refresh_status = str(refresh_result.get("status") or "")
    if refresh_status not in ("ok", "partial"):
        logger.info(
            "CIDR DB scheduler: skipping compile after refresh (status=%s)",
            refresh_status,
        )
        if log_id:
            svc.append_refresh_log_pipeline_details(
                log_id,
                {
                    "compile_after_refresh": True,
                    "compile_skipped_reason": f"refresh_status={refresh_status}",
                },
            )
        return

    logger.info("CIDR DB scheduler: starting compile after refresh")
    compile_result = run_compile(progress_callback=progress_callback, **_last_build_options(db))
    summary["compile"] = compile_result
    artifact_stamp = compute_artifact_stamp()
    compiled_at = datetime.now(timezone.utc).isoformat()

    if log_id:
        svc.append_refresh_log_pipeline_details(
            log_id,
            {
                "compile_after_refresh": True,
                "compiled_at": compiled_at,
                "artifact_stamp": artifact_stamp,
                "compile": _summarize_compile_result(compile_result),
            },
        )

    logger.info(
        "CIDR DB scheduler: compile done success=%s updated=%d",
        compile_result.get("success"),
        len(compile_result.get("updated") or []),
    )

    if not settings.cidr_db_deploy_after_compile:
        return

    compile_ok = bool(compile_result.get("success") or compile_result.get("updated"))
    if not compile_ok:
        logger.info("CIDR DB scheduler: skipping deploy after compile (compile failed)")
        if log_id:
            svc.append_refresh_log_pipeline_details(
                log_id,
                {
                    "deploy_after_compile": True,
                    "deploy_skipped_reason": "compile_failed",
                },
            )
        return

    deploy_kwargs = _resolve_cron_deploy_kwargs(settings)
    if settings.cidr_db_deploy_target == "node_ids" and not deploy_kwargs:
        logger.warning(
            "CIDR DB scheduler: CIDR_DB_DEPLOY_TARGET=node_ids but no node IDs configured — deploy skipped",
        )
        if log_id:
            svc.append_refresh_log_pipeline_details(
                log_id,
                {
                    "deploy_after_compile": True,
                    "deploy_target": settings.cidr_db_deploy_target,
                    "deploy_skipped_reason": "empty_node_ids",
                },
            )
        return

    logger.info(
        "CIDR DB scheduler: starting deploy after compile (target=%s)",
        settings.cidr_db_deploy_target,
    )
    deploy_result = run_multi_deploy(
        db,
        files=compile_result.get("updated"),
        sync_after=True,
        apply_after=False,
        **deploy_kwargs,
    )
    summary["deploy"] = deploy_result

    if log_id:
        svc.append_refresh_log_pipeline_details(
            log_id,
            {
                "deploy_after_compile": True,
                "deploy_target": settings.cidr_db_deploy_target,
                "deployed_at": datetime.now(timezone.utc).isoformat(),
                "deployed_artifact_stamp": deploy_result.get("artifact_stamp") or artifact_stamp,
                "deploy": _summarize_deploy_result(deploy_result),
            },
        )

    logger.info(
        "CIDR DB scheduler: deploy done success=%s nodes=%d failed=%d skipped=%d",
        deploy_result.get("success"),
        deploy_result.get("nodes_deployed", 0),
        deploy_result.get("nodes_failed", 0),
        deploy_result.get("nodes_skipped", 0),
    )


def _is_routing_module_enabled() -> bool:
    """Runtime gate — startup also checks this, but toggles can change without restart."""
    from app.services.feature_guards import get_feature_service

    return get_feature_service().is_enabled("routing")


def _scheduler_may_run(settings: Settings) -> bool:
    return bool(settings.cidr_db_refresh_enabled) and _is_routing_module_enabled()


def retry_time(db: Session, settings: Settings) -> datetime | None:
    if not (getattr(settings, "cidr_db_refresh_retry", False)
            and settings.cidr_db_refresh_enabled and settings.cidr_db_refresh_source == "github"):
        return None
    try:
        retry = datetime.fromisoformat(_get_setting(db, snapshot_status.RETRY) or "")
    except ValueError:
        return None
    if retry.tzinfo and retry > datetime.now(timezone.utc) - timedelta(days=1):
        return retry
    return None


def _retry_due(settings: Settings) -> bool:
    with SessionLocal() as db:
        retry = retry_time(db, settings)
    return bool(retry and retry <= datetime.now(timezone.utc))


def _run_scheduled_refresh(settings: Settings, retry: bool = False) -> None:
    db = SessionLocal()
    try:
        interval_days = max(1, int(settings.cidr_db_refresh_interval_days or 1))
        if retry:
            due = retry_time(db, settings)
            if not due or due > datetime.now(timezone.utc):
                return
            _set_setting(db, snapshot_status.RETRY, "", commit=True)
        if not _should_run_interval(db, interval_days):
            last = get_last_cron_run_at(db)
            logger.info(
                "CIDR DB scheduler: skipped (interval=%d day(s), last_run=%s)",
                interval_days,
                last.isoformat() if last else "never",
            )
            return
        started_at = datetime.now(timezone.utc)
        db.commit()
        summary = run_nightly_cidr_pipeline(db, settings)
        if summary.get("skipped"):
            logger.info("CIDR DB scheduler: run skipped (%s)", summary["skipped"])
            return
        refresh_status = str((summary.get("refresh") or {}).get("status") or "")
        if refresh_status in ("ok", "partial"):
            mark_cron_run(db, started_at)
            db.commit()
        else:
            if (not retry and getattr(settings, "cidr_db_refresh_retry", False)
                    and settings.cidr_db_refresh_source == "github"):
                when = datetime.now(timezone.utc) + timedelta(hours=1)
                _set_setting(db, snapshot_status.RETRY, when.isoformat(), commit=True)
            logger.warning(
                "CIDR DB scheduler: refresh status=%s — last_run not updated, will retry next slot",
                refresh_status or "empty",
            )
    finally:
        db.close()


async def run_cidr_db_scheduler_loop() -> None:
    while True:
        try:
            adopt_env_file_settings(CIDR_SCHEDULE_ENV_PREFIXES)
            settings = get_settings()
            if not _scheduler_may_run(settings):
                await asyncio.sleep(60)
                continue

            hour = max(0, min(23, int(settings.cidr_db_refresh_hour)))
            minute = max(0, min(59, int(settings.cidr_db_refresh_minute)))
            delay = _seconds_until_next_run(hour, minute)
            if delay > 60:
                if getattr(settings, "cidr_db_refresh_retry", False) and await asyncio.to_thread(_retry_due, settings):
                    await run_long_background_step(_run_scheduled_refresh, settings, True)
                # Short naps: a new time or switch must work at once, not after the old slot.
                await asyncio.sleep(60)
                continue
            await asyncio.sleep(delay)

            # Provider downloads, compile and deploy take minutes.
            await run_long_background_step(_run_scheduled_refresh, settings)
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("CIDR DB scheduler error: %s", exc)
            await asyncio.sleep(300)
