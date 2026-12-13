"""HA-6: «отключить устройство + блокировка на N минут» — только на primary и с репликацией срока.

Блок ``block_minutes`` в ``/openvpn/disconnect-session`` — это политика клиента, а не
разовый разрыв сессии: на реплике HA-группы она запрещена гардом, на primary срок
(``openvpn_access_policy.block_until``) уезжает на реплики существующей репликацией
``block_temp`` — тем же абсолютным сроком, а не новым окном «N минут от сейчас».
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, OpenVpnAccessPolicy, User, UserRole, VpnConfig, VpnType
from app.routers import client_access as access_router
from app.services.node_sync import policy_sync


class _FakeAdapter:
    """Достаточная часть адаптера узла: kill сессии и banned_clients через агент."""

    def __init__(self) -> None:
        self.written: dict[str, str] = {}
        self.killed: list[tuple[str, int]] = []

    def kill_openvpn_session(self, profile: str, client_id: int) -> dict:
        self.killed.append((profile, client_id))
        return {"success": True, "client_id": client_id}

    def read_config_file(self, name: str) -> str:
        return self.written.get(name, "")

    def write_config_file(self, name: str, content: str) -> None:
        self.written[name] = content

    def ensure_openvpn_ban_check(self) -> None:
        return None


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _node(db, name: str, *, is_local: bool, node_id: int, antizapret_path: Path) -> Node:
    node = Node(
        id=node_id,
        name=name,
        host="127.0.0.1" if is_local else "10.0.0.2",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=is_local,
        node_kind="vpn",
        node_metadata=f'{{"antizapret_path": "{antizapret_path}"}}',
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


@pytest.fixture()
def topology(db, tmp_path):
    primary = _node(db, "primary", is_local=True, node_id=1, antizapret_path=tmp_path / "primary")
    replica = _node(db, "replica", is_local=False, node_id=2, antizapret_path=tmp_path / "replica")
    owner = User(id=1, username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(owner)
    db.commit()
    group = NodeSyncGroup(
        name="main",
        shared_domain="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids=f"[{replica.id}]",
        sync_mode="auto",
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    primary_config = VpnConfig(
        node_id=primary.id,
        client_name="bob",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        sync_group_id=group.id,
    )
    db.add(primary_config)
    db.commit()
    db.refresh(primary_config)
    db.add(
        VpnConfig(
            node_id=replica.id,
            client_name="bob",
            vpn_type=VpnType.openvpn,
            owner_id=owner.id,
            sync_group_id=group.id,
            ha_primary_config_id=primary_config.id,
        )
    )
    db.commit()
    return primary, replica


def _payload(node_id: int, *, block_minutes: int | None = 15):
    return access_router.OpenVpnSessionDisconnectRequest(
        profile="antizapret-udp",
        client_id=1041,
        node_id=node_id,
        client_name="bob",
        block_minutes=block_minutes,
    )


def _fake_adapters(monkeypatch) -> dict[int, _FakeAdapter]:
    adapters = {1: _FakeAdapter(), 2: _FakeAdapter()}
    monkeypatch.setattr(access_router, "get_adapter_for_node", lambda node: adapters[node.id])
    monkeypatch.setattr(policy_sync, "get_adapter_for_node", lambda node: adapters[node.id])
    monkeypatch.setattr(access_router, "log_action", lambda *_a, **_k: None)
    return adapters


def _admin(db) -> User:
    return db.get(User, 1)


def test_block_on_replica_is_forbidden_before_any_session_kill(db, topology, monkeypatch):
    primary, replica = topology
    adapters = _fake_adapters(monkeypatch)

    with pytest.raises(HTTPException) as excinfo:
        access_router.openvpn_disconnect_session(_payload(replica.id), MagicMock(), db=db, user=_admin(db))

    assert excinfo.value.status_code == 403
    assert "replica" in str(excinfo.value.detail)
    assert adapters[2].killed == []
    assert db.query(OpenVpnAccessPolicy).count() == 0


def test_session_only_disconnect_still_works_on_replica(db, topology, monkeypatch):
    _primary, replica = topology
    adapters = _fake_adapters(monkeypatch)

    result = access_router.openvpn_disconnect_session(
        _payload(replica.id, block_minutes=None), MagicMock(), db=db, user=_admin(db)
    )

    assert result["success"] is True
    assert adapters[2].killed == [("antizapret-udp", 1041)]


def test_block_on_primary_replicates_the_same_expiry_to_replica(db, topology, monkeypatch):
    primary, replica = topology
    adapters = _fake_adapters(monkeypatch)
    before = datetime.now(timezone.utc).replace(tzinfo=None)

    result = access_router.openvpn_disconnect_session(
        _payload(primary.id), MagicMock(), db=db, user=_admin(db)
    )

    assert result["success"] is True
    assert result["block_minutes"] == 15
    assert result["blocked_client"] == "bob"

    primary_row = db.query(OpenVpnAccessPolicy).filter_by(node_id=primary.id, client_name="bob").one()
    replica_row = db.query(OpenVpnAccessPolicy).filter_by(node_id=replica.id, client_name="bob").one()
    assert primary_row.is_temp_blocked is True
    assert replica_row.is_temp_blocked is True
    assert replica_row.block_reason == "manual_temp"
    assert replica_row.block_until == primary_row.block_until
    seconds = (primary_row.block_until - before).total_seconds()
    assert 890 <= seconds <= 910
    # Реплика получила бан через агент, а не только строкой политики.
    assert "bob" in adapters[2].written.get("banned_clients", "")


def test_block_until_is_rejected_for_non_openvpn_policy_ops():
    config = VpnConfig(client_name="bob", vpn_type=VpnType.wireguard)

    with pytest.raises(ValueError):
        policy_sync._validate_policy_op(config, "block_temp", block_until=datetime.now(timezone.utc))


def test_manual_full_group_does_not_touch_the_replica(db, topology, monkeypatch):
    primary, replica = topology
    group = db.query(NodeSyncGroup).one()
    group.sync_mode = "manual_full"
    db.commit()
    adapters = _fake_adapters(monkeypatch)

    access_router.openvpn_disconnect_session(_payload(primary.id), MagicMock(), db=db, user=_admin(db))

    assert db.query(OpenVpnAccessPolicy).filter_by(node_id=primary.id).count() == 1
    assert db.query(OpenVpnAccessPolicy).filter_by(node_id=replica.id).count() == 0
    assert "banned_clients" not in adapters[2].written
