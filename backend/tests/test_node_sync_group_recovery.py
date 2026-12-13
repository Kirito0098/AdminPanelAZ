"""HA groups left pending by a dead worker are recovered, not held forever."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import BackgroundTask, Node, NodeSyncGroup, SyncStatus


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _pending_group(db, *, task_status: str = "running", owner: str = "4242:777") -> NodeSyncGroup:
    node = Node(name="primary", host="10.0.0.1", port=9100, api_key_hash="h", api_key_encrypted="e")
    db.add(node)
    db.flush()
    task = BackgroundTask(
        id="task-1",
        task_type="node_sync_push_full",
        status=task_status,
        owner=owner,
        subject_key="sync_group:1",
    )
    db.add(task)
    group = NodeSyncGroup(
        name="ha-1",
        shared_domain="ha.example.com",
        primary_node_id=node.id,
        sync_status=SyncStatus.pending,
        last_sync_task_id="task-1",
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return group


def test_pending_group_of_dead_worker_is_recovered(db, monkeypatch):
    from app.services.node_sync import group_status

    group = _pending_group(db)
    monkeypatch.setattr(group_status, "is_owner_alive", lambda _owner: False)

    recovered = group_status.recover_stuck_pending_groups(db)

    assert recovered == 1
    db.refresh(group)
    assert group.sync_status == SyncStatus.failed
    assert "Синхронизация не завершилась" in group.last_sync_error


def test_pending_group_of_live_worker_stays_pending(db, monkeypatch):
    from app.services.node_sync import group_status

    group = _pending_group(db)
    monkeypatch.setattr(group_status, "is_owner_alive", lambda _owner: True)

    assert group_status.recover_stuck_pending_groups(db) == 0
    db.refresh(group)
    assert group.sync_status == SyncStatus.pending


def test_takeover_runs_orphan_recovery(monkeypatch):
    import app.services.lifespan_workers as lifespan

    calls: list[str] = []
    monkeypatch.setattr(lifespan, "_recover_after_takeover", lambda: calls.append("recover"))
    lock = MagicMock()
    lock.try_acquire.return_value = True
    start = MagicMock(return_value={"node_health": None})

    asyncio.run(lifespan._take_over_leadership(lock, {"leader_takeover": None}, start))

    assert calls == ["recover"]
    start.assert_called_once()


def test_orphan_recovery_marks_stale_tasks_and_pending_groups(monkeypatch):
    import app.services.lifespan_workers as lifespan
    from app.services import background_tasks
    from app.services.node_sync import group_status

    stale = MagicMock(return_value=2)
    stuck = MagicMock(return_value=1)
    monkeypatch.setattr(background_tasks.background_task_service, "recover_stale_running_tasks", stale)
    monkeypatch.setattr(group_status, "recover_stuck_pending_groups_once", stuck)

    lifespan._recover_after_takeover()

    stale.assert_called_once()
    stuck.assert_called_once()
