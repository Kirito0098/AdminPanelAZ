from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, User, UserActionLog, UserRole
from app.routers import warper as warper_router
from app.services.stream_ticket import issue_stream_ticket


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    primary = Node(
        name="primary",
        host="10.0.0.1",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    replica = Node(
        name="replica",
        host="10.0.0.2",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    admin = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add_all([primary, replica, admin])
    db.commit()
    db.add(
        NodeSyncGroup(
            name="main",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=f"[{replica.id}]",
            sync_mode="auto",
        )
    )
    db.commit()
    for obj in (primary, replica, admin):
        db.refresh(obj)
    monkeypatch.setattr(warper_router, "SessionLocal", factory)
    app = FastAPI()
    app.include_router(warper_router.router, prefix="/api")
    try:
        yield SimpleNamespace(
            client=TestClient(app),
            factory=factory,
            primary=primary,
            replica=replica,
            admin=admin,
        )
    finally:
        db.close()
        engine.dispose()


def test_updates_stream_rejects_ha_replica_before_starting_update(env, monkeypatch):
    adapter = SimpleNamespace(
        warper_iter_update_stream=lambda: (_ for _ in ()).throw(AssertionError("stream started"))
    )
    monkeypatch.setattr(warper_router, "get_active_node", lambda _db: env.replica)
    monkeypatch.setattr(warper_router, "get_active_adapter", lambda _db: adapter)
    ticket = issue_stream_ticket(env.admin, "warper_update")

    response = env.client.get(f"/api/warper/updates/stream?ticket={ticket}")

    assert response.status_code == 403, response.text
    assert "replica" in response.json()["detail"]


def test_updates_stream_still_runs_on_ha_primary(env, monkeypatch):
    events = [{"event": "done", "success": True, "update_pending": False}]
    adapter = SimpleNamespace(warper_iter_update_stream=lambda: iter(events))
    monkeypatch.setattr(warper_router, "get_active_node", lambda _db: env.primary)
    monkeypatch.setattr(warper_router, "get_active_adapter", lambda _db: adapter)
    ticket = issue_stream_ticket(env.admin, "warper_update")

    response = env.client.get(f"/api/warper/updates/stream?ticket={ticket}")

    assert response.status_code == 200, response.text
    assert '"event": "done"' in response.text

    db = env.factory()
    try:
        rows = db.query(UserActionLog).filter_by(action="warper_update_start").all()
    finally:
        db.close()
    assert len(rows) == 1
    assert rows[0].user_id == env.admin.id
    assert env.primary.name in (rows[0].details or "")
    assert ticket not in (rows[0].details or "")
