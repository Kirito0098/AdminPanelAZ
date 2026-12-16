"""HA drift notifications: one alert per drift transition plus recovery."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.services import admin_notify
from app.services.node_sync import drift_notify


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def sent(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        admin_notify.admin_notify_service,
        "send",
        lambda _db, event_type, **kwargs: calls.append({"event_type": event_type, **kwargs}),
    )
    return calls


def _drift(group_id: int = 1, summary: str = "replica offline") -> dict:
    return {
        "group_id": group_id,
        "name": "group-1",
        "shared_domain": "vpn.example.com",
        "summary": summary,
        "notify": True,
    }


def test_repeated_drift_sends_once_then_recovery(db, sent):
    drift_notify.notify_reconcile_outcome(db, drift_items=[_drift()], healthy_groups=[])
    drift_notify.notify_reconcile_outcome(db, drift_items=[_drift()], healthy_groups=[])
    assert len(sent) == 1
    assert sent[0]["event_type"] == "node_sync_drift"
    assert json.loads(sent[0]["details"])["group_id"] == 1

    drift_notify.notify_reconcile_outcome(
        db,
        drift_items=[],
        healthy_groups=[{"group_id": 1, "name": "group-1", "shared_domain": "vpn.example.com"}],
    )
    assert len(sent) == 2
    recovery = json.loads(sent[1]["details"])
    assert recovery["resolved"] is True
    assert "устранено" in recovery["summary"]

    drift_notify.notify_reconcile_outcome(
        db,
        drift_items=[],
        healthy_groups=[{"group_id": 1, "name": "group-1", "shared_domain": "vpn.example.com"}],
    )
    assert len(sent) == 2


def test_new_drift_after_recovery_notifies_again(db, sent):
    drift_notify.notify_reconcile_outcome(db, drift_items=[_drift()], healthy_groups=[])
    drift_notify.notify_reconcile_outcome(
        db,
        drift_items=[],
        healthy_groups=[{"group_id": 1, "name": "group-1", "shared_domain": "vpn.example.com"}],
    )
    drift_notify.notify_reconcile_outcome(db, drift_items=[_drift(summary="new drift")], healthy_groups=[])
    assert len(sent) == 3


def test_suspension_change_notifies_once(db, sent):
    normal = _drift()
    drift_notify.notify_reconcile_outcome(db, drift_items=[normal], healthy_groups=[])
    suspended = {**_drift(), "auto_heal_suspended": True}
    drift_notify.notify_reconcile_outcome(db, drift_items=[suspended], healthy_groups=[])
    drift_notify.notify_reconcile_outcome(db, drift_items=[suspended], healthy_groups=[])
    assert len(sent) == 2


def test_replica_drift_uses_same_transition_state(db, sent):
    from app.services.node_sync import group_status

    class _Group:
        id = 7
        name = "group-7"
        shared_domain = "vpn.example.com"

    group_status.notify_replica_drift(
        db,
        _Group(),
        [{"node_name": "replica", "error": "WG не применён"}],
    )
    group_status.notify_replica_drift(
        db,
        _Group(),
        [{"node_name": "replica", "error": "WG не применён"}],
    )
    assert len(sent) == 1
    assert "WG" in json.loads(sent[0]["details"])["summary"]
