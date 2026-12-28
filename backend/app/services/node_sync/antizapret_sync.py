"""HA auto-sync for AntiZapret setup settings (primary → replicas)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.models import BackgroundTask, Node, NodeSyncGroup
from app.services.antizapret_params import ANTIZAPRET_PARAMS, needs_antizapret_restart
from app.services.antizapret_settings import VERIFIED_WRITE_TYPES, setting_write_mismatch_warnings
from app.services.background_tasks import background_task_service
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.groups import get_replica_nodes, is_auto_sync_enabled
from app.services.node_sync.replicate import ReplicateOperation, ReplicateResult, finalize_replicate_outcome

logger = logging.getLogger(__name__)


def replicate_antizapret_settings(
    db: Session,
    group: NodeSyncGroup,
    updates: dict[str, Any],
    *,
    replica_ids: set[int] | None = None,
) -> ReplicateResult:
    """Replicate setup settings from primary to all HA group replicas."""
    result = ReplicateResult(operation=ReplicateOperation.ANTIZAPRET_SETTINGS_PATCH)

    if not is_auto_sync_enabled(group):
        result.skipped = True
        return result

    if not updates:
        finalize_replicate_outcome(
            db,
            group,
            result,
            payload={"updates": updates, "filtered_updates": updates},
            set_synced_on_success=True,
        )
        return result

    has_verified_keys = any(
        (p["type"] in VERIFIED_WRITE_TYPES or p.get("verify_write")) and p["key"] in updates
        for p in ANTIZAPRET_PARAMS
    )
    restart_replica = needs_antizapret_restart(updates)
    subnets_changed = bool({"alternative_client_ip", "alternative_fake_ip"} & set(updates))
    replica_nodes = get_replica_nodes(db, group)
    if replica_ids is not None:
        replica_nodes = [node for node in replica_nodes if node.id in replica_ids]
    for replica_node in replica_nodes:
        try:
            adapter = get_adapter_for_node(replica_node)
            previous_subnets: dict[str, str] = {}
            if subnets_changed:
                try:
                    before = adapter.get_antizapret_settings()
                except Exception as exc:  # noqa: BLE001 — откат подсетей best-effort
                    logger.warning("HA antizapret sync: cannot read subnets on %s: %s", replica_node.name, exc)
                    before = {}
                previous_subnets = {
                    key: before[key]
                    for key in ("alternative_client_ip", "alternative_fake_ip")
                    if key in before
                }
            written = adapter.update_antizapret_settings(updates)
            changed = bool(written.get("changes"))
            if subnets_changed:
                # kresd.conf/proxy.py/services.env setup.sh и update.sh не переписывают:
                # сначала патчим файлы, иначе рестарт поднимет proxy.py со старым fake-пулом.
                try:
                    current = adapter.get_antizapret_settings()
                    outcome = adapter.apply_client_subnets(
                        alternative_client_ip=current.get("alternative_client_ip", "y") == "y",
                        alternative_fake_ip=current.get("alternative_fake_ip", "y") == "y",
                    )
                except Exception:
                    if previous_subnets:
                        try:
                            adapter.update_antizapret_settings(previous_subnets)
                        except Exception as exc:  # noqa: BLE001 — откат best-effort
                            logger.warning(
                                "HA antizapret sync: subnet rollback failed on %s: %s",
                                replica_node.name,
                                exc,
                            )
                    raise
                changed = changed or bool(outcome.get("changed"))
            if restart_replica and changed:
                # up.sh применяет firewall/WARP-ключи только при старте службы antizapret.
                adapter.restart_service("antizapret")
            if has_verified_keys:
                mismatch = setting_write_mismatch_warnings(updates, adapter.get_antizapret_settings())
                if mismatch:
                    raise RuntimeError(" ".join(mismatch))
        except Exception as exc:
            logger.warning(
                "HA antizapret settings sync failed on replica %s: %s",
                replica_node.name,
                exc,
            )
            result.errors.append(
                {"node_id": replica_node.id, "node_name": replica_node.name, "error": str(exc)}
            )
            continue
        result.successes.append({"node_id": replica_node.id, "node_name": replica_node.name})

    finalize_replicate_outcome(
        db,
        group,
        result,
        payload={"updates": updates, "filtered_updates": updates},
        set_synced_on_success=True,
        audit_on_partial_failure=True,
    )
    return result


def heal_antizapret_drift(
    db: Session,
    group: NodeSyncGroup,
    *,
    replica_ids: set[int] | None = None,
) -> dict[str, Any]:
    """Incremental reconcile heal: replicate primary setup settings and enqueue apply on replicas."""
    if not is_auto_sync_enabled(group):
        return {"success": False, "skipped": True, "errors": [], "applied": []}

    primary_node = db.get(Node, group.primary_node_id)
    if primary_node is None:
        return {
            "success": False,
            "skipped": False,
            "errors": [{"error": f"Primary node {group.primary_node_id} not found"}],
            "applied": [],
        }

    try:
        primary_settings = get_adapter_for_node(primary_node).get_antizapret_settings()
    except Exception as exc:
        logger.warning("HA antizapret heal: failed to read primary settings: %s", exc)
        return {
            "success": False,
            "skipped": False,
            "errors": [{"error": str(exc)}],
            "applied": [],
        }

    replicate_result = replicate_antizapret_settings(
        db, group, primary_settings, replica_ids=replica_ids
    )
    if replicate_result.errors:
        return {
            "success": False,
            "skipped": False,
            "errors": replicate_result.errors,
            "applied": replicate_result.successes,
        }

    enqueue_ha_routing_apply_replicas(db, group, created_by_username="system", replica_ids=replica_ids)
    return {
        "success": True,
        "skipped": False,
        "errors": [],
        "applied": replicate_result.successes,
    }


def _recorded_routing_apply(group_id: int, node_id: int, apply: Callable[..., dict[str, Any]]):
    """Verify cannot see a failed doall.sh, so the failure is kept until the replica applies it."""

    def _callable(progress_updater=None) -> dict[str, Any]:
        from app.database import SessionLocal
        from app.services.node_sync.replica_apply import ROUTING_APPLY, record_replica_outcome

        error: str | None = None
        try:
            return apply(progress_updater)
        except Exception as exc:
            error = str(getattr(exc, "detail", None) or exc) or type(exc).__name__
            raise
        finally:
            db = SessionLocal()
            try:
                record_replica_outcome(db, group_id, node_id, ROUTING_APPLY, {"node_id": node_id}, error)
            finally:
                db.close()

    return _callable


def enqueue_ha_routing_apply_replicas(
    db: Session,
    group: NodeSyncGroup,
    *,
    created_by_username: str | None = None,
    replica_ids: set[int] | None = None,
    entries: list[dict[str, Any]] | None = None,
) -> list[BackgroundTask]:
    """Enqueue independent routing apply tasks for each HA replica (non-blocking)."""
    if not is_auto_sync_enabled(group):
        return []

    replica_nodes = get_replica_nodes(db, group)
    if replica_ids is not None:
        replica_nodes = [node for node in replica_nodes if node.id in replica_ids]
    tasks = []
    for replica_node in replica_nodes:
        task = background_task_service.enqueue_background_task(
            "routing_apply_replica",
            # recreate_profiles=False: client.sh 7 on a replica would rebuild
            # .ovpn from replica-local PKI and break byte-parity with primary;
            # routing changes do not affect profile contents.
            _recorded_routing_apply(
                group.id,
                replica_node.id,
                background_task_service.make_routing_apply_for_node_callable(
                    replica_node.id, recreate_profiles=False
                ),
            ),
            created_by_username=created_by_username,
            queued_message=f"Применение маршрутизации на replica «{replica_node.name}»…",
        )
        tasks.append(task)
        if entries is not None:
            entries.append(
                {
                    "task_id": task.id,
                    "node_id": replica_node.id,
                    "node_name": replica_node.name,
                }
            )
    return tasks
