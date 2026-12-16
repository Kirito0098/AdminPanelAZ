"""HA auto-sync for CIDR provider list files (primary → replicas)."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.models import NodeSyncGroup
from app.services.atomic_file import atomic_write_text
from app.services.cidr.constants import IP_FILES
from app.services.cidr.pipeline.constants import LIST_DIR
from app.services.cidr.pipeline.orchestrator import run_multi_deploy
from app.services.node_adapter import NodeAdapter
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.groups import get_replica_nodes, is_auto_sync_enabled
from app.services.node_sync.replicate import ReplicateOperation, ReplicateResult, finalize_replicate_outcome

logger = logging.getLogger(__name__)


def _filenames_to_deploy(primary_adapter: NodeAdapter) -> list[str]:
    overview = primary_adapter.get_routing_overview()
    providers = overview.get("providers") or []
    return [
        str(item["filename"])
        for item in providers
        if item.get("enabled")
        and item.get("has_source")
        and str(item.get("filename") or "") in IP_FILES
    ]


def _stage_primary_list_files(
    primary_adapter: NodeAdapter, filenames: list[str]
) -> tuple[list[str], list[str]]:
    """Copy enabled provider list files from primary into controller LIST_DIR for deploy.

    Returns ``(staged, errors)``: an empty ``staged`` with a non-empty ``errors``
    means the primary could not be read and must not be reported as success.
    """
    os.makedirs(LIST_DIR, exist_ok=True)
    staged: list[str] = []
    errors: list[str] = []
    for filename in filenames:
        try:
            data = primary_adapter.get_provider_content(filename)
            content = data.get("content", "")
        except Exception as exc:  # noqa: BLE001 - one unreadable list must not stop the rest
            logger.warning("HA provider deploy: skip staging %s: %s", filename, exc)
            errors.append(filename)
            continue
        path = os.path.join(LIST_DIR, filename)
        # LIST_DIR is shared with route_budget/deploy: a torn write would be deployed as an artifact.
        atomic_write_text(path, content)
        staged.append(filename)
    return staged, errors


def _deploy_result_to_replicate_result(deploy: dict[str, Any]) -> ReplicateResult:
    result = ReplicateResult(operation=ReplicateOperation.CIDR_DEPLOY_FILES)
    for entry in deploy.get("per_node") or []:
        status = entry.get("status")
        node_payload = {
            "node_id": entry.get("node_id"),
            "node_name": entry.get("node_name"),
            "pushed_files": entry.get("pushed_files") or [],
        }
        if status == "success":
            result.successes.append(node_payload)
        elif status in {"failed", "skipped"}:
            result.errors.append(
                {
                    **node_payload,
                    "error": entry.get("error") or f"deploy {status}",
                }
            )
    return result


def deploy_compiled_providers_to_replicas(
    db: Session,
    group: NodeSyncGroup,
    primary_adapter: NodeAdapter,
    *,
    sync_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """After compile/sync on primary, deploy list files to HA replicas via CIDR deploy path."""
    del sync_result  # reserved for future selective deploy from sync metadata

    if not is_auto_sync_enabled(group):
        return {"skipped": True, "success": False, "deploy": None, "filenames": []}

    replica_nodes = get_replica_nodes(db, group)
    if not replica_nodes:
        result = ReplicateResult(operation=ReplicateOperation.CIDR_DEPLOY_FILES)
        finalize_replicate_outcome(
            db,
            group,
            result,
            payload={"filenames": []},
            set_synced_on_success=True,
        )
        return {"skipped": False, "success": True, "deploy": None, "filenames": []}

    try:
        filenames = _filenames_to_deploy(primary_adapter)
    except Exception as exc:  # noqa: BLE001 - overview failure must finalize the group status, not escape
        logger.warning("HA provider deploy: failed to read primary routing overview: %s", exc)
        result = ReplicateResult(operation=ReplicateOperation.CIDR_DEPLOY_FILES)
        result.errors = [
            {"error": f"Не удалось получить список провайдеров с основного узла: {exc}"}
        ]
        finalize_replicate_outcome(
            db,
            group,
            result,
            payload={"filenames": []},
            set_synced_on_success=False,
        )
        return {"skipped": False, "success": False, "deploy": None, "filenames": [], "errors": result.errors}

    staged, stage_errors = _stage_primary_list_files(primary_adapter, filenames)
    if not staged:
        result = ReplicateResult(operation=ReplicateOperation.CIDR_DEPLOY_FILES)
        if stage_errors:
            # Пустой staged без ошибок — «нет провайдеров с источником», а с ошибками —
            # сбой чтения с primary; второе нельзя выдавать за успешную репликацию.
            result.errors = [
                {
                    "error": (
                        "Не удалось прочитать списки с основного узла: "
                        + ", ".join(stage_errors)
                    )
                }
            ]
        finalize_replicate_outcome(
            db,
            group,
            result,
            payload={"filenames": []},
            set_synced_on_success=not stage_errors,
        )
        return {"skipped": False, "success": not stage_errors, "deploy": None, "filenames": []}

    deploy = run_multi_deploy(
        db,
        target_node_ids=[node.id for node in replica_nodes],
        files=staged,
        sync_after=True,
        apply_after=False,
        triggered_by="ha_routing_sync",
    )
    result = _deploy_result_to_replicate_result(deploy)
    if stage_errors:
        # Частичная ошибка чтения с primary не должна теряться при успешном деплое остальных.
        result.errors.append(
            {
                "error": (
                    "Не удалось прочитать списки с основного узла: "
                    + ", ".join(stage_errors)
                )
            }
        )
    finalize_replicate_outcome(
        db,
        group,
        result,
        payload={"filenames": staged},
        set_synced_on_success=True,
        audit_on_partial_failure=True,
    )
    return {
        "skipped": False,
        "success": bool(deploy.get("success")) and not stage_errors,
        "filenames": staged,
        "deploy": deploy,
        "errors": result.errors,
    }


def _replicate_provider_op(
    db: Session,
    group: NodeSyncGroup,
    *,
    filename: str,
    payload: dict[str, Any],
    replica_call: Callable[[NodeAdapter], None],
) -> ReplicateResult:
    """Run one provider-file operation on every replica; a failed replica does not stop the rest."""
    result = ReplicateResult(operation=ReplicateOperation.CIDR_DEPLOY_FILES)

    if not is_auto_sync_enabled(group):
        result.skipped = True
        return result

    for replica_node in get_replica_nodes(db, group):
        try:
            replica_call(get_adapter_for_node(replica_node))
        except Exception as exc:
            logger.warning(
                "HA provider sync failed on replica %s: %s",
                replica_node.name,
                exc,
            )
            result.errors.append(
                {"node_id": replica_node.id, "node_name": replica_node.name, "error": str(exc)}
            )
            continue
        result.successes.append({"node_id": replica_node.id, "node_name": replica_node.name, "filename": filename})

    finalize_replicate_outcome(
        db,
        group,
        result,
        payload=payload,
        set_synced_on_success=True,
        audit_on_partial_failure=True,
    )
    return result


def replicate_provider_content(
    db: Session,
    group: NodeSyncGroup,
    filename: str,
    content: str,
) -> ReplicateResult:
    """Replicate a provider list file from primary to all HA group replicas."""
    return _replicate_provider_op(
        db,
        group,
        filename=filename,
        payload={"filename": filename},
        replica_call=lambda adapter: adapter.save_provider_content(filename, content),
    )


def replicate_provider_enabled(
    db: Session,
    group: NodeSyncGroup,
    filename: str,
    enabled: bool,
) -> ReplicateResult:
    """Toggle a provider file on all replicas: include/exclude lists must match the primary."""
    return _replicate_provider_op(
        db,
        group,
        filename=filename,
        payload={"filename": filename, "enabled": enabled},
        replica_call=lambda adapter: adapter.set_provider_enabled(filename, enabled),
    )
