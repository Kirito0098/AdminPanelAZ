"""Mini App nodes: HA role is visible and an HA replica cannot be activated.

Регрессия: раньше `/tg-mini/nodes` не отдавал HA-роль, а активация реплики
проходила без проверки, из-за чего конфиги можно было создавать «не на том»
сервере. Теперь роль видна, а активация реплики → 403.
"""

import json
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_tg_mini_user
from app.database import Base, get_db
from app.models import (
    Node,
    NodeStatus,
    NodeSyncGroup,
    SyncStatus,
    User,
    UserRole,
)
from app.routers.tg_mini.nodes import router as nodes_router


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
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


@pytest.fixture()
def ha_nodes(db):
    primary = Node(
        name="Primary",
        host="127.0.0.1",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    replica = Node(
        name="Replica",
        host="127.0.0.2",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=False,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add_all([primary, replica])
    db.commit()
    db.refresh(primary)
    db.refresh(replica)
    group = NodeSyncGroup(
        name="ha",
        shared_domain="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids=json.dumps([replica.id]),
        sync_mode="auto",
        sync_status=SyncStatus.synced,
    )
    db.add(group)
    db.commit()
    return primary, replica


@pytest.fixture()
def client(db, admin, ha_nodes):
    app = FastAPI()
    app.include_router(nodes_router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_tg_mini_user] = lambda: admin
    with (
        patch("app.routers.tg_mini.nodes.sync_local_node", lambda *_a, **_k: None),
        patch("app.routers.tg_mini.nodes.check_node_health", lambda *_a, **_k: {"ok": True}),
        patch("app.routers.tg_mini.nodes.update_node_from_health", lambda *_a, **_k: None),
    ):
        yield TestClient(app)


def test_nodes_expose_ha_role(client, ha_nodes):
    primary, replica = ha_nodes

    resp = client.get("/nodes")

    assert resp.status_code == 200
    by_id = {node["id"]: node for node in resp.json()["nodes"]}
    assert by_id[primary.id]["ha_role"] == "primary"
    assert by_id[replica.id]["ha_role"] == "replica"
    assert by_id[replica.id]["ha_primary_name"] == primary.name


def test_replica_cannot_be_activated(client, ha_nodes):
    _, replica = ha_nodes

    resp = client.post(f"/nodes/{replica.id}/activate")

    assert resp.status_code == 403
    assert "replica" in resp.json()["detail"].lower()


def test_primary_can_be_activated(client, ha_nodes):
    primary, _ = ha_nodes

    resp = client.post(f"/nodes/{primary.id}/activate")

    assert resp.status_code == 200
    assert resp.json()["node"]["ha_role"] == "primary"


def test_nodes_endpoints_are_closed_when_the_nodes_module_is_disabled(client, ha_nodes, monkeypatch):
    from app.routers.tg_mini import nodes as nodes_module
    from app.services.feature_guards import module_disabled_message

    primary, _ = ha_nodes
    monkeypatch.setattr(nodes_module, "is_nodes_enabled", lambda db=None: False)

    list_resp = client.get("/nodes")
    activate_resp = client.post(f"/nodes/{primary.id}/activate")

    for resp in (list_resp, activate_resp):
        assert resp.status_code == 403
        assert resp.json()["detail"] == module_disabled_message("nodes")


def test_mini_overview_gates_and_subscriber_counts(client, db, admin, ha_nodes):
    from datetime import datetime, timedelta, timezone

    from app.models import TrafficSessionState, VpnConfig, VpnType

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    primary, replica = ha_nodes
    replica.status = NodeStatus.offline
    user = User(username="alice", password_hash="x", role=UserRole.user, access_until=now + timedelta(days=2))
    db.add_all(
        [
            user,
            User(
                username="bob",
                password_hash="x",
                role=UserRole.user,
                access_until=now - timedelta(days=1),
                traffic_limit_blocked=True,
            ),
            User(username="gone", password_hash="x", role=UserRole.user, provision_state="pending_deletion"),
        ]
    )
    db.flush()
    db.add(VpnConfig(node_id=primary.id, owner_id=user.id, client_name="alice", vpn_type=VpnType.openvpn))
    other = db.query(User).filter_by(username="bob").one()
    db.add(VpnConfig(node_id=replica.id, owner_id=other.id, client_name="alice", vpn_type=VpnType.openvpn))
    db.add(VpnConfig(node_id=primary.id, owner_id=other.id, client_name="alice", vpn_type=VpnType.wireguard))
    for key in ("first", "second"):
        db.add(
            TrafficSessionState(
                node_id=primary.id, session_key=key, profile="vpn-udp", common_name="alice", last_seen_at=now
            )
        )
    db.commit()

    from app.routers.users import _user_list_online

    with patch("app.routers.users.get_feature_service") as service:
        service.return_value.is_enabled.return_value = True
        assert _user_list_online(db, [user, other]) == {user.id: True, other.id: False}
    with patch("app.services.tg_mini_overview.get_feature_service") as service:
        service.return_value.is_enabled.return_value = True
        data = client.get("/overview").json()
        assert data["subscribers"] == dict(total=2, online=1, expired=1, expiring=1, blocked=1)
        assert data["pending"] == data["unread"] == 0
        assert data["nodes"]["online"] == 1
        assert data["nodes"]["problems"][0]["name"] == replica.name
        service.return_value.is_enabled.return_value = False
        data = client.get("/overview").json()
        assert all(data[key] is None for key in ("nodes", "subscribers", "pending", "unread"))
        admin.role = UserRole.user
        assert client.get("/overview").status_code == 403
