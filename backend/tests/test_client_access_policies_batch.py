"""GET /client-access/policies: policies are read in bulk, not per client.

Dashboard calls this endpoint with every config name of the active node, so the
cost must not grow with the client count: three ``IN`` queries over the policy
tables, one traffic aggregate per distinct limit window and a single
``banned_clients`` read per node.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    Node,
    NodeStatus,
    OpenVpnAccessPolicy,
    UserTrafficSample,
    UserTrafficStatProtocol,
    WgAccessPolicy,
)
from app.services.access_policy import AccessPolicyService


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    node = Node(
        name="node-1",
        host="127.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        status=NodeStatus.online,
        is_local=True,
        node_metadata="{}",
    )
    session.add(node)
    session.commit()
    session.refresh(node)
    try:
        yield session, node
    finally:
        session.close()
        engine.dispose()


def _svc(db, node, adapter, tmp_path) -> AccessPolicyService:
    return AccessPolicyService(
        db,
        antizapret_path=tmp_path / "antizapret",
        node_id=node.id,
        node_name=node.name,
        adapter=adapter,
    )


def _adapter(banned: str = "") -> MagicMock:
    adapter = MagicMock()
    adapter.read_config_file.return_value = banned
    adapter.write_config_file.return_value = None
    adapter.ensure_openvpn_ban_check.return_value = None
    return adapter


@contextlib.contextmanager
def _select_counter(session):
    captured: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            captured.append(statement)

    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", _capture)
    try:
        yield captured
    finally:
        event.remove(engine, "before_cursor_execute", _capture)


def test_all_policies_reads_banned_clients_once_per_node(db, tmp_path):
    session, node = db
    adapter = _adapter(banned="ghost\n")
    svc = _svc(session, node, adapter, tmp_path)

    result = svc.get_all_policies(["alice", "bob", "carol"])

    assert adapter.read_config_file.call_count == 1
    assert result["alice"]["openvpn"]["is_blocked"] is False
    assert result["bob"]["openvpn"]["is_blocked"] is False


def test_all_policies_marks_banned_client_without_policy_row(db, tmp_path):
    session, node = db
    adapter = _adapter(banned="ghost\n")
    svc = _svc(session, node, adapter, tmp_path)

    result = svc.get_all_policies(["ghost"])

    assert result["ghost"]["openvpn"]["is_blocked"] is True
    assert result["ghost"]["openvpn"]["block_mode"] == "none"


def test_all_policies_query_count_does_not_grow_with_clients(db, tmp_path):
    session, node = db
    names = [f"client-{idx:02d}" for idx in range(20)]
    adapter = _adapter()
    svc = _svc(session, node, adapter, tmp_path)
    consumed_calls: list[tuple] = []
    original = svc._consumed_bytes

    def _spy(*args, **kwargs):
        consumed_calls.append(args)
        return original(*args, **kwargs)

    svc._consumed_bytes = _spy
    with _select_counter(session) as selects:
        result = svc.get_all_policies(names)

    assert len(result) == 20
    assert len(selects) <= 8, selects
    assert len(consumed_calls) <= 3, consumed_calls


def test_all_policies_survives_offline_node(db, tmp_path):
    session, node = db
    adapter = _adapter()
    adapter.read_config_file.side_effect = HTTPException(status_code=502, detail="node offline")
    svc = _svc(session, node, adapter, tmp_path)

    result = svc.get_all_policies(["alice", "bob"])

    assert result["alice"]["openvpn"]["is_blocked"] is False
    assert result["bob"]["openvpn"]["is_blocked"] is False


def _stat(node_id: int, name: str, protocol: str, total: int) -> UserTrafficStatProtocol:
    return UserTrafficStatProtocol(
        node_id=node_id,
        common_name=name,
        protocol_type=protocol,
        total_received=total,
        total_sent=0,
        total_received_vpn=0,
        total_sent_vpn=0,
        total_received_antizapret=0,
        total_sent_antizapret=0,
        total_sessions=0,
        updated_at=datetime.utcnow(),
    )


DISPLAY_FIELDS = {
    "traffic_display_period_days",
    "traffic_display_bytes",
    "traffic_display_human",
    "traffic_display_udp_bytes",
    "traffic_display_udp_human",
    "traffic_display_tcp_bytes",
    "traffic_display_tcp_human",
}


def test_all_policies_matches_single_client_getters(db, tmp_path):
    session, node = db
    now = datetime.now(timezone.utc)
    session.add_all(
        [
            OpenVpnAccessPolicy(
                node_id=node.id,
                client_name="Alice",
                traffic_limit_bytes=1000,
                traffic_limit_period_days=30,
            ),
            WgAccessPolicy(
                node_id=node.id,
                client_name="alice",
                traffic_limit_bytes=500,
                traffic_limit_period_days=7,
            ),
            _stat(node.id, "Alice", "openvpn-udp", 120),
            _stat(node.id, "Alice", "openvpn-tcp", 30),
            _stat(node.id, "alice", "wireguard", 500),
            UserTrafficSample(
                node_id=node.id,
                common_name="Alice",
                protocol_type="openvpn-udp",
                delta_received=100,
                delta_sent=10,
                created_at=now.replace(tzinfo=None) - timedelta(minutes=5),
            ),
            UserTrafficSample(
                node_id=node.id,
                common_name="alice",
                protocol_type="wireguard",
                delta_received=40,
                delta_sent=2,
                created_at=now.replace(tzinfo=None) - timedelta(minutes=5),
            ),
        ]
    )
    session.commit()
    adapter = _adapter(banned="ghost\n")
    svc = _svc(session, node, adapter, tmp_path)
    names = ["Alice", "bob", "ghost"]

    batched = svc.get_all_policies(names)

    for name in names:
        expected = {
            "openvpn": svc.get_openvpn_policy(name),
            "wireguard": svc.get_wg_policy(name),
            "amneziawg2": svc.get_awg2_policy(name),
        }
        for protocol in ("openvpn", "wireguard", "amneziawg2"):
            for field, value in expected[protocol].items():
                assert batched[name][protocol][field] == value, (name, protocol, field)
            assert {k for k in batched[name][protocol] if k.startswith("traffic_display_")} == DISPLAY_FIELDS
