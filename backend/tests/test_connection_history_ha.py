from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database
from app.auth import require_admin
from app.database import Base, get_db
from app.models import (
    ConnectionCountSample,
    Node,
    NodeStatus,
    NodeSyncGroup,
    TrafficSessionState,
    User,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.routers import monitoring as monitoring_router
from app.schemas import WireGuardPeer
from app.services import connection_history
from app.services.resource_metrics import history_gaps


@pytest.fixture()
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine)
    try:
        yield make
    finally:
        engine.dispose()


def _handshake() -> str:
    return datetime.utcnow().isoformat()


def _wg_peer(name: str, *, rx: int, tx: int) -> WireGuardPeer:
    return WireGuardPeer(
        interface="antizapret",
        public_key=f"pk-{name}",
        client_name=name,
        latest_handshake=_handshake(),
        transfer_rx=rx,
        transfer_tx=tx,
    )


def _adapter(*, wireguard_peers: list[WireGuardPeer] | None = None):
    return SimpleNamespace(
        get_openvpn_status_snapshot=lambda: ([], "none"),
        parse_wireguard_status=lambda: wireguard_peers or [],
    )


def _nodes_with_ha(db, *, wireguard: bool = True):
    primary = Node(id=1, name="primary", host="h1", is_local=True, status=NodeStatus.online, node_kind="vpn")
    replica = Node(id=2, name="replica", host="h2", is_local=False, status=NodeStatus.online, node_kind="vpn")
    owner = User(id=1, username="owner", password_hash="x", role=UserRole.admin, is_active=True)
    db.add_all([primary, replica, owner])
    db.commit()
    group = NodeSyncGroup(
        name="ha",
        shared_domain="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids="[2]",
        sync_mode="auto",
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    if wireguard:
        for name in ("alice", "bob"):
            primary_config = VpnConfig(
                node_id=primary.id,
                client_name=name,
                vpn_type=VpnType.wireguard,
                owner_id=owner.id,
                sync_group_id=group.id,
            )
            db.add(primary_config)
            db.commit()
            db.refresh(primary_config)
            db.add(
                VpnConfig(
                    node_id=replica.id,
                    client_name=name,
                    vpn_type=VpnType.wireguard,
                    owner_id=owner.id,
                    sync_group_id=group.id,
                    ha_primary_config_id=primary_config.id,
                )
            )
        db.commit()
    return primary, replica


def _session(node_id: int, name: str) -> TrafficSessionState:
    return TrafficSessionState(
        node_id=node_id,
        session_key=f"antizapret-udp:{name}",
        profile="antizapret-udp",
        common_name=name,
        real_address="203.0.113.7:1194",
        virtual_address="10.8.0.5",
        is_active=True,
        last_seen_at=datetime.utcnow(),
    )


def test_collect_connection_samples_merges_db_openvpn_sessions(factory, monkeypatch):
    with factory() as db:
        node = Node(id=1, name="node-a", host="h1", is_local=True, status=NodeStatus.online, node_kind="vpn")
        db.add(node)
        db.commit()
        db.add(_session(node.id, "alice"))
        db.commit()
        monkeypatch.setattr(connection_history, "is_awg2_enabled", lambda _db: False)
        monkeypatch.setattr(connection_history, "is_vpn_node", lambda _node: True)
        monkeypatch.setattr(connection_history, "get_adapter_for_node", lambda _node: _adapter())

        written = connection_history.collect_connection_samples(db)
        sample = db.query(ConnectionCountSample).one()

    assert written == 1
    assert sample.openvpn_count == 1
    assert sample.openvpn_deduped_count == 1


def test_collect_connection_samples_stores_ha_deduped_wireguard_counts(factory, monkeypatch):
    with factory() as db:
        _nodes_with_ha(db)
        adapters = {
            1: _adapter(wireguard_peers=[_wg_peer("alice", rx=300, tx=200)]),
            2: _adapter(
                wireguard_peers=[
                    _wg_peer("alice", rx=50, tx=50),
                    _wg_peer("bob", rx=10, tx=10),
                ]
            ),
        }
        monkeypatch.setattr(connection_history, "is_awg2_enabled", lambda _db: False)
        monkeypatch.setattr(connection_history, "is_vpn_node", lambda _node: True)
        monkeypatch.setattr(connection_history, "get_adapter_for_node", lambda node: adapters[node.id])

        connection_history.collect_connection_samples(db)
        samples = {
            sample.node_id: sample
            for sample in db.query(ConnectionCountSample).order_by(ConnectionCountSample.node_id).all()
        }

    assert samples[1].wireguard_count == 1
    assert samples[1].wireguard_deduped_count == 1
    assert samples[2].wireguard_count == 2
    assert samples[2].wireguard_deduped_count == 1


def test_connection_history_respects_ha_mode(factory):
    with factory() as db:
        db.add_all(
            [
                Node(id=1, name="primary", host="h1", is_local=True, status=NodeStatus.online),
                Node(id=2, name="replica", host="h2", is_local=False, status=NodeStatus.online),
            ]
        )
        db.commit()
        created = datetime.utcnow() - timedelta(minutes=5)
        db.add_all(
            [
                ConnectionCountSample(
                    node_id=1,
                    openvpn_count=1,
                    wireguard_count=2,
                    amneziawg2_count=0,
                    openvpn_deduped_count=1,
                    wireguard_deduped_count=2,
                    amneziawg2_deduped_count=0,
                    created_at=created,
                ),
                ConnectionCountSample(
                    node_id=2,
                    openvpn_count=1,
                    wireguard_count=1,
                    amneziawg2_count=0,
                    openvpn_deduped_count=1,
                    wireguard_deduped_count=0,
                    amneziawg2_deduped_count=0,
                    created_at=created,
                ),
                ConnectionCountSample(
                    node_id=1,
                    openvpn_count=4,
                    wireguard_count=6,
                    amneziawg2_count=0,
                    openvpn_deduped_count=None,
                    wireguard_deduped_count=None,
                    amneziawg2_deduped_count=None,
                    created_at=created - timedelta(hours=2),
                ),
            ]
        )
        db.commit()

        raw_points, _ = connection_history.query_connection_history(
            db, period="24h", scope="all", ha_mode="raw"
        )
        dedupe_points, _ = connection_history.query_connection_history(
            db, period="24h", scope="all", ha_mode="dedupe"
        )

    assert len(raw_points) == 2
    assert raw_points[-1]["wireguard"] == 3
    assert raw_points[-1]["total"] == 5
    assert dedupe_points[-1]["wireguard"] == 2
    assert dedupe_points[-1]["total"] == 4
    assert raw_points[0]["wireguard"] == 6


def test_connection_history_route_passes_ha_mode(monkeypatch):
    seen: list[dict] = []

    def fake_query(_db, **kwargs):
        seen.append(kwargs)
        return ([], 0)

    monkeypatch.setattr(monitoring_router, "query_connection_history", fake_query)
    app = FastAPI()
    app.include_router(monitoring_router.router, prefix="/api")
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")
    app.dependency_overrides[get_db] = lambda: SimpleNamespace()
    client = TestClient(app)

    response = client.get("/api/monitoring/connection-history?period=1h&scope=all&ha_mode=raw")

    assert response.status_code == 200, response.text
    assert response.json()["ha_mode"] == "raw"
    assert seen == [{"period": "1h", "scope": "all", "ha_mode": "raw"}]


def test_connection_count_deduped_columns_migration_is_idempotent(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}", connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE connection_count_samples ("
                "id INTEGER PRIMARY KEY, node_id INTEGER NOT NULL, "
                "openvpn_count INTEGER DEFAULT 0, wireguard_count INTEGER DEFAULT 0, "
                "amneziawg2_count INTEGER DEFAULT 0, created_at DATETIME)"
            )
        )
    monkeypatch.setattr(database, "engine", engine)
    try:
        database._migrate_connection_count_samples_deduped_columns()
        database._migrate_connection_count_samples_deduped_columns()
        columns = {col["name"] for col in inspect(engine).get_columns("connection_count_samples")}
    finally:
        engine.dispose()

    assert {
        "openvpn_deduped_count",
        "wireguard_deduped_count",
        "amneziawg2_deduped_count",
    } <= columns


def _raising(exc):
    def call(*_args):
        raise exc

    return call


@pytest.mark.parametrize(
    ("status", "awg2_error", "written"),
    [
        (NodeStatus.offline, None, 0),
        (NodeStatus.online, HTTPException(status_code=504, detail="timeout"), 0),
        (NodeStatus.online, HTTPException(status_code=409, detail="not installed"), 1),
        (NodeStatus.online, HTTPException(status_code=404, detail="old agent"), 1),
    ],
)
def test_unanswered_poll_is_a_gap_not_zero_clients(factory, monkeypatch, status, awg2_error, written):
    with factory() as db:
        db.add(Node(id=1, name="node-a", host="h1", is_local=False, status=status, node_kind="vpn"))
        db.commit()
        adapter = _adapter()
        adapter.get_awg2_monitoring = _raising(awg2_error)
        monkeypatch.setattr(connection_history, "is_awg2_enabled", lambda _db: True)
        monkeypatch.setattr(connection_history, "is_vpn_node", lambda _node: True)
        monkeypatch.setattr(connection_history, "get_adapter_for_node", lambda _node: adapter)

        assert connection_history.collect_connection_samples(db) == written
        assert db.query(ConnectionCountSample).count() == written


def test_node_that_stopped_answering_is_marked_not_counted_as_zero(factory):
    now = datetime.utcnow().replace(minute=0, second=0, microsecond=0)
    with factory() as db:
        db.add_all([Node(id=1, name="a", host="h1"), Node(id=2, name="b", host="h2")])
        db.commit()
        for minutes, counts in ((60, {1: 1, 2: 5}), (59, {1: 1}), (58, {1: 1}), (57, {1: 0}), (45, {1: 1})):
            for node_id, count in counts.items():
                db.add(
                    ConnectionCountSample(
                        node_id=node_id, openvpn_count=count, created_at=now - timedelta(minutes=minutes)
                    )
                )
        db.commit()

        points, _ = connection_history.query_connection_history(db, period="24h", scope="all")

    # Three polls of four saw the client of node 1: the average is rounded, not cut to zero.
    assert [(point["openvpn"], point["nodes_silent"]) for point in points] == [(6, 0), (1, 1)]


def test_history_gaps_mark_silence_but_not_one_late_poll():
    now = datetime.now(timezone.utc).replace(tzinfo=None, second=0, microsecond=0)
    start = now - timedelta(minutes=60)
    minutes = [0, 1, 3, 4, 30, *range(31, 61)]

    gaps = history_gaps([start + timedelta(minutes=m) for m in minutes], 60)

    assert gaps == [start + timedelta(minutes=m) for m in range(5, 30)]
