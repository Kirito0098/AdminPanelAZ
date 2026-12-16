"""Применение изменения на репликах HA-группы — общий путь для DNS и OpenVPN-tuning.

Раньше обход реплик был скопирован в роутеры и исполнялся синхронно в запросе:
реплика за дропающим файрволом держала HTTP на полном таймауте адаптера, и админ
жал «Сохранить» повторно. Здесь один helper: применяет в фоновой задаче, собирает
предупреждения и помечает группу failed, если реплика не приняла изменение.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Node
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.groups import (
    find_sync_group_for_primary,
    get_replica_nodes,
    is_auto_sync_enabled,
)

logger = logging.getLogger(__name__)

REPLICA_APPLY_TASK_TYPE = "replica_apply"

ProgressCallback = Callable[[int, str, str | None], None]
ApplyToReplica = Callable[[Any], Any]


def _detail_text(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, str):
        return detail
    if isinstance(detail, dict):
        return str(detail.get("message") or detail)
    return str(detail)


def _result_warnings(value: Any) -> list[str]:
    """Warnings/errors from a replica response (dict or tuple of dicts), not only exceptions."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return []
    if isinstance(value, (list, tuple)):
        collected: list[str] = []
        for item in value:
            collected.extend(_result_warnings(item))
        return collected
    if not isinstance(value, dict):
        return []

    found: list[str] = []
    warnings = value.get("warnings")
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


def apply_on_replicas(
    db: Session,
    node_ids: list[int],
    apply_to_replica: ApplyToReplica,
    *,
    label: str,
    progress: ProgressCallback | None = None,
) -> list[str]:
    """Применить на каждой реплике; вернуть русские предупреждения, никогда не бросать."""
    warnings: list[str] = []
    total = len(node_ids)
    for index, node_id in enumerate(node_ids, start=1):
        node = db.get(Node, node_id)
        if node is None:
            continue
        if progress is not None:
            percent = int((index - 1) * 100 / max(total, 1))
            progress(percent, f"{label}: реплика «{node.name}»", None)
        try:
            returned = apply_to_replica(get_adapter_for_node(node))
        except HTTPException as exc:
            warnings.append(f"Реплика «{node.name}»: {_detail_text(exc)}")
        except Exception as exc:  # noqa: BLE001 - одна реплика не должна ломать остальные
            logger.warning("%s: реплика %s (%s): %s", label, node.id, node.name, exc)
            warnings.append(f"Реплика «{node.name}»: {exc}")
        else:
            for warning in _result_warnings(returned):
                warnings.append(f"Реплика «{node.name}»: {warning}")
    return warnings


def enqueue_replica_apply(
    db: Session,
    primary_node_id: int,
    apply_to_replica: ApplyToReplica,
    *,
    label: str,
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
    from app.services.node_sync.group_status import mark_group_sync_failed

    group_id = group.id
    expected_sync_task_id = group.last_sync_task_id

    def _runner(progress_updater: ProgressCallback | None = None) -> dict[str, Any]:
        task_db = SessionLocal()
        try:
            warnings = apply_on_replicas(
                task_db,
                replica_ids,
                apply_to_replica,
                label=label,
                progress=progress_updater,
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
        REPLICA_APPLY_TASK_TYPE,
        _runner,
        created_by_username=created_by_username,
        queued_message=f"{label}: применение на репликах HA",
    )
    return task.id
