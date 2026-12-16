"""Background worker — collects panel process metrics on the controller."""

import asyncio
import logging

from app.config import get_settings
from app.database import SessionLocal
from app.services.admin_notify import admin_notify_service
from app.services.panel_resource_metrics import persist_sample, purge_old_samples
from app.services.resource_alert_sustained import SustainedMetricSource
from app.services.background_gate import run_background_step
from app.services.shared_helpers import is_resource_monitor_enabled as _is_resource_monitor_enabled

logger = logging.getLogger(__name__)


async def run_panel_resource_metrics_loop():
    while True:
        settings = get_settings()
        interval = max(5, int(settings.panel_resource_metrics_interval_seconds or 60))
        try:
            if not settings.panel_resource_metrics_enabled:
                logger.debug("panel_resource_metrics skipped — panel_resource_metrics_enabled disabled")
            elif not _is_resource_monitor_enabled():
                logger.debug("panel_resource_metrics skipped — resource_monitor disabled")
            else:
                await run_background_step(_collect_sample)
            # Host snapshots may be written even when the panel worker is off, and
            # retention.py only runs when retention is enabled.
            if not settings.retention_enabled:
                await run_background_step(_purge_samples)
        except Exception as exc:
            logger.warning("Panel resource metrics collector error: %s", exc)
        await asyncio.sleep(interval)


def _purge_samples() -> None:
    db = SessionLocal()
    try:
        purge_old_samples(db)
    finally:
        db.close()


def _collect_sample():
    db = SessionLocal()
    try:
        from app.services.panel_resource_collector import collect_panel_metrics

        metrics = collect_panel_metrics()
        persist_sample(db, metrics)
        # Retention worker purges panel_resource_sample when enabled.
        if not get_settings().retention_enabled:
            purge_old_samples(db)
        admin_notify_service.maybe_send_resource_alert(
            db,
            cpu_percent=float(metrics.get("backend_cpu_percent") or 0),
            ram_percent=None,
            node_name="Panel",
            cpu_source=SustainedMetricSource.panel_backend_cpu,
        )
    finally:
        db.close()
