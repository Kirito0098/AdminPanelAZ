"""HA-20: контракт активного узла на панельной поверхности — 409 и отказ активации реплики.

Mini App-поверхность пинит ``test_tg_mini_expected_node.py``; здесь тот же контракт проверяется
для админских маршрутов панели (``require_admin``): запись с устаревшим ``X-Expected-Node-Id``
получает 409 ``active_node_changed``, а ``POST /nodes/{id}/activate`` для HA-реплики — 403.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus, User, UserRole
from app.routers import client_access
from app.routers import nodes as nodes_router_module
from app.services.app_setting_store import _set_setting
from app.services.node_manager import ACTIVE_NODE_KEY
from app.services.expected_node import ExpectedNodeMiddleware


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def admin(db):
    user = User(
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_node(db: Session, name: str, host: str) -> Node:
    node = Node(
        name=name,
        host=host,
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=False,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


@pytest.fixture()
def nodes(db):
    primary = _make_node(db, "Основной", "127.0.0.2")
    replica = _make_node(db, "Реплика", "127.0.0.3")
    db.add(
        NodeSyncGroup(
            name="ha",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=json.dumps([replica.id]),
            sync_mode="auto",
            sync_status=SyncStatus.synced,
        )
    )
    db.commit()
    _set_setting(db, ACTIVE_NODE_KEY, str(primary.id), commit=True)
    return primary, replica


@pytest.fixture()
def blocked_calls(monkeypatch):
    calls: list[tuple[str, int]] = []

    class FakeAccessPolicyService:
        def __init__(self, *_args, **_kwargs):
            pass

        def openvpn_temp_block(self, client_name: str, days: int, actor: str | None = None):
            calls.append((client_name, days))
            return {"client_name": client_name, "block_until": None}

    monkeypatch.setattr(client_access, "AccessPolicyService", FakeAccessPolicyService)
    monkeypatch.setattr(client_access, "get_active_adapter", lambda _db: object())
    monkeypatch.setattr(client_access, "log_action", lambda *_a, **_k: None)
    monkeypatch.setattr(client_access, "_notify_client_ban", lambda *_a, **_k: None)
    monkeypatch.setattr(client_access, "_replicate_policy_after_success", lambda *_a, **_k: None)
    return calls


@pytest.fixture()
def client(db, admin, monkeypatch):
    monkeypatch.setattr(nodes_router_module, "_require_nodes_module", lambda _db: None)
    monkeypatch.setattr(nodes_router_module, "check_node_health", lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr(nodes_router_module, "update_node_from_health", lambda *_a, **_k: None)
    monkeypatch.setattr(nodes_router_module, "log_action", lambda *_a, **_k: None)

    app = FastAPI()
    app.add_middleware(ExpectedNodeMiddleware)
    app.include_router(client_access.router, prefix="/api")
    app.include_router(nodes_router_module.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def test_panel_write_with_stale_expected_node_gets_409(client, nodes, blocked_calls):
    primary, replica = nodes

    resp = client.post(
        "/api/client-access/openvpn/temp-block",
        json={"client_name": "ivan", "days": 3},
        headers={"X-Expected-Node-Id": str(replica.id)},
    )

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "active_node_changed"
    assert detail["active_node_id"] == primary.id
    assert "Активный узел сменился" in detail["message"]
    assert blocked_calls == []


def test_panel_write_for_the_shown_node_goes_through(client, nodes, blocked_calls):
    primary, _ = nodes

    resp = client.post(
        "/api/client-access/openvpn/temp-block",
        json={"client_name": "ivan", "days": 3},
        headers={"X-Expected-Node-Id": str(primary.id)},
    )

    assert resp.status_code == 200
    assert blocked_calls == [("ivan", 3)]


def test_panel_activation_of_replica_is_refused(client, nodes):
    _, replica = nodes

    resp = client.post(f"/api/nodes/{replica.id}/activate")

    assert resp.status_code == 403
    assert "replica" in resp.json()["detail"].lower()


def test_panel_activation_of_primary_switches_active_node(client, nodes):
    primary, _ = nodes

    resp = client.post(f"/api/nodes/{primary.id}/activate")

    assert resp.status_code == 200
    assert resp.json()["node"]["id"] == primary.id
