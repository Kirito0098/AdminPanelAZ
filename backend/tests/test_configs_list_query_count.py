"""``GET /api/configs`` must not run a query per row (core-03-F4).

The list used to build each response row on its own: a ``SELECT`` for the owner and a
``db.get(NodeSyncGroup)`` for every HA config, so a 1000-config page issued 1000-2000 queries.
The endpoint now preloads owners and sync groups for the whole page. Response shape and values
stay identical — only the cost changes.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_current_user
from app.database import Base, get_db
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus, User, UserRole, VpnConfig, VpnType
from app.routers import configs as configs_router
from app.services import node_manager, vpn_profile_visibility
from app.services.app_setting_store import _set_setting
from app.services.node_manager import ACTIVE_NODE_KEY

MAX_SELECTS_PER_PAGE = 12


@pytest.fixture()
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def db(engine):
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _fake_adapter() -> MagicMock:
    adapter = MagicMock()
    adapter.read_wireguard_server_config.return_value = ""
    adapter.parse_wireguard_status.return_value = []
    adapter.get_openvpn_status_snapshot.return_value = ([], "management")
    adapter.get_profile_files_batch.return_value = {}
    return adapter


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setattr(vpn_profile_visibility, "feature_flags_from_service", lambda: {
        "openvpn": True,
        "wireguard": True,
        "amneziawg": True,
        "awg2": True,
    })
    adapter = _fake_adapter()
    monkeypatch.setattr(node_manager, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(configs_router, "get_active_adapter", lambda _db: adapter)

    app = FastAPI()
    app.include_router(configs_router.router, prefix="/api")

    def _get_db():
        yield db

    app.dependency_overrides[get_db] = _get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _seed(db, *, config_count: int) -> User:
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    node = Node(
        name="Германия",
        host="127.0.0.1",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add_all([admin, node])
    db.commit()
    db.refresh(admin)
    db.refresh(node)
    _set_setting(db, ACTIVE_NODE_KEY, str(node.id), commit=True)
    group = NodeSyncGroup(
        name="Кластер",
        primary_node_id=node.id,
        replica_node_ids="[]",
        shared_domain="vpn.example.com",
        sync_mode="auto",
        sync_status=SyncStatus.synced,
    )
    db.add(group)
    db.commit()
    db.refresh(group)

    for index in range(config_count):
        owner = User(
            username=f"user{index}",
            password_hash="x",
            role=UserRole.user,
            is_active=True,
        )
        db.add(owner)
        db.commit()
        db.refresh(owner)
        db.add(
            VpnConfig(
                node_id=node.id,
                client_name=f"client{index}",
                vpn_type=VpnType.wireguard,
                owner_id=owner.id,
                sync_group_id=group.id,
            )
        )
    db.commit()
    return admin


def _count_selects(engine, callback) -> tuple[int, list[str]]:
    statements: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        callback()
    finally:
        event.remove(engine, "before_cursor_execute", _capture)
    return len(statements), statements


def test_configs_list_keeps_select_count_constant(db, client, engine):
    admin = _seed(db, config_count=50)

    def _call() -> list[dict]:
        response = client.get("/api/configs")
        assert response.status_code == 200, response.text
        return response.json()

    with_admin = client.app.dependency_overrides
    with_admin[get_current_user] = lambda: admin
    select_count, statements = _count_selects(engine, _call)
    payload = _call()

    assert len(payload) == 50
    assert select_count <= MAX_SELECTS_PER_PAGE, [s for s in statements]
    first = payload[0]
    assert first["owner_username"] == "user49"
    assert first["ha"]["sync_group_id"] is not None
    assert first["ha"]["shared_domain"] == "vpn.example.com"


def test_configs_list_count_does_not_grow_with_rows(db, client, engine):
    admin = _seed(db, config_count=5)
    client.app.dependency_overrides[get_current_user] = lambda: admin

    small_count, _ = _count_selects(engine, lambda: client.get("/api/configs"))

    for index in range(5, 30):
        owner = User(username=f"extra{index}", password_hash="x", role=UserRole.user, is_active=True)
        db.add(owner)
        db.commit()
        db.refresh(owner)
        node_id = db.query(VpnConfig.node_id).first()[0]
        db.add(
            VpnConfig(
                node_id=node_id,
                client_name=f"extra{index}",
                vpn_type=VpnType.wireguard,
                owner_id=owner.id,
            )
        )
    db.commit()

    large_count, statements = _count_selects(engine, lambda: client.get("/api/configs"))

    assert large_count == small_count, [s for s in statements]
