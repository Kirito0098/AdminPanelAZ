"""Traffic-limit notifications: transitions, query volume and per-node contract."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    Node,
    NodeSyncGroup,
    TrafficLimitNotifyState,
    UserTrafficSample,
    UserTrafficStatProtocol,
    WgAccessPolicy,
)
from app.services.access_policy import AccessPolicyService
from app.services.shared_helpers import utcnow_naive
from app.services.traffic_limit_notify import TrafficLimitNotifyService


class _AdminNotifyStub:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def send_traffic_limit_block(self, _db, **kwargs):
        self.calls.append(("block", kwargs))

    def send_traffic_limit_unblock(self, _db, **kwargs):
        self.calls.append(("unblock", kwargs))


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


def _node(db, name: str = "node-1") -> Node:
    node = Node(name=name, host="10.0.0.1", port=9100, node_kind="vpn")
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _wg_policy(db, node_id: int, name: str, *, limit: int, period: int | None = None) -> WgAccessPolicy:
    row = WgAccessPolicy(
        node_id=node_id,
        client_name=name,
        traffic_limit_bytes=limit,
        traffic_limit_period_days=period,
        is_temp_blocked=False,
        is_permanent_blocked=False,
    )
    db.add(row)
    db.commit()
    return row


def _totals(db, node_id: int, name: str, received: int, protocol: str = "wireguard") -> None:
    db.add(
        UserTrafficStatProtocol(
            node_id=node_id,
            common_name=name,
            protocol_type=protocol,
            total_received=received,
            total_sent=0,
        )
    )
    db.commit()


def _service(db, node: Node) -> tuple[TrafficLimitNotifyService, AccessPolicyService, _AdminNotifyStub]:
    notify = _AdminNotifyStub()
    service = TrafficLimitNotifyService(admin_notify=notify)
    access = AccessPolicyService(db, antizapret_path=Path("/tmp"), node_id=node.id, node_name=node.name)
    return service, access, notify


def test_all_time_block_unblock_reblock_notifies_each_transition(db):
    node = _node(db)
    policy = _wg_policy(db, node.id, "alice", limit=100, period=None)
    _totals(db, node.id, "alice", 150)
    service, access, notify = _service(db, node)

    service.process_node(db, node, access)
    assert [kind for kind, _ in notify.calls] == ["block"]

    policy.traffic_limit_bytes = 200
    db.commit()
    service.process_node(db, node, access)
    assert [kind for kind, _ in notify.calls] == ["block", "unblock"]

    policy.traffic_limit_bytes = 100
    db.commit()
    service.process_node(db, node, access)
    assert [kind for kind, _ in notify.calls] == ["block", "unblock", "block"]

    state = db.query(TrafficLimitNotifyState).filter_by(node_id=node.id).one()
    assert state.traffic_blocked is True
    assert state.notified_block_period == "all-time"


def test_period_limit_reblocks_in_same_period_after_manual_unblock(db):
    node = _node(db)
    policy = _wg_policy(db, node.id, "bob", limit=100, period=30)
    db.add(
        UserTrafficSample(
            node_id=node.id,
            common_name="bob",
            protocol_type="wireguard",
            delta_received=150,
            delta_sent=0,
            created_at=utcnow_naive(),
        )
    )
    _totals(db, node.id, "bob", 150)
    service, access, notify = _service(db, node)

    service.process_node(db, node, access)
    policy.traffic_limit_bytes = 200
    db.commit()
    service.process_node(db, node, access)
    policy.traffic_limit_bytes = 100
    db.commit()
    service.process_node(db, node, access)

    assert [kind for kind, _ in notify.calls] == ["block", "unblock", "block"]


def test_process_node_query_count_does_not_grow_with_clients(db):
    node = _node(db)
    for index in range(30):
        name = f"client-{index:02d}"
        _wg_policy(db, node.id, name, limit=100)
        _totals(db, node.id, name, 150)
    service, access, notify = _service(db, node)
    selects: list[str] = []

    @event.listens_for(db.get_bind(), "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    service.process_node(db, node, access)

    assert len(notify.calls) == 30
    assert len(selects) < 20


def test_alerts_stay_per_node_for_ha_group_members(db):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    db.add(
        NodeSyncGroup(
            name="group-1",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=f"[{replica.id}]",
        )
    )
    _wg_policy(db, primary.id, "carol", limit=100)
    _wg_policy(db, replica.id, "carol", limit=100)
    _totals(db, primary.id, "carol", 150)
    _totals(db, replica.id, "carol", 150)
    db.commit()
    notify = _AdminNotifyStub()
    service = TrafficLimitNotifyService(admin_notify=notify)

    for node in (primary, replica):
        access = AccessPolicyService(
            db, antizapret_path=Path("/tmp"), node_id=node.id, node_name=node.name
        )
        service.process_node(db, node, access)

    assert [(kind, call["node_id"]) for kind, call in notify.calls] == [
        ("block", primary.id),
        ("block", replica.id),
    ]
