from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import BackgroundTask, Node, NodeStatus
from app.services import node_update_roll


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


def _add_node(db, *, name: str, kind: str = "vpn", local: bool = False) -> Node:
    node = Node(
        name=name,
        host="127.0.0.1" if local else "10.0.0.1",
        port=9100,
        is_local=local,
        node_kind=kind,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _stub_service(monkeypatch):
    service = MagicMock()
    service.enqueue_background_task.return_value = SimpleNamespace(id="roll-1")
    monkeypatch.setattr(node_update_roll, "background_task_service", service)
    return service


@pytest.mark.parametrize(
    ("kind", "local", "name"),
    [("vpn", True, "panel-host"), ("proxy", False, "proxy-ru")],
)
def test_enqueue_roll_rejects_local_and_proxy_before_enqueue(db, monkeypatch, kind, local, name):
    node = _add_node(db, name=name, kind=kind, local=local)
    service = _stub_service(monkeypatch)
    valid = _add_node(db, name="vpn-1")

    with pytest.raises(ValueError) as exc:
        node_update_roll.enqueue_node_update_roll(
            db, node_ids=[valid.id, node.id], actor_username="admin"
        )

    assert name in str(exc.value)
    service.enqueue_background_task.assert_not_called()
    assert db.query(BackgroundTask).count() == 0
