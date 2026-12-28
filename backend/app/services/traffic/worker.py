"""Background traffic collector task."""

import asyncio
import logging
import time

from sqlalchemy import true
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.database import SessionLocal
from app.models import Node, TrafficSessionState
from app.services.awg2_noc import fetch_awg2_peers_for_adapter
from app.services.feature_toggles import is_awg2_enabled
from app.services.monitoring_overview import _known_offline
from app.services.node_adapter import node_quick_read
from app.services.node_manager import is_vpn_node, get_adapter_for_node
from app.services.traffic.collector import (
    TrafficCollectorService,
    build_status_rows,
    record_traffic_poll,
)
from app.services.background_gate import run_background_step

logger = logging.getLogger(__name__)

# Nodes whose last collection failed: the journal gets the first failure and the recovery.
_failing_nodes: set[int] = set()


def _is_traffic_sync_enabled() -> bool:
    """Runtime gate — TRAFFIC_SYNC_ENABLED / traffic_sync can flip without restart."""
    from app.services.feature_guards import get_feature_service

    return get_feature_service().is_enabled("traffic_sync")


async def run_traffic_collector_loop():
    while True:
        settings = get_settings()
        interval = max(5, int(settings.traffic_sync_interval_seconds or 60))
        try:
            if not settings.traffic_sync_enabled or not _is_traffic_sync_enabled():
                logger.debug("traffic_collector skipped — traffic_sync disabled")
                await run_background_step(end_stale_sessions)
            else:
                await run_background_step(_collect_all_nodes)
        except Exception as exc:
            logger.warning("Traffic collector error: %s", exc)
        await asyncio.sleep(interval)


def end_stale_sessions() -> None:
    """Nobody updates sessions while collection is off: without this they stay online forever."""
    db = SessionLocal()
    try:
        ended = (
            db.query(TrafficSessionState)
            .filter(TrafficSessionState.is_active == true())
            .update(
                {
                    TrafficSessionState.is_active: False,
                    TrafficSessionState.ended_at: TrafficSessionState.last_seen_at,
                },
                synchronize_session=False,
            )
        )
        db.commit()
    finally:
        db.close()
    if ended:
        logger.info("Traffic collection is off: %d session(s) closed", ended)


def _reconcile_user_limits(db) -> None:
    """Per-user traffic limits: one pass per tick, after every node's counters are persisted."""
    from app.services.user_traffic_limit import reconcile_user_traffic_limits

    try:
        result = reconcile_user_traffic_limits(db)
    except Exception as exc:  # noqa: BLE001 - per-user enforcement must not break traffic collection
        db.rollback()
        logger.warning("User traffic limit reconcile failed: %s", exc)
        return
    logger.info("User traffic limits blocked=%d unblocked=%d reminded=%d", result["blocked"], result["unblocked"], result["reminded"])


def _collect_all_nodes():
    started = time.perf_counter()
    settings = get_settings()
    db = SessionLocal()
    total_wg_runtime_calls = 0
    nodes_processed = 0
    polled_nodes: list[int] = []
    try:
        nodes = db.query(Node).all()
        awg2_enabled = is_awg2_enabled(db)
        from app.services.node_http_gate import NodeHttpBusy, node_http_gate_nonblocking

        for node in nodes:
            if not is_vpn_node(node) or _known_offline(node):
                continue
            node_id, node_name = node.id, node.name
            node_started = time.perf_counter()
            wg_runtime_calls = 0
            clients_changed = 0
            try:
                with node_quick_read(), node_http_gate_nonblocking():
                    adapter = get_adapter_for_node(node)
                    ovpn = adapter.parse_openvpn_status()
                    wg = adapter.parse_wireguard_status()
                    awg2_peers = fetch_awg2_peers_for_adapter(adapter) if awg2_enabled else []
                status_rows = build_status_rows(ovpn, wg, awg2_peers)
                # DB writes stay outside the slot: a waiter must not race a write transaction.
                collector = TrafficCollectorService(db, node.id)
                collector.persist_snapshot(status_rows)
                if settings.traffic_limit_reconcile_after_sync:
                    from app.services.traffic_limit_reconcile import reconcile_traffic_limit_policies_safe

                    reconcile_result = reconcile_traffic_limit_policies_safe(db, node_id=node.id)
                    wg_runtime_calls = int(reconcile_result.get("wg_runtime_calls") or 0)
                    clients_changed = int(reconcile_result.get("clients_changed") or 0)
                nodes_processed += 1
                polled_nodes.append(node_id)
                if node_id in _failing_nodes:
                    _failing_nodes.discard(node_id)
                    logger.warning("Traffic collect works again for node %s", node_name)
                total_wg_runtime_calls += wg_runtime_calls
                logger.info(
                    "Traffic collect node=%s node_id=%d duration_ms=%d wg_runtime_calls=%d clients_changed=%d",
                    node.name,
                    node.id,
                    int((time.perf_counter() - node_started) * 1000),
                    wg_runtime_calls,
                    clients_changed,
                )
            except NodeHttpBusy:
                logger.debug("Traffic collect skipped for %s: agent slot busy", node_name)
            except SQLAlchemyError as exc:
                db.rollback()
                logger.warning("Traffic collect failed for node %s: %s", node_name, exc)
            except Exception as exc:
                db.rollback()
                if node_id not in _failing_nodes:
                    _failing_nodes.add(node_id)
                    logger.warning("Traffic collect failed for node %s: %s", node_name, exc)
        record_traffic_poll(db, polled_nodes)
        if settings.traffic_limit_reconcile_after_sync:
            _reconcile_user_limits(db)
    finally:
        db.close()
    logger.info(
        "Traffic collect finished nodes=%d duration_ms=%d wg_runtime_calls=%d",
        nodes_processed,
        int((time.perf_counter() - started) * 1000),
        total_wg_runtime_calls,
    )
