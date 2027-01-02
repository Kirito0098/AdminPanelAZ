import json
import logging
import re

from sqlalchemy.orm import Session

from app.models import BackgroundTask, Node, UserActionLog
from app.services.expected_node import confirmed_node_id, work_node_id

logger = logging.getLogger(__name__)

_TASK_TYPES = {
    "node_sync_group_setup": "node_sync_setup",
    "node_sync_group_retry_settings": "node_sync_retry_settings",
    "node_sync_group_apply_shared_domain": "node_sync_shared_domain",
    "node_update_roll_queued": "node_update_roll",
}
_COMMITTED = {
    "node_create", "node_update", "node_delete", "node_activate", "node_online",
    "node_transport_ssh", "node_transport_update", "node_transport_http",
    "node_sync_group_create", "node_sync_group_update", "node_sync_group_delete",
}
_PROBLEMS = {"node_offline", "node_sync_drift", "ha_replicate_partial_failure"}
_EXPLICIT = {
    "node_sync_group_verify", "proxy_destination_update", "node_remote_hosts_update",
    "node_openvpn_multihome_update",
}


def _task_outcome(task: BackgroundTask) -> str:
    if task.status in ("queued", "running"):
        return "pending"
    if task.status == "failed":
        return "error"
    if task.status != "completed":
        return "unknown"
    if task.task_type == "node_sync_setup":
        return "ok"  # setup includes verification and fails on drift
    try:
        result = json.loads(task.output or "")
    except ValueError:
        return "unknown"
    if not isinstance(result, dict):
        return "unknown"
    if task.task_type == "node_update_roll":
        if result.get("failed"):
            return "error"
        return "ok" if result.get("failed") == [] and result.get("succeeded") else "unknown"
    # Sending settings or a domain may succeed while verification still finds drift.
    # Pipeline tasks wrap the original JSON string in output; older rows are flat.
    if "verify_ready" not in result and isinstance(result.get("output"), str):
        try:
            result = json.loads(result["output"])
        except ValueError:
            return "unknown"
        if not isinstance(result, dict):
            return "unknown"
    ready = result.get("verify_ready")
    return ("ok" if ready else "error") if isinstance(ready, bool) else "unknown"


def infrastructure_outcomes(db: Session, rows: list[UserActionLog]) -> dict[int, str]:
    """Resolve the recorded operation, never the current health of the node or HA group."""
    outcomes: dict[int, str] = {}
    task_ids = {}
    for row in rows:
        if row.action in _COMMITTED:
            outcomes[row.id] = "ok"
        elif row.action in _PROBLEMS:
            outcomes[row.id] = "error"
        elif row.action in _EXPLICIT:
            match = re.match(r"outcome=(ok|error), ", row.details or "")
            if match:
                outcomes[row.id] = match[1]
        elif row.action in _TASK_TYPES:
            match = re.match(r"task_id=([0-9a-f]{32}), ", row.details or "")
            if match:
                task_ids[row.id] = match[1]
    if task_ids:
        tasks = {
            task.id: task
            for task in db.query(BackgroundTask).filter(BackgroundTask.id.in_(set(task_ids.values())))
        }
        for row in rows:
            task = tasks.get(task_ids.get(row.id))
            if task and task.task_type == _TASK_TYPES[row.action]:
                outcomes[row.id] = _task_outcome(task)
    return outcomes


def log_action(
    db: Session,
    *,
    action: str,
    user_id: int | None = None,
    username: str | None = None,
    details: str | None = None,
    remote_addr: str | None = None,
    target_user_id: int | None = None,
) -> UserActionLog | None:
    # Each admin picks a node per tab, so the log is the only place that tells where they acted.
    node_id = work_node_id()
    if node_id is not None and node_id == confirmed_node_id():
        node = db.get(Node, node_id)
        details = "; ".join(filter(None, (details, f"Узел: {node.name if node else node_id}")))
    row = UserActionLog(
        user_id=user_id,
        username=username,
        action=action,
        details=details,
        remote_addr=remote_addr,
        target_user_id=target_user_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    try:
        from app.services.audit_stream import audit_stream_service
        from app.services.event_webhooks import event_webhook_service

        event_webhook_service.dispatch_after_log(row, db=db)
        audit_stream_service.dispatch_after_log(row, db=db)
    except Exception:
        logger.exception("action log dispatch failed action=%s", action)
    return row
