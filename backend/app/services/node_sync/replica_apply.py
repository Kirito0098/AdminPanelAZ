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
            apply_to_replica(get_adapter_for_node(node))
        except HTTPException as exc:
            warnings.append(f"Реплика «{node.name}»: {_detail_text(exc)}")
        except Exception as exc:  # noqa: BLE001 - одна реплика не должна ломать остальные
            logger.warning("%s: реплика %s (%s): %s", label, node.id, node.name, exc)
            warnings.append(f"Реплика «{node.name}»: {exc}")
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
                mark_group_sync_failed(task_db, group_id, "; ".join(warnings))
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
