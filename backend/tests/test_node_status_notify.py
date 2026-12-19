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


def test_offline_poll_persists_structured_link_error(db, admin_notify, log):
    from app.services.node_manager import update_node_from_health

    node = _node(db, last_seen_seconds_ago=10, metadata={"region": "eu"}, status=NodeStatus.online)
    error = {"code": "node_timeout", "message": "timeout", "hint": "check port"}
    update_node_from_health(node, {"status": "offline", "link_error": error}, db)
    db.refresh(node)
    meta = _meta(node)
    assert node.status == NodeStatus.offline
    assert meta["region"] == "eu"
    assert meta["last_error"] == error["message"]
    assert error.items() <= meta["last_link_error"].items()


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


def test_failed_offline_delivery_is_not_marked_sent_and_retries(db, admin_notify, log):
    node = _node(db, last_seen_seconds_ago=600)
    admin_notify.send_node_offline.side_effect = RuntimeError("telegram down")

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline, error="timeout")

    assert notify.ALERT_SENT_META_KEY not in _meta(node)
    assert db.query(Node).count() == 1
    admin_notify.send_node_offline.side_effect = None
    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline, error="timeout")
    assert admin_notify.send_node_offline.call_count == 2
    assert _meta(node)[notify.ALERT_SENT_META_KEY] is True


def test_failed_recovery_delivery_keeps_state_for_retry(db, admin_notify):
    node = _node(
        db,
        last_seen_seconds_ago=600,
        metadata={
            "tg_offline_alert_sent": True,
            "offline_since": (datetime.utcnow() - timedelta(seconds=600)).isoformat(),
        },
    )
    admin_notify.send_node_online.side_effect = RuntimeError("offline tg")

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.online)

    assert _meta(node)["tg_offline_alert_sent"] is True
    assert _meta(node)["offline_since"]
    admin_notify.send_node_online.side_effect = None
    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.online)
    assert _meta(node).get("tg_offline_alert_sent") is None
    assert admin_notify.send_node_online.call_count == 2


def test_notify_preserves_other_metadata_committed_concurrently(tmp_path):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(f"sqlite:///{tmp_path / 'nodes.db'}")
    Base.metadata.create_all(engine)
    first = sessionmaker(bind=engine)()
    second = sessionmaker(bind=engine)()
    try:
        first.add(
            Node(
                name="vpn-1",
                host="10.0.0.5",
                port=9100,
                node_kind="vpn",
                status=NodeStatus.offline,
                last_seen_at=datetime.utcnow() - timedelta(seconds=600),
                node_metadata=json.dumps({"awg2_installed": True}),
            )
        )
        first.commit()
        node = first.query(Node).first()
        second.execute(
            text(
                "UPDATE nodes SET node_metadata = json_set(node_metadata, '$.extra', 'new') "
                "WHERE id = :id"
            ),
            {"id": node.id},
        )
        second.commit()

        notify.evaluate_node_offline_notify(first, node, new_status=NodeStatus.offline)

        meta = json.loads(first.query(Node.node_metadata).filter(Node.id == node.id).scalar())
        assert meta["extra"] == "new"
        assert meta["awg2_installed"] is True
        assert meta["tg_offline_alert_sent"] is True
    finally:
        first.close()
        second.close()
        engine.dispose()


def test_recovery_anti_flap_suppresses_immediate_repeat_offline(db, admin_notify):
    node = _node(db, last_seen_seconds_ago=600)
    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline)
    assert admin_notify.send_node_offline.call_count == 1

    node.last_seen_at = datetime.utcnow()
    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.online)
    assert admin_notify.send_node_online.call_count == 1

    node.last_seen_at = datetime.utcnow() - timedelta(seconds=600)
    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline)
    assert admin_notify.send_node_offline.call_count == 1

    old_recovery = datetime.now(notify.timezone.utc) - timedelta(
        seconds=notify.REALERT_COOLDOWN_SECONDS + 1
    )
    notify._update_meta(
        db,
        node,
        updates={notify.LAST_RECOVERY_META_KEY: old_recovery.isoformat()},
    )
    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline)
    assert admin_notify.send_node_offline.call_count == 2


def test_long_error_is_sanitized_and_truncated(db, admin_notify):
    node = _node(db, last_seen_seconds_ago=600)
    raw_error = "\x00\x07" + ("<html>error\n" * 1000)

    notify.evaluate_node_offline_notify(db, node, new_status=NodeStatus.offline, error=raw_error)

    details = admin_notify.send_node_offline.call_args.kwargs["details"]
    assert "<html>" in details
    assert len(details) < 1000
    assert details.count("\n") <= 3
    assert "\x00" not in details


def test_check_node_health_slot_timeout_is_busy_not_offline(db, monkeypatch):
    from app.services import node_manager
    from app.services.node_http_gate import NodeHttpTimeout

    node = _node(db, last_seen_seconds_ago=10, status=NodeStatus.online)
    node.is_local = True

    class _Adapter:
        def health_check(self):
            raise NodeHttpTimeout("10.0.0.5:9100")

    monkeypatch.setattr(node_manager, "LocalNodeAdapter", lambda: _Adapter())
    health = node_manager.check_node_health(node)

    assert health["status"] == "busy"
    node_manager.update_node_from_health(node, health, db)
    assert db.get(Node, node.id).status == NodeStatus.online


def test_verify_busy_probe_skips_update(db, monkeypatch):
    from app.services import node_status_notify
    from app.services.node_http_gate import NodeHttpBusy
    from app.services.node_sync import verify

    node = _node(db, last_seen_seconds_ago=10, status=NodeStatus.online)
    updates: list[object] = []
    monkeypatch.setattr(verify, "check_node_health", lambda _node: (_ for _ in ()).throw(NodeHttpBusy("slot")))
    monkeypatch.setattr(verify, "update_node_from_health", lambda *args: updates.append(args))
    monkeypatch.setattr(node_status_notify.admin_notify_service, "send_node_offline", MagicMock())

    online, reason = verify._safe_refresh_node_online(db, node)

    assert online is False
    assert reason
    assert updates == []
    node_status_notify.admin_notify_service.send_node_offline.assert_not_called()
