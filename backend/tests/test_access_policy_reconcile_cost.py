"""Traffic-limit reconcile: banned_clients is read and written once per node, only on change."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    Node,
    NodeStatus,
    OpenVpnAccessPolicy,
    User,
    UserRole,
    VpnType,
    WgAccessPolicy,
)
from app.services import config_provisioning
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


class _RuntimeNode:
    """Node whose blocks live only in the running interface, like ``wg set … peer remove``."""

    def __init__(self, *clients: str) -> None:
        self.config = set(clients)
        self.live = set(clients)
        self.down = False

    def _call(self) -> None:
        if self.down:
            raise HTTPException(status_code=503, detail="узел недоступен")

    def _block_many(self, names: list[str]) -> dict[str, dict]:
        self._call()
        self.live -= set(names)
        return {name: {"success": True} for name in names}

    def _block(self, name: str) -> dict:
        return self._block_many([name])[name]

    def _unblock(self, name: str) -> dict:
        self._call()
        self.live.add(name)
        return {"success": True}

    block_wireguard_clients_runtime = block_awg2_clients_runtime = _block_many
    block_wireguard_client_runtime = block_awg2_client_runtime = _block
    unblock_wireguard_client_runtime = unblock_awg2_client_runtime = _unblock

    def list_wireguard_clients(self):
        return []

    def add_wireguard_client(self, name: str) -> str:
        self.config.add(name)
        self.live = set(self.config)  # client.sh ends with wg syncconf
        return "ok"

    def delete_wireguard_client(self, name: str) -> str:
        self.config.discard(name)
        self.live = set(self.config)
        return "ok"


@pytest.fixture(params=["wg", "awg2"])
def runtime_case(request, db, tmp_path):
    session, node = db
    runtime_node = _RuntimeNode("alive", "target")
    svc = _svc(session, node, runtime_node, tmp_path)
    is_wg = request.param == "wg"
    yield SimpleNamespace(
        node=runtime_node,
        block=svc.wg_permanent_block if is_wg else svc.awg2_permanent_block,
        unblock=svc.wg_unblock if is_wg else svc.awg2_unblock,
        reconcile_all=svc.reconcile_all_wg_policies if is_wg else svc.reconcile_all_awg2_policies,
        reconcile_limits=svc.reconcile_all_traffic_limits,
    )


@pytest.mark.parametrize("retry", ["reconcile_all", "reconcile_limits"])
def test_block_and_unblock_lost_on_a_down_node_are_repeated(runtime_case, retry):
    node = runtime_case.node
    for change, expected in ((runtime_case.block, {"alive"}), (runtime_case.unblock, {"alive", "target"})):
        node.down = True
        with pytest.raises(HTTPException):
            change("target")
        node.down = False
        getattr(runtime_case, retry)()
        assert node.live == expected


def test_reconcile_restores_blocks_after_the_node_reloaded_its_config(runtime_case):
    runtime_case.block("target")
    runtime_case.node.live = set(runtime_case.node.config)

    runtime_case.reconcile_all()

    assert runtime_case.node.live == {"alive"}


@pytest.mark.parametrize("failure", [None, "exception", "result"])
def test_client_unblocked_during_the_reblock_batch_stays_online(db, tmp_path, failure):
    session, node = db
    runtime_node = _RuntimeNode("target")
    svc = _svc(session, node, runtime_node, tmp_path)
    svc.wg_permanent_block("target")

    def _batch(names):
        result = runtime_node._block_many(names)
        session.query(WgAccessPolicy).update({"is_permanent_blocked": False, "block_reason": None})
        session.commit()
        return result

    def _failing_unblock(name):
        if failure == "exception":
            raise RuntimeError("узел не ответил")
        return {"success": False, "errors": ["wg set failed"]}

    runtime_node.block_wireguard_clients_runtime = _batch
    if failure:
        runtime_node.unblock_wireguard_client_runtime = _failing_unblock
    svc.reconcile_all_wg_policies()
    if failure:
        assert runtime_node.live == set()
        del runtime_node.unblock_wireguard_client_runtime
        # The retry must not depend on the memory of the process that failed.
        _svc(session, node, runtime_node, tmp_path).reconcile_all_wg_policies()

    assert runtime_node.live == {"target"}
    assert not session.query(WgAccessPolicy).filter_by(runtime_pending=True).count()


def test_creating_and_deleting_a_wireguard_client_keeps_other_blocks(db, tmp_path, monkeypatch):
    session, node = db
    runtime_node = _RuntimeNode("alive", "target")
    _svc(session, node, runtime_node, tmp_path).wg_permanent_block("target")
    admin = User(username="admin", password_hash="x", role=UserRole.admin)
    session.add(admin)
    session.commit()
    monkeypatch.setattr(config_provisioning, "get_adapter_for_node", lambda _node: runtime_node)
    monkeypatch.setattr(config_provisioning, "require_vpn_type", lambda *_a, **_k: None)

    config, _warning, _task = config_provisioning.provision_config(
        session, node=node, client_name="fresh", vpn_type=VpnType.wireguard, owner=admin, actor=admin, notify=False
    )
    assert runtime_node.live == {"alive", "fresh"}

    config_provisioning.deprovision_config(session, config=config, actor_username=admin.username, notify=False)
    assert runtime_node.live == {"alive"}


def _row(db, node, **fields) -> OpenVpnAccessPolicy:
    row = OpenVpnAccessPolicy(node_id=node.id, client_name="ivan", **fields)
    db.add(row)
    db.commit()
    return row


def test_blocking_a_connected_openvpn_client_closes_its_session(db, tmp_path):
    session, node = db
    adapter = _adapter("")
    adapter.parse_openvpn_status.return_value = [SimpleNamespace(common_name=name) for name in ("ivan", "petr")]
    adapter.kill_openvpn_client.return_value = {"success": True}
    svc = _svc(session, node, adapter, tmp_path)

    svc.openvpn_permanent_block("ivan")

    assert {call.args[1] for call in adapter.kill_openvpn_client.call_args_list} == {"ivan"}


@pytest.mark.parametrize(
    ("fields", "banned", "written"),
    [
        ({"access_until": datetime(2020, 1, 1), "block_reason": "access_expired"}, "", "ivan\n"),
        ({"is_temp_blocked": True, "block_reason": "manual_temp", "block_until": datetime(2020, 1, 1)}, "ivan\n", ""),
        ({"access_until": datetime(2090, 1, 1)}, "ivan\n", ""),
    ],
)
def test_missed_openvpn_blocks_and_unblocks_are_repeated(db, tmp_path, fields, banned, written):
    session, node = db
    _row(session, node, **fields)
    adapter = _adapter(banned)

    _svc(session, node, adapter, tmp_path).repeat_openvpn_bans()

    adapter.write_config_file.assert_called_once_with("banned_clients", written)
