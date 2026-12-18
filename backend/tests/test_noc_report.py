"""AWG 2.0 sessions must not be counted as OpenVPN/WireGuard in alert rules and the NOC report."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, TrafficSessionState
from app.services import alert_rules as alert_rules_service
from app.services import noc_report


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


def _node(db, name: str = "node-a") -> Node:
    node = Node(
        name=name,
        host="10.0.0.1",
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


def _session(
    db,
    node_id: int,
    name: str,
    profile: str,
    *,
    connected_since_ts: int = 0,
    last_seen_at: datetime | None = None,
) -> None:
    db.add(
        TrafficSessionState(
            node_id=node_id,
            session_key=f"{profile}|{name}",
            profile=profile,
            common_name=name,
            connected_since_ts=connected_since_ts,
            is_active=True,
            last_seen_at=last_seen_at,
        )
    )
    db.commit()


def test_alert_rule_session_counts_exclude_awg2_from_openvpn(db):
    node = _node(db)
    _session(db, node.id, "ovpn-1", "antizapret-udp")
    _session(db, node.id, "wg-1", "antizapret-wg")
    _session(db, node.id, "wg-2", "vpn-wg")
    _session(db, node.id, "awg2-1", "antizapret-awg2")
    _session(db, node.id, "awg2-2", "vpn-awg2")

    assert alert_rules_service._session_counts(db) == (1, 2)


def test_noc_summary_excludes_awg2_from_openvpn_and_wireguard(db, monkeypatch):
    monkeypatch.setattr(noc_report, "is_awg2_enabled", lambda _db: False)
    node = _node(db)
    _session(db, node.id, "ovpn-1", "antizapret-udp")
    _session(db, node.id, "wg-1", "antizapret-wg")
    _session(db, node.id, "awg2-1", "antizapret-awg2")

    summary = noc_report.build_noc_summary(db)

    assert summary["total_openvpn"] == 1
    assert summary["total_wireguard"] == 1
    node_line = next(item for item in summary["nodes"] if item["node_id"] == node.id)
    assert node_line["openvpn"] == 1
    assert node_line["wireguard"] == 1


def test_noc_period_session_stats_exclude_awg2(db):
    node = _node(db)
    until = datetime(2026, 1, 1, 12, 0, 0)
    since = until - timedelta(minutes=1)
    connected_ts = int((since - timedelta(minutes=5)).replace(tzinfo=timezone.utc).timestamp())
    _session(db, node.id, "ovpn-1", "antizapret-udp", connected_since_ts=connected_ts)
    _session(
        db,
        node.id,
        "wg-1",
        "antizapret-wg",
        last_seen_at=until - timedelta(seconds=10),
    )
    _session(
        db,
        node.id,
        "awg2-1",
        "antizapret-awg2",
        last_seen_at=until - timedelta(seconds=30),
    )

    stats_by_node, fleet_peaks = noc_report._session_stats_by_node(
        db, since=since, until=until
    )

    assert stats_by_node[node.id]["openvpn"] == 1.0
    assert stats_by_node[node.id]["wireguard"] == 1.0
    assert fleet_peaks["openvpn_peak"] == 1
