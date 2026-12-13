"""Node offline alerts: grace window, one alert per outage, recovery (nodes-02-F15).

The whole «порог → одно уведомление → сброс при возврате» chain depends on ``node_metadata``
keys and was untested: a regression here means either silence about a dead node or spam.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.services.node_status_notify as notify
from app.database import Base
from app.models import Node, NodeStatus


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def admin_notify(monkeypatch) -> MagicMock:
    fake = MagicMock()
    monkeypatch.setattr(notify, "admin_notify_service", fake)
    return fake


@pytest.fixture
def log(monkeypatch) -> MagicMock:
    recorder = MagicMock()
    monkeypatch.setattr(notify, "log_action", recorder)
    return recorder


def _node(
    db,
    *,
    last_seen_seconds_ago: int,
    metadata: dict | None = None,
    status: NodeStatus = NodeStatus.offline,
) -> Node:
    node = Node(
        name="vpn-1",
        host="10.0.0.5",
        port=9100,
        node_kind="vpn",
        status=status,
        last_seen_at=datetime.utcnow() - timedelta(seconds=last_seen_seconds_ago),
        node_metadata=json.dumps(metadata or {}),
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _meta(node: Node) -> dict:
    return json.loads(node.node_metadata)


def test_offline_within_grace_is_silent_but_records_start(db, admin_notify, log):
    node = _node(db, last_seen_seconds_ago=60)

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline)

    admin_notify.send_node_offline.assert_not_called()
    log.assert_not_called()
    assert _meta(node)["offline_since"]
    assert "tg_offline_alert_sent" not in _meta(node)


def test_offline_past_grace_sends_one_alert(db, admin_notify, log):
    node = _node(db, last_seen_seconds_ago=600)

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline, error="Таймаут связи")

    admin_notify.send_node_offline.assert_called_once()
    kwargs = admin_notify.send_node_offline.call_args.kwargs
    assert kwargs["node_id"] == node.id
    assert "Таймаут связи" in kwargs["details"]
    assert _meta(node)["tg_offline_alert_sent"] is True
    assert log.call_args.kwargs["action"] == "node_offline"


def test_repeated_offline_does_not_repeat_alert(db, admin_notify):
    node = _node(db, last_seen_seconds_ago=600)

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline)
    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline)

    assert admin_notify.send_node_offline.call_count == 1


def test_online_after_alert_resets_state_and_notifies(db, admin_notify, log):
    node = _node(
        db,
        last_seen_seconds_ago=600,
        metadata={
            "tg_offline_alert_sent": True,
            "offline_since": (datetime.utcnow() - timedelta(seconds=600)).isoformat(),
        },
    )

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.online)

    admin_notify.send_node_online.assert_called_once()
    admin_notify.send_node_offline.assert_not_called()
    assert "tg_offline_alert_sent" not in _meta(node)
    assert "offline_since" not in _meta(node)
    assert log.call_args.kwargs["action"] == "node_online"


def test_online_without_previous_alert_is_silent(db, admin_notify):
    node = _node(db, last_seen_seconds_ago=10, status=NodeStatus.online)

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.online)

    admin_notify.send_node_online.assert_not_called()
