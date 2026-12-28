"""Sequential rolling node updates via background task."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from sqlalchemy.orm import Session

from app.services.plural import NODES, plural_ru
from app.database import SessionLocal
from app.models import BackgroundTask, Node, NodeStatus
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
ROLL_ACTIVE_MESSAGE = "Обновление агентов уже выполняется — дождитесь завершения"
NODE_UPDATE_BUSY_MESSAGE = "Обновление этого узла уже выполняется"


class NodeUpdateRollConflictError(ValueError):
    """Another rolling update is active or one of the nodes is being updated."""


class NodeUpdateBusyError(RuntimeError):
    """The per-node update lock is held by another update."""


_ROLL_ENQUEUE_LOCAL_LOCK = threading.Lock()


def _roll_enqueue_lock_path(db: Session) -> Path | None:
    try:
        bind = db.get_bind()
        if bind.url.get_backend_name() != "sqlite":
            return None
        database = bind.url.database
    except Exception:  # noqa: BLE001 - mocked session has no URL; share one local lock
        return None
    if not database or database == ":memory:" or str(database).startswith("file:"):
        return None
    return Path(f"{database}.node-update-roll.lock")


@contextmanager
def node_update_roll_enqueue_lock(db: Session) -> Iterator[None]:
    """Serialize the active-roll check with task creation (threads and processes)."""
    path = _roll_enqueue_lock_path(db)
    if path is None:
        with _ROLL_ENQUEUE_LOCAL_LOCK:
            yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _lock_dir() -> Path:
    return Path(
        os.environ.get(
            "NODE_UPDATE_LOCK_DIR",
            str(Path(tempfile.gettempdir()) / "adminpanelaz-node-update-locks"),
        )
    )


@contextmanager
def node_update_lock(node_id: int, *, blocking: bool = False) -> Iterator[None]:
    directory = _lock_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"node-{int(node_id)}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        try:
            fcntl.flock(fd, flags)
        except BlockingIOError as exc:
            raise NodeUpdateBusyError(NODE_UPDATE_BUSY_MESSAGE) from exc
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _node_update_locked(node_id: int) -> bool:
    try:
        with node_update_lock(node_id):
            return False
    except NodeUpdateBusyError:
        return True


def _load_node_snapshot(node_id: int) -> Node | None:
    db = SessionLocal()
    try:
        node = db.query(Node).filter(Node.id == node_id).first()
        if node is not None:
            db.expunge(node)
        return node
    finally:
        db.close()


def _record_health(node_id: int, health: dict) -> Node | None:
    db = SessionLocal()
    try:
        node = db.query(Node).filter(Node.id == node_id).first()
        if node is None:
            return None
        update_node_from_health(node, health, db)
        db.commit()
        db.refresh(node)
        db.expunge(node)
        return node
    finally:
        db.close()


def _wait_agent_return(node_id: int) -> bool:
    """An agent that is restarting answers only once it is back: without this wait the task reports success."""
    deadline = time.monotonic() + RESTART_WAIT_BUDGET_SECONDS
    for _attempt in range(RESTART_WAIT_ATTEMPTS):
        pause = min(RESTART_WAIT_PAUSE_SECONDS, max(0.0, deadline - time.monotonic()))
        if pause > 0:
            time.sleep(pause)
        node = _load_node_snapshot(node_id)
        if node is None:
            return False
        health = check_node_health(node)
        _record_health(node_id, health)
        if health.get("status") == "online":
            return True
        if time.monotonic() >= deadline:
            break
    return False


def _update_single_node(node_id: int) -> dict[str, Any]:
    try:
        node = _load_node_snapshot(node_id)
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
            refreshed = _record_health(node_id, health)
            if refreshed is None or refreshed.status == NodeStatus.offline:
                return {"node_id": node_id, "node_name": node.name, "ok": False, "error": "узел недоступен"}
            node = refreshed

        try:
            with node_update_lock(node_id):
                adapter = get_adapter_for_node(node)
                result = adapter.apply_update()
        except NodeUpdateBusyError:
            return {
                "node_id": node.id,
                "node_name": node.name,
                "ok": False,
                "error": NODE_UPDATE_BUSY_MESSAGE,
            }
        success = bool(result.get("success"))
        if success and result.get("updated") is False:
            return {
                "node_id": node.id,
                "node_name": node.name,
                "ok": False,
                "skipped": True,
                "message": result.get("message") or "Узел уже на актуальном коммите",
            }
        if success and result.get("restarting"):
            if not _wait_agent_return(node_id):
                return {
                    "node_id": node.id,
                    "node_name": node.name,
                    "ok": False,
                    "message": AGENT_RETURN_TIMEOUT_MESSAGE,
                    "restarting": True,
                    "errors": [AGENT_RETURN_TIMEOUT_MESSAGE],
                }
        elif success:
            current = _load_node_snapshot(node_id)
            if current is not None:
                health = check_node_health(current)
                _record_health(node_id, health)

        return {
            "node_id": node.id,
            "node_name": node.name,
            "ok": success,
            "message": result.get("message"),
            "restarting": bool(result.get("restarting")),
            "errors": result.get("errors") or [],
        }
    except Exception as exc:
        logger.exception("Rolling update failed for node %s: %s", node_id, exc)
        return {"node_id": node_id, "ok": False, "error": str(exc)}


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

    with node_update_roll_enqueue_lock(db):
        # End any read snapshot opened before the lock so the active check sees
        # a task created by another process while this request was waiting.
        db.commit()
        nodes_by_id = {
            node.id: node for node in db.query(Node).filter(Node.id.in_(unique_ids)).all()
        }
        missing = [nid for nid in unique_ids if nid not in nodes_by_id]
        if missing:
            raise ValueError(f"Узлы не найдены: {', '.join(str(x) for x in missing)}")
        not_updatable = [
            nodes_by_id[nid]
            for nid in unique_ids
            if nodes_by_id[nid].is_local or not is_vpn_node(nodes_by_id[nid])
        ]
        if not_updatable:
            names = ", ".join(node.name or str(node.id) for node in not_updatable)
            raise ValueError(f"Обновление агентов доступно только удалённым VPN-узлам: {names}")

        active = (
            db.query(BackgroundTask)
            .filter(
                BackgroundTask.task_type == "node_update_roll",
                BackgroundTask.status.in_(["queued", "running"]),
            )
            .first()
        )
        if active is not None:
            raise NodeUpdateRollConflictError(ROLL_ACTIVE_MESSAGE)
        busy = [nid for nid in unique_ids if _node_update_locked(nid)]
        if busy:
            raise NodeUpdateRollConflictError(
                f"{NODE_UPDATE_BUSY_MESSAGE}: {', '.join(str(x) for x in busy)}"
            )

        def task_callable(progress_updater=None):
            return run_node_update_roll(node_ids=unique_ids, progress_updater=progress_updater)

        task = background_task_service.enqueue_background_task(
            "node_update_roll",
            task_callable,
            created_by_username=actor_username,
            queued_message=f"Обновление агентов: {plural_ru(len(unique_ids), NODES)}",
            subject_key="node_update_roll",
        )
        return task.id