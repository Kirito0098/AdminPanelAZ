"""POST /nodes with node_kind=proxy validates DESTINATION like update does (core-06-F2).

`PUT /nodes` and `PUT /nodes/{id}/proxy/destination` reject a non-IPv4 destination,
but create stored any string, which was then shown as `DESTINATION=…` on the dashboard.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node
from app.routers import nodes as nodes_router
from app.schemas import NodeCreate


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


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    monkeypatch.setattr(nodes_router, "_require_nodes_module", lambda _db: None)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host)
    monkeypatch.setattr(nodes_router, "is_proxy_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", False)


def _payload(destination: str) -> NodeCreate:
    return NodeCreate(
        name="proxy-a",
        host="10.0.0.5",
        api_key="0123456789abcdef",
        node_kind="proxy",
        destination_ip=destination,
    )


@pytest.mark.parametrize("destination", ["example.com", "999.1.1.1", "0.0.0.0"])
def test_create_proxy_rejects_bad_destination(db, destination):
    with pytest.raises(HTTPException) as exc:
        nodes_router.create_node(_payload(destination), SimpleNamespace(), None, db=db)

    assert exc.value.status_code == 400
    assert db.query(Node).count() == 0


def test_create_proxy_accepts_ipv4_destination(db, monkeypatch):
    created = {}

    def _health(node, **_kwargs):
        created["node_id"] = node.id
        return SimpleNamespace(status="unknown", latency_ms=None)

    monkeypatch.setattr(nodes_router, "check_node_health", _health)
    monkeypatch.setattr(nodes_router, "update_node_from_health", lambda *_a, **_k: None)

    response = nodes_router.create_node(
        _payload("10.20.30.40"), SimpleNamespace(), SimpleNamespace(id=1, username="admin"), db=db
    )

    assert response.destination_ip == "10.20.30.40"
    assert created["node_id"] == response.id


def test_create_proxy_normalizes_like_update(db, monkeypatch):
    monkeypatch.setattr(nodes_router, "check_node_health", lambda *_a, **_k: SimpleNamespace(status="unknown"))
    monkeypatch.setattr(nodes_router, "update_node_from_health", lambda *_a, **_k: None)

    response = nodes_router.create_node(
        _payload("10.20.30.40\r\n"), SimpleNamespace(), SimpleNamespace(id=1, username="admin"), db=db
    )

    assert response.destination_ip == "10.20.30.40"
