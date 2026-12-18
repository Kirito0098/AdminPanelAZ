"""Traffic-limit reconcile: banned_clients is read and written once per node, only on change."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, OpenVpnAccessPolicy
from app.services.access_policy import AccessPolicyService

CLIENTS = [f"client-{idx:02d}" for idx in range(20)]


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


def _adapter(banned: str = "") -> MagicMock:
    adapter = MagicMock()
    adapter.read_config_file.return_value = banned
    adapter.write_config_file.return_value = None
    adapter.ensure_openvpn_ban_check.return_value = None
    return adapter


def _svc(db, node, adapter, tmp_path) -> AccessPolicyService:
    return AccessPolicyService(
        db,
        antizapret_path=tmp_path / "antizapret",
        node_id=node.id,
        node_name=node.name,
        adapter=adapter,
    )


def _seed_rows(db, node, count: int = len(CLIENTS)) -> None:
    for name in CLIENTS[:count]:
        db.add(OpenVpnAccessPolicy(node_id=node.id, client_name=name))
    db.commit()


def test_reconcile_all_traffic_limits_does_not_write_when_nothing_changed(db, tmp_path):
    session, node = db
    _seed_rows(session, node)
    adapter = _adapter()
    svc = _svc(session, node, adapter, tmp_path)

    result = svc.reconcile_all_traffic_limits(node_id=node.id)

    assert result["traffic_limit_reconcile"] == "ok"
    assert result["clients_total"] == len(CLIENTS)
    assert adapter.read_config_file.call_count == 1
    assert adapter.write_config_file.call_count == 0


def test_reconcile_all_traffic_limits_writes_once_when_one_client_changes(db, tmp_path):
    session, node = db
    _seed_rows(session, node)
    session.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="blocked-one",
            is_permanent_blocked=True,
            block_reason="manual_permanent",
            block_started_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
    )
    session.commit()
    adapter = _adapter()
    svc = _svc(session, node, adapter, tmp_path)

    result = svc.reconcile_all_traffic_limits(node_id=node.id)

    assert result["changed"] == 0
    assert adapter.write_config_file.call_count == 1
    assert "blocked-one" in adapter.write_config_file.call_args.args[1]


def test_reconcile_openvpn_skips_write_when_ban_state_is_unchanged(db, tmp_path):
    session, node = db
    _seed_rows(session, node, count=1)
    adapter = _adapter()
    svc = _svc(session, node, adapter, tmp_path)

    svc.reconcile_openvpn(CLIENTS[0])
    svc.reconcile_openvpn(CLIENTS[0])

    assert adapter.read_config_file.call_count == 2
    assert adapter.write_config_file.call_count == 0


def test_reconcile_openvpn_writes_when_ban_state_changes(db, tmp_path):
    session, node = db
    _seed_rows(session, node, count=1)
    adapter = _adapter()
    svc = _svc(session, node, adapter, tmp_path)
    row = session.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name=CLIENTS[0]).one()
    row.is_permanent_blocked = True
    row.block_reason = "manual_permanent"
    session.commit()

    svc.reconcile_openvpn(CLIENTS[0])

    assert adapter.write_config_file.call_count == 1
    assert CLIENTS[0] in adapter.write_config_file.call_args.args[1]
