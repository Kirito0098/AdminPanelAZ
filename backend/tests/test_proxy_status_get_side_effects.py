"""GET статуса прокси-узла только читает; кэш destination_ip обновляет PUT."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from app.routers import nodes


def _setup(monkeypatch):
    node = SimpleNamespace(id=5, name="proxy", destination_ip="1.1.1.1")
    adapter = SimpleNamespace(
        proxy_status=lambda: {"installed": True, "destination_ip": "2.2.2.2", "detail": None}
    )
    synced: list[dict] = []
    monkeypatch.setattr(nodes, "_require_proxy_node", lambda node_id, db: node)
    monkeypatch.setattr(nodes, "_require_nodes_module", lambda db: None)
    monkeypatch.setattr(nodes, "get_proxy_adapter", lambda target: adapter)
    monkeypatch.setattr(
        nodes, "_sync_destination_ip", lambda target, payload, db: synced.append(payload)
    )
    return node, synced


def test_get_proxy_status_does_not_touch_the_database(monkeypatch):
    _node, synced = _setup(monkeypatch)
    db = MagicMock()

    response = nodes.get_proxy_status(5, _=SimpleNamespace(id=1), db=db)

    assert response.installed is True
    assert synced == []
    assert db.commit.call_count == 0
    assert db.add.call_count == 0


def test_put_proxy_status_syncs_cached_destination(monkeypatch):
    _node, synced = _setup(monkeypatch)

    response = nodes.refresh_proxy_status(5, _=SimpleNamespace(id=1), db=MagicMock())

    assert response.destination_ip == "2.2.2.2"
    assert synced == [{"installed": True, "destination_ip": "2.2.2.2", "detail": None}]
