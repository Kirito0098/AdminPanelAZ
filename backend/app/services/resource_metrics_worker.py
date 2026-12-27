"""Background worker — polls node metrics and stores resource history."""

import asyncio
import logging

from app.config import get_settings
from app.database import SessionLocal
from app.models import Node
from app.services.monitoring_overview import _known_offline
from app.services.node_adapter import node_quick_read
from app.services.node_manager import is_vpn_node, get_adapter_for_node
from app.services.admin_notify import admin_notify_service
from app.services.resource_metrics import persist_sample, purge_old_samples
from app.services.background_gate import run_background_step
from app.services.shared_helpers import is_resource_monitor_enabled as _is_resource_monitor_enabled

logger = logging.getLogger(__name__)


async def run_resource_metrics_loop():
    while True:
        settings = get_settings()
        interval = max(5, int(settings.resource_metrics_interval_seconds or 60))
        try:
            if not settings.resource_metrics_enabled:
                logger.debug("resource_metrics skipped — resource_metrics_enabled disabled")
            elif not _is_resource_monitor_enabled():
                logger.debug("resource_metrics skipped — resource_monitor disabled")
            else:
                await run_background_step(_collect_all_nodes)
        except Exception as exc:
            logger.warning("Resource metrics collector error: %s", exc)
        await asyncio.sleep(interval)


def _collect_all_nodes():
    db = SessionLocal()
    try:
        nodes = db.query(Node).all()
        from app.services.node_http_gate import NodeHttpBusy, node_http_gate_nonblocking

        for node in nodes:
            if not is_vpn_node(node) or _known_offline(node):
                continue
            try:
                with node_quick_read(), node_http_gate_nonblocking():
                    adapter = get_adapter_for_node(node)
                    metrics = adapter.get_server_metrics()
                # Sample and alert write to the DB: keep them out of the node slot.
                persist_sample(db, node.id, metrics)
                admin_notify_service.maybe_send_resource_alert(
                    db,
                    cpu_percent=float(metrics.get("cpu_percent") or 0),
                    ram_percent=float(metrics.get("memory_percent") or 0),
                    node_id=node.id,
                    node_name=node.name,
                )
            except NodeHttpBusy:
                logger.debug("Resource metrics skipped for %s: agent slot busy", node.name)
            except Exception as exc:
                logger.debug("Resource metrics collect failed for node %s: %s", node.name, exc)
        # Retention worker purges node_resource_sample when enabled.
        if not get_settings().retention_enabled:
            purge_old_samples(db)
    finally:
        db.close()
