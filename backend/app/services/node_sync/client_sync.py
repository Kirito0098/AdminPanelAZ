"""Auto-sync VPN clients from primary to replicas in a sync group."""

from __future__ import annotations

import fcntl
import logging
import os
import tempfile
import threading
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import BackgroundTask, Node, VpnConfig, VpnType
from app.services.access_policy import delete_policy_for_deleted_client, forget_deleted_openvpn_client
from app.services.background_tasks import background_task_service
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.groups import (
    awaits_first_sync,
    find_sync_group_for_primary,
    get_replica_nodes,
    is_auto_sync_enabled,
)
from app.services.node_sync.group_status import ACTIVE_TASK_STATUSES, group_is_pending
from app.services.node_sync.manual_link import link_primary_config_to_group
from app.services.node_sync.replicate import (
    ReplicateOperation,
    ReplicateResult,
    finalize_replicate_outcome,
    get_shadow_configs,
    replicate_to_replicas,
)
from app.services.node_sync.vpn_state_sync import (
    ReplicaRuntimeError,
    replicate_primary_crypto_to_replicas,
    shared_crypto_sync,
    sync_vpn_crypto_from_primary,
)

logger = logging.getLogger(__name__)

HA_CLIENT_SYNC_TASK = "ha_client_sync"
REPLICA_APPLY_TASK = "replica_apply"
# A hung task must not switch the parity checks off for good.
_ACTIVE_SYNC_MAX_AGE = timedelta(minutes=30)


def ha_group_subject_key(group_id: int) -> str:
    return f"ha-group:{group_id}"


def replica_sync_in_progress(group_id: int) -> bool:
    """Changes are on their way to the replicas: a difference found now proves nothing."""
    for task_type in (HA_CLIENT_SYNC_TASK, REPLICA_APPLY_TASK):
        task = background_task_service.find_active_task(task_type, subject_key=ha_group_subject_key(group_id))
        if task is not None and datetime.utcnow() - task.created_at < _ACTIVE_SYNC_MAX_AGE:
            return True
    return False


HA_GROUP_LOCK_DIR = Path(os.environ.get("HA_GROUP_LOCK_DIR", "/run/adminpanelaz/ha-locks"))
_PENDING_WAIT_SECONDS = 900
_GROUP_LOCK_STATE = threading.local()


def _ha_group_lock_dir() -> Path:
    try:
        HA_GROUP_LOCK_DIR.mkdir(parents=True, exist_ok=True)
        return HA_GROUP_LOCK_DIR
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "adminpanelaz-ha-locks"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


@contextmanager
def ha_group_lock(group_id: int) -> Iterator[None]:
    """Serialize HA crypto ops (client sync, AWG2 overlay) per sync group.

    File-based ``flock``: cross-process safe (multi-worker) and still serializes
    threads within one process (separate open file descriptions block each other).
    Re-entrant within one thread so Setup -> shared domain -> Push full can nest.
    """
    held = getattr(_GROUP_LOCK_STATE, "held", None)
    if held is None:
        held = set()
        _GROUP_LOCK_STATE.held = held
    if group_id in held:
        yield
        return
    handle = (_ha_group_lock_dir() / f"group-{group_id}.lock").open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        held.add(group_id)
        yield
    finally:
        held.discard(group_id)
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _ha_group_lock(group_id: int) -> Iterator[None]:
    return ha_group_lock(group_id)


def format_ha_replicate_errors(result: dict[str, Any] | None) -> str | None:
    if not result:
        return None
    errors = result.get("errors") or []
    if not errors:
        return None
    nodes = ", ".join(str(entry.get("node_name") or entry.get("node_id") or "?") for entry in errors)
    first_error = str(errors[0].get("error") or "неизвестная ошибка")
    return f"Не удалось синхронизировать VPN-ключи на реплику ({nodes}): {first_error}"


def replicate_client_create(
    db: Session,
    group,
    primary_config: VpnConfig,
) -> dict[str, Any]:
    """Create matching client on all replicas and linked VpnConfig rows."""
    result = replicate_to_replicas(
        db,
        group,
        ReplicateOperation.CLIENT_CREATE,
        {"primary_config": primary_config},
    )
    return result.to_legacy_dict()


def purge_ha_shadow_configs(db: Session, primary_config_id: int) -> int:
    """Remove replica VpnConfig rows pointing at a primary (FK safety before primary delete)."""
    return (
        db.query(VpnConfig)
        .filter(VpnConfig.ha_primary_config_id == primary_config_id)
        .delete(synchronize_session=False)
    )


def maybe_replicate_config_metadata(
    db: Session,
    *,
    node_id: int,
    primary_config: VpnConfig,
) -> dict[str, Any] | None:
    group = find_sync_group_for_primary(db, node_id)
    if not group or not is_auto_sync_enabled(group):
        return None
    result = replicate_to_replicas(
        db,
        group,
        ReplicateOperation.CLIENT_METADATA_PATCH,
        {"primary_config": primary_config},
    )
    return result.to_legacy_dict()


def _group_is_pending_now(group_id: int) -> bool:
    from app.models import NodeSyncGroup

    check_db = SessionLocal()
    try:
        status = (
            check_db.query(NodeSyncGroup.sync_status)
            .filter(NodeSyncGroup.id == group_id)
            .scalar()
        )
        return status == "pending" or getattr(status, "value", None) == "pending"
    finally:
        check_db.close()


@dataclass
class _ClientSyncBatch:
    """Client operations of one group that share a task until it starts copying."""

    payloads: list[dict[str, Any]]
    task: BackgroundTask | None = None


_open_batches: dict[int, _ClientSyncBatch] = {}
_open_batches_lock = threading.RLock()


def _close_batch(group_id: int, batch: _ClientSyncBatch) -> list[dict[str, Any]]:
    """Later operations go to a new batch: this one is about to read the primary."""
    with _open_batches_lock:
        if _open_batches.get(group_id) is batch:
            del _open_batches[group_id]
        return list(batch.payloads)


def _join_open_batch(group_id: int, payload: dict[str, Any]) -> BackgroundTask | None:
    batch = _open_batches.get(group_id)
    if batch is None or batch.task is None:
        return None
    task = background_task_service.get_task(batch.task.id)
    if task is None or task.status not in ACTIVE_TASK_STATUSES:
        # The task ended without running (panel busy with a restore): do not add to a dead batch.
        return None
    batch.payloads.append(payload)
    background_task_service.update_background_task(
        task.id, message=f"HA sync: в очереди операций с клиентами — {len(batch.payloads)}"
    )
    return task


def _enqueue_ha_client_sync(
    *,
    group_id: int,
    op: str,
    created_by_username: str | None,
    queued_message: str,
    payload: dict[str, Any],
) -> BackgroundTask:
    """One waiting task per group: a mass operation must not take every background thread."""
    with _open_batches_lock:
        joined = _join_open_batch(group_id, payload)
        if joined is not None:
            return joined

        batch = _ClientSyncBatch(payloads=[payload])

        def _callable(progress_updater=None) -> dict[str, Any]:
            if progress_updater:
                progress_updater(20, f"HA sync ({op})…")
            deadline = time.monotonic() + _PENDING_WAIT_SECONDS
            try:
                while True:
                    with _ha_group_lock(group_id):
                        if not _group_is_pending_now(group_id):
                            return _run_ha_client_sync_batch(_close_batch(group_id, batch))
                    if time.monotonic() >= deadline:
                        raise RuntimeError(
                            f"HA-группа {group_id} остаётся в статусе pending — повторите синхронизацию клиента"
                        )
                    time.sleep(0.5)
            finally:
                _close_batch(group_id, batch)

        _open_batches[group_id] = batch
        try:
            batch.task = background_task_service.enqueue_background_task(
                HA_CLIENT_SYNC_TASK,
                _callable,
                created_by_username=created_by_username,
                queued_message=queued_message,
                subject_key=ha_group_subject_key(group_id),
            )
        except Exception:
            _close_batch(group_id, batch)
            raise
        return batch.task


def _client_key(payload: dict[str, Any]) -> tuple[str, str]:
    return str(payload["vpn_type"]), str(payload["client_name"]).lower()


def _run_ha_client_sync_batch(payloads: list[dict[str, Any]]) -> dict[str, Any]:
    if len(payloads) == 1:
        return _run_ha_client_sync_payload(payloads[0])

    last_delete = {_client_key(item): index for index, item in enumerate(payloads) if item["op"] == "delete"}
    # A client created and deleted while waiting is only a delete by now: its row is gone.
    todo = [
        item
        for index, item in enumerate(payloads)
        if item["op"] == "delete" or index > last_delete.get(_client_key(item), -1)
    ]
    failures: list[str] = []
    with shared_crypto_sync(Counter(VpnType(item["vpn_type"]) for item in todo)):
        for item in todo:
            try:
                _run_ha_client_sync_payload(item)
            except Exception as exc:  # noqa: BLE001 - one client must not drop the rest of the batch
                failures.append(f"«{item['client_name']}»: {exc}")
    if failures:
        shown = "; ".join(failures[:5])
        more = f"; и ещё {len(failures) - 5}" if len(failures) > 5 else ""
        raise RuntimeError(f"Не синхронизировано клиентов: {len(failures)} из {len(todo)}. {shown}{more}")
    return {"ok": True, "op": "batch", "count": len(todo)}


def _run_ha_client_sync_payload(payload: dict[str, Any]) -> dict[str, Any]:
    from app.models import NodeSyncGroup

    op = str(payload.get("op") or "")
    group_id = int(payload["group_id"])
    db = SessionLocal()
    try:
        group = db.get(NodeSyncGroup, group_id)
        if not group:
            raise RuntimeError(f"HA-группа {group_id} не найдена")

        if group_is_pending(db, group):
            logger.info(
                "HA client sync пропущен: группа %s в статусе pending (идёт Push full)",
                group_id,
            )
            return {"ok": True, "op": op, "skipped_pending": True}
        if awaits_first_sync(group):
            logger.info("HA client sync пропущен: группа %s ещё не синхронизирована", group_id)
            return {"ok": True, "op": op, "skipped_first_sync": True}

        if op == "create":
            # A delete can overtake a queued create. SQLite may also reuse its row id.
            query = db.query(VpnConfig).filter_by(
                id=int(payload["primary_config_id"]), node_id=group.primary_node_id
            )
            if "client_name" in payload and "vpn_type" in payload:
                query = query.filter_by(client_name=payload["client_name"], vpn_type=VpnType(payload["vpn_type"]))
            config = query.one_or_none()
            if config is None:
                return {"ok": True, "op": op, "skipped_deleted": True}
            if is_auto_sync_enabled(group):
                result = replicate_client_create(db, group, config)
            else:
                crypto = replicate_primary_crypto_to_replicas(db, group, config)
                # Manual mode links before enqueue. The row can disappear during the network copy.
                result = {
                    "replicated": crypto.get("successes") or [],
                    "errors": crypto.get("errors") or [],
                    "linked": True,
                    "crypto": crypto,
                }
            db.commit()
            errors = result.get("errors") or []
            if errors:
                raise RuntimeError(format_ha_replicate_errors(result) or "HA create sync failed")
            return {"ok": True, "op": op, "result": result}

        if op == "renew_cert":
            config = db.get(VpnConfig, int(payload["primary_config_id"]))
            if not config:
                raise RuntimeError("Конфиг для HA renew не найден")
            cert_expire_days = int(payload["cert_expire_days"])
            if is_auto_sync_enabled(group):
                result = replicate_to_replicas(
                    db,
                    group,
                    ReplicateOperation.CLIENT_RENEW_CERT,
                    {"primary_config": config, "cert_expire_days": cert_expire_days},
                ).to_legacy_dict()
            else:
                if config.vpn_type != VpnType.openvpn:
                    return {"ok": True, "op": op, "skipped": True}
                crypto = replicate_primary_crypto_to_replicas(db, group, config)
                for shadow in get_shadow_configs(db, group, config):
                    shadow.cert_expire_days = cert_expire_days
                    shadow.cert_expires_at = config.cert_expires_at
                result = {
                    "successes": crypto.get("successes") or [],
                    "errors": crypto.get("errors") or [],
                    "crypto": crypto,
                }
            db.commit()
            errors = result.get("errors") or []
            if errors:
                raise RuntimeError(format_ha_replicate_errors(result) or "HA renew sync failed")
            return {"ok": True, "op": op, "result": result}

        if op == "delete":
            # Primary DB row / shadows may already be gone; sync disk state to replicas.
            result = _sync_delete_to_replicas_disk(
                db,
                group,
                node_id=int(payload["node_id"]),
                client_name=str(payload["client_name"]),
                vpn_type=VpnType(str(payload["vpn_type"])),
            )
            db.commit()
            errors = result.get("errors") or []
            if errors:
                raise RuntimeError(format_ha_replicate_errors(result) or "HA delete sync failed")
            return {"ok": True, "op": op, "result": result}

        raise RuntimeError(f"Неизвестная HA sync операция: {op}")
    finally:
        db.close()


def _delete_replica_shadow_and_policy(
    db: Session,
    replica_node: Node,
    *,
    client_name: str,
    vpn_type: VpnType,
) -> None:
    """Delete replica shadow row and access policy for a client removed on primary."""
    shadow_query = db.query(VpnConfig).filter(
        VpnConfig.node_id == replica_node.id,
        VpnConfig.vpn_type == vpn_type,
    )
    if vpn_type == VpnType.openvpn:
        shadow_query = shadow_query.filter(VpnConfig.client_name == client_name)
    else:
        shadow_query = shadow_query.filter(func.lower(VpnConfig.client_name) == client_name.strip().lower())
    shadow_query.delete(synchronize_session=False)
    delete_policy_for_deleted_client(
        db, node_id=replica_node.id, client_name=client_name, vpn_type=vpn_type
    )


def _sync_delete_to_replicas_disk(
    db: Session,
    group,
    *,
    node_id: int,
    client_name: str,
    vpn_type: VpnType,
) -> dict[str, Any]:
    """After primary disk delete (+ DB purge), push crypto state to replicas.

    Завершается через ``finalize_replicate_outcome``: ошибка на реплике должна
    отмечаться в ``sync_status`` группы и уведомлять о дрейфе, как у остальных HA-операций.
    """
    primary_node = db.get(Node, node_id)
    if not primary_node:
        raise RuntimeError(f"Primary node {node_id} не найден")
    primary_adapter = get_adapter_for_node(primary_node)
    result = ReplicateResult(operation=ReplicateOperation.CLIENT_DELETE)
    for replica_node in get_replica_nodes(db, group):
        # Сброс banned_clients прошлой итерации не должен держать write-lock,
        # пока идёт сеть к следующей реплике.
        db.commit()
        drift_error: str | None = None
        try:
            replica_adapter = get_adapter_for_node(replica_node)
            try:
                sync_vpn_crypto_from_primary(
                    primary_adapter,
                    replica_adapter,
                    vpn_type,
                    db=db,
                    replica_node=replica_node,
                    client_name=client_name if vpn_type != VpnType.openvpn else None,
                    openvpn_multihome=replica_node.openvpn_multihome,
                )
            except ReplicaRuntimeError as exc:
                # Файлы уже скопированы, клиента на реплике нет: строки в базе убираем и при дрейфе.
                logger.warning("HA async delete: runtime drift on replica %s: %s", replica_node.name, exc)
                drift_error = str(exc)
            if vpn_type == VpnType.openvpn:
                forget_deleted_openvpn_client(
                    db, replica_adapter, node_id=replica_node.id, client_name=client_name
                )
            _delete_replica_shadow_and_policy(
                db, replica_node, client_name=client_name, vpn_type=vpn_type
            )
        except Exception as exc:  # noqa: BLE001 — сбой одной реплики не должен останавливать остальные
            logger.warning("HA async delete failed on replica %s: %s", replica_node.name, exc)
            result.errors.append(
                {"node_id": replica_node.id, "node_name": replica_node.name, "error": str(exc)}
            )
            continue
        entry = {"node_id": replica_node.id, "node_name": replica_node.name}
        if drift_error is None:
            result.successes.append(entry)
        else:
            result.drifts.append({**entry, "error": drift_error})
    finalize_replicate_outcome(
        db,
        group,
        result,
        payload={"client_name": client_name},
        set_synced_on_success=False,
    )
    legacy = result.to_legacy_dict()
    legacy["successes"] = result.successes
    legacy["drifts"] = result.drifts
    return legacy


def _group_to_sync(db: Session, node_id: int):
    """HA group of this primary whose replicas take client changes.

    While the first full sync runs the change waits for its end: the archive may already be taken.
    """
    group = find_sync_group_for_primary(db, node_id)
    if group and awaits_first_sync(group) and not group_is_pending(db, group):
        return None
    return group


def enqueue_maybe_replicate_create(
    db: Session,
    *,
    node_id: int,
    primary_config: VpnConfig,
    created_by_username: str | None = None,
) -> dict[str, Any] | None:
    """Queue HA create sync; returns ``{task_id}`` or None when node is not an HA primary."""
    group = _group_to_sync(db, node_id)
    if not group:
        return None
    if not is_auto_sync_enabled(group):
        link_primary_config_to_group(db, group, primary_config)
        db.flush()
    task = _enqueue_ha_client_sync(
        group_id=group.id,
        op="create",
        created_by_username=created_by_username,
        queued_message=f"HA sync: создание «{primary_config.client_name}»…",
        payload={
            "op": "create",
            "group_id": group.id,
            "primary_config_id": primary_config.id,
            "client_name": primary_config.client_name,
            "vpn_type": primary_config.vpn_type.value,
        },
    )
    return {"task_id": task.id, "queued": True}


def enqueue_maybe_replicate_delete(
    db: Session,
    *,
    node_id: int,
    primary_config: VpnConfig,
    created_by_username: str | None = None,
) -> dict[str, Any] | None:
    """Queue HA delete disk sync. Caller still purges shadow rows and deletes primary."""
    group = _group_to_sync(db, node_id)
    if not group:
        return None
    task = _enqueue_ha_client_sync(
        group_id=group.id,
        op="delete",
        created_by_username=created_by_username,
        queued_message=f"HA sync: удаление «{primary_config.client_name}»…",
        payload={
            "op": "delete",
            "group_id": group.id,
            "node_id": node_id,
            "client_name": primary_config.client_name,
            "vpn_type": primary_config.vpn_type.value,
        },
    )
    return {"task_id": task.id, "queued": True}


def enqueue_maybe_replicate_cert_renew(
    db: Session,
    *,
    node_id: int,
    primary_config: VpnConfig,
    cert_expire_days: int,
    created_by_username: str | None = None,
) -> dict[str, Any] | None:
    group = _group_to_sync(db, node_id)
    if not group:
        return None
    task = _enqueue_ha_client_sync(
        group_id=group.id,
        op="renew_cert",
        created_by_username=created_by_username,
        queued_message=f"HA sync: продление «{primary_config.client_name}»…",
        payload={
            "op": "renew_cert",
            "group_id": group.id,
            "primary_config_id": primary_config.id,
            "client_name": primary_config.client_name,
            "vpn_type": primary_config.vpn_type.value,
            "cert_expire_days": cert_expire_days,
        },
    )
    return {"task_id": task.id, "queued": True}
