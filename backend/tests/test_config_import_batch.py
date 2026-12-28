"""``import_clients_from_disk`` batches node and DB access (services-04-F4).

Per OpenVPN client the import ran a ``SELECT`` for the row and two agent calls
(``get_profile_files`` + ``read_profile_file``) just to learn the certificate expiry — also for rows
that already had it. ``POST /api/configs/sync`` (and Push full per replica) therefore made ~2 node
requests per client. The import now loads rows in one query, reads the node's expiry map once and
touches a profile file only for a client the map does not know.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, VpnConfig, VpnType
from app.services import config_import

CLIENT_COUNT = 50
MAX_SELECTS = 6


@pytest.fixture()
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def db(engine):
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _node(db) -> Node:
    node = Node(
        name="Германия",
        host="127.0.0.1",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _expires_in_days(days: int) -> datetime:
    return (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0)


def _expiry_map(count: int) -> dict[str, datetime]:
    expires_at = _expires_in_days(19)
    return {f"client{index}": expires_at for index in range(count)}


def _adapter(count: int) -> MagicMock:
    adapter = MagicMock()
    adapter.list_openvpn_clients.return_value = [f"client{index}" for index in range(count)]
    adapter.list_wireguard_clients.return_value = []
    adapter.list_amneziawg2_clients.return_value = []
    adapter.get_openvpn_cert_expiry_map.return_value = _expiry_map(count)
    adapter.get_profile_files.return_value = []
    return adapter


def _select_count(engine, callback) -> tuple[int, list[str]]:
    statements: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        callback()
    finally:
        event.remove(engine, "before_cursor_execute", _capture)
    return len(statements), statements


def test_existing_clients_cost_one_query_and_one_node_round_trip(db, engine, monkeypatch):
    expires_at = _expires_in_days(19)
    node = _node(db)
    for index in range(CLIENT_COUNT - 1):
        db.add(
            VpnConfig(
                node_id=node.id,
                client_name=f"client{index}",
                vpn_type=VpnType.openvpn,
                owner_id=1,
                cert_expire_days=100,
                cert_expires_at=expires_at.replace(tzinfo=None),
            )
        )
    db.commit()
    adapter = _adapter(CLIENT_COUNT)
    adapter.get_openvpn_cert_expiry_map.return_value = {
        f"client{index}": expires_at for index in range(CLIENT_COUNT)
    }
    monkeypatch.setattr(config_import, "get_adapter_for_node", lambda _node: adapter)

    result: dict = {}

    def _run():
        result["sync"] = config_import.import_clients_from_disk(db, node, owner_id=1)

    select_count, statements = _select_count(engine, _run)

    sync = result["sync"]
    assert sync.imported == 1
    assert sync.removed == 0
    assert adapter.get_openvpn_cert_expiry_map.call_count == 1
    assert adapter.get_profile_files.call_count == 0
    assert adapter.read_profile_file.call_count == 0
    assert select_count <= MAX_SELECTS, [s for s in statements]

    imported = (
        db.query(VpnConfig)
        .filter(VpnConfig.client_name == f"client{CLIENT_COUNT - 1}")
        .one()
    )
    assert imported.cert_expires_at == expires_at.replace(tzinfo=None)
    assert imported.cert_expire_days == pytest.approx(19, abs=2)


def test_expiry_falls_back_to_profile_when_map_lacks_client(db, monkeypatch):
    node = _node(db)
    adapter = _adapter(2)
    adapter.get_openvpn_cert_expiry_map.return_value = {}
    monkeypatch.setattr(config_import, "get_adapter_for_node", lambda _node: adapter)

    config_import.import_clients_from_disk(db, node, owner_id=1)

    assert adapter.get_profile_files.call_count == 2
    assert adapter.read_profile_file.call_count == 0


def test_expiry_map_failure_keeps_import_working(db, monkeypatch):
    node = _node(db)
    adapter = _adapter(2)
    adapter.get_openvpn_cert_expiry_map.side_effect = RuntimeError("agent is too old")
    monkeypatch.setattr(config_import, "get_adapter_for_node", lambda _node: adapter)

    result = config_import.import_clients_from_disk(db, node, owner_id=1)

    assert result.imported == 2
    assert db.query(VpnConfig).filter(VpnConfig.cert_expires_at.is_(None)).count() == 2


def test_sync_removes_panel_rows_only_after_confirmation(db, monkeypatch):
    node = _node(db)
    for name in ("ivan", "petr"):
        db.add(VpnConfig(node_id=node.id, client_name=name, vpn_type=VpnType.wireguard, owner_id=1))
    db.commit()
    monkeypatch.setattr(config_import, "get_adapter_for_node", lambda _node: _adapter(1))

    with pytest.raises(config_import.ConfigSyncRemovalNotConfirmed) as exc:
        config_import.import_clients_from_disk(db, node, owner_id=1, max_removals=1)
    assert exc.value.count == 2
    assert db.query(VpnConfig).count() == 2

    result = config_import.import_clients_from_disk(db, node, owner_id=1, max_removals=2)
    assert (result.imported, result.removed) == (1, 2)


def test_node_error_text_is_not_taken_for_clients(db, monkeypatch):
    node = _node(db)
    db.add(VpnConfig(node_id=node.id, client_name="ivan", vpn_type=VpnType.openvpn, owner_id=1))
    db.commit()
    adapter = _adapter(0)
    adapter.list_openvpn_clients.return_value = ["ls: cannot access '/etc/openvpn/x': No such file or directory"]
    monkeypatch.setattr(config_import, "get_adapter_for_node", lambda _node: adapter)

    with pytest.raises(HTTPException):
        config_import.import_clients_from_disk(db, node, owner_id=1)
    assert [row.client_name for row in db.query(VpnConfig)] == ["ivan"]


def test_unmanaged_clients_are_those_without_a_panel_row(db, monkeypatch):
    node = _node(db)
    db.add(VpnConfig(node_id=node.id, client_name="Ivan", vpn_type=VpnType.openvpn, owner_id=1))
    db.commit()
    adapter = MagicMock()
    adapter.list_openvpn_clients.return_value = ["ivan", "ghost"]
    adapter.list_wireguard_clients.return_value = ["ivan"]
    adapter.list_amneziawg2_clients.side_effect = HTTPException(404, "нет AWG2")
    monkeypatch.setattr(config_import, "get_adapter_for_node", lambda _node: adapter)

    assert config_import.list_unmanaged_clients(db, node) == [
        {"client_name": "ghost", "vpn_type": "openvpn"},
        {"client_name": "ivan", "vpn_type": "wireguard"},
    ]
