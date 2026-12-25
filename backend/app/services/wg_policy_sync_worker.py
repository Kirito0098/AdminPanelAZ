"""Background WG/AWG access policy sync worker (ported from AdminAntizapret wg_awg_policy_sync)."""

import asyncio
import logging
import time
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import Node, NodeStatus, WgAccessPolicy, AmneziaWg2AccessPolicy
from app.services.access_policy import AccessPolicyService, is_node_unreachable
from app.services.node_manager import is_vpn_node, get_adapter_for_node, node_metadata_dict
from app.services.background_gate import run_background_step

logger = logging.getLogger(__name__)
_startup_full_sync_done = False
# None on first startup pass (all nodes); a set of node ids that still wait for full sync.
_startup_full_sync_pending: set[int] | None = None


def _is_wg_policy_sync_enabled() -> bool:
    """Runtime gate — WG_POLICY_SYNC_ENABLED / wg_policy_sync can flip without restart."""
    from app.services.feature_guards import get_feature_service

    return get_feature_service().is_enabled("wg_policy_sync")


def _candidate_node_ids(
    db: Session,
    *,
    sync_all_runtime: bool,
    node_ids: set[int] | None,
    exclude_node_ids: set[int] | None = None,
) -> tuple[list[int], int]:
    candidates: list[int] = []
    skipped_empty = 0
    skipped_offline = 0
    for node in db.query(Node).order_by(Node.id).all():
        if not is_vpn_node(node):
            continue
        if node_ids is not None and node.id not in node_ids:
            continue
        if exclude_node_ids and node.id in exclude_node_ids:
            continue
        # A node known to be down would only cost a timeout; its blocks are repeated once it answers again.
        if not sync_all_runtime and node.status == NodeStatus.offline and get_settings().node_health_sync_enabled:
            skipped_offline += 1
            continue
        # Avoid adapter/SSH setup when the node has no WG/AWG2 policy rows to reconcile.
        if not sync_all_runtime:
            has_policy = (
                db.query(WgAccessPolicy.id)
                .filter(WgAccessPolicy.node_id == node.id)
                .limit(1)
                .first()
            )
            has_awg2_policy = (
                db.query(AmneziaWg2AccessPolicy.id)
                .filter(AmneziaWg2AccessPolicy.node_id == node.id)
                .limit(1)
                .first()
            )
            if has_policy is None and has_awg2_policy is None:
                skipped_empty += 1
                continue
        candidates.append(node.id)
    if skipped_offline:
        logger.debug("WG policy sync skipped %d offline node(s)", skipped_offline)
    # Release the read transaction before the per-node network calls.
    db.commit()
    return candidates, skipped_empty


def reconcile_wg_policies_for_all_nodes(
    db: Session,
    *,
    sync_all_runtime: bool = False,
    node_ids: set[int] | None = None,
    exclude_node_ids: set[int] | None = None,
) -> dict:
    total_blocked = 0
    total_unblocked = 0
    nodes_processed = 0
    total_wg_runtime_calls = 0
    total_clients_changed = 0
    total_awg2_blocked = 0
    total_awg2_unblocked = 0
    nodes_failed = 0
    nodes_busy = 0
    pending_node_ids: list[int] = []

    candidates, nodes_skipped_empty = _candidate_node_ids(
        db,
        sync_all_runtime=sync_all_runtime,
        node_ids=node_ids,
        exclude_node_ids=exclude_node_ids,
    )
    for node_id in candidates:
        node = db.get(Node, node_id)
        if node is None:
            continue
        try:
            from app.services.node_http_gate import NodeHttpBusy, node_http_gate_nonblocking

            with node_http_gate_nonblocking():
                result = _reconcile_for_node(db, node, sync_all_runtime=sync_all_runtime)
            db.commit()
        except NodeHttpBusy:
            db.rollback()
            nodes_busy += 1
            pending_node_ids.append(node_id)
            logger.debug("WG policy sync skipped node %s: agent slot busy", node_id)
            continue
        except Exception as exc:
            db.rollback()
            nodes_failed += 1
            pending_node_ids.append(node_id)
            logger.warning("WG policy sync skipped node %s: %s", node_id, exc)
            continue
        if result.get("wg_policy_reconcile") == "ok":
            nodes_processed += 1
            total_blocked += len(result.get("blocked_clients") or [])
            total_unblocked += len(result.get("unblocked_clients") or [])
            total_wg_runtime_calls += int(result.get("wg_runtime_calls") or 0)
            total_clients_changed += int(result.get("clients_changed") or 0)
            total_awg2_blocked += len(result.get("awg2_blocked_clients") or [])
            total_awg2_unblocked += len(result.get("awg2_unblocked_clients") or [])
        else:
            pending_node_ids.append(node_id)
    return {
        "wg_policy_sync": "ok",
        "nodes_processed": nodes_processed,
        "nodes_skipped_empty": nodes_skipped_empty,
        "nodes_failed": nodes_failed,
        "nodes_busy": nodes_busy,
        "pending_node_ids": sorted(set(pending_node_ids)),
        "blocked_clients": total_blocked,
        "unblocked_clients": total_unblocked,
        "awg2_blocked_clients": total_awg2_blocked,
        "awg2_unblocked_clients": total_awg2_unblocked,
        "wg_runtime_calls": total_wg_runtime_calls,
        "clients_changed": total_clients_changed,
    }


def _reconcile_for_node(db: Session, node: Node, *, sync_all_runtime: bool = False) -> dict:
    settings = get_settings()
    meta = node_metadata_dict(node)
    antizapret_path = Path(str(meta.get("antizapret_path") or settings.antizapret_path))
    node_id = node.id
    try:
        db.expunge(node)
    except Exception:  # noqa: BLE001 - test doubles/plain nodes are not session-bound
        pass
    # Close the read transaction before adapter setup / runtime calls.
    db.commit()
    svc = AccessPolicyService(
        db,
        antizapret_path=antizapret_path,
        node_id=node_id,
        adapter=get_adapter_for_node(node),
    )
    wg_error: Exception | None = None
    result: dict = {}
    try:
        result = svc.reconcile_all_wg_policies(
            apply_runtime=True,
            node_id=node_id,
            sync_all_runtime=sync_all_runtime,
        )
    except Exception as exc:  # noqa: BLE001 - raised below, after AWG 2.0 got its own pass
        if is_node_unreachable(exc):
            raise
        db.rollback()
        wg_error = exc
    awg2_result = svc.reconcile_all_awg2_policies(
        apply_runtime=True,
        node_id=node_id,
        sync_all_runtime=sync_all_runtime,
    )
    if awg2_result.get("awg2_policy_reconcile") == "ok":
        result["awg2_blocked_clients"] = awg2_result.get("blocked_clients") or []
        result["awg2_unblocked_clients"] = awg2_result.get("unblocked_clients") or []
    if wg_error is not None:
        raise wg_error
    return result


def reconcile_wg_policies_safe(
    db: Session,
    *,
    sync_all_runtime: bool = False,
    node_ids: set[int] | None = None,
    exclude_node_ids: set[int] | None = None,
) -> dict:
    try:
        return reconcile_wg_policies_for_all_nodes(
            db,
            sync_all_runtime=sync_all_runtime,
            node_ids=node_ids,
            exclude_node_ids=exclude_node_ids,
        )
    except Exception as exc:
        logger.warning("WG policy sync failed: %s", exc)
        return {"wg_policy_sync": "error", "error": str(exc)}


def _reconcile_all_nodes_once(
    *,
    sync_all_runtime: bool = False,
    node_ids: set[int] | None = None,
    exclude_node_ids: set[int] | None = None,
) -> dict:
    started = time.perf_counter()
    db = SessionLocal()
    try:
        result = reconcile_wg_policies_safe(
            db,
            sync_all_runtime=sync_all_runtime,
            node_ids=node_ids,
            exclude_node_ids=exclude_node_ids,
        )
        if result.get("wg_policy_sync") == "ok":
            logger.info(
                "WG policy sync: nodes=%d skipped_empty=%d failed=%d busy=%d blocked=%d unblocked=%d "
                "awg2_blocked=%d awg2_unblocked=%d "
                "clients_changed=%d wg_runtime_calls=%d duration_ms=%d sync_all_runtime=%s",
                result.get("nodes_processed", 0),
                result.get("nodes_skipped_empty", 0),
                result.get("nodes_failed", 0),
                result.get("nodes_busy", 0),
                result.get("blocked_clients", 0),
                result.get("unblocked_clients", 0),
                result.get("awg2_blocked_clients", 0),
                result.get("awg2_unblocked_clients", 0),
                result.get("clients_changed", 0),
                result.get("wg_runtime_calls", 0),
                int((time.perf_counter() - started) * 1000),
                sync_all_runtime,
            )
        return result
    finally:
        db.close()


async def run_wg_policy_sync_loop() -> None:
    """Policy sync loop — re-checks wg_policy_sync each tick (toggle can flip without restart)."""
    global _startup_full_sync_done, _startup_full_sync_pending

    while True:
        settings = get_settings()
        interval = max(30, int(settings.wg_policy_sync_interval_seconds or 120))
        try:
            if not _is_wg_policy_sync_enabled():
                logger.debug("wg_policy_sync skipped — wg_policy_sync disabled")
            elif not _startup_full_sync_done:
                target_ids = _startup_full_sync_pending
                if target_ids is not None:
                    # An unreachable node keeps the startup sync pending; the others still need their regular pass.
                    await run_background_step(
                        _reconcile_all_nodes_once,
                        sync_all_runtime=False,
                        exclude_node_ids=set(target_ids),
                    )
                result = await run_background_step(
                    _reconcile_all_nodes_once,
                    sync_all_runtime=True,
                    node_ids=target_ids,
                )
                if result is None:
                    # Step skipped during a backup restore: keep startup full-sync pending.
                    pass
                elif result.get("wg_policy_sync") == "ok":
                    pending = set(result.get("pending_node_ids") or [])
                    if pending or int(result.get("nodes_failed") or 0) > 0:
                        _startup_full_sync_pending = pending or target_ids
                    else:
                        _startup_full_sync_done = True
                        _startup_full_sync_pending = None
            else:
                await run_background_step(_reconcile_all_nodes_once, sync_all_runtime=False)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("WG policy sync error: %s", exc)
        await asyncio.sleep(interval)
