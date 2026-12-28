"""CIDR pipeline orchestration: ingest → compile → deploy → apply."""

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.services.plural import FILES, ON_NODES, plural_ru
from app.cidr_database import CidrSessionLocal
from app.models import Node, NodeStatus
from app.services.cidr.apply_pipeline import apply_routing_changes
from app.services.cidr.cidr_notify import (
    maybe_notify_deploy_failed,
    maybe_notify_ingest_partial,
    maybe_notify_rollback_failed,
)
from app.services.cidr.pipeline.deploy import _normalize_filenames, compute_artifact_stamp, push_cidr_artifacts
from app.services.cidr.pipeline.db_pipeline import update_cidr_files_from_db
from app.services.cidr.pipeline.db_service import CidrDbUpdaterService
from app.services.cidr.pipeline.file_pipeline import rollback_from_runtime_backup
from app.services.cidr.pipeline.manual_entries import (
    read_custom_list,
    remember_custom_list,
    sync_custom_list,
)
from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY
from app.services.node_adapter import NodeAdapter, RemoteNodeAdapter
from app.services.node_manager import is_vpn_node, get_active_node, get_adapter_for_node

logger = logging.getLogger(__name__)


def run_ingest(
    db: Session,
    *,
    triggered_by: str = "cron",
    selected_files: list[str] | None = None,
    progress_callback=None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Download provider CIDRs into SQLite (ingest stage)."""
    svc = CidrDbUpdaterService(db=db)
    try:
        result = svc.refresh_all_providers(
            triggered_by=triggered_by,
            selected_files=selected_files,
            progress_callback=progress_callback,
            dry_run=dry_run,
        )
    finally:
        svc.close()
    maybe_notify_ingest_partial(db, result, triggered_by=triggered_by)
    return result


def run_compile(*, progress_callback=None, **kwargs) -> dict[str, Any]:
    """Generate CIDR list files from DB (compile stage)."""
    result = update_cidr_files_from_db(progress_callback=progress_callback, **kwargs)
    if result.get("success") or result.get("updated"):
        result["artifact_stamp"] = compute_artifact_stamp()
    return result


def run_deploy(
    adapter: NodeAdapter,
    files: list[str] | list[dict] | None = None,
    *,
    db: Session | None = None,
    node: Node | None = None,
    deployed_node_ids: set[int] | None = None,
    contents: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Deploy compiled artifacts to a node.

    Local adapter: sync list → config via ``sync_cidr_providers``.
    Remote adapter: push LIST_DIR artifacts, then sync on the node.

    ``db`` + ``node`` enable the HA step: a deploy to the primary is replicated to the
    replicas of its sync group, so a failover does not serve stale lists.

    ``contents`` replaces the compiled artifacts: LIST_DIR is neither read nor written.
    """
    if isinstance(adapter, RemoteNodeAdapter):
        push_result = push_cidr_artifacts(adapter, filenames=files, contents=contents)
        sync_result = adapter.sync_cidr_providers()
        result: dict[str, Any] = {
            "mode": "remote",
            "pushed": push_result["pushed"],
            "failed": push_result["failed"],
            "skipped": push_result["skipped"],
            "sync": sync_result,
        }
    else:
        sync_result = adapter.sync_cidr_providers(
            only=_normalize_filenames(files) if files else None, contents=contents
        )
        inner = sync_result.get("sync") or {}
        result = {
            "mode": "local",
            # ``pushed`` stays "really changed"; ``synced`` is the deploy volume for the UI.
            "pushed": list(inner.get("updated") or []),
            "synced": list(inner.get("synced") or []),
            "skipped": list(inner.get("missing_sources") or []),
            "sync": sync_result,
        }

    if db is not None and node is not None:
        ha = _replicate_deploy_to_ha(
            db,
            node,
            adapter,
            skip_node_ids=set(deployed_node_ids or ()) | {node.id},
        )
        if ha is not None:
            result["ha_replicas"] = ha
            ha_warnings = _ha_replica_warnings(result)
            if ha_warnings:
                result["warnings"] = ha_warnings
    return result


def _replicate_deploy_to_ha(
    db: Session,
    node: Node,
    adapter: NodeAdapter,
    *,
    skip_node_ids: set[int],
) -> dict[str, Any] | None:
    """Replicate a primary deploy to HA replicas; replica errors never fail the deploy."""
    from app.services.node_sync.groups import (
        find_sync_group_for_primary,
        get_replica_nodes,
        is_auto_sync_enabled,
    )

    group = find_sync_group_for_primary(db, node.id)
    if group is None or not is_auto_sync_enabled(group):
        return None
    replica_ids = {replica.id for replica in get_replica_nodes(db, group)}
    if not replica_ids:
        return None
    if replica_ids & skip_node_ids:
        # Replicas are already in this deploy target: pushing twice only doubles the traffic.
        logger.info("CIDR deploy: replicas already targeted, HA replication skipped")
        return None

    from app.services.node_sync.provider_sync import deploy_compiled_providers_to_replicas

    try:
        return deploy_compiled_providers_to_replicas(db, group, adapter)
    except Exception as exc:
        logger.warning("CIDR deploy: HA replica replication failed: %s", exc)
        return {"skipped": False, "success": False, "error": str(exc), "filenames": []}


def run_apply(
    adapter: NodeAdapter,
    *,
    sync_after: bool = True,
    apply_after: bool = False,
    ensure_openvpn_multihome: bool = False,
) -> dict[str, Any]:
    """Sync CIDR providers and optionally run doall.sh (profiles via Providers → doall + 7)."""
    return apply_routing_changes(
        adapter,
        sync=sync_after,
        doall=apply_after,
        ips_only=True,
        ensure_multihome=ensure_openvpn_multihome,
    )


def resolve_deploy_targets(
    db: Session,
    *,
    target_node_ids: list[int] | None = None,
    all_online: bool = False,
    target_node_id: int | None = None,
) -> tuple[list[Node], list[dict[str, Any]]]:
    """Resolve nodes to deploy to; offline/missing nodes are returned as skipped entries."""
    skipped: list[dict[str, Any]] = []

    def _skip_proxy(node: Node) -> dict[str, Any]:
        return {
            "node_id": node.id,
            "node_name": node.name,
            "status": "skipped",
            "pushed_files": [],
            "failed": [],
            "error": "Прокси-узел: списки CIDR и файлы AntiZapret сюда не применяются",
        }

    if all_online:
        nodes = db.query(Node).filter(Node.status == NodeStatus.online).order_by(Node.id).all()
        vpn_nodes: list[Node] = []
        for node in nodes:
            if is_vpn_node(node):
                vpn_nodes.append(node)
            else:
                skipped.append(_skip_proxy(node))
        return vpn_nodes, skipped

    requested_ids: list[int] = []
    if target_node_ids:
        requested_ids = list(dict.fromkeys(target_node_ids))
    elif target_node_id is not None:
        requested_ids = [target_node_id]
    else:
        return [get_active_node(db)], skipped

    nodes: list[Node] = []
    for node_id in requested_ids:
        node = db.query(Node).filter(Node.id == node_id).first()
        if not node:
            skipped.append(
                {
                    "node_id": node_id,
                    "node_name": None,
                    "status": "skipped",
                    "pushed_files": [],
                    "failed": [],
                    "error": f"Узел {node_id} не найден",
                }
            )
            continue
        if not is_vpn_node(node):
            skipped.append(_skip_proxy(node))
            continue
        if node.status != NodeStatus.online:
            skipped.append(
                {
                    "node_id": node.id,
                    "node_name": node.name,
                    "status": "skipped",
                    "pushed_files": [],
                    "failed": [],
                    "error": "Узел недоступен",
                }
            )
            logger.info(
                "CIDR deploy: node %s (id=%s) offline — skipped, queued for manual retry",
                node.name,
                node.id,
            )
            continue
        nodes.append(node)
    return nodes, skipped


def _deploy_single_node(
    node: Node,
    adapter: NodeAdapter,
    *,
    files: list[str] | list[dict] | None,
    sync_after: bool,
    apply_after: bool,
    db: Session | None = None,
    deployed_node_ids: set[int] | None = None,
    contents: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Push artifacts to one node, then optional sync/apply."""
    entry: dict[str, Any] = {
        "node_id": node.id,
        "node_name": node.name,
        "pushed_files": [],
        "failed": [],
    }
    try:
        deploy_result = run_deploy(
            adapter,
            files=files,
            db=db,
            node=node,
            deployed_node_ids=deployed_node_ids,
            contents=contents,
        )
    except Exception as exc:
        entry["status"] = "failed"
        entry["error"] = str(exc)
        entry["failed"] = [{"file": "*", "error": str(exc)}]
        return entry

    failed = deploy_result.get("failed") or []
    pushed = deploy_result.get("pushed") or []
    synced = deploy_result.get("synced") or []
    skipped = deploy_result.get("skipped") or []
    entry["pushed_files"] = pushed
    entry["synced_files"] = synced
    entry["updated_files"] = pushed
    entry["failed"] = failed
    if deploy_result.get("sync") is not None:
        entry["sync"] = deploy_result["sync"]
    if deploy_result.get("ha_replicas") is not None:
        entry["ha_replicas"] = deploy_result["ha_replicas"]

    if failed:
        entry["status"] = "failed"
        entry["error"] = f"Ошибка развёртывания: {plural_ru(len(failed), FILES)}"
        return entry

    if not pushed and not synced and skipped:
        # Nothing compiled for enabled providers: that is a real problem, not a success.
        entry["status"] = "skipped"
        entry["error"] = "Нечего разворачивать: нет собранных файлов для включённых провайдеров"
        return entry

    if apply_after:
        apply_result = run_apply(
            adapter,
            sync_after=False,
            apply_after=True,
            ensure_openvpn_multihome=bool(node.openvpn_multihome),
        )
        entry.update(apply_result)
    elif sync_after and deploy_result.get("mode") != "local":
        apply_result = run_apply(adapter, sync_after=not bool(pushed), apply_after=False)
        entry.update(apply_result)

    entry["status"] = "success"
    entry["noop"] = len(pushed) == 0
    return entry


def ha_replica_warning_entries(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Structured replica failures from one deploy entry for warnings and UI rows."""
    ha = entry.get("ha_replicas")
    if not isinstance(ha, dict) or ha.get("skipped") or ha.get("success"):
        return []
    warnings: list[dict[str, Any]] = []
    for item in (ha.get("deploy") or {}).get("per_node") or []:
        if not isinstance(item, dict):
            continue
        error = str(item.get("error") or "").strip()
        if error and item.get("status") != "success":
            warnings.append(
                {
                    "node_id": (
                        item.get("node_id")
                        if item.get("node_id") is not None
                        else entry.get("node_id", 0)
                    ),
                    "node_name": item.get("node_name") or item.get("node_id"),
                    "status": "warning",
                    "error": error,
                }
            )
    if warnings:
        return warnings
    error = str(ha.get("error") or "").strip()
    if error:
        return [
            {
                "node_id": entry.get("node_id") if entry.get("node_id") is not None else 0,
                "node_name": "HA-реплики",
                "status": "warning",
                "error": error,
            }
        ]
    errors = ha.get("errors") or []
    if isinstance(errors, list):
        messages = [str(item.get("error") or "").strip() for item in errors if isinstance(item, dict)]
        messages = [message for message in messages if message]
        if messages:
            return [
                {
                    "node_id": entry.get("node_id") if entry.get("node_id") is not None else 0,
                    "node_name": "HA-реплики",
                    "status": "warning",
                    "error": "; ".join(messages),
                }
            ]
    return []


def _ha_replica_warnings(entry: dict[str, Any]) -> list[str]:
    """Replica failures from ``ha_replicas`` as human-readable warnings, without failing the deploy."""
    ha = entry.get("ha_replicas")
    if not isinstance(ha, dict) or ha.get("skipped") or ha.get("success"):
        return []
    if ha.get("error"):
        return [f"HA-реплики не обновлены: {ha['error']}"]
    warnings: list[str] = []
    for item in ha_replica_warning_entries(entry):
        node_name = item.get("node_name") or item.get("node_id")
        if node_name == "HA-реплики":
            warnings.append(f"HA-реплики не обновлены: {item['error']}")
        else:
            warnings.append(f"HA-реплика «{node_name}»: {item['error']}")
    return warnings


def run_multi_deploy(
    db: Session,
    *,
    target_node_ids: list[int] | None = None,
    all_online: bool = False,
    target_node_id: int | None = None,
    files: list[str] | list[dict] | None = None,
    sync_after: bool = True,
    apply_after: bool = False,
    triggered_by: str | None = None,
    contents: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Deploy CIDR artifacts to one or more nodes; offline nodes are skipped and logged."""
    nodes, skipped = resolve_deploy_targets(
        db,
        target_node_ids=target_node_ids,
        all_online=all_online,
        target_node_id=target_node_id,
    )
    per_node: list[dict[str, Any]] = list(skipped)
    all_pushed: list[str] = []
    all_failed: list[dict[str, str]] = []
    deployed_node_ids = {node.id for node in nodes}

    for node in nodes:
        try:
            adapter = get_adapter_for_node(node)
        except Exception as exc:
            per_node.append(
                {
                    "node_id": node.id,
                    "node_name": node.name,
                    "status": "failed",
                    "pushed_files": [],
                    "failed": [{"file": "*", "error": str(exc)}],
                    "error": str(exc),
                }
            )
            all_failed.append({"file": "*", "error": str(exc)})
            continue

        entry = _deploy_single_node(
            node,
            adapter,
            files=files,
            sync_after=sync_after,
            apply_after=apply_after,
            db=db,
            deployed_node_ids=deployed_node_ids,
            contents=contents,
        )
        per_node.append(entry)
        all_pushed.extend(entry.get("pushed_files") or [])
        all_failed.extend(entry.get("failed") or [])

    success_nodes = [e for e in per_node if e.get("status") == "success"]
    failed_nodes = [e for e in per_node if e.get("status") == "failed"]
    skipped_nodes = [e for e in per_node if e.get("status") == "skipped"]
    warnings = [warning for entry in per_node for warning in _ha_replica_warnings(entry)]
    pushed_total = len(all_pushed)
    synced_total = sum(
        len(entry.get("synced_files") or entry.get("pushed_files") or []) for entry in success_nodes
    )
    node_count = len(success_nodes)

    if failed_nodes:
        message = f"Развёртывание завершено с ошибками на {plural_ru(len(failed_nodes), ON_NODES)}"
    elif skipped_nodes and not success_nodes and not nodes:
        message = f"Нет узлов на связи для развёртывания ({len(skipped_nodes)} пропущено)"
    elif synced_total == 0:
        message = "Нечего разворачивать: файлы не собраны (выполните сборку — этап 2)"
    elif pushed_total == 0:
        message = f"Развёрнуто на {plural_ru(node_count, ON_NODES)}: файлов {synced_total}, изменений нет"
    else:
        message = (
            f"Развёрнуто на {plural_ru(node_count, ON_NODES)}, файлов: {synced_total} "
            f"(изменено {pushed_total})"
        )

    result = {
        "success": len(failed_nodes) == 0 and node_count > 0 and synced_total > 0,
        "noop": pushed_total == 0 and not failed_nodes,
        "message": message,
        "artifact_stamp": compute_artifact_stamp(),
        "per_node": per_node,
        "deploy": {
            "pushed": all_pushed,
            "failed": all_failed,
        },
        "nodes_deployed": node_count,
        "nodes_failed": len(failed_nodes),
        "nodes_skipped": len(skipped_nodes),
    }
    # Replica problems are reported, not fatal: the primary deploy already succeeded.
    if warnings:
        result["warnings"] = warnings
    maybe_notify_deploy_failed(db, result, triggered_by=triggered_by)
    return result


def run_rollback(
    db: Session,
    backup_stamp: str,
    *,
    selected_files: list[str] | None = None,
    redeploy_after: bool = False,
    target_node_ids: list[int] | None = None,
    all_online: bool = False,
    target_node_id: int | None = None,
    sync_after: bool = True,
    apply_after: bool = False,
    triggered_by: str | None = None,
    progress_callback=None,
) -> dict[str, Any]:
    """Restore controller LIST_DIR from runtime_backups; optionally redeploy to nodes."""
    # The rollback overwrites custom-ips.txt: keep what the user typed there since the last build.
    cidr_db = CidrSessionLocal()
    try:
        sync_custom_list(db, cidr_db)
    finally:
        cidr_db.close()
    result = rollback_from_runtime_backup(
        backup_stamp,
        selected_files=selected_files,
        progress_callback=progress_callback,
    )
    if CUSTOM_PROVIDER_KEY in (result.get("restored") or []):
        remember_custom_list(db, read_custom_list() or "")
    if not result.get("success"):
        maybe_notify_rollback_failed(db, result, triggered_by=triggered_by)
        return result

    result["artifact_stamp"] = compute_artifact_stamp()

    if redeploy_after:
        deploy_result = run_multi_deploy(
            db,
            target_node_ids=target_node_ids,
            all_online=all_online,
            target_node_id=target_node_id,
            files=result.get("restored"),
            sync_after=sync_after,
            apply_after=apply_after,
            triggered_by=triggered_by,
        )
        result["deploy"] = deploy_result.get("deploy")
        result["per_node"] = deploy_result.get("per_node")
        result["nodes_deployed"] = deploy_result.get("nodes_deployed")
        result["nodes_failed"] = deploy_result.get("nodes_failed")
        result["nodes_skipped"] = deploy_result.get("nodes_skipped")
        deploy_warnings = list(deploy_result.get("warnings") or [])
        if deploy_warnings:
            existing_warnings = list(result.get("warnings") or [])
            result["warnings"] = [
                *existing_warnings,
                *[warning for warning in deploy_warnings if warning not in existing_warnings],
            ]
        result["success"] = bool(deploy_result.get("success"))
        if result["success"]:
            result["message"] = (
                f"{result.get('message', '')} · развёрнуто на {plural_ru(deploy_result.get('nodes_deployed', 0), ON_NODES)}"
            ).strip(" ·")
        else:
            result["message"] = deploy_result.get("message") or result.get("message")

    maybe_notify_rollback_failed(db, result, triggered_by=triggered_by)
    return result
