"""Сброс статистики трафика и удаление «удалённого клиента» покрывают всю HA-группу."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    Node,
    NodeStatus,
    NodeSyncGroup,
    TrafficSessionState,
    User,
    UserRole,
    UserTrafficSample,
    UserTrafficStatProtocol,
)
from app.routers import traffic as traffic_router
from app.routers.traffic import TrafficDeleteClientRequest, TrafficResetRequest
from app.services.traffic.ha_aggregate import resolve_traffic_scope

REQUEST = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))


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


def _node(db: Node, name: str, *, is_local: bool) -> Node:
    node = Node(
        name=name,
        host="127.0.0.1" if is_local else "10.0.0.2",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=is_local,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _traffic_rows(db, node_id: int, client: str) -> None:
    now = datetime.utcnow()
    db.add_all(
        [
            UserTrafficSample(
                node_id=node_id,
                common_name=client,
                protocol_type="openvpn",
                delta_received=100,
                delta_sent=50,
                created_at=now,
            ),
            UserTrafficStatProtocol(
                node_id=node_id,
                common_name=client,
                protocol_type="openvpn",
                total_received=100,
                total_sent=50,
                first_seen_at=now,
                last_seen_at=now,
            ),
            TrafficSessionState(
                node_id=node_id,
                session_key=f"openvpn|{client}",
                profile="openvpn-server",
                common_name=client,
                is_active=True,
            ),
        ]
    )
    db.commit()


@pytest.fixture()
def topology(db):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica", is_local=False)
    db.add(
        NodeSyncGroup(
            name="main",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=f"[{replica.id}]",
            sync_mode="auto",
        )
    )
    admin = User(username="admin", password_hash="x", role=UserRole.admin)
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return primary, replica, SimpleNamespace(id=admin.id, username="admin")


def _fake_adapters(monkeypatch, *, failing_node_ids: set[int] | None = None):
    failing = failing_node_ids or set()

    def _adapter(node):
        if node.id in failing:
            def _boom():
                raise RuntimeError("узел недоступен")

            return SimpleNamespace(parse_openvpn_status=_boom, parse_wireguard_status=lambda: [])
        return SimpleNamespace(
            parse_openvpn_status=lambda: [{"profile": "openvpn-server", "traffic_clients": []}],
            parse_wireguard_status=lambda: [],
        )

    monkeypatch.setattr(traffic_router, "get_adapter_for_node", _adapter)
    monkeypatch.setattr(traffic_router, "is_awg2_enabled", lambda db: False, raising=False)


def test_scope_covers_both_group_nodes(db, topology):
    primary, replica, _ = topology

    scope = resolve_traffic_scope(db, primary.id)

    assert sorted(scope.node_ids) == sorted([primary.id, replica.id])


def test_reset_clears_every_node_of_the_group(db, topology, monkeypatch):
    primary, replica, admin = topology
    _traffic_rows(db, primary.id, "ivan")
    _traffic_rows(db, replica.id, "ivan")
    _fake_adapters(monkeypatch)

    result = traffic_router.reset_traffic(TrafficResetRequest(scope="all"), request=REQUEST, current_user=admin, db=db)

    for node_id in (primary.id, replica.id):
        assert db.query(UserTrafficSample).filter(UserTrafficSample.node_id == node_id).count() == 0
        assert (
            db.query(UserTrafficStatProtocol)
            .filter(UserTrafficStatProtocol.node_id == node_id)
            .count()
            == 0
        )
        assert (
            db.query(TrafficSessionState)
            .filter(TrafficSessionState.node_id == node_id)
            .count()
            == 0
        )
    assert set(result.detail["nodes"]) == {str(primary.id), str(replica.id)}


def test_reset_survives_offline_replica(db, topology, monkeypatch):
    primary, replica, admin = topology
    _traffic_rows(db, primary.id, "ivan")
    _traffic_rows(db, replica.id, "ivan")
    _fake_adapters(monkeypatch, failing_node_ids={replica.id})

    result = traffic_router.reset_traffic(TrafficResetRequest(scope="all"), request=REQUEST, current_user=admin, db=db)

    assert db.query(UserTrafficSample).filter(UserTrafficSample.node_id == replica.id).count() == 0
    warnings = result.detail["warnings"]
    assert warnings and any("replica" in warning for warning in warnings)


def test_reset_fails_only_when_no_node_succeeded(db, topology, monkeypatch):
    primary, replica, admin = topology
    monkeypatch.setattr(
        traffic_router,
        "TrafficMaintenanceService",
        lambda db, node_id: SimpleNamespace(
            reset_persisted_traffic_data=lambda scope, adapter: (False, "database is locked", {})
        ),
    )

    with pytest.raises(HTTPException) as exc_info:
        traffic_router.reset_traffic(TrafficResetRequest(scope="all"), request=REQUEST, current_user=admin, db=db)

    assert exc_info.value.status_code == 500
    assert "database is locked" in exc_info.value.detail


def test_delete_deleted_client_clears_every_node(db, topology, monkeypatch):
    primary, replica, admin = topology
    _traffic_rows(db, primary.id, "gone")
    _traffic_rows(db, replica.id, "gone")

    result = traffic_router.delete_deleted_client_traffic(
        TrafficDeleteClientRequest(client_name="gone"), request=REQUEST, current_user=admin, db=db
    )

    for node_id in (primary.id, replica.id):
        assert db.query(UserTrafficSample).filter(UserTrafficSample.node_id == node_id).count() == 0
        assert (
            db.query(UserTrafficStatProtocol)
            .filter(UserTrafficStatProtocol.node_id == node_id)
            .count()
            == 0
        )
    assert result.detail["nodes"]


def test_delete_deleted_client_keeps_client_with_config_on_any_node(db, topology):
    primary, replica, admin = topology
    _traffic_rows(db, replica.id, "alive")
    from app.models import VpnConfig, VpnType

    db.add(
        VpnConfig(
            node_id=replica.id,
            client_name="alive",
            vpn_type=VpnType.openvpn,
            owner_id=admin.id,
        )
    )
    db.commit()

    with pytest.raises(HTTPException) as exc_info:
        traffic_router.delete_deleted_client_traffic(
            TrafficDeleteClientRequest(client_name="alive"), request=REQUEST, current_user=admin, db=db
        )

    assert exc_info.value.status_code == 400
    assert db.query(UserTrafficSample).filter(UserTrafficSample.node_id == replica.id).count() == 1


def test_protocol_reset_keeps_totals_of_other_protocols(db):
    """Totals outlive samples (retention prunes them), so they must not be recounted from samples."""
    from app.services.traffic.maintenance import TrafficMaintenanceService

    node = _node(db, "solo", is_local=True)
    now = datetime.utcnow()
    for protocol, total in (("openvpn", 9_000), ("wireguard", 7_000), ("amneziawg2", 5_000)):
        db.add(
            UserTrafficStatProtocol(
                node_id=node.id,
                common_name="alice",
                protocol_type=protocol,
                total_received=total,
                total_sessions=3,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        db.add(
            UserTrafficSample(
                node_id=node.id, common_name="alice", protocol_type=protocol, delta_received=1, created_at=now
            )
        )
    db.commit()
    online = {"common_name": "alice", "bytes_received": 10, "bytes_sent": 10, "real_address": "1.1.1.1:1"}
    service = TrafficMaintenanceService(db, node.id)
    service.collect_status_rows_for_snapshot = lambda _adapter: [{"profile": "vpn-wg", "traffic_clients": [online]}]

    ok, message, _detail = service.reset_persisted_traffic_data("wireguard", object())

    assert ok, message
    rows = {row.protocol_type: row for row in db.query(UserTrafficStatProtocol).all()}
    assert (rows["openvpn"].total_received, rows["openvpn"].total_sessions) == (9_000, 3)
    assert rows["amneziawg2"].total_received == 5_000
    assert rows["wireguard"].total_received == 0
