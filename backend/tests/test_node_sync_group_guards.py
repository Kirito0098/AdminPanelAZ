"""Решения владельца по HA-группам: HA-8, HA-9, HA-12.

- HA-8: ``validate_sync_group_payload`` отклоняет прокси-узел (400, русский текст);
  уже существующие смешанные группы не меняются — предупреждение в списке групп.
- HA-9: выключение локального AntiZapret не удаляет локальный узел, пока он в HA-группе.
- HA-12: auto → manual_full снимает ``sync_group_id`` у теневых строк реплик.
"""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    Node,
    NodeStatus,
    NodeSyncGroup,
    SyncStatus,
    User,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.routers import node_sync as node_sync_router
from app.schemas import NodeSyncGroupCreate
from app.services import node_manager
from app.services.node_sync.dissolve import clear_shadow_links_for_group
from app.services.node_sync.groups import group_to_dict, validate_sync_group_payload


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


def _node(
    db: Session, name: str, *, is_local: bool = False, node_kind: str = "vpn"
) -> Node:
    node = Node(
        name=name,
        host="127.0.0.1" if is_local else f"127.0.0.{len(name)}",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=is_local,
        node_kind=node_kind,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _group(db: Session, primary: Node, replicas: list[Node], *, name: str = "ha") -> NodeSyncGroup:
    group = NodeSyncGroup(
        name=name,
        shared_domain="vpn.example.com",
        shared_domain_wireguard="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids=json.dumps([node.id for node in replicas]),
        sync_mode="auto",
        sync_status=SyncStatus.synced,
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return group


def _owner(db: Session) -> User:
    user = User(username="owner", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_validate_rejects_proxy_primary_with_russian_400(db):
    proxy = _node(db, "Прокси", node_kind="proxy")
    vpn = _node(db, "VPN")

    with pytest.raises(HTTPException) as exc:
        validate_sync_group_payload(db, primary_node_id=proxy.id, replica_node_ids=[vpn.id])

    assert exc.value.status_code == 400
    assert "«Прокси»" in str(exc.value.detail)
    assert "VPN" in str(exc.value.detail)


def test_validate_rejects_proxy_replica_with_russian_400(db):
    vpn = _node(db, "Основной")
    proxy = _node(db, "РУ-прокси", node_kind="proxy")

    with pytest.raises(HTTPException) as exc:
        validate_sync_group_payload(db, primary_node_id=vpn.id, replica_node_ids=[proxy.id])

    assert exc.value.status_code == 400
    assert "«РУ-прокси»" in str(exc.value.detail)


def test_create_group_with_proxy_node_returns_400(db, monkeypatch):
    monkeypatch.setattr(node_sync_router, "_reject_shared_domains_panel_conflict", lambda *_a: None)
    vpn = _node(db, "Основной")
    proxy = _node(db, "Прокси", node_kind="proxy")
    payload = NodeSyncGroupCreate(
        name="ha",
        shared_domain="vpn.example.com",
        primary_node_id=vpn.id,
        replica_node_ids=[proxy.id],
    )

    with pytest.raises(HTTPException) as exc:
        node_sync_router.create_sync_group(payload, SimpleNamespace(), db=db)

    assert exc.value.status_code == 400
    assert db.query(NodeSyncGroup).count() == 0


def test_existing_group_with_proxy_member_is_warned_not_changed(db):
    vpn = _node(db, "Основной")
    proxy = _node(db, "Прокси", node_kind="proxy")
    group = _group(db, vpn, [proxy])

    data = group_to_dict(group, db)

    assert [member["node_id"] for member in data["members"]] == [vpn.id, proxy.id]
    assert any("Прокси" in item and "VPN" in item for item in data["warnings"])
    db.expire_all()
    stored = db.get(NodeSyncGroup, group.id)
    assert json.loads(stored.replica_node_ids) == [proxy.id]


def test_sync_local_node_keeps_grouped_local_node(db, monkeypatch, caplog):
    monkeypatch.setattr(node_manager.settings, "local_antizapret_enabled", False)
    local = _node(db, "Локальный", is_local=True)
    remote = _node(db, "Реплика")
    group = _group(db, local, [remote], name="Пара")

    with caplog.at_level(logging.WARNING, logger="app.services.node_manager"):
        result = node_manager.sync_local_node(db)

    assert result is None
    assert db.get(Node, local.id) is not None
    assert db.get(NodeSyncGroup, group.id) is not None
    assert any("Пара" in record.getMessage() for record in caplog.records)


def test_sync_local_node_removes_ungrouped_local_node(db, monkeypatch):
    monkeypatch.setattr(node_manager.settings, "local_antizapret_enabled", False)
    local = _node(db, "Локальный", is_local=True)

    assert node_manager.sync_local_node(db) is None
    assert db.get(Node, local.id) is None


def test_group_list_warns_when_local_node_kept_without_antizapret(db, monkeypatch):
    monkeypatch.setattr(node_manager.settings, "local_antizapret_enabled", False)
    local = _node(db, "Локальный", is_local=True)
    remote = _node(db, "Реплика")
    group = _group(db, local, [remote], name="Пара")

    data = group_to_dict(group, db)

    assert (
        "Локальный узел состоит в HA-группе «Пара» — сначала расформируйте группу"
        in data["warnings"]
    )


def test_clear_shadow_links_detaches_only_replica_rows(db):
    owner = _owner(db)
    primary = _node(db, "Основной")
    replica_a = _node(db, "Реплика-1")
    replica_b = _node(db, "Реплика-2")
    group = _group(db, primary, [replica_a, replica_b])

    primary_config = VpnConfig(
        node_id=primary.id,
        client_name="client1",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        sync_group_id=group.id,
    )
    db.add(primary_config)
    db.commit()
    db.refresh(primary_config)
    shadow_a = VpnConfig(
        node_id=replica_a.id,
        client_name="client1",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        sync_group_id=group.id,
        ha_primary_config_id=primary_config.id,
    )
    shadow_b = VpnConfig(
        node_id=replica_b.id,
        client_name="client1",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        sync_group_id=group.id,
        ha_primary_config_id=primary_config.id,
    )
    db.add_all([shadow_a, shadow_b])
    db.commit()

    cleared = clear_shadow_links_for_group(db, group)
    db.commit()
    db.expire_all()

    assert cleared == 2
    assert db.get(VpnConfig, primary_config.id).sync_group_id == group.id
    for shadow_id in (shadow_a.id, shadow_b.id):
        shadow = db.get(VpnConfig, shadow_id)
        assert shadow.sync_group_id is None
        assert shadow.ha_primary_config_id is None
