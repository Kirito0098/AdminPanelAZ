"""Автолечение политик: один пересчёт на реплику, а не вызов на каждого клиента.

`heal_policy_drift` копирует строки политик с primary на реплику и должен применять
runtime только для изменившихся клиентов: один пересчёт `banned_clients`, один
пакетный re-block, точечный `reconcile_*` — только по реально изменившимся строкам.
Раньше каждый разблокированный клиент запускал полный `_reapply_all_blocked_runtime`,
то есть N пересчётов и N пакетных вызовов на N клиентов.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    Node,
    NodeStatus,
    NodeSyncGroup,
    OpenVpnAccessPolicy,
    OpenVpnBufferGuardEvent,
    WgAccessPolicy,
)
from app.services.node_sync import policy_sync, verify, vpn_state_sync


def _naive_utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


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
    return primary, replica, group


def _adapter() -> MagicMock:
    adapter = MagicMock()
    adapter.read_config_file.return_value = ""
    return adapter


def _seed(
    db,
    nodes,
    *,
    plain_openvpn: int = 0,
    expired_temp: int = 0,
    permanent_wg: int = 0,
    permanent_ovpn: int = 0,
) -> None:
    past = _naive_utcnow() - timedelta(hours=1)
    for index in range(plain_openvpn):
        for node in nodes:
            db.add(OpenVpnAccessPolicy(node_id=node.id, client_name=f"plain-{index:02d}"))
    for index in range(expired_temp):
        name = f"expired-{index:02d}"
        for node in nodes:
            db.add(OpenVpnAccessPolicy(node_id=node.id, client_name=name))
            db.add(
                WgAccessPolicy(
                    node_id=node.id,
                    client_name=name,
                    is_temp_blocked=True,
                    block_until=past,
                    block_reason="manual_temp",
                )
            )
    for index in range(permanent_wg):
        for node in nodes:
            db.add(
                WgAccessPolicy(
                    node_id=node.id,
                    client_name=f"banned-{index:02d}",
                    is_permanent_blocked=True,
                    block_reason="manual_permanent",
                )
            )
    for index in range(permanent_ovpn):
        for node in nodes:
            db.add(
                OpenVpnAccessPolicy(
                    node_id=node.id,
                    client_name=f"banned-{index:02d}",
                    is_permanent_blocked=True,
                    block_reason="manual_permanent",
                )
            )
    db.commit()


def _heal(db, group, adapter):
    with (
        patch.object(policy_sync, "get_adapter_for_node", return_value=adapter),
        patch.object(policy_sync, "finalize_replicate_outcome"),
    ):
        return policy_sync.heal_policy_drift(db, group)


def test_unchanged_rows_cost_one_reblock_batch(db, topology):
    primary, replica, group = topology
    _seed(db, (primary, replica), plain_openvpn=50, permanent_wg=50)
    adapter = _adapter()

    result = _heal(db, group, adapter)

    assert result["success"] is True
    assert adapter.read_config_file.call_count == 1
    assert adapter.write_config_file.call_count == 0
    adapter.block_wireguard_client_runtime.assert_not_called()
    adapter.unblock_wireguard_client_runtime.assert_not_called()
    assert adapter.block_wireguard_clients_runtime.call_count == 1


def test_expired_blocks_reapply_runtime_in_one_batch(db, topology):
    primary, replica, group = topology
    _seed(db, (primary, replica), expired_temp=50, permanent_wg=5)
    adapter = _adapter()

    result = _heal(db, group, adapter)

    assert result["success"] is True
    assert adapter.write_config_file.call_count <= 1
    assert adapter.unblock_wireguard_client_runtime.call_count == 50
    assert adapter.block_wireguard_clients_runtime.call_count == 1


def test_heal_reports_replica_error_without_aborting(db, topology):
    primary, replica, group = topology
    _seed(db, (primary, replica), permanent_ovpn=2)
    adapter = _adapter()
    adapter.read_config_file.side_effect = ConnectionError("узел offline")

    result = _heal(db, group, adapter)

    assert result["success"] is False
    assert result["errors"]


def test_push_full_reblock_restores_openvpn_bans(db, topology):
    """client.sh 8 does not archive banned_clients, so the HA restore leaves the replica without bans (#37)."""
    _primary, replica, _group = topology
    _seed(db, [replica], plain_openvpn=1, permanent_ovpn=1)
    db.add(
        OpenVpnBufferGuardEvent(
            node_id=replica.id,
            unit="openvpn",
            mode="kill_restart_temp_ban",
            common_name="guarded",
            ban_expires_at=_naive_utcnow() + timedelta(hours=1),
        )
    )
    db.commit()
    adapter = _adapter()

    vpn_state_sync.reapply_blocked_runtime_policies(db, replica, adapter, awg2=False)

    name, content = adapter.write_config_file.call_args.args
    assert name == "banned_clients"
    assert set(content.split()) == {"banned-00", "guarded"}
    # Зеркало, которое читает OpenVPN, обновляется вместе со списком.
    adapter.ensure_openvpn_ban_check.assert_called()


def test_push_full_reblock_clears_stale_openvpn_mirror(db, topology):
    _primary, replica, _group = topology
    _seed(db, [replica], plain_openvpn=1)
    adapter = _adapter()

    vpn_state_sync.reapply_blocked_runtime_policies(db, replica, adapter, awg2=False)

    adapter.write_config_file.assert_called_once()
    adapter.ensure_openvpn_ban_check.assert_called_once()


@pytest.mark.parametrize(
    ("primary_files", "replica_files", "drift"),
    [
        ({"a.txt": "1", "banned_clients": "x"}, {"a.txt": "1"}, None),
        ({"a.txt": "1"}, {"a.txt": "1", "banned_clients": "x"}, None),
        ({"a.txt": "1", "banned_clients": "x"}, {"a.txt": "1", "banned_clients": "y"}, None),
        ({"a.txt": "1", "banned_clients": "x"}, {"a.txt": "2"}, ["a.txt"]),
    ],
)
def test_verify_ignores_only_the_ban_list(primary_files, replica_files, drift):
    def fingerprints(files, aggregate):
        return {"antizapret/config": aggregate, **{f"antizapret/config/{k}": v for k, v in files.items()}}

    mismatches = verify._fingerprint_mismatches(fingerprints(primary_files, "p"), fingerprints(replica_files, "r"))

    assert [item["changed_files"] for item in mismatches] == ([] if drift is None else [drift])
