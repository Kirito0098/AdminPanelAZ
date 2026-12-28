"""Keep an HA group out of ``pending`` once its sync task has ended.

``pending`` blocks new setup / shared-domain runs (409) and auto-heal, so a task that raised
or died with the panel process must not leave it behind.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.models import BackgroundTask, NodeSyncGroup, ReplicaPendingChange, SyncStatus
from app.services.process_identity import is_owner_alive

logger = logging.getLogger(__name__)

ACTIVE_TASK_STATUSES = ("queued", "running")
ERROR_MAX_LEN = 1000
# A claim commits ``pending`` before the router creates its background task and stores
# ``last_sync_task_id``. Recovery must not treat that short window as a stuck sync.
CLAIM_GRACE_SECONDS = 60
_UNSET = object()
REPLICA_DRIFT_HINT = (
    "Файлы на реплику скопированы, но WireGuard / AWG 2.0 их не применил: "
    "проверьте реплику и нажмите «Синхронизировать»"
)


def mark_group_sync_failed(
    db: Session,
    group_id: int,
    error: str,
    *,
    expected_task_id: Any = _UNSET,
    skip_if_pending: bool = False,
) -> bool:
    """Mark the group failed unless the caller's generation is stale.

    A late background warning must not overwrite a newer sync (``expected_task_id``
    differs) or an active ``pending`` claim (``skip_if_pending``).
    """
    db.rollback()
    group = db.get(NodeSyncGroup, group_id)
    if group is None:
        return False
    if skip_if_pending and group.sync_status == SyncStatus.pending:
        return False
    if expected_task_id is not _UNSET and group.last_sync_task_id != expected_task_id:
        return False
    group.sync_status = SyncStatus.failed
    group.last_sync_error = error[:ERROR_MAX_LEN]
    db.commit()
    return True


def has_open_problem(group: NodeSyncGroup) -> bool:
    """A recorded failure or drift. One operation that went well says nothing about it:
    only a verify that compares the nodes (or a full sync) may clear it."""
    return group.sync_status in (SyncStatus.failed, SyncStatus.drift)


def group_is_pending(db: Session, group: NodeSyncGroup) -> bool:
    """Committed status, not the loaded copy: a setup / Push full may have started meanwhile."""
    status = db.query(NodeSyncGroup.sync_status).filter(NodeSyncGroup.id == group.id).scalar()
    return status == SyncStatus.pending


def try_claim_pending(db: Session, group_id: int) -> bool:
    """Atomically move a group to ``pending``; False when another sync already claimed it.

    Closes the read-then-write race in the router: two concurrent Setup / Push full
    requests both read ``sync_status != pending``, but only one UPDATE matches the row.
    Commits immediately so the SQLite write lock is released before the caller enqueues
    its background task in a separate session (a bare ``flush`` would hold the lock and
    make that INSERT fail with ``database is locked``).
    """
    claimed = (
        db.query(NodeSyncGroup)
        .filter(
            NodeSyncGroup.id == group_id,
            NodeSyncGroup.sync_status != SyncStatus.pending,
        )
        .update(
            {
                "sync_status": SyncStatus.pending,
                "last_sync_error": None,
                "last_sync_task_id": None,
                "updated_at": datetime.utcnow(),
            },
            synchronize_session=False,
        )
    )
    if claimed:
        db.commit()
    return bool(claimed)


def notify_replica_drift(db: Session, group: NodeSyncGroup, drifts: list[dict[str, Any]]) -> None:
    """Same admin event as the reconcile drift; a failed notify must not undo the replication."""
    if not drifts:
        return
    try:
        from app.services.node_sync.drift_notify import notify_drift_items

        summary = "; ".join(f"{item.get('node_name') or item.get('node_id')}: {item.get('error')}" for item in drifts)
        notify_drift_items(
            db,
            [
                {
                    "group_id": group.id,
                    "name": group.name,
                    "shared_domain": group.shared_domain,
                    "summary": summary[:ERROR_MAX_LEN],
                    "hint": REPLICA_DRIFT_HINT,
                }
            ],
        )
    except Exception as exc:
        logger.warning("HA replica drift notify failed for group %s: %s", group.id, exc)


@contextmanager
def fail_group_on_error(db: Session, group_id: int) -> Iterator[None]:
    """Mark the group failed if the block raises; the exception still fails the task."""
    try:
        yield
    except BaseException as exc:
        try:
            mark_group_sync_failed(db, group_id, str(exc) or type(exc).__name__)
        except Exception:
            logger.exception("Could not mark sync group %s as failed", group_id)
        raise


def _claim_is_fresh(group: NodeSyncGroup, now: datetime) -> bool:
    """True while a just-claimed pending group awaits its task id from the router."""
    if group.last_sync_task_id:
        return False
    updated_at = getattr(group, "updated_at", None)
    if not isinstance(updated_at, datetime):
        return False
    return now - updated_at < timedelta(seconds=CLAIM_GRACE_SECONDS)


def mark_interrupted_ha_syncs(db: Session, tasks: list[BackgroundTask]) -> None:
    """A client or AWG 2.0 change that a restart cut off never reached the replicas. No commit."""
    for task in tasks:
        subject = str(task.subject_key or "")
        if task.task_type not in ("ha_client_sync", "ha_awg2_sync") or not subject.startswith("ha-group:"):
            continue
        group = db.get(NodeSyncGroup, int(subject.removeprefix("ha-group:")))
        if group is None:
            continue
        if group.sync_status != SyncStatus.pending:
            group.sync_status = SyncStatus.failed
            group.last_sync_error = "Перенос на реплики прерван перезапуском панели: нажмите «Синхронизировать»"
        if task.task_type != "ha_awg2_sync":
            continue
        # The check compares only AWG 2.0 client names, so the unsent keys are remembered here.
        for node_id in json.loads(group.replica_node_ids or "[]"):
            owed = {"group_id": group.id, "node_id": node_id, "operation": "awg2_state"}
            if db.query(ReplicaPendingChange).filter_by(**owed).first() is None:
                params = {"primary_node_id": group.primary_node_id, "replica_node_id": node_id}
                db.add(ReplicaPendingChange(**owed, params=json.dumps(params), error="прервано перезапуском панели"))
                db.flush()


def recover_stuck_pending_groups(db: Session) -> int:
    recovered = 0
    now = datetime.utcnow()
    for group in db.query(NodeSyncGroup).filter(NodeSyncGroup.sync_status == SyncStatus.pending).all():
        if _claim_is_fresh(group, now):
            continue
        task = db.get(BackgroundTask, group.last_sync_task_id) if group.last_sync_task_id else None
        # A task left ``running`` by a worker that died (leader takeover) is not active work.
        if task is not None and task.status in ACTIVE_TASK_STATUSES and is_owner_alive(task.owner):
            continue
        group.sync_status = SyncStatus.failed
        detail = (task.error if task is not None else None) or "задача синхронизации завершилась без итогового статуса"
        group.last_sync_error = f"Синхронизация не завершилась: {detail}"[:ERROR_MAX_LEN]
        recovered += 1
    if recovered:
        db.commit()
    return recovered


def recover_stuck_pending_groups_once() -> int:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return recover_stuck_pending_groups(db)
    finally:
        db.close()
