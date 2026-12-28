"""Background queue: doall + HA config replicate, recreate profiles, AWG2 HA sync."""

from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import BackgroundTask, Node
from app.services.background_tasks import background_task_service, find_active_heavy_apply_task
from app.services.cidr.apply_pipeline import apply_key_for_adapter, apply_slot
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.config_sync import maybe_replicate_config_files
from app.services.node_sync.groups import awaits_first_sync, find_sync_group_for_primary, get_replica_nodes
from app.services.node_sync.vpn_state_sync import (
    Awg2NotInstalledError,
    ReplicaRuntimeError,
    sync_amneziawg2_state_from_primary,
)
from app.services.openvpn_profile_repair import recreate_openvpn_profiles
from app.services.profile_delivery import load_node_remote_hosts

logger = logging.getLogger(__name__)

CONFIG_APPLY_TASK = "config_apply"
RECREATE_PROFILES_TASK = "recreate_profiles"
HA_AWG2_SYNC_TASK = "ha_awg2_sync"

# A saved file must be applied: the task waits for the running apply of the node instead of skipping doall.
APPLY_WAIT_SECONDS = 30 * 60
APPLY_POLL_SECONDS = 3.0


def _wait_for_task(task_id: str) -> bool:
    """Wait until the task ends. Tasks wait only for older ones, so they cannot block each other."""
    deadline = time.monotonic() + APPLY_WAIT_SECONDS
    while True:
        task = background_task_service.get_task(task_id)
        if task is None or task.status not in ("queued", "running"):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(APPLY_POLL_SECONDS)


def enqueue_doall_and_replicate(
    *,
    node_id: int,
    file_keys: list[str],
    content_overrides: dict[str, str] | None,
    created_by_username: str | None,
    run_doall: bool = True,
    run_replicate: bool = True,
    queued_message: str | None = None,
) -> BackgroundTask:
    """After files are already written on primary: doall (no client.sh 7) then HA replicate."""
    captured_keys = list(file_keys)
    captured_overrides = dict(content_overrides) if content_overrides else None
    captured_doall = bool(run_doall)
    captured_replicate = bool(run_replicate)
    captured_node_id = int(node_id)

    wait_for: str | None = None
    if captured_doall:
        check_db = SessionLocal()
        try:
            active = find_active_heavy_apply_task(check_db, node_id=captured_node_id)
            wait_for = active.id if active is not None else None
        finally:
            check_db.close()

    def _callable(progress_updater=None) -> dict[str, Any]:
        if wait_for is not None:
            if progress_updater:
                progress_updater(5, "Ждём, пока закончится другое применение на узле…")
            if not _wait_for_task(wait_for):
                message = "Файлы сохранены, но не применены: узел слишком долго занят другим применением"
                return {"success": False, "message": message, "error": message, "node_id": captured_node_id}
        db = SessionLocal()
        try:
            node = db.get(Node, captured_node_id)
            if node is None:
                raise RuntimeError(f"Узел {captured_node_id} не найден")
            adapter = get_adapter_for_node(node)
            output = ""
            if captured_doall:
                if progress_updater:
                    progress_updater(15, f"{node.name}: doall.sh…")
                # Explicit False: edit/settings save must not drag in client.sh 7.
                result = background_task_service.task_run_doall(
                    adapter,
                    progress_updater,
                    recreate_profiles=False,
                    hosts=None,
                    ensure_openvpn_multihome=bool(node.openvpn_multihome),
                )
                output = str(result.get("output") or "")
            if captured_replicate and captured_keys:
                if progress_updater:
                    progress_updater(70, f"{node.name}: HA-репликация файлов…")
                replication = maybe_replicate_config_files(
                    db,
                    node_id=captured_node_id,
                    file_keys=captured_keys,
                    run_doall=captured_doall,
                    content_overrides=captured_overrides,
                )
                db.commit()
                errors = (replication or {}).get("errors") or []
                if errors:
                    details = "; ".join(
                        f"{item.get('node_name') or item.get('node_id') or 'реплика'}: "
                        f"{item.get('error') or item.get('message') or 'ошибка'}"
                        for item in errors
                        if isinstance(item, dict)
                    )
                    message = "Файлы сохранены, но HA-репликация завершилась с ошибками"
                    return {
                        "success": False,
                        "message": message,
                        "error": f"{message}: {details}" if details else message,
                        "output": output,
                        "node_id": captured_node_id,
                    }
                if (
                    isinstance(replication, dict)
                    and replication.get("success") is False
                    and not replication.get("skipped")
                ):
                    message = "Файлы сохранены, но HA-репликация не удалась"
                    return {
                        "success": False,
                        "message": message,
                        "error": message,
                        "output": output,
                        "node_id": captured_node_id,
                    }
            return {"success": True, "ok": True, "output": output, "node_id": captured_node_id}
        finally:
            db.close()

    return background_task_service.enqueue_background_task(
        CONFIG_APPLY_TASK,
        _callable,
        created_by_username=created_by_username,
        queued_message=queued_message or "Применение конфигурации в фоне…",
        subject_key=f"node:{node_id}:config-apply",
    )


def enqueue_recreate_profiles(
    *,
    node_id: int,
    created_by_username: str | None,
) -> BackgroundTask:
    captured_node_id = int(node_id)

    def _callable(progress_updater=None) -> dict[str, Any]:
        db = SessionLocal()
        try:
            node = db.get(Node, captured_node_id)
            if node is None:
                raise RuntimeError(f"Узел {captured_node_id} не найден")
            if progress_updater:
                progress_updater(20, f"{node.name}: client.sh 7…")
            adapter = get_adapter_for_node(node)
            with apply_slot(node_key=apply_key_for_adapter(adapter)):
                result = recreate_openvpn_profiles(
                    adapter,
                    hosts=load_node_remote_hosts(db, captured_node_id),
                )
            if not result.success:
                raise RuntimeError(
                    result.errors[0] if result.errors else "Ошибка пересоздания профилей"
                )
            return {"ok": True, "output": result.output or ""}
        finally:
            db.close()

    return background_task_service.enqueue_background_task(
        RECREATE_PROFILES_TASK,
        _callable,
        created_by_username=created_by_username,
        queued_message="Пересоздание профилей поставлено в очередь",
        subject_key=f"node:{node_id}:recreate-profiles",
    )


def run_ha_awg2_sync(db: Session, *, primary_node_id: int) -> dict[str, Any]:
    """Sync AWG2 overlay primary → replicas; a failure marks the group and the task (never raises)."""
    from app.services.node_sync.replica_apply import AWG2_STATE, record_replica_outcome
    from app.services.node_sync.replicate import (
        ReplicateOperation,
        ReplicateResult,
        finalize_replicate_outcome,
    )

    try:
        group = find_sync_group_for_primary(db, primary_node_id)
        if not group or awaits_first_sync(group):
            return {"attempted": False, "errors": []}
        primary = db.get(Node, primary_node_id)
        if primary is None:
            raise RuntimeError("Основной узел не найден")
        primary_adapter = get_adapter_for_node(primary)
        result = ReplicateResult(operation=ReplicateOperation.AWG2_STATE_SYNC)
        for replica in get_replica_nodes(db, group):
            entry = {"node_id": replica.id, "node_name": replica.name}
            params = {"primary_node_id": primary_node_id, "replica_node_id": replica.id}
            error: str | None = None
            try:
                sync_amneziawg2_state_from_primary(
                    primary_adapter,
                    get_adapter_for_node(replica),
                    db=db,
                    replica_node=replica,
                )
                result.successes.append(entry)
            except Exception as exc:  # noqa: BLE001 - one replica must not stop the rest
                db.rollback()
                logger.warning("HA AWG2 sync failed on replica %s: %s", entry["node_name"], exc)
                error = str(getattr(exc, "detail", None) or exc) or type(exc).__name__
                target = result.drifts if isinstance(exc, ReplicaRuntimeError) else result.errors
                target.append({**entry, "error": error})
                if isinstance(exc, Awg2NotInstalledError):
                    # Verify reports the missing layer itself, a retry cannot help.
                    continue
            record_replica_outcome(db, group.id, entry["node_id"], AWG2_STATE, params, error)
        finalize_replicate_outcome(db, group, result, set_synced_on_success=False)
        errors = [*result.errors, *result.drifts]
        if not errors:
            return {"attempted": True, "errors": []}
        return _ha_awg2_failure([{"node_name": item["node_name"], "error": item["error"]} for item in errors])
    except Exception as exc:  # noqa: BLE001
        logger.warning("HA AWG2 sync failed to start: %s", exc)
        return _ha_awg2_failure([{"node_name": None, "error": str(exc)}])


def _ha_awg2_failure(errors: list[dict[str, str | None]]) -> dict[str, Any]:
    details = "; ".join(
        f"«{item['node_name']}»: {item['error']}" if item["node_name"] else str(item["error"]) for item in errors
    )
    message = f"AWG 2.0 не обновлён на репликах. {details}"
    return {"success": False, "attempted": True, "errors": errors, "message": message, "error": message}


def enqueue_ha_awg2_sync(
    *,
    primary_node_id: int,
    created_by_username: str | None = None,
) -> BackgroundTask | None:
    """Queue AWG2 HA push if node is HA primary; None when no sync group."""
    db = SessionLocal()
    try:
        group = find_sync_group_for_primary(db, primary_node_id)
        if not group or awaits_first_sync(group):
            return None
        group_id = group.id
    finally:
        db.close()

    def _callable(progress_updater=None) -> dict[str, Any]:
        from app.services.node_sync.client_sync import ha_group_lock

        with ha_group_lock(group_id):
            if progress_updater:
                progress_updater(25, "HA AWG2 sync…")
            worker = SessionLocal()
            try:
                return run_ha_awg2_sync(worker, primary_node_id=primary_node_id)
            finally:
                worker.close()

    return background_task_service.enqueue_background_task(
        HA_AWG2_SYNC_TASK,
        _callable,
        created_by_username=created_by_username,
        queued_message="HA-синхронизация AZ-AWG2 в фоне…",
        subject_key=f"ha-group:{group_id}",
    )
