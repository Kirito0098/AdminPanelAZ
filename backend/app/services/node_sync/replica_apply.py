"""Применение изменения на репликах HA-группы — общий путь для DNS и OpenVPN-tuning.

Раньше обход реплик был скопирован в роутеры и исполнялся синхронно в запросе:
реплика за дропающим файрволом держала HTTP на полном таймауте адаптера, и админ
жал «Сохранить» повторно. Здесь один helper: применяет в фоновой задаче, собирает
предупреждения и помечает группу failed, если реплика не приняла изменение.

Изменение сначала записывается в ``replica_pending_changes`` и удаляется оттуда, только
когда реплика его приняла: на диске реплики эти настройки проверка паритета не видит.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Node, NodeSyncGroup, ReplicaPendingChange
from app.services.file_editor import EDITABLE_FILES, is_kresd_custom_key
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.antizapret_sync import heal_antizapret_drift
from app.services.node_sync.client_sync import REPLICA_APPLY_TASK, ha_group_lock, ha_group_subject_key
from app.services.node_sync.group_status import mark_group_sync_failed
from app.services.node_sync.groups import (
    find_sync_group_for_primary,
    get_replica_nodes,
    is_auto_sync_enabled,
)

logger = logging.getLogger(__name__)

RETRY_SETTINGS_TASK = "node_sync_retry_settings"
SETTINGS_MISMATCH_KINDS = frozenset({"host_settings", "antizapret_settings"})

ProgressCallback = Callable[[int, str, str | None], None]


@dataclass(frozen=True)
class _ReplicaOperation:
    label: str
    apply: Callable[[Any, dict[str, Any]], Any]


def setup_tuning_updates(duplicate: bool, logs: bool) -> dict[str, str]:
    """Ключи setup AntiZapret: их читает установщик, поэтому переустановка повторит выбор панели."""
    return {
        "OPENVPN_DUPLICATE": "y" if duplicate else "n",
        "OPENVPN_LOG": "y" if logs else "n",
    }


def _apply_awg2_state(adapter, params: dict[str, Any]) -> None:
    from app.database import SessionLocal
    from app.services.node_sync.vpn_state_sync import sync_amneziawg2_state_from_primary

    db = SessionLocal()
    try:
        primary = db.get(Node, params["primary_node_id"])
        replica = db.get(Node, params["replica_node_id"])
        if primary is None or replica is None:
            raise RuntimeError("Узел HA-группы не найден")
        sync_amneziawg2_state_from_primary(get_adapter_for_node(primary), adapter, db=db, replica_node=replica)
    finally:
        db.close()


def _apply_config_files(adapter, params: dict[str, Any]) -> None:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        primary = db.get(Node, params["primary_node_id"])
        if primary is None:
            raise RuntimeError("Основной узел HA-группы не найден")
        source = get_adapter_for_node(primary)
    finally:
        db.close()
    for file_key in params["files"]:
        filename = EDITABLE_FILES[file_key]
        adapter.write_config_file(filename, source.read_config_file(filename))


def _apply_routing(_adapter, params: dict[str, Any]) -> None:
    from app.services.background_tasks import background_task_service

    background_task_service.make_routing_apply_for_node_callable(params["node_id"], recreate_profiles=False)()


# Verify compares files and client names: it cannot see that one of these did not reach the replica.
AWG2_STATE = "awg2_state"
KRESD_FILES = "kresd_files"
ROUTING_APPLY = "routing_apply"

REPLICA_OPERATIONS: dict[str, _ReplicaOperation] = {
    AWG2_STATE: _ReplicaOperation("AWG 2.0: ключи и настройки", _apply_awg2_state),
    KRESD_FILES: _ReplicaOperation("Файлы Knot Resolver", _apply_config_files),
    ROUTING_APPLY: _ReplicaOperation("Применение маршрутизации", _apply_routing),
    "dns_servers": _ReplicaOperation("DNS-серверы", lambda adapter, params: adapter.apply_dns_servers(**params)),
    "openvpn_tuning": _ReplicaOperation(
        "OpenVPN: профили и логи",
        lambda adapter, params: (
            adapter.apply_openvpn_tuning(**params),
            adapter.update_antizapret_settings(setup_tuning_updates(**params)),
        ),
    ),
    "openvpn_mtu": _ReplicaOperation("OpenVPN: MTU", lambda adapter, params: adapter.apply_mtu(**params)),
    "openvpn_dco": _ReplicaOperation("OpenVPN: DCO", lambda adapter, params: adapter.apply_dco(params["enabled"])),
    "openvpn_protocols": _ReplicaOperation(
        "OpenVPN: протоколы", lambda adapter, params: adapter.apply_protocols(params["units"])
    ),
    "openvpn_patch": _ReplicaOperation(
        "OpenVPN: патч", lambda adapter, params: adapter.apply_openvpn_patch(params["algorithm"])
    ),
}


def operation_label(operation: str) -> str:
    spec = REPLICA_OPERATIONS.get(operation)
    return spec.label if spec else operation


def _detail_text(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, str):
        return detail
    if isinstance(detail, dict):
        return str(detail.get("message") or detail)
    return str(detail)


def _result_warnings(value: Any, *, failures_only: bool = False) -> list[str]:
    """Warnings/errors from a replica response (dict or tuple of dicts), not only exceptions."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return []
    if isinstance(value, (list, tuple)):
        collected: list[str] = []
        for item in value:
            collected.extend(_result_warnings(item, failures_only=failures_only))
        return collected
    if not isinstance(value, dict):
        return []

    found: list[str] = []
    warnings = None if failures_only else value.get("warnings")
    if isinstance(warnings, list):
        found.extend(str(item) for item in warnings if item)
    elif isinstance(warnings, str) and warnings.strip():
        found.append(warnings.strip())
    errors = value.get("errors")
    if isinstance(errors, list):
        for entry in errors:
            if isinstance(entry, dict):
                text = entry.get("error") or entry.get("message") or entry.get("stderr")
            else:
                text = entry
            if text:
                found.append(str(text))
    applied = value.get("applied")
    if isinstance(applied, list):
        for entry in applied:
            if isinstance(entry, dict) and entry.get("ok") is False:
                label = entry.get("unit") or entry.get("name") or entry.get("client_name") or ""
                error = entry.get("error") or entry.get("message") or "не применено"
                found.append(f"{label}: {error}" if label else str(error))
    if value.get("success") is False or int(value.get("error_count") or 0) > 0:
        message = value.get("message") or value.get("error")
        if message:
            found.append(str(message))
        elif int(value.get("error_count") or 0) > 0 and not found:
            found.append("операция завершилась с ошибкой")
    deduped: list[str] = []
    for item in found:
        text = str(item).strip()
        if text and text not in deduped:
            deduped.append(text)
    return deduped


def _merge_params(stored: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """A partial choice (only one MTU, one protocol) must not drop the part still owed."""
    merged = dict(stored)
    for key, value in new.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        elif value is not None or key not in merged:
            merged[key] = value
    return merged


def _remember_change(
    db: Session, group_id: int, node_ids: list[int], operation: str, params: dict[str, Any]
) -> None:
    rows = {
        row.node_id: row
        for row in db.query(ReplicaPendingChange).filter(
            ReplicaPendingChange.group_id == group_id, ReplicaPendingChange.operation == operation
        )
    }
    for node_id in node_ids:
        row = rows.get(node_id)
        if row is None:
            db.add(
                ReplicaPendingChange(
                    group_id=group_id, node_id=node_id, operation=operation, params=json.dumps(params)
                )
            )
            continue
        # A complete DNS selection supersedes all previous custom addresses, even omitted scopes.
        if operation == "dns_servers" and params.get("antizapret") and params.get("vpn"):
            row.params = json.dumps(params)
        else:
            row.params = json.dumps(_merge_params(json.loads(row.params), params))
        row.revision += 1
        row.error = None
    db.commit()


def record_replica_outcome(
    db: Session, group_id: int, node_id: int, operation: str, params: dict[str, Any], error: str | None
) -> None:
    """Keep a failure until the replica accepts the same operation; success forgets it."""
    if error is None:
        db.query(ReplicaPendingChange).filter(
            ReplicaPendingChange.group_id == group_id,
            ReplicaPendingChange.node_id == node_id,
            ReplicaPendingChange.operation == operation,
        ).delete(synchronize_session=False)
    else:
        _remember_change(db, group_id, [node_id], operation, params)
        db.query(ReplicaPendingChange).filter(
            ReplicaPendingChange.group_id == group_id,
            ReplicaPendingChange.node_id == node_id,
            ReplicaPendingChange.operation == operation,
        ).update({"error": error[:1000]}, synchronize_session=False)
    db.commit()


def record_file_transfer(
    db: Session, group: NodeSyncGroup, transfer: dict[str, Any], file_keys: list[str], *, run_doall: bool
) -> None:
    """Verify sees the files of config/, but neither the Knot Resolver files nor a failed doall.sh."""
    kresd_keys = [key for key in file_keys if is_kresd_custom_key(key)]
    run_doall = run_doall and len(kresd_keys) < len(file_keys)
    for entry in transfer.get("per_node") or []:
        node_id = entry["node_id"]
        failed = entry.get("status") != "success"
        error = str(entry.get("error") or "файлы не переданы") if failed else None
        if run_doall:
            record_replica_outcome(db, group.id, node_id, ROUTING_APPLY, {"node_id": node_id}, error)
        if not kresd_keys:
            continue
        done = {*(entry.get("transferred_files") or []), *(entry.get("unsupported_files") or [])}
        owed = {key: True for key in kresd_keys if EDITABLE_FILES[key] not in done} if failed else {}
        if owed:
            params = {"primary_node_id": group.primary_node_id, "files": owed}
            record_replica_outcome(db, group.id, node_id, KRESD_FILES, params, error)
            continue
        stored = (
            db.query(ReplicaPendingChange.params)
            .filter_by(group_id=group.id, node_id=node_id, operation=KRESD_FILES)
            .scalar()
        )
        if stored and set(json.loads(stored)["files"]) <= set(kresd_keys):
            record_replica_outcome(db, group.id, node_id, KRESD_FILES, {}, None)


def pending_changes(db: Session, group: NodeSyncGroup) -> list[ReplicaPendingChange]:
    replica_ids = [node.id for node in get_replica_nodes(db, group)]
    return (
        db.query(ReplicaPendingChange)
        .filter(ReplicaPendingChange.group_id == group.id, ReplicaPendingChange.node_id.in_(replica_ids))
        .order_by(ReplicaPendingChange.id)
        .all()
    )


def apply_pending_changes(
    db: Session,
    group: NodeSyncGroup,
    *,
    operation: str | None = None,
    replica_ids: set[int] | None = None,
    progress: ProgressCallback | None = None,
) -> list[str]:
    """Применить записанные изменения; вернуть русские предупреждения, никогда не бросать."""
    warnings: list[str] = []
    with ha_group_lock(group.id):
        todo = [
            (row.id, row.revision, row.node_id, row.operation, json.loads(row.params))
            for row in pending_changes(db, group)
            if (operation is None or row.operation == operation)
            and (replica_ids is None or row.node_id in replica_ids)
        ]
        for index, (row_id, revision, node_id, name, params) in enumerate(todo):
            node = db.get(Node, node_id)
            spec = REPLICA_OPERATIONS.get(name)
            if node is None or spec is None:
                continue
            node_name = node.name
            if progress is not None:
                progress(int(index * 100 / len(todo)), f"{spec.label}: реплика «{node_name}»", None)
            failures: list[str] = []
            notes: list[str] = []
            try:
                adapter = get_adapter_for_node(node)
                # Сеть до реплики не должна держать транзакцию SQLite.
                db.commit()
                revision_token = None
                if name == "dns_servers":
                    from app.services import dns_restore

                    params, preset, revision_token = dns_restore.prepare_replica_dns(adapter, params)
                elif name in ("openvpn_mtu", "openvpn_dco"):
                    from app.services import openvpn_comparison

                    if not openvpn_comparison.before_change(db, node_id, adapter):
                        raise HTTPException(409, "Не удалось сохранить исходные MTU и DCO реплики. Проверьте узел.")
                if name in ("dns_servers", "openvpn_mtu", "openvpn_dco"):
                    # The choice may have been replaced while reading the replica.
                    current = db.query(ReplicaPendingChange.id).filter_by(id=row_id, revision=revision).first()
                    db.commit()
                    if not current:
                        continue
                returned = spec.apply(adapter, {**params, "expected_revision": revision_token} if revision_token else params)
                if name == "dns_servers" and not _result_warnings(returned, failures_only=True):
                    dns_restore.confirm_replica_dns(params, preset, returned)
                    dns_restore.remember_dns(db, node, params, returned)
            except HTTPException as exc:
                failures = [_detail_text(exc)]
            except Exception as exc:  # noqa: BLE001 - одна реплика не должна ломать остальные
                logger.warning("%s: реплика %s (%s): %s", spec.label, node_id, node_name, exc)
                failures = [str(exc) or type(exc).__name__]
            else:
                failures = _result_warnings(returned, failures_only=True)
                notes = _result_warnings(returned)
            same_choice = db.query(ReplicaPendingChange).filter(
                ReplicaPendingChange.id == row_id, ReplicaPendingChange.revision == revision
            )
            if failures:
                same_choice.update({"error": "; ".join(failures)[:1000]}, synchronize_session=False)
            else:
                same_choice.delete(synchronize_session=False)
            db.commit()
            warnings.extend(f"Реплика «{node_name}»: {text}" for text in notes or failures)
    return warnings


def heal_replica_changes(
    db: Session, group: NodeSyncGroup, *, replica_ids: set[int] | None = None
) -> dict[str, Any]:
    warnings = apply_pending_changes(db, group, replica_ids=replica_ids)
    return {"success": not warnings, "errors": [{"error": text} for text in warnings]}


def enqueue_replica_apply(
    db: Session,
    primary_node_id: int,
    operation: str,
    params: dict[str, Any],
    *,
    created_by_username: str | None = None,
) -> str | None:
    """Поставить применение на репликах в фон; None, когда реплик нет или sync_mode=manual_full."""
    group = find_sync_group_for_primary(db, primary_node_id)
    if group is None or not is_auto_sync_enabled(group):
        return None
    replica_ids = [node.id for node in get_replica_nodes(db, group)]
    if not replica_ids:
        return None

    from app.database import SessionLocal
    from app.services.background_tasks import background_task_service

    label = REPLICA_OPERATIONS[operation].label
    group_id = group.id
    expected_sync_task_id = group.last_sync_task_id
    _remember_change(db, group_id, replica_ids, operation, params)

    def _runner(progress_updater: ProgressCallback | None = None) -> dict[str, Any]:
        task_db = SessionLocal()
        try:
            task_group = task_db.get(NodeSyncGroup, group_id)
            warnings = (
                apply_pending_changes(task_db, task_group, operation=operation, progress=progress_updater)
                if task_group is not None
                else []
            )
            if warnings:
                # A late warning from this task must not overwrite a newer sync or a pending claim.
                mark_group_sync_failed(
                    task_db,
                    group_id,
                    "; ".join(warnings),
                    expected_task_id=expected_sync_task_id,
                    skip_if_pending=True,
                )
        finally:
            task_db.close()
        if warnings:
            return {
                "success": False,
                "message": f"{label}: реплики обновлены с предупреждениями",
                "warnings": warnings,
            }
        return {"success": True, "message": f"{label}: изменение применено на репликах"}

    task = background_task_service.enqueue_background_task(
        REPLICA_APPLY_TASK,
        _runner,
        created_by_username=created_by_username,
        queued_message=f"{label}: применение на репликах HA",
        subject_key=ha_group_subject_key(group_id),
    )
    return task.id


def _replicas_with_settings_mismatch(group: NodeSyncGroup) -> set[int]:
    try:
        verify = json.loads(group.last_verify_result or "{}")
    except ValueError:
        return set()
    return {
        int(replica["node_id"])
        for replica in verify.get("replicas") or []
        if any(item.get("kind") in SETTINGS_MISMATCH_KINDS for item in replica.get("mismatches") or [])
    }


def make_retry_settings_callable(group_id: int) -> Callable[..., dict[str, Any]]:
    """«Повторить»: снова отправить на реплики настройки, которые до них не дошли, и проверить."""

    def _callable(progress_updater: ProgressCallback | None = None) -> dict[str, Any]:
        from app.database import SessionLocal
        from app.services.node_sync.verify import verify_sync_group

        db = SessionLocal()
        try:
            group = db.get(NodeSyncGroup, group_id)
            if group is None:
                raise RuntimeError("HA-группа не найдена")
            errors: list[str] = []
            with ha_group_lock(group_id):
                replica_ids = _replicas_with_settings_mismatch(group)
                if replica_ids:
                    if progress_updater:
                        progress_updater(10, "Настройки AntiZapret на репликах…", None)
                    healed = heal_antizapret_drift(db, group, replica_ids=replica_ids)
                    errors.extend(
                        f"{item.get('node_name') or 'Основной узел'}: {item.get('error')}"
                        for item in healed.get("errors") or []
                    )
                errors.extend(apply_pending_changes(db, group, progress=progress_updater))
                result = verify_sync_group(db, group)
            if errors:
                raise RuntimeError("; ".join(errors))
            return {
                "success": True,
                "output": json.dumps({"verify_ready": result.get("ready")}),
                "message": "Настройки отправлены на реплики. " + str(result.get("summary") or ""),
            }
        finally:
            db.close()

    return _callable
