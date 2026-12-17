"""/traffic API: онлайн по протоколам, HA-скоуп active-clients, регистронезависимые ACL/график, аудит и HA-guard."""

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
    UserActionLog,
    UserRole,
    UserTrafficSample,
    UserTrafficStatProtocol,
)
from app.routers import traffic as traffic_router
from app.routers.traffic import TrafficDeleteClientRequest, TrafficResetRequest
from app.schemas import WireGuardPeer
from app.services.traffic import active_clients
from app.services.traffic.active_clients import (
    db_active_names_by_protocol,
    live_active_names_by_protocol_for_node,
    live_active_names_for_node,
)
from app.services.traffic.chart import fetch_traffic_chart
from app.services.traffic.collector import TrafficCollectorService
from app.services.traffic.sessions import fetch_client_sessions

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


def _node(db, name: str, *, is_local: bool) -> Node:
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
    return primary, replica, SimpleNamespace(id=admin.id, username="admin", role=UserRole.admin)


def _stat(db, node_id: int, name: str, protocol: str, total: int = 100) -> None:
    now = datetime.utcnow()
    db.add(
        UserTrafficStatProtocol(
            node_id=node_id,
            common_name=name,
            protocol_type=protocol,
            total_received=total,
            total_sent=0,
            first_seen_at=now,
            last_seen_at=now,
        )
    )
    db.commit()


def _session(db, node_id: int, name: str, profile: str, *, active: bool = True) -> None:
    db.add(
        TrafficSessionState(
            node_id=node_id,
            session_key=f"{profile}|{name}",
            profile=profile,
            common_name=name,
            is_active=active,
        )
    )
    db.commit()


def _by_proto(openvpn=(), wireguard=(), amneziawg2=()) -> dict[str, set[str]]:
    return {"openvpn": set(openvpn), "wireguard": set(wireguard), "amneziawg2": set(amneziawg2)}


def test_get_summary_marks_only_the_protocol_that_is_online(db, topology):
    primary, _replica, _ = topology
    _stat(db, primary.id, "ivan", "openvpn")
    _stat(db, primary.id, "ivan", "wireguard")

    rows, summary = TrafficCollectorService(db, primary.id).get_summary(
        {"ivan"},
        600,
        node_ids=[primary.id],
        active_by_node_protocol={primary.id: _by_proto(wireguard={"Ivan"})},
    )

    active = {row.protocol_type: row.is_active for row in rows}
    assert active == {"openvpn": False, "wireguard": True}
    assert summary.active_users_count == 1


def test_get_summary_without_protocol_map_stays_protocol_agnostic(db, topology):
    primary, _replica, _ = topology
    _stat(db, primary.id, "ivan", "openvpn")
    _stat(db, primary.id, "ivan", "wireguard")

    rows, _summary = TrafficCollectorService(db, primary.id).get_summary({"ivan"}, 600)

    assert all(row.is_active for row in rows)


def test_db_active_names_by_protocol_uses_session_profile(db, topology):
    primary, _replica, _ = topology
    _session(db, primary.id, "ivan", "antizapret-wg")
    _session(db, primary.id, "petr", "vpn-udp")
    _session(db, primary.id, "anna", "antizapret-awg2")
    _session(db, primary.id, "gone", "antizapret-wg", active=False)

    assert db_active_names_by_protocol(db, primary.id) == _by_proto(
        openvpn={"petr"}, wireguard={"ivan"}, amneziawg2={"anna"}
    )


def _fake_probe(monkeypatch, *, ovpn=(), wg=(), awg2=(), fail=False):
    def _boom():
        raise RuntimeError("узел недоступен")

    adapter = SimpleNamespace(
        parse_openvpn_status=_boom if fail else (lambda: [SimpleNamespace(common_name=n) for n in ovpn]),
        parse_wireguard_status=lambda: [WireGuardPeer(interface="wg0", public_key=n, client_name=n) for n in wg],
    )
    monkeypatch.setattr(active_clients, "get_adapter_for_node", lambda node: adapter)
    monkeypatch.setattr(active_clients, "wireguard_peer_is_online", lambda peer: True)
    monkeypatch.setattr("app.services.feature_toggles.is_awg2_enabled", lambda db: True)
    monkeypatch.setattr(
        "app.services.awg2_noc.fetch_awg2_peers_for_adapter",
        lambda adapter: [WireGuardPeer(interface="awg0", public_key=n, client_name=n) for n in awg2],
    )


def test_live_probe_splits_names_by_protocol(db, topology, monkeypatch):
    primary, _replica, _ = topology
    _fake_probe(monkeypatch, ovpn=["petr"], wg=["ivan"], awg2=["anna"])

    result = live_active_names_by_protocol_for_node(db, primary, ttl_seconds=None)

    assert result == _by_proto(openvpn={"petr"}, wireguard={"ivan"}, amneziawg2={"anna"})
    assert live_active_names_for_node(db, primary, ttl_seconds=None) == {"petr", "ivan", "anna"}


def test_live_probe_failure_falls_back_to_db_per_protocol(db, topology, monkeypatch):
    primary, _replica, _ = topology
    _fake_probe(monkeypatch, fail=True)
    _session(db, primary.id, "ivan", "antizapret-wg")
    _session(db, primary.id, "petr", "vpn-udp")

    result = live_active_names_by_protocol_for_node(db, primary, ttl_seconds=None)

    assert result == _by_proto(openvpn={"petr"}, wireguard={"ivan"})


def test_active_clients_merges_ha_scope_and_splits_protocols(db, topology, monkeypatch):
    primary, replica, admin = topology
    per_node = {
        primary.id: _by_proto(openvpn={"petr"}, wireguard={"Ivan"}),
        replica.id: _by_proto(wireguard={"ivan"}, amneziawg2={"anna"}),
    }
    monkeypatch.setattr(traffic_router, "get_active_node", lambda db: primary)
    monkeypatch.setattr(
        traffic_router, "live_active_names_by_protocol_for_node", lambda db, node: per_node[node.id]
    )
    monkeypatch.setattr(traffic_router, "accessible_client_names", lambda db, user, node_id: None)

    result = traffic_router.traffic_active_clients(current_user=admin, db=db)

    assert result["node_id"] == primary.id
    assert result["node_name"] == "primary"
    assert "timestamp" in result
    assert result["active_clients"] == sorted({"petr", "Ivan", "ivan", "anna"})
    by_protocol = result["active_clients_by_protocol"]
    assert by_protocol["openvpn"] == ["petr"]
    assert by_protocol["wireguard"] == ["Ivan", "ivan"]
    assert by_protocol["amneziawg2"] == ["anna"]


def test_active_clients_acl_is_case_insensitive(db, topology, monkeypatch):
    primary, _replica, admin = topology
    monkeypatch.setattr(traffic_router, "get_active_node", lambda db: primary)
    monkeypatch.setattr(
        traffic_router,
        "live_active_names_by_protocol_for_node",
        lambda db, node: _by_proto(openvpn={"Ivan", "petr"}),
    )
    monkeypatch.setattr(traffic_router, "accessible_client_names", lambda db, user, node_id: {"ivan"})

    result = traffic_router.traffic_active_clients(current_user=admin, db=db)

    assert result["active_clients"] == ["Ivan"]
    assert result["active_clients_by_protocol"]["openvpn"] == ["Ivan"]


def _overview(db, user, *, live=False):
    return traffic_router.traffic_overview(
        request=None,
        live=live,
        period="30d",
        from_date=None,
        to_date=None,
        current_user=user,
        db=db,
    )


def test_overview_keeps_case_variant_allowed_by_acl_and_marks_protocol(db, topology, monkeypatch):
    primary, _replica, admin = topology
    _stat(db, primary.id, "Ivan", "openvpn", total=500)
    _stat(db, primary.id, "ivan", "openvpn", total=10)
    _stat(db, primary.id, "Ivan", "wireguard", total=50)
    _session(db, primary.id, "Ivan", "antizapret-wg")
    monkeypatch.setattr(traffic_router, "get_active_node", lambda db: primary)
    monkeypatch.setattr(traffic_router, "resolve_chart_timezone", lambda **kwargs: "UTC")
    monkeypatch.setattr(traffic_router, "accessible_client_names", lambda db, user, node_id: {"ivan"})

    result = _overview(db, admin)

    by_protocol = {row.protocol_type: row for row in result.rows}
    assert set(by_protocol) == {"openvpn", "wireguard"}
    assert by_protocol["openvpn"].is_active is False
    assert by_protocol["wireguard"].is_active is True
    assert result.summary.users_count == 2
    assert result.summary.active_users_count == 1


def test_chart_matches_case_variants(db, topology):
    primary, _replica, _ = topology
    _stat(db, primary.id, "Ivan", "openvpn")
    db.add(
        UserTrafficSample(
            node_id=primary.id,
            common_name="Ivan",
            protocol_type="openvpn",
            delta_received=70,
            delta_sent=30,
            created_at=datetime.utcnow(),
        )
    )
    db.commit()

    result = fetch_traffic_chart(db, [primary.id], "ivan", "7d", "all", tz_name="UTC")

    assert result["total"] == 100


def test_chart_and_sessions_acl_ignore_case(db, topology, monkeypatch):
    primary, _replica, admin = topology
    _session(db, primary.id, "Ivan", "vpn-udp")
    monkeypatch.setattr(traffic_router, "get_active_node", lambda db: primary)
    monkeypatch.setattr(traffic_router, "resolve_chart_timezone", lambda **kwargs: "UTC")
    monkeypatch.setattr(traffic_router, "accessible_client_names", lambda db, user, node_id: {"Ivan"})

    chart = traffic_router.traffic_chart(
        request=None,
        client="ivan",
        range="7d",
        protocol="all",
        from_date=None,
        to_date=None,
        current_user=admin,
        db=db,
    )
    sessions = traffic_router.traffic_client_sessions(client="IVAN", current_user=admin, db=db)

    assert chart["client"] == "ivan"
    assert sessions.total_sessions == 1

    with pytest.raises(HTTPException) as exc_info:
        traffic_router.traffic_client_sessions(client="petr", current_user=admin, db=db)
    assert exc_info.value.status_code == 403


def test_fetch_client_sessions_matches_case_variants(db, topology):
    primary, _replica, _ = topology
    _session(db, primary.id, "Ivan", "vpn-udp")

    assert fetch_client_sessions(db, [primary.id], "ivan")["total_sessions"] == 1


def _fake_reset_adapters(monkeypatch):
    monkeypatch.setattr(
        traffic_router,
        "get_adapter_for_node",
        lambda node: SimpleNamespace(
            parse_openvpn_status=lambda: [{"profile": "openvpn-server", "traffic_clients": []}],
            parse_wireguard_status=lambda: [],
        ),
    )


def test_reset_writes_audit_entry(db, topology, monkeypatch):
    primary, _replica, admin = topology
    monkeypatch.setattr(traffic_router, "get_active_node", lambda db: primary)
    _fake_reset_adapters(monkeypatch)

    traffic_router.reset_traffic(TrafficResetRequest(scope="all"), request=REQUEST, current_user=admin, db=db)

    entry = db.query(UserActionLog).filter(UserActionLog.action == "traffic_reset").one()
    assert entry.user_id == admin.id
    assert entry.username == "admin"
    assert entry.remote_addr == "127.0.0.1"
    assert "all" in (entry.details or "")


def test_reset_is_rejected_on_ha_replica(db, topology, monkeypatch):
    primary, replica, admin = topology
    _stat(db, replica.id, "ivan", "openvpn")
    monkeypatch.setattr(traffic_router, "get_active_node", lambda db: replica)
    _fake_reset_adapters(monkeypatch)

    with pytest.raises(HTTPException) as exc_info:
        traffic_router.reset_traffic(
            TrafficResetRequest(scope="all"), request=REQUEST, current_user=admin, db=db
        )

    assert exc_info.value.status_code == 403
    assert db.query(UserTrafficStatProtocol).count() == 1
    assert db.query(UserActionLog).count() == 0


def test_delete_deleted_client_writes_audit_entry(db, topology, monkeypatch):
    primary, _replica, admin = topology
    _stat(db, primary.id, "gone", "openvpn")
    monkeypatch.setattr(traffic_router, "get_active_node", lambda db: primary)

    traffic_router.delete_deleted_client_traffic(
        TrafficDeleteClientRequest(client_name="gone"), request=REQUEST, current_user=admin, db=db
    )

    entry = db.query(UserActionLog).filter(UserActionLog.action == "traffic_delete_client").one()
    assert entry.user_id == admin.id
    assert entry.details == "gone"


def test_delete_deleted_client_is_rejected_on_ha_replica(db, topology, monkeypatch):
    _primary, replica, admin = topology
    _stat(db, replica.id, "gone", "openvpn")
    monkeypatch.setattr(traffic_router, "get_active_node", lambda db: replica)

    with pytest.raises(HTTPException) as exc_info:
        traffic_router.delete_deleted_client_traffic(
            TrafficDeleteClientRequest(client_name="gone"), request=REQUEST, current_user=admin, db=db
        )

    assert exc_info.value.status_code == 403
    assert db.query(UserTrafficStatProtocol).count() == 1
