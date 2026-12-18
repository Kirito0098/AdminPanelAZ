"""N-14: whitespace-only node name must be rejected before it is saved empty."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import Node, NodeStatus
from app.routers import nodes as nodes_router
from app.schemas import NodeCreate, NodeUpdate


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
    monkeypatch.setattr(
        nodes_router, "check_node_health", lambda *_a, **_k: SimpleNamespace(status="unknown")
    )
    monkeypatch.setattr(nodes_router, "update_node_from_health", lambda *_a, **_k: None)


@pytest.fixture()
def client(db):
    app = FastAPI()
    app.include_router(nodes_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")
    return TestClient(app)


def test_schema_rejects_whitespace_only_name():
    with pytest.raises(ValidationError):
        NodeCreate(name="   ", host="10.0.0.5", api_key="0123456789abcdef")
    with pytest.raises(ValidationError):
        NodeUpdate(name=" \t\n ")


def test_schema_strips_name_before_length_check():
    assert NodeCreate(name="  node-1  ", host="10.0.0.5", api_key="0123456789abcdef").name == "node-1"
    assert NodeUpdate(name="  node-1  ").name == "node-1"


def test_create_node_api_rejects_whitespace_name(client, db):
    response = client.post(
        "/api/nodes",
        json={
            "name": "   ",
            "host": "10.0.0.5",
            "port": 9100,
            "api_key": "0123456789abcdef",
        },
    )

    assert response.status_code == 422, response.text
    assert db.query(Node).count() == 0


def test_update_node_api_rejects_whitespace_name(client, db):
    node = Node(
        name="node-1",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)

    response = client.put(f"/api/nodes/{node.id}", json={"name": "   "})

    assert response.status_code == 422, response.text
    db.expire_all()
    assert db.get(Node, node.id).name == "node-1"
