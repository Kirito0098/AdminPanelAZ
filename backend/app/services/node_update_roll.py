"""Sequential rolling node updates via background task."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Node, NodeStatus
from app.services.background_tasks import background_task_service
from app.services.node_manager import (
    is_vpn_node,
    check_node_health,
    get_adapter_for_node,
    proxy_is_not_vpn_message,
    update_node_from_health,
)

logger = logging.getLogger(__name__)

RESTART_WAIT_ATTEMPTS = 3
RESTART_WAIT_PAUSE_SECONDS = 20.0
RESTART_WAIT_BUDGET_SECONDS = 60.0
LOCAL_NODE_UPDATE_MESSAGE = (
    "Локальный узел обновляется вместе с панелью — отдельное обновление агента не требуется"
)
AGENT_RETURN_TIMEOUT_MESSAGE = "Узел обновлён, но agent не вернулся после перезапуска"


def _wait_agent_return(node: Node, db: Session) -> bool:
    """An agent that is restarting answers only once it is back: without this wait the task reports success."""
    deadline = time.monotonic() + RESTART_WAIT_BUDGET_SECONDS
    for _attempt in range(RESTART_WAIT_ATTEMPTS):
        pause = min(RESTART_WAIT_PAUSE_SECONDS, max(0.0, deadline - time.monotonic()))
        if pause > 0:
            time.sleep(pause)
        health = check_node_health(node)
        update_node_from_health(node, health, db)
        if health.get("status") == "online":
            return True
        if time.monotonic() >= deadline:
            break
    return False


def _update_single_node(node_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        node = db.query(Node).filter(Node.id == node_id).first()
        if not node:
            return {"node_id": node_id, "ok": False, "error": "узел не найден"}
        if node.is_local:
            return {
                "node_id": node.id,
                "node_name": node.name,
                "ok": False,
                "skipped": True,
                "message": LOCAL_NODE_UPDATE_MESSAGE,
            }
        if not is_vpn_node(node):
            return {
                "node_id": node_id,
                "node_name": node.name,
                "ok": False,
                "error": proxy_is_not_vpn_message(node),
            }

        if node.status == NodeStatus.offline:
            health = check_node_health(node)
            update_node_from_health(node, health, db)
            db.commit()
            db.refresh(node)
            if node.status == NodeStatus.offline:
                return {"node_id": node_id, "node_name": node.name, "ok": False, "error": "узел недоступен"}

        adapter = get_adapter_for_node(node)
        result = adapter.apply_update()
        success = bool(result.get("success"))
        if success and result.get("restarting"):
            if not _wait_agent_return(node, db):
                return {
                    "node_id": node.id,
                    "node_name": node.name,
                    "ok": False,
                    "message": AGENT_RETURN_TIMEOUT_MESSAGE,
                    "restarting": True,
                    "errors": [AGENT_RETURN_TIMEOUT_MESSAGE],
                }
        elif success:
            health = check_node_health(node)
            update_node_from_health(node, health, db)
            db.commit()

        return {
            "node_id": node.id,
            "node_name": node.name,
            "ok": success,
            "message": result.get("message"),
            "restarting": bool(result.get("restarting")),
            "errors": result.get("errors") or [],
        }
    except Exception as exc:
        db.rollback()
        logger.exception("Rolling update failed for node %s: %s", node_id, exc)
        return {"node_id": node_id, "ok": False, "error": str(exc)}
    finally:
        db.close()


def run_node_update_roll(
    *,
    node_ids: list[int],
    progress_updater: Callable[[int, str, str | None], None] | None = None,
) -> dict[str, Any]:
    unique_ids = list(dict.fromkeys(node_ids))
    total = len(unique_ids)
    if not total:
        return {
            "message": "Нет узлов для обновления",
            "output": json.dumps({"succeeded": [], "failed": [], "skipped": [], "node_ids": []}, ensure_ascii=False),
        }

    succeeded: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for idx, node_id in enumerate(unique_ids, start=1):
        result = _update_single_node(node_id)
        if result.get("skipped"):
            skipped.append(result)
        elif result.get("ok"):
            succeeded.append(result)
        else:
            failed.append(result)
        if progress_updater:
            label = result.get("node_name") or str(node_id)
            pct = int(idx * 100 / total)
            progress_updater(pct, f"{label} ({idx}/{total})")

    summary = {
        "node_ids": unique_ids,
        "total": total,
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
    }
    msg = f"Обновление узлов: {len(succeeded)}/{total}"
    if skipped:
        msg += f", пропущено: {len(skipped)}"
    msg += f", ошибок: {len(failed)}"
    return {
        "message": msg,
        "output": json.dumps(summary, ensure_ascii=False),
    }


def enqueue_node_update_roll(
    db: Session,
    *,
    node_ids: list[int],
    actor_username: str,
) -> str:
    unique_ids = list(dict.fromkeys(node_ids))
    if not unique_ids:
        raise ValueError("Укажите хотя бы один узел")

    missing = [nid for nid in unique_ids if db.query(Node).filter(Node.id == nid).first() is None]
    if missing:
        raise ValueError(f"Узлы не найдены: {', '.join(str(x) for x in missing)}")

    def task_callable(progress_updater=None):
        return run_node_update_roll(node_ids=unique_ids, progress_updater=progress_updater)

    task = background_task_service.enqueue_background_task(
        "node_update_roll",
        task_callable,
        created_by_username=actor_username,
        queued_message=f"Rolling update: {len(unique_ids)} узл(ов)",
    )
    return task.id
