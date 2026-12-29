import logging

from sqlalchemy.orm import Session

from app.models import Node, UserActionLog
from app.services.expected_node import confirmed_node_id, work_node_id

logger = logging.getLogger(__name__)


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
