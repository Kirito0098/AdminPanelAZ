"""AZ-AWG2 presence comes from agent /health, with a TTL probe for old agents (nodes-01-F7).

A failing probe used to write ``awg2_installed=false``, so a temporary timeout hid AZ-AWG2
from the node card and protocol selectors until the next poll.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

import app.services.node_manager as node_manager
from app.models import Node


@pytest.fixture(autouse=True)
def _silence_notify(monkeypatch):
    monkeypatch.setattr("app.services.node_status_notify.evaluate_node_offline_notify", lambda *_a, **_k: None)


def _node(metadata: dict | None = None) -> Node:
    return Node(
        name="vpn-1",
        host="10.0.0.5",
        port=9100,
        node_kind="vpn",
        node_metadata=json.dumps(metadata or {}),
    )


def _db() -> MagicMock:
    return MagicMock()


def _adapter(monkeypatch, *, installed: bool | None = None, error: Exception | None = None):
    adapter = MagicMock()
    if error is not None:
        adapter.get_awg2_health.side_effect = error
    else:
        adapter.get_awg2_health.return_value = {"installed": installed}
    monkeypatch.setattr(node_manager, "get_adapter_for_node", lambda _node: adapter)
    return adapter


def _meta(node: Node) -> dict:
    return json.loads(node.node_metadata)


def test_health_key_is_used_without_extra_probe(monkeypatch):
    adapter = _adapter(monkeypatch, installed=False)
    node = _node()

    node_manager.update_node_from_health(node, {"status": "online", "awg2_installed": True}, _db())

    assert _meta(node)["awg2_installed"] is True
    assert _meta(node)["awg2_checked_at"]
    adapter.get_awg2_health.assert_not_called()


def test_old_agent_probe_follows_ttl(monkeypatch):
    adapter = _adapter(monkeypatch, installed=True)
    node = _node()

    node_manager.update_node_from_health(node, {"status": "online"}, _db())
    node_manager.update_node_from_health(node, {"status": "online"}, _db())

    assert _meta(node)["awg2_installed"] is True
    assert adapter.get_awg2_health.call_count == 1


def test_probe_is_repeated_after_ttl_expires(monkeypatch):
    stale = (datetime.utcnow() - timedelta(seconds=node_manager.AWG2_PROBE_TTL_SECONDS + 5)).isoformat() + "Z"
    adapter = _adapter(monkeypatch, installed=False)
    node = _node({"awg2_installed": True, "awg2_checked_at": stale})

    node_manager.update_node_from_health(node, {"status": "online"}, _db())

    assert adapter.get_awg2_health.call_count == 1
    assert _meta(node)["awg2_installed"] is False


def test_probe_error_keeps_previously_known_value(monkeypatch):
    stale = (datetime.utcnow() - timedelta(seconds=node_manager.AWG2_PROBE_TTL_SECONDS + 5)).isoformat() + "Z"
    adapter = _adapter(monkeypatch, error=RuntimeError("agent timed out"))
    node = _node({"awg2_installed": True, "awg2_checked_at": stale})

    node_manager.update_node_from_health(node, {"status": "online"}, _db())

    assert adapter.get_awg2_health.call_count == 1
    assert _meta(node)["awg2_installed"] is True
    assert _meta(node)["awg2_checked_at"] != stale


def test_probe_error_without_known_value_does_not_invent_false(monkeypatch):
    _adapter(monkeypatch, error=RuntimeError("agent timed out"))
    node = _node()

    node_manager.update_node_from_health(node, {"status": "online"}, _db())

    assert "awg2_installed" not in _meta(node)
