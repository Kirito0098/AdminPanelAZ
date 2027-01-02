from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.auth import require_admin
from app.database import Base, get_db
from app.models import (
    Node,
    NodeStatus,
    NodeSyncGroup,
    User,
    UserActionLog,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.routers import configs as configs_router
from app.routers import configs_bulk as configs_bulk_router
from app.schemas import BulkConfigOpRequest, VpnConfigCreate, VpnConfigUpdate
from app.services import monitoring_overview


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


def _node(db, name: str = "node-a", host: str = "127.0.0.1") -> Node:
    node = Node(
        name=name,
        host=host,
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        is_local=False,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _admin(db) -> User:
    user = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _config(db, node: Node, owner: User, name: str = "ivan") -> VpnConfig:
    config = VpnConfig(
        node_id=node.id,
        client_name=name,
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


@pytest.mark.parametrize(
    ("operation", "field"),
    [("block_temp", "block_days"), ("renew_cert", "renew_cert_days")],
)
def test_bulk_op_rejects_explicit_null_days(db, operation, field):
    app = FastAPI()
    app.include_router(configs_bulk_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")

    response = TestClient(app).post(
        "/api/configs/bulk",
        json={"operation": operation, "config_ids": [1], field: None},
    )

    assert response.status_code == 422, response.text


def test_bulk_op_keeps_default_days_when_field_is_omitted():
    payload = BulkConfigOpRequest(operation="renew_cert", config_ids=[1])

    assert payload.renew_cert_days == 3650


def test_node_summary_exposes_server_ip(db):
    node = _node(db)
    summary = monitoring_overview._build_node_summary(
        {
            "node": node,
            "ovpn_clients": [],
            "wireguard_peers": [],
            "amneziawg2_peers": [],
            "services": [],
            "server_ip": "203.0.113.7",
            "error": None,
            "cpu_percent": None,
            "memory_percent": None,
            "total_traffic_bytes": None,
            "cidr_routes_count": None,
        }
    )

    assert summary.server_ip == "203.0.113.7"


def test_export_csv_uses_primary_scope_on_ha_replica(db, monkeypatch):
    primary = _node(db, "primary", "10.0.0.1")
    replica = _node(db, "replica", "10.0.0.2")
    admin = _admin(db)
    db.add(
        NodeSyncGroup(
            name="main",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=f"[{replica.id}]",
            sync_mode="auto",
        )
    )
    db.add(VpnConfig(node_id=primary.id, client_name="primary-client", vpn_type=VpnType.openvpn, owner_id=admin.id))
    db.add(VpnConfig(node_id=replica.id, client_name="replica-client", vpn_type=VpnType.openvpn, owner_id=admin.id))
    db.commit()
    monkeypatch.setattr(configs_router, "get_active_node", lambda _db: replica)

    app = FastAPI()
    app.include_router(configs_router.router, prefix="/api")

    def _get_db():
        yield db

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[require_admin] = lambda: admin

    response = TestClient(app).get("/api/configs/export")

    assert response.status_code == 200, response.text
    assert "primary-client" in response.text
    assert "replica-client" not in response.text


def test_create_config_logs_action(db, monkeypatch):
    node = _node(db)
    admin = _admin(db)

    def fake_provision(db, *, node, client_name, vpn_type, owner, actor, **kwargs):
        config = VpnConfig(
            node_id=node.id,
            client_name=client_name,
            vpn_type=vpn_type,
            owner_id=owner.id,
        )
        db.add(config)
        db.commit()
        db.refresh(config)
        return config, None, None

    for name in (
        "enforce_user_can_create_config",
        "require_ha_primary_for_client_ops",
        "validate_new_client_name",
        "require_vpn_type",
        "enforce_can_create_vpn_type",
        "_to_response",
        "_viewer_visibility_policy",
        "resolve_openvpn_group_for_user",
        "_local_ip_for_config",
    ):
        monkeypatch.setattr(configs_router, name, lambda *_a, **_k: None)
    monkeypatch.setattr(configs_router, "get_active_node", lambda _db: node)
    monkeypatch.setattr(configs_router, "get_active_adapter", lambda _db: MagicMock())
    monkeypatch.setattr(configs_router, "get_feature_service", lambda: SimpleNamespace())
    monkeypatch.setattr(configs_router, "provision_config", fake_provision)

    configs_router.create_config(
        VpnConfigCreate(client_name="ivan", vpn_type=VpnType.wireguard),
        db=db,
        current_user=admin,
    )

    row = db.query(UserActionLog).filter_by(action="config_create").one()
    assert row.user_id == admin.id
    assert row.username == "admin"
    assert "ivan" in row.details


def test_update_config_logs_action(db, monkeypatch):
    node = _node(db)
    admin = _admin(db)
    config = _config(db, node, admin)
    monkeypatch.setattr(configs_router, "_get_config_for_active_node", lambda *_a: config)
    monkeypatch.setattr(configs_router, "_can_access_config", lambda *_a: True)
    monkeypatch.setattr("app.services.config_management.require_ha_primary_for_client_ops", lambda *_a, **_k: None)
    monkeypatch.setattr("app.services.config_management.maybe_replicate_config_metadata", lambda *_a, **_k: None)
    monkeypatch.setattr(configs_router, "_to_response", lambda *_a, **_k: None)
    monkeypatch.setattr(configs_router, "get_active_node", lambda _db: node)
    for name in (
        "_viewer_visibility_policy",
        "resolve_openvpn_group_for_user",
        "_local_ip_for_config",
    ):
        monkeypatch.setattr(configs_router, name, lambda *_a, **_k: None)

    configs_router.update_config(
        config.id,
        VpnConfigUpdate(description="new"),
        db=db,
        current_user=admin,
    )

    row = db.query(UserActionLog).filter_by(action="config_update").one()
    assert row.user_id == admin.id
    assert f"id={config.id}" in row.details
    assert "ivan" in row.details


def test_equipment_patch_preserves_omitted_fields_and_clears_explicitly(db, monkeypatch):
    node = _node(db)
    admin = _admin(db)
    config = _config(db, node, admin)
    config.description = "existing"
    db.commit()
    from app.services import config_management

    monkeypatch.setattr(config_management, "require_ha_primary_for_client_ops", lambda *_a, **_kw: None)
    monkeypatch.setattr(config_management, "maybe_replicate_config_metadata", lambda *_a, **_kw: None)
    for patch, expected in [
        ({"device": "router", "os": "OpenWrt"}, ("router", "OpenWrt")),
        ({"device": ""}, (None, "OpenWrt")),
        ({"os": None}, (None, None)),
    ]:
        config_management.update_managed_config(
            db, config=config, actor=admin, guard_node=node, payload=VpnConfigUpdate(**patch)
        )
        db.refresh(config)
        assert (config.device, config.os) == expected
        assert config.description == "existing"


def test_delete_config_logs_action(db, monkeypatch):
    node = _node(db)
    admin = _admin(db)
    config = _config(db, node, admin)
    config_id = config.id
    monkeypatch.setattr(configs_router, "_get_config_for_active_node", lambda *_a: config)
    monkeypatch.setattr(configs_router, "_can_access_config", lambda *_a: True)
    monkeypatch.setattr("app.services.config_management.require_ha_primary_for_client_ops", lambda *_a, **_k: None)
    monkeypatch.setattr("app.services.config_management.is_in_plan_config", lambda *_a, **_k: False)

    def fake_deprovision(db, *, config, actor_username, notify, request=None):
        db.delete(config)
        db.commit()
        return None

    monkeypatch.setattr("app.services.config_management.deprovision_config", fake_deprovision)

    configs_router.delete_config(
        config_id,
        SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={}),
        db=db,
        current_user=admin,
    )

    row = db.query(UserActionLog).filter_by(action="config_delete").one()
    assert row.user_id == admin.id
    assert f"id={config_id}" in row.details
    assert "ivan" in row.details


def test_import_configs_csv_logs_action(db, monkeypatch):
    admin = _admin(db)
    monkeypatch.setattr(configs_router, "require_ha_primary_for_client_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(configs_router, "_active_node_id", lambda _db: 1)
    monkeypatch.setattr(configs_router, "should_import_async", lambda _count: False)
    monkeypatch.setattr(
        configs_router,
        "run_config_csv_import",
        lambda **kwargs: {"message": "Импорт CSV: 1/1, ошибок: 0", "output": "{}"},
    )
    upload = StarletteUploadFile(
        file=io.BytesIO(b"client_name,vpn_type\nivan,openvpn\n"),
        filename="clients.csv",
    )

    configs_router.import_configs_csv(file=upload, db=db, admin=admin)

    row = db.query(UserActionLog).filter_by(action="config_import").one()
    assert row.user_id == admin.id
    assert "rows=1" in row.details


def test_sync_configs_logs_action(db, monkeypatch):
    node = _node(db)
    admin = _admin(db)
    monkeypatch.setattr(configs_router, "get_active_node", lambda _db: node)
    monkeypatch.setattr(configs_router, "require_ha_primary_for_client_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(
        configs_router,
        "import_clients_from_disk",
        lambda _db, _node, _owner_id, **_kwargs: SimpleNamespace(
            imported=2, removed=1, awg2_skipped=False
        ),
    )

    configs_router.sync_from_antizapret(db=db, admin=admin)

    row = db.query(UserActionLog).filter_by(action="config_sync").one()
    assert row.user_id == admin.id
    assert "imported=2" in row.details


def test_bulk_config_operation_logs_action(db, monkeypatch):
    admin = _admin(db)
    monkeypatch.setattr(configs_bulk_router, "get_settings", lambda: SimpleNamespace(access_path=""))
    monkeypatch.setattr(configs_bulk_router, "require_ha_primary_for_client_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(configs_bulk_router, "enqueue_bulk_config_op", lambda db, **kwargs: "task-123")

    configs_bulk_router.bulk_config_operation(
        BulkConfigOpRequest(operation="delete", config_ids=[1]),
        db=db,
        admin=admin,
    )

    row = db.query(UserActionLog).filter_by(action="config_bulk_op").one()
    assert row.user_id == admin.id
    assert "delete" in row.details
    assert "task=task-123" in row.details
