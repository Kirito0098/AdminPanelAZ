"""Regression tests for the access-policy, crypto and provider audit findings (r2)."""

from __future__ import annotations

import io
import tarfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    NodeStatus,
    NodeSyncGroup,
    OpenVpnAccessPolicy,
    SyncStatus,
    User,
    UserRole,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.services import antizapret_settings
from app.services.access_policy import AccessPolicyService, delete_policy_for_deleted_client
from app.services.node_sync import antizapret_sync, client_sync, policy_sync, provider_sync, vpn_state_sync
from app.services.policy_import import copy_access_policies_from_node, copy_single_client_policy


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


def _node(db, name: str = "node", *, host: str | None = None, is_local: bool = False) -> Node:
    node = Node(
        name=name,
        host=host or f"127.0.0.{abs(hash(name)) % 200 + 1}",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=is_local,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _owner(db, username: str = "owner") -> User:
    user = User(username=username, password_hash="x", role=UserRole.user)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _group(db, primary: Node, replicas: list[Node]) -> NodeSyncGroup:
    group = NodeSyncGroup(
        name="g",
        shared_domain="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids=f"[{','.join(str(node.id) for node in replicas)}]",
        sync_mode="auto",
        sync_status=SyncStatus.synced,
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return group


def _adapter() -> MagicMock:
    adapter = MagicMock()
    adapter.read_config_file.return_value = ""
    adapter.write_config_file.return_value = None
    adapter.ensure_openvpn_ban_check.return_value = None
    return adapter


def test_sync_delete_removes_replica_policy_and_shadow(db, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica")
    owner = _owner(db)
    group = _group(db, primary, [replica])
    db.add(
        VpnConfig(
            node_id=replica.id,
            client_name="alice",
            vpn_type=VpnType.wireguard,
            owner_id=owner.id,
        )
    )
    db.add(
        WgAccessPolicy(
            node_id=replica.id,
            client_name="alice",
            is_permanent_blocked=True,
            block_reason="manual_permanent",
        )
    )
    db.commit()
    replica_adapter = MagicMock()
    monkeypatch.setattr(client_sync, "get_adapter_for_node", lambda _node: replica_adapter)
    monkeypatch.setattr(client_sync, "sync_vpn_crypto_from_primary", MagicMock())

    result = client_sync._sync_delete_to_replicas_disk(
        db, group, node_id=primary.id, client_name="alice", vpn_type=VpnType.wireguard
    )

    assert result["errors"] == []
    assert db.query(VpnConfig).filter_by(node_id=replica.id).count() == 0
    assert db.query(WgAccessPolicy).filter_by(node_id=replica.id).count() == 0


def test_copy_access_policies_removes_target_rows_missing_on_primary(db):
    source = _node(db, "source", is_local=True)
    target = _node(db, "target")
    db.add(OpenVpnAccessPolicy(node_id=source.id, client_name="keep"))
    db.add(OpenVpnAccessPolicy(node_id=target.id, client_name="keep"))
    db.add(OpenVpnAccessPolicy(node_id=target.id, client_name="stale"))
    db.add(OpenVpnAccessPolicy(node_id=target.id, client_name="__node_default__"))
    db.commit()

    copy_access_policies_from_node(db, source, target)
    db.expire_all()

    names = {
        row.client_name
        for row in db.query(OpenVpnAccessPolicy).filter_by(node_id=target.id).all()
    }
    assert names == {"keep", "__node_default__"}


def test_copy_single_policy_removes_stale_target_when_primary_has_none(db):
    source = _node(db, "source", is_local=True)
    target = _node(db, "target")
    db.add(OpenVpnAccessPolicy(node_id=target.id, client_name="stale"))
    db.commit()

    copied = copy_single_client_policy(
        db, source, target, "stale", vpn_type=VpnType.openvpn
    )
    db.commit()

    assert copied == 0
    assert db.query(OpenVpnAccessPolicy).filter_by(node_id=target.id).count() == 0


def _empty_tar_gz() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz"):
        pass
    return buf.getvalue()


def _awg2_tar(*, amnezia_files: dict[str, bytes], client_files: dict[str, bytes], manifest: bool = True) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as archive:
        for name, content in amnezia_files.items():
            info = tarfile.TarInfo(name=f"amneziawg/{name}")
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
        for name, content in client_files.items():
            info = tarfile.TarInfo(name=f"clients/{name}")
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
        if manifest:
            data = b"kind=az-awg2-state\n"
            info = tarfile.TarInfo(name="MANIFEST")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.parametrize(
    ("sync", "export_attr", "import_attr"),
    [
        pytest.param(
            vpn_state_sync._copy_all_wireguard_profiles_from_primary,
            "export_wireguard_client_profiles_archive",
            "import_wireguard_client_profiles_archive",
            id="wireguard",
        ),
        pytest.param(
            vpn_state_sync.copy_openvpn_profiles_from_primary,
            "export_openvpn_client_profiles_archive",
            "import_openvpn_client_profiles_archive",
            id="openvpn",
        ),
    ],
)
def test_empty_profile_archive_is_forwarded_to_replica(sync, export_attr, import_attr):
    primary = MagicMock()
    replica = MagicMock()
    archive = _empty_tar_gz()
    getattr(primary, export_attr).return_value = archive

    sync(primary, replica)

    getattr(replica, import_attr).assert_called_once_with(archive)


def test_awg2_installed_with_zero_clients_is_not_empty_state_error():
    primary = MagicMock()
    replica = MagicMock()
    replica.get_awg2_health.return_value = {"installed": True}
    archive = _awg2_tar(amnezia_files={"awg0.conf": b"x"}, client_files={})
    primary.export_awg2_state_archive.return_value = archive
    replica.apply_awg2_runtime.return_value = {"success": True}

    vpn_state_sync.sync_amneziawg2_state_from_primary(primary, replica)

    replica.import_awg2_state_archive.assert_called_once_with(archive)


def test_awg2_missing_server_state_still_raises_empty_state_error():
    primary = MagicMock()
    replica = MagicMock()
    replica.get_awg2_health.return_value = {"installed": True}
    primary.export_awg2_state_archive.return_value = _awg2_tar(
        amnezia_files={}, client_files={}, manifest=True
    )

    with pytest.raises(vpn_state_sync.Awg2EmptyStateError):
        vpn_state_sync.sync_amneziawg2_state_from_primary(primary, replica)


def test_concurrent_banned_clients_updates_do_not_lose_names(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'policy.db'}", connect_args={"check_same_thread": False, "timeout": 10}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as setup_db:
        node = Node(
            name="node",
            host="127.0.0.1",
            port=9100,
            api_key_hash="h",
            api_key_encrypted="e",
            status=NodeStatus.online,
            is_local=True,
            node_kind="vpn",
            node_metadata="{}",
        )
        setup_db.add(node)
        setup_db.flush()
        setup_db.add(OpenVpnAccessPolicy(node_id=node.id, client_name="alice"))
        setup_db.add(OpenVpnAccessPolicy(node_id=node.id, client_name="bob"))
        setup_db.commit()
        node_id = node.id
    monkeypatch.setenv("ACCESS_POLICY_LOCK_DIR", str(tmp_path))

    class SlowAdapter:
        def __init__(self):
            self.content = ""
            self.guard = threading.Lock()

        def read_config_file(self, _filename):
            time.sleep(0.08)
            with self.guard:
                return self.content

        def write_config_file(self, _filename, content):
            with self.guard:
                self.content = content

        def ensure_openvpn_ban_check(self):
            return None

    adapter = SlowAdapter()
    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def worker(name: str) -> None:
        session = factory()
        try:
            svc = AccessPolicyService(
                session,
                antizapret_path=tmp_path,
                node_id=node_id,
                node_name="node",
                adapter=adapter,
            )
            barrier.wait(timeout=3)
            svc.openvpn_permanent_block(name, actor="admin")
        except Exception as exc:  # noqa: BLE001 - surfaced by assertion below
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=worker, args=(name,)) for name in ("alice", "bob")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    try:
        assert errors == []
        names = set(adapter.content.splitlines())
        assert names == {"alice", "bob"}
    finally:
        engine.dispose()


def test_reconcile_awg2_commits_policy_before_runtime_failure(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'awg2.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    node = Node(
        name="node",
        host="127.0.0.1",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    session.add(node)
    session.commit()
    node_id = node.id
    past = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
    row = AmneziaWg2AccessPolicy(
        node_id=node.id,
        client_name="ivan",
        is_temp_blocked=True,
        block_until=past,
        block_reason="manual_temp",
    )
    session.add(row)
    session.commit()
    adapter = MagicMock()
    adapter.unblock_awg2_client_runtime.side_effect = RuntimeError("runtime failed")
    svc = AccessPolicyService(
        session,
        antizapret_path=Path("/tmp"),
        node_id=node.id,
        adapter=adapter,
    )

    with pytest.raises(RuntimeError, match="runtime failed"):
        svc.reconcile_awg2("ivan", force_runtime=True)

    session.close()
    with factory() as fresh:
        stored = (
            fresh.query(AmneziaWg2AccessPolicy)
            .filter_by(node_id=node_id, client_name="ivan")
            .one()
        )
        assert stored.is_temp_blocked is False
        assert stored.block_reason is None
    engine.dispose()


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: vpn_state_sync.Awg2NotInstalledError(vpn_state_sync.AWG2_REPLICA_NOT_INSTALLED_MSG),
        lambda: vpn_state_sync.Awg2EmptyStateError(vpn_state_sync.AWG2_PRIMARY_EMPTY_STATE_MSG),
    ],
)
def test_full_crypto_sync_reports_awg2_state_errors(monkeypatch, exc_factory):
    primary = MagicMock()
    primary.get_awg2_health.return_value = {"installed": True}
    replica = MagicMock()
    monkeypatch.setattr(vpn_state_sync, "sync_wireguard_state_from_primary", lambda *a, **k: None)
    monkeypatch.setattr(vpn_state_sync, "sync_openvpn_pki_from_primary", lambda *a, **k: None)
    monkeypatch.setattr(
        vpn_state_sync,
        "sync_amneziawg2_state_from_primary",
        MagicMock(side_effect=exc_factory()),
    )

    with pytest.raises(RuntimeError) as excinfo:
        vpn_state_sync.sync_all_vpn_crypto_from_primary(primary, replica)

    assert not isinstance(excinfo.value, vpn_state_sync.ReplicaRuntimeError)
    assert "AWG" in str(excinfo.value)


def test_reblock_batch_exposes_per_client_failure_and_ignores_no_peers():
    adapter = MagicMock()
    adapter.block_wireguard_clients_runtime.return_value = {
        "ok": {"success": True, "error_count": 0, "errors": []},
        "bad": {
            "success": False,
            "error_count": 1,
            "errors": [{"stderr": "wg set failed"}],
        },
        "gone": {
            "success": False,
            "error_count": 1,
            "errors": [{"stderr": "Пиры клиента не найдены"}],
        },
    }
    svc = AccessPolicyService(MagicMock(), antizapret_path=Path("/tmp"), node_id=1, adapter=adapter)

    items = svc._reblock_runtime_batch(
        ["ok", "bad", "gone"],
        node_id=1,
        apply=MagicMock(),
        batch_method="block_wireguard_clients_runtime",
        local_batch=MagicMock(),
    )

    by_name = {item["client_name"]: item for item in items}
    assert "error" not in by_name["ok"]
    assert "wg set failed" in by_name["bad"]["error"]
    assert "error" not in by_name["gone"]


def test_single_wg_reconcile_raises_on_runtime_success_false(db):
    node = _node(db, "node", is_local=True)
    future = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1)
    db.add(
        WgAccessPolicy(
            node_id=node.id,
            client_name="ivan",
            is_temp_blocked=True,
            block_until=future,
            block_reason="manual_temp",
        )
    )
    db.commit()
    adapter = MagicMock()
    adapter.block_wireguard_client_runtime.return_value = {
        "success": False,
        "error_count": 1,
        "errors": [{"stderr": "wg set failed"}],
    }
    svc = AccessPolicyService(
        db, antizapret_path=Path("/tmp"), node_id=node.id, adapter=adapter
    )

    with pytest.raises(RuntimeError, match="wg set failed"):
        svc.reconcile_wg("ivan", force_runtime=True)


def test_update_antizapret_settings_same_values_report_no_changes(tmp_path):
    setup_path = tmp_path / "setup"
    setup_path.write_text("OPENVPN_BACKUP_TCP=y\n", encoding="utf-8")

    same = antizapret_settings.update_antizapret_settings(
        setup_path, {"OPENVPN_BACKUP_TCP": True}
    )
    assert same["changes"] == 0
    assert same["needs_apply"] is False
    assert setup_path.read_text(encoding="utf-8") == "OPENVPN_BACKUP_TCP=y\n"

    changed = antizapret_settings.update_antizapret_settings(
        setup_path, {"OPENVPN_BACKUP_TCP": False}
    )
    assert changed["changes"] == 1
    assert changed["needs_apply"] is True
    assert "OPENVPN_BACKUP_TCP=n" in setup_path.read_text(encoding="utf-8")


def test_replicate_settings_does_not_restart_when_nothing_changed(monkeypatch):
    group = SimpleNamespace(id=1, name="g", sync_mode="auto", primary_node_id=1)
    replica = SimpleNamespace(id=2, name="replica")
    adapter = MagicMock()
    adapter.update_antizapret_settings.return_value = {"success": True, "changes": 0}
    monkeypatch.setattr(antizapret_sync, "get_replica_nodes", lambda _db, _group: [replica])
    monkeypatch.setattr(antizapret_sync, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(antizapret_sync, "finalize_replicate_outcome", MagicMock())

    result = antizapret_sync.replicate_antizapret_settings(
        MagicMock(), group, {"OPENVPN_BACKUP_TCP": True}
    )

    assert result.errors == []
    adapter.update_antizapret_settings.assert_called_once()
    adapter.restart_service.assert_not_called()


def test_maybe_replicate_policy_op_finds_wg_config_case_insensitively(db, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    owner = _owner(db)
    group = _group(db, primary, [])
    config = VpnConfig(
        node_id=primary.id,
        client_name="Ivan",
        vpn_type=VpnType.wireguard,
        owner_id=owner.id,
        cert_expire_days=30,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    monkeypatch.setattr(policy_sync, "is_auto_sync_enabled", lambda _g: True)
    monkeypatch.setattr(
        policy_sync,
        "get_settings",
        lambda: SimpleNamespace(node_sync_auto_replicate_policies=True),
    )
    monkeypatch.setattr(
        policy_sync, "find_sync_group_for_primary", lambda _db, _node_id: group
    )
    replicate = MagicMock(return_value={"ok": True})
    monkeypatch.setattr(policy_sync, "replicate_policy_op", replicate)

    result = policy_sync.maybe_replicate_policy_op(
        db,
        node_id=primary.id,
        client_name="ivan",
        vpn_type=VpnType.wireguard,
        op="block_permanent",
    )

    assert result == {"ok": True}
    assert replicate.call_args.args[2] is config

    openvpn_config = VpnConfig(
        node_id=primary.id,
        client_name="Ivan",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        cert_expire_days=30,
    )
    db.add(openvpn_config)
    db.commit()
    replicate.reset_mock()
    assert (
        policy_sync.maybe_replicate_policy_op(
            db,
            node_id=primary.id,
            client_name="ivan",
            vpn_type=VpnType.openvpn,
            op="unblock",
        )
        is None
    )
    replicate.assert_not_called()


def test_disconnect_openvpn_client_falls_back_when_kill_success_false():
    adapter = MagicMock()
    units = list(vpn_state_sync.OPENVPN_SERVER_UNITS)
    fails = {units[0]: {"success": False, "message": "Сокет недоступен"}}
    adapter.kill_openvpn_client.side_effect = lambda unit, _name: fails.get(
        unit, {"success": True}
    )
    adapter.disconnect_openvpn_client.return_value = {"success": True}

    assert vpn_state_sync._disconnect_openvpn_client(adapter, "bob") is None
    adapter.disconnect_openvpn_client.assert_called_once_with("bob")

    adapter.disconnect_openvpn_client.reset_mock()
    adapter.kill_openvpn_client.side_effect = None
    adapter.kill_openvpn_client.return_value = {"success": True}
    assert vpn_state_sync._disconnect_openvpn_client(adapter, "bob") is None
    adapter.disconnect_openvpn_client.assert_not_called()

    adapter.kill_openvpn_client.side_effect = None
    adapter.kill_openvpn_client.return_value = {"success": False, "message": "Сокет недоступен"}
    adapter.disconnect_openvpn_client.return_value = {
        "success": False,
        "message": "Клиент bob не найден среди подключённых",
    }
    assert vpn_state_sync._disconnect_openvpn_client(adapter, "bob") is None

    adapter.disconnect_openvpn_client.return_value = {"success": False, "message": "boom"}
    failure = vpn_state_sync._disconnect_openvpn_client(adapter, "bob")
    assert failure is not None
    assert "Сокет недоступен" in failure and "boom" in failure


def test_policy_reconcile_traffic_query_count_is_constant(tmp_path, monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    monkeypatch.setenv("ACCESS_POLICY_LOCK_DIR", str(tmp_path))
    node = Node(
        name="node",
        host="127.0.0.1",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    session.add(node)
    session.commit()
    node_id = node.id
    adapter = _adapter()
    traffic_queries: list[str] = []

    def _before(_conn, _cursor, statement, _parameters, _context, _executemany):
        if not statement.lstrip().upper().startswith("SELECT"):
            return
        lowered = statement.lower()
        if "user_traffic_sample" in lowered or "user_traffic_stat_protocol" in lowered:
            traffic_queries.append(statement)

    event.listen(engine, "before_cursor_execute", _before)
    try:
        def _measure(count: int) -> tuple[int, int]:
            session.query(OpenVpnAccessPolicy).filter_by(node_id=node_id).delete()
            session.query(WgAccessPolicy).filter_by(node_id=node_id).delete()
            session.commit()
            for index in range(count):
                session.add(
                    OpenVpnAccessPolicy(
                        node_id=node_id,
                        client_name=f"ovpn-{index}",
                        traffic_limit_bytes=10**12,
                        traffic_limit_period_days=30,
                    )
                )
                session.add(
                    WgAccessPolicy(
                        node_id=node_id,
                        client_name=f"wg-{index}",
                        traffic_limit_bytes=10**12,
                        traffic_limit_period_days=30,
                    )
                )
            session.commit()
            svc = AccessPolicyService(
                session,
                antizapret_path=tmp_path,
                node_id=node_id,
                adapter=adapter,
            )
            traffic_queries.clear()
            svc.reconcile_all_traffic_limits(node_id=node_id)
            traffic_all = len(traffic_queries)
            traffic_queries.clear()
            svc.reconcile_all_wg_policies(node_id=node_id, apply_runtime=False)
            traffic_wg = len(traffic_queries)
            return traffic_all, traffic_wg

        small = _measure(5)
        large = _measure(30)

        assert small == large
        assert small[0] <= 4
        assert small[1] <= 2
    finally:
        event.remove(engine, "before_cursor_execute", _before)
        session.close()
        engine.dispose()


def test_reapply_blocked_runtime_policies_combines_both_errors(monkeypatch):
    monkeypatch.setattr(
        vpn_state_sync,
        "_reapply_blocked_wireguard_policies",
        MagicMock(side_effect=RuntimeError("wg fail")),
    )
    monkeypatch.setattr(
        vpn_state_sync,
        "_reapply_blocked_awg2_policies",
        MagicMock(side_effect=RuntimeError("awg fail")),
    )
    node = SimpleNamespace(id=1, name="replica")

    with pytest.raises(RuntimeError) as excinfo:
        vpn_state_sync.reapply_blocked_runtime_policies(
            MagicMock(), node, MagicMock(), awg2=True
        )

    message = str(excinfo.value)
    assert "wg fail" in message
    assert "awg fail" in message
