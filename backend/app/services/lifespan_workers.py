"""Background worker startup plan and task spawning for app lifespan."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Callable

from app.config import get_settings
from app.cidr_database import resolve_cidr_db_path
from app.services.backup_scheduler import run_backup_scheduler_loop, run_runtime_backup_cleanup_loop
from app.services.cloudflare_ips_scheduler import run_cloudflare_ips_scheduler_loop
from app.services.access_expiry_worker import run_access_expiry_loop
from app.services.awg2_expire_worker import run_awg2_expire_loop
from app.services.cert_sync_worker import run_cert_sync_loop
from app.services.cidr.cidr_scheduler import run_cidr_db_scheduler_loop
from app.services.node_sync.reconcile_worker import run_node_sync_reconcile_loop
from app.services.nightly_idle_restart_worker import run_nightly_idle_restart_loop
from app.services.node_health_worker import run_node_health_loop
from app.services.node_key_rotation import run_node_key_rotation_loop
from app.services.panel_resource_metrics_worker import run_panel_resource_metrics_loop
from app.services.resource_metrics_worker import run_resource_metrics_loop
from app.services.connection_history_worker import run_connection_history_loop
from app.services.retention_worker import run_retention_loop
from app.services.traffic.worker import run_traffic_collector_loop
from app.services.wg_policy_sync_worker import run_wg_policy_sync_loop
from app.services.user_reminder_worker import run_user_reminder_loop
from app.services.noc_report_scheduler import run_noc_report_scheduler_loop
from app.services.alert_rule_worker import run_alert_rules_loop
from app.services.openvpn_buffer_guard_worker import run_openvpn_buffer_guard_loop
from app.services.panel_update_notifier import run_panel_update_check_loop
from app.services.telegram_polling_worker import run_telegram_polling_loop
from app.services.webhook_delivery_worker import run_webhook_delivery_loop
from app.services.worker_lifecycle import (
    should_start_backup_scheduler,
    should_start_cert_sync,
    should_start_cidr_scheduler,
    should_start_key_rotation,
    should_start_nightly_idle_restart,
    should_start_node_health,
    should_start_panel_resource_metrics,
    should_start_resource_metrics,
    should_start_resource_monitor,
    should_start_retention,
    should_start_runtime_backup_cleanup,
    should_start_traffic_collector,
    should_start_connection_history,
    should_start_wg_policy_sync,
    should_start_node_sync_reconcile,
    should_start_user_reminders,
    should_start_noc_report_scheduler,
    should_start_alert_rules_worker,
    should_start_awg2_expire,
    should_start_access_expiry,
    should_start_cloudflare_ips_scheduler,
    should_start_openvpn_buffer_guard,
)
from app.services.worker_leader import WorkerLeaderLock

logger = logging.getLogger(__name__)

LEADER_RETRY_SECONDS = 15


def get_worker_startup_plan() -> dict[str, bool]:
    """Return which background workers should start (read at process startup)."""
    return {
        "traffic_collector": should_start_traffic_collector(),
        "cert_sync": should_start_cert_sync(),
        "node_health": should_start_node_health(),
        "resource_metrics": should_start_resource_metrics(),
        "connection_history": should_start_connection_history(),
        "panel_resource_metrics": should_start_panel_resource_metrics(),
        "backup_scheduler": should_start_backup_scheduler(),
        "runtime_backup_cleanup": should_start_runtime_backup_cleanup(),
        "cidr_scheduler": should_start_cidr_scheduler(),
        "wg_policy_sync": should_start_wg_policy_sync(),
        "node_sync_reconcile": should_start_node_sync_reconcile(),
        "nightly_idle_restart": should_start_nightly_idle_restart(),
        "key_rotation": should_start_key_rotation(),
        "retention": should_start_retention(),
        "resource_monitor": should_start_resource_monitor(),
        "user_reminders": should_start_user_reminders(),
        "noc_report_scheduler": should_start_noc_report_scheduler(),
        "alert_rules": should_start_alert_rules_worker(),
        "awg2_expire": should_start_awg2_expire(),
        "access_expiry": should_start_access_expiry(),
        "cloudflare_ips_scheduler": should_start_cloudflare_ips_scheduler(),
        "openvpn_buffer_guard": should_start_openvpn_buffer_guard(),
    }


def spawn_background_tasks(
    *,
    app_root: Path,
    db_path: Path,
    env_path: Path,
    worker_lifecycle: bool = True,
    create_task: Callable = asyncio.create_task,
) -> dict[str, asyncio.Task | None]:
    """Create asyncio tasks for enabled workers. Used by main.py lifespan."""
    settings = get_settings()
    plan = get_worker_startup_plan() if worker_lifecycle else {}
    tasks: dict[str, asyncio.Task | None] = {}

    if plan.get("traffic_collector"):
        tasks["traffic_collector"] = create_task(run_traffic_collector_loop())
    if plan.get("cert_sync"):
        tasks["cert_sync"] = create_task(run_cert_sync_loop())
    if plan.get("node_health"):
        tasks["node_health"] = create_task(run_node_health_loop())
    if plan.get("resource_metrics"):
        tasks["resource_metrics"] = create_task(run_resource_metrics_loop())
    if plan.get("connection_history"):
        tasks["connection_history"] = create_task(run_connection_history_loop())
    if plan.get("panel_resource_metrics"):
        tasks["panel_resource_metrics"] = create_task(run_panel_resource_metrics_loop())
    if plan.get("backup_scheduler"):
        tasks["backup_scheduler"] = create_task(
            run_backup_scheduler_loop(
                app_root=app_root,
                backup_root=Path(settings.backup_root),
                db_path=db_path,
                env_path=env_path,
                cidr_db_path=resolve_cidr_db_path(),
            )
        )
    if plan.get("runtime_backup_cleanup"):
        tasks["runtime_backup_cleanup"] = create_task(run_runtime_backup_cleanup_loop(env_path=env_path))
    if plan.get("cidr_scheduler"):
        tasks["cidr_scheduler"] = create_task(run_cidr_db_scheduler_loop())
    if plan.get("wg_policy_sync"):
        tasks["wg_policy_sync"] = create_task(run_wg_policy_sync_loop())
    if plan.get("node_sync_reconcile"):
        tasks["node_sync_reconcile"] = create_task(run_node_sync_reconcile_loop())
    if plan.get("nightly_idle_restart"):
        tasks["nightly_idle_restart"] = create_task(run_nightly_idle_restart_loop())
    if plan.get("key_rotation"):
        tasks["key_rotation"] = create_task(run_node_key_rotation_loop())
    if plan.get("retention"):
        tasks["retention"] = create_task(run_retention_loop())
    if plan.get("user_reminders"):
        tasks["user_reminders"] = create_task(run_user_reminder_loop())
    if plan.get("noc_report_scheduler"):
        tasks["noc_report_scheduler"] = create_task(run_noc_report_scheduler_loop())
    if plan.get("alert_rules"):
        tasks["alert_rules"] = create_task(run_alert_rules_loop())
    if plan.get("awg2_expire"):
        tasks["awg2_expire"] = create_task(run_awg2_expire_loop())
    if plan.get("access_expiry"):
        tasks["access_expiry"] = create_task(run_access_expiry_loop())
    if plan.get("cloudflare_ips_scheduler"):
        tasks["cloudflare_ips_scheduler"] = create_task(run_cloudflare_ips_scheduler_loop())
    if plan.get("openvpn_buffer_guard"):
        tasks["openvpn_buffer_guard"] = create_task(run_openvpn_buffer_guard_loop())

    tasks["webhook_delivery"] = create_task(run_webhook_delivery_loop())
    tasks["panel_update_check"] = create_task(run_panel_update_check_loop())
    tasks["telegram_polling"] = create_task(run_telegram_polling_loop())

    return tasks


def leader_lock_path(db_path: Path) -> Path:
    return db_path.with_name(f"{db_path.name}.leader.lock")


def _recover_after_takeover() -> None:
    """Clean up work orphaned by the dead leader: stale tasks and HA groups it left pending."""
    try:
        from app.services.background_tasks import background_task_service

        recovered = background_task_service.recover_stale_running_tasks()
        if recovered:
            logger.info("Recovered %d stale background task(s) after leader takeover", recovered)
    except Exception:  # noqa: BLE001 - takeover must still start workers; the failure is logged
        logger.exception("Failed to recover stale background tasks after leader takeover")
    try:
        from app.services.node_sync.group_status import recover_stuck_pending_groups_once

        stuck = recover_stuck_pending_groups_once()
        if stuck:
            logger.info("Marked %d HA group(s) left pending by the dead leader as failed", stuck)
    except Exception:  # noqa: BLE001 - takeover must still start workers; the failure is logged
        logger.exception("Failed to recover pending HA groups after leader takeover")


async def _take_over_leadership(
    lock: WorkerLeaderLock,
    tasks: dict[str, asyncio.Task | None],
    start: Callable[[], dict[str, asyncio.Task | None]],
) -> None:
    while not lock.try_acquire():
        await asyncio.sleep(LEADER_RETRY_SECONDS)
    logger.info("Worker pid=%s took over background tasks", os.getpid())
    _recover_after_takeover()
    try:
        tasks.update(start())
    except Exception:
        logger.exception("Worker pid=%s failed to take over background tasks", os.getpid())
        lock.release()


def start_leader_workers(
    lock: WorkerLeaderLock,
    *,
    start: Callable[[], dict[str, asyncio.Task | None]],
    on_startup: Callable[[], None],
) -> dict[str, asyncio.Task | None]:
    """Run schedulers in one worker; the others wait to take over if it exits.

    ``on_startup`` covers one-shot actions of a fresh panel start (recovering
    interrupted tasks, firewall sync). A worker that takes over later runs
    ``_recover_after_takeover`` for the dead leader's orphans instead: the
    remaining workers never ran those tasks themselves.
    """
    if lock.try_acquire():
        tasks = start()
        on_startup()
        return tasks
    logger.info("Worker pid=%s: background tasks run in another worker", os.getpid())
    tasks: dict[str, asyncio.Task | None] = {}
    tasks["leader_takeover"] = asyncio.create_task(_take_over_leadership(lock, tasks, start))
    return tasks


async def cancel_background_tasks(tasks: dict[str, asyncio.Task | None]) -> None:
    for name, task in tasks.items():
        if task is None:
            continue
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("Background task %s failed while stopping", name)
