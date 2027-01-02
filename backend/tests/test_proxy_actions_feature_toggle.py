"""Proxy actions follow proxy_nodes, not the Nodes module toggle."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Node, NodeStatus
from app.routers import nodes as nodes_router
from app.schemas import NodeUpdate, ProxyDestinationBody


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _add_node(db, *, name: str, kind: str = "vpn", port: int = 9100) -> Node:
    node = Node(
        name=name,
        host="10.0.0.1",
        port=port,
        api_key_hash="hash",
        api_key_encrypted="enc",
        is_local=False,
        node_kind=kind,
        status=NodeStatus.unknown,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _proxy_only_toggles(monkeypatch) -> None:
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: False)
    monkeypatch.setattr(nodes_router, "is_proxy_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", False)


def test_refresh_proxy_status_works_when_nodes_module_off(db, monkeypatch):
    proxy = _add_node(db, name="proxy-status", kind="proxy", port=9101)
    _proxy_only_toggles(monkeypatch)
    adapter = SimpleNamespace(
        proxy_status=lambda: {
            "installed": True,
            "destination_ip": "2.2.2.2",
            "detail": None,
            "persisted": True,
        }
    )
    monkeypatch.setattr(nodes_router, "get_proxy_adapter", lambda _node: adapter)

    response = nodes_router.refresh_proxy_status(proxy.id, _=SimpleNamespace(id=1), db=db)

    assert response.destination_ip == "2.2.2.2"


def test_put_proxy_destination_works_when_nodes_module_off(db, monkeypatch):
    proxy = _add_node(db, name="proxy-dest", kind="proxy", port=9101)
    vpn = _add_node(db, name="observed")
    proxy.linked_vpn_node_id = vpn.id
    db.commit()
    _proxy_only_toggles(monkeypatch)
    adapter = SimpleNamespace(
        set_destination=lambda ip: {
            "installed": True,
            "destination_ip": ip,
            "detail": None,
            "persisted": True,
        }
    )
    monkeypatch.setattr(nodes_router, "get_proxy_adapter", lambda _node: adapter)

    response = nodes_router.put_proxy_destination(
        proxy.id,
        ProxyDestinationBody(destination_ip="3.3.3.3"),
        MagicMock(),
        admin=SimpleNamespace(id=1, username="admin"),
        db=db,
    )

    assert response.destination_ip == "3.3.3.3"
    db.refresh(proxy)
    assert proxy.destination_ip == "3.3.3.3"
    assert proxy.linked_vpn_node_id == vpn.id


def test_update_proxy_link_works_when_nodes_module_off(db, monkeypatch):
    vpn = _add_node(db, name="vpn-target")
    proxy = _add_node(db, name="proxy-link", kind="proxy", port=9101)
    _proxy_only_toggles(monkeypatch)

    response = nodes_router.update_node(
        proxy.id,
        NodeUpdate(linked_vpn_node_id=vpn.id),
        MagicMock(),
        admin=SimpleNamespace(id=1, username="admin"),
        db=db,
    )

    assert response.linked_vpn_node_id == vpn.id


def test_update_vpn_node_still_requires_nodes_module(db, monkeypatch):
    vpn = _add_node(db, name="vpn-update")
    _proxy_only_toggles(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        nodes_router.update_node(
            vpn.id,
            NodeUpdate(name="renamed"),
            MagicMock(),
            admin=SimpleNamespace(id=1, username="admin"),
            db=db,
        )

    assert exc.value.status_code == 403
