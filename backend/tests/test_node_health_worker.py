"""Health poll finishes an interrupted API key rotation once the agent answers."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import app.services.node_health_worker as worker
from app.services import node_http_gate

AUTH_FAILED = {"status": "offline", "error_code": "node_auth"}
ONLINE = {"status": "online"}
TIMEOUT = {"status": "offline", "error": "timeout"}


def _poll(monkeypatch, node, healths, complete):
    db = MagicMock()
    db.query.return_value.all.return_value = [node]
    monkeypatch.setattr(worker, "SessionLocal", lambda: db)
    answers = iter(healths)
    monkeypatch.setattr(worker, "check_node_health", lambda _node: next(answers))
    monkeypatch.setattr(worker, "complete_pending_key_rotation", complete)
    updates: list[dict] = []
    monkeypatch.setattr(worker, "update_node_from_health", lambda _node, health, _db: updates.append(health))
    monkeypatch.setattr(worker, "_replay_user_blocks", lambda _db, _node: None)
    worker._poll_all_nodes()
    return db, updates


def test_auth_failure_with_pending_key_finishes_rotation(monkeypatch):
    node = SimpleNamespace(id="vpn", name="vpn", api_key_pending_encrypted="enc")
    complete = MagicMock(return_value=True)

    _db, updates = _poll(monkeypatch, node, [AUTH_FAILED, ONLINE], complete)

    complete.assert_called_once()
    assert updates == [ONLINE]


def test_online_node_with_pending_key_finishes_rotation(monkeypatch):
    node = SimpleNamespace(id="vpn", name="vpn", api_key_pending_encrypted="enc")
    complete = MagicMock(return_value=True)

    _db, updates = _poll(monkeypatch, node, [ONLINE, ONLINE], complete)

    complete.assert_called_once()
    assert updates == [ONLINE]


def test_unreachable_node_keeps_pending_key_for_later(monkeypatch):
    node = SimpleNamespace(id="vpn", name="vpn", api_key_pending_encrypted="enc")
    complete = MagicMock()

    _db, updates = _poll(monkeypatch, node, [TIMEOUT], complete)

    complete.assert_not_called()
    assert updates == [TIMEOUT]


def test_node_without_pending_key_is_polled_as_before(monkeypatch):
    node = SimpleNamespace(id="vpn", name="vpn", api_key_pending_encrypted="")
    complete = MagicMock()

    _db, updates = _poll(monkeypatch, node, [AUTH_FAILED], complete)

    complete.assert_not_called()
    assert updates == [AUTH_FAILED]


def test_failed_completion_rolls_back_and_keeps_polling(monkeypatch):
    node = SimpleNamespace(id="vpn", name="vpn", api_key_pending_encrypted="enc")
    complete = MagicMock(side_effect=RuntimeError("agent refused"))

    db, updates = _poll(monkeypatch, node, [AUTH_FAILED], complete)

    db.rollback.assert_called_once()
    assert updates == [AUTH_FAILED]


def test_poll_replays_user_blocks_after_status_update(monkeypatch):
    node = SimpleNamespace(id="vpn", name="vpn", api_key_pending_encrypted="")
    db = MagicMock()
    db.query.return_value.all.return_value = [node]
    monkeypatch.setattr(worker, "SessionLocal", lambda: db)
    monkeypatch.setattr(worker, "check_node_health", lambda _node: ONLINE)
    order: list[str] = []
    monkeypatch.setattr(worker, "update_node_from_health", lambda *_: order.append("status"))
    monkeypatch.setattr(worker, "_replay_user_blocks", lambda _db, _node: order.append("replay"))

    worker._poll_all_nodes()

    assert order == ["status", "replay"]


def test_one_node_failure_rolls_back_and_keeps_polling(monkeypatch):
    """A failed node must not poison the session for every later node (nodes-01-F3)."""
    nodes = [
        SimpleNamespace(id="a", name="a", api_key_pending_encrypted=""),
        SimpleNamespace(id="b", name="b", api_key_pending_encrypted=""),
        SimpleNamespace(id="c", name="c", api_key_pending_encrypted=""),
    ]
    db = MagicMock()
    db.query.return_value.all.return_value = nodes
    monkeypatch.setattr(worker, "SessionLocal", lambda: db)
    monkeypatch.setattr(worker, "check_node_health", lambda _node: ONLINE)
    order: list[str] = []

    def update(node, _health, _db):
        order.append(node.name)
        if node.name == "b":
            raise RuntimeError("database is locked")

    monkeypatch.setattr(worker, "update_node_from_health", update)
    monkeypatch.setattr(worker, "_replay_user_blocks", lambda _db, node: order.append(f"replay:{node.name}"))

    worker._poll_all_nodes()

    assert order == ["a", "replay:a", "b", "c", "replay:c"]
    db.rollback.assert_called_once()


def test_user_block_replay_failure_is_contained(monkeypatch):
    db = MagicMock()

    def boom(_db, _node):
        raise RuntimeError("node refused")

    monkeypatch.setattr("app.services.user_blocks.reconcile_user_blocks_for_node", boom)

    worker._replay_user_blocks(db, SimpleNamespace(name="vpn"))

    db.rollback.assert_called_once()


def test_constantly_busy_node_is_checked_after_two_skips(monkeypatch):
    """An open monitoring page keeps the slot busy; the node must still be reported offline."""
    node = SimpleNamespace(id=7, name="vpn", api_key_pending_encrypted="")
    db = MagicMock()
    db.query.return_value.all.return_value = [node]
    monkeypatch.setattr(worker, "SessionLocal", lambda: db)
    monkeypatch.setattr(worker, "_busy_skips", {})
    monkeypatch.setattr(worker, "_replay_user_blocks", lambda _db, _node: None)

    def check(_node):
        if not node_http_gate._wait.get():
            raise node_http_gate.NodeHttpBusy("vpn")
        return TIMEOUT

    monkeypatch.setattr(worker, "check_node_health", check)
    updates: list[dict] = []
    monkeypatch.setattr(worker, "update_node_from_health", lambda _node, health, _db: updates.append(health))

    worker._poll_all_nodes()
    worker._poll_all_nodes()
    assert updates == []
    worker._poll_all_nodes()

    assert updates == [TIMEOUT]
    assert worker._busy_skips == {}
