import fcntl
import io
import json
import tarfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import AmneziaWg2AccessPolicy, Node, NodeStatus, NodeSyncGroup, SyncStatus, VpnType, WgAccessPolicy
from app.services.antizapret import AntiZapretService
from app.services.node_sync import client_sync, reconcile_worker, vpn_state_sync
from app.services.openvpn_pki import ProfileValidationResult
from app.services.node_sync.replicate import (
    ReplicateOperation,
    _handle_client_create,
    _handle_client_delete,
    _handle_client_renew_cert,
)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def _make_node(db, *, name: str = "node-1") -> Node:
    node = Node(
        name=name,
        host="127.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        status=NodeStatus.online,
        is_local=True,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def test_sync_wireguard_state_from_primary_copies_configs_profiles_and_applies_runtime():
    primary = MagicMock()
    replica = MagicMock()
    primary.list_wireguard_server_config_files.return_value = ["antizapret.conf", "vpn.conf"]
    replica.list_wireguard_server_config_files.return_value = ["antizapret.conf", "vpn.conf", "warp-antizapret.conf"]
    primary.read_wireguard_server_config.side_effect = lambda iface: f"{iface}-primary"
    replica.apply_wireguard_runtime.return_value = {"success": True, "synced": ["antizapret", "vpn"]}
    primary.export_wireguard_client_profiles_archive.return_value = _sample_profile_archive()

    vpn_state_sync.sync_wireguard_state_from_primary(primary, replica, client_name="test-1")

    assert replica.write_wireguard_server_config.call_args_list == [
        (("antizapret", "antizapret-primary"),),
        (("vpn", "vpn-primary"),),
    ]
    replica.delete_wireguard_server_config_file.assert_not_called()
    replica.apply_wireguard_runtime.assert_called_once()
    replica.import_wireguard_client_profiles_archive.assert_called_once()
    replica.recreate_profiles.assert_not_called()
    primary.export_easyrsa3_archive.assert_not_called()


def test_prune_replica_vpn_clients_removes_only_replica_clients():
    primary = MagicMock()
    replica = MagicMock()
    primary.list_openvpn_clients.return_value = ["shared-ovpn", "primary-only"]
    primary.list_wireguard_clients.return_value = ["shared-wg"]
    replica.list_openvpn_clients.return_value = ["shared-ovpn", "replica-only-ovpn"]
    replica.list_wireguard_clients.return_value = ["shared-wg", "replica-only-wg"]

    result = vpn_state_sync.prune_replica_vpn_clients(primary, replica)

    replica.delete_openvpn_client.assert_called_once_with("replica-only-ovpn")
    replica.delete_wireguard_client.assert_called_once_with("replica-only-wg")
    assert result["removed_ovpn"] == ["replica-only-ovpn"]
    assert result["removed_wg"] == ["replica-only-wg"]
    assert result["success"] is True
    assert result["errors"] == []


def test_sync_openvpn_pki_from_primary_imports_pki_and_profiles_without_recreate(monkeypatch):
    primary = MagicMock()
    replica = MagicMock()
    primary.export_easyrsa3_archive.return_value = b"archive-bytes"
    primary.export_openvpn_client_profiles_archive.return_value = b"ovpn-profiles"

    monkeypatch.setattr(
        "app.services.node_sync.vpn_state_sync.validate_all_openvpn_profiles",
        lambda adapter: ProfileValidationResult(ready=True, issues=()),
    )
    monkeypatch.setattr(
        "app.services.node_sync.vpn_state_sync.restart_all_openvpn_servers",
        lambda adapter: {"success": True, "restarted": [], "skipped": [], "failed": []},
    )

    vpn_state_sync.sync_openvpn_pki_from_primary(primary, replica)

    primary.export_easyrsa3_archive.assert_called_once()
    replica.import_easyrsa3_archive.assert_called_once_with(b"archive-bytes")
    replica.recreate_profiles.assert_not_called()
    primary.export_openvpn_client_profiles_archive.assert_called_once()
    replica.import_openvpn_client_profiles_archive.assert_called_once_with(b"ovpn-profiles")


def _awg2_state_tar(*, amnezia_files: dict[str, bytes], client_files: dict[str, bytes]) -> bytes:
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
        manifest = b"kind=az-awg2-state\n"
        info = tarfile.TarInfo(name="MANIFEST")
        info.size = len(manifest)
        archive.addfile(info, io.BytesIO(manifest))
    return buf.getvalue()


def test_sync_amneziawg2_exports_imports_applies():
    primary = MagicMock()
    replica = MagicMock()
    replica.get_awg2_health.return_value = {"installed": True}
    archive = _awg2_state_tar(
        amnezia_files={"awg0.conf": b"x"},
        client_files={"antizapret/antizapret-ivan-am.conf": b"y"},
    )
    primary.export_awg2_state_archive.return_value = archive
    replica.apply_awg2_runtime.return_value = {"success": True}

    vpn_state_sync.sync_amneziawg2_state_from_primary(primary, replica)

    replica.import_awg2_state_archive.assert_called_once_with(archive)
    replica.apply_awg2_runtime.assert_called_once()


def test_crypto_import_does_not_delete_awg2_policy_rows(db):
    replica_node = _make_node(db, name="replica")
    row = AmneziaWg2AccessPolicy(
        node_id=replica_node.id,
        client_name="ivan",
        is_temp_blocked=True,
        block_reason="manual_temp",
        block_started_at=datetime.utcnow(),
        block_days=3,
        block_until=datetime.utcnow() + timedelta(days=3),
        updated_by="admin",
    )
    db.add(row)
    db.commit()

    primary = MagicMock()
    replica = MagicMock()
    replica.get_awg2_health.return_value = {"installed": True}
    primary.export_awg2_state_archive.return_value = _awg2_state_tar(
        amnezia_files={"awg0.conf": b"x"},
        client_files={"antizapret/antizapret-ivan-am.conf": b"y"},
    )
    replica.apply_awg2_runtime.return_value = {"success": True}

    with patch(
        "app.services.node_sync.vpn_state_sync.AccessPolicyService._reapply_all_blocked_awg2_runtime",
        return_value=[],
    ):
        vpn_state_sync.sync_amneziawg2_state_from_primary(
            primary,
            replica,
            db=db,
            replica_node=replica_node,
        )

    rows = db.query(AmneziaWg2AccessPolicy).filter_by(node_id=replica_node.id).all()
    assert len(rows) == 1
    assert rows[0].client_name == "ivan"
    assert rows[0].is_temp_blocked is True


def test_post_import_reapply_blocked_awg2_peers(db):
    replica_node = _make_node(db, name="replica")
    db.add_all(
        [
            AmneziaWg2AccessPolicy(
                node_id=replica_node.id,
                client_name="blocked-temp",
                is_temp_blocked=True,
                block_reason="manual_temp",
                block_started_at=datetime.utcnow(),
                block_days=2,
                block_until=datetime.utcnow() + timedelta(days=2),
            ),
            AmneziaWg2AccessPolicy(
                node_id=replica_node.id,
                client_name="blocked-perm",
                is_permanent_blocked=True,
                block_reason="manual_permanent",
                block_started_at=datetime.utcnow(),
            ),
            AmneziaWg2AccessPolicy(
                node_id=replica_node.id,
                client_name="open",
            ),
        ]
    )
    db.commit()

    primary = MagicMock()
    replica = MagicMock()
    replica.get_awg2_health.return_value = {"installed": True}
    primary.export_awg2_state_archive.return_value = _awg2_state_tar(
        amnezia_files={"awg0.conf": b"x"},
        client_files={"antizapret/antizapret-ivan-am.conf": b"y"},
    )
    replica.apply_awg2_runtime.return_value = {"success": True}

    vpn_state_sync.sync_amneziawg2_state_from_primary(
        primary,
        replica,
        db=db,
        replica_node=replica_node,
    )

    replica.block_awg2_clients_runtime.assert_called_once()
    assert sorted(replica.block_awg2_clients_runtime.call_args.args[0]) == ["blocked-perm", "blocked-temp"]
    replica.block_awg2_client_runtime.assert_not_called()


def _add_wg_block_policies(db, node_id: int) -> None:
    db.add_all(
        [
            WgAccessPolicy(
                node_id=node_id,
                client_name="wg-temp",
                is_temp_blocked=True,
                block_reason="manual_temp",
                block_started_at=datetime.utcnow(),
                block_days=2,
                block_until=datetime.utcnow() + timedelta(days=2),
            ),
            WgAccessPolicy(
                node_id=node_id,
                client_name="wg-perm",
                is_permanent_blocked=True,
                block_reason="manual_permanent",
                block_started_at=datetime.utcnow(),
            ),
            WgAccessPolicy(node_id=node_id, client_name="wg-open"),
        ]
    )
    db.commit()


def _wg_sync_adapters():
    primary = MagicMock()
    replica = MagicMock()
    primary.list_wireguard_server_config_files.return_value = ["vpn.conf"]
    replica.list_wireguard_server_config_files.return_value = ["vpn.conf"]
    primary.read_wireguard_server_config.return_value = "conf"
    primary.export_wireguard_client_profiles_archive.return_value = _sample_profile_archive()
    replica.apply_wireguard_runtime.return_value = {"success": True}
    return primary, replica


def _assert_wg_blocks_reapplied(replica) -> None:
    replica.block_wireguard_clients_runtime.assert_called_once()
    assert sorted(replica.block_wireguard_clients_runtime.call_args.args[0]) == ["wg-perm", "wg-temp"]
    replica.block_wireguard_client_runtime.assert_not_called()


def test_sync_wireguard_state_reapplies_blocked_peers_after_syncconf(db):
    replica_node = _make_node(db, name="replica")
    _add_wg_block_policies(db, replica_node.id)
    primary, replica = _wg_sync_adapters()
    order = MagicMock()
    order.attach_mock(replica.apply_wireguard_runtime, "apply")
    order.attach_mock(replica.block_wireguard_clients_runtime, "block")

    vpn_state_sync.sync_wireguard_state_from_primary(
        primary,
        replica,
        db=db,
        replica_node=replica_node,
    )

    _assert_wg_blocks_reapplied(replica)
    assert order.mock_calls[0] == call.apply()


def test_sync_wireguard_state_reblocks_after_profile_copy_and_reports_failed_batch(db):
    replica_node = _make_node(db, name="replica")
    _add_wg_block_policies(db, replica_node.id)
    primary, replica = _wg_sync_adapters()
    order = MagicMock()
    order.attach_mock(replica.import_wireguard_client_profiles_archive, "copy")
    order.attach_mock(replica.block_wireguard_clients_runtime, "block")
    replica.block_wireguard_clients_runtime.side_effect = RuntimeError("agent timeout")

    with pytest.raises(RuntimeError, match="wg-temp: agent timeout.*wg-perm: agent timeout"):
        vpn_state_sync.sync_wireguard_state_from_primary(
            primary,
            replica,
            db=db,
            replica_node=replica_node,
        )

    replica.import_wireguard_client_profiles_archive.assert_called_once()
    _assert_wg_blocks_reapplied(replica)
    assert order.mock_calls[0][0] == "copy"


def _add_awg2_block_policy(db, node_id: int) -> None:
    db.add(
        AmneziaWg2AccessPolicy(
            node_id=node_id,
            client_name="awg-perm",
            is_permanent_blocked=True,
            block_reason="manual_permanent",
            block_started_at=datetime.utcnow(),
        )
    )
    db.commit()


def test_sync_amneziawg2_reblocks_when_runtime_apply_raises(db):
    replica_node = _make_node(db, name="replica")
    _add_awg2_block_policy(db, replica_node.id)
    primary = MagicMock()
    replica = MagicMock()
    replica.get_awg2_health.return_value = {"installed": True}
    primary.export_awg2_state_archive.return_value = _awg2_state_tar(
        amnezia_files={"awg0.conf": b"x"},
        client_files={"antizapret/antizapret-ivan-am.conf": b"y"},
    )
    replica.apply_awg2_runtime.side_effect = RuntimeError("agent timeout after apply")

    with pytest.raises(RuntimeError, match="agent timeout after apply"):
        vpn_state_sync.sync_amneziawg2_state_from_primary(primary, replica, db=db, replica_node=replica_node)

    replica.block_awg2_clients_runtime.assert_called_once()
    assert replica.block_awg2_clients_runtime.call_args.args[0] == ["awg-perm"]


def test_sync_all_vpn_crypto_reapplies_wireguard_blocks(db, monkeypatch):
    replica_node = _make_node(db, name="replica")
    _add_wg_block_policies(db, replica_node.id)
    primary, replica = _wg_sync_adapters()
    primary.get_awg2_health.return_value = {"installed": False}
    monkeypatch.setattr(vpn_state_sync, "sync_openvpn_pki_from_primary", MagicMock())

    vpn_state_sync.sync_all_vpn_crypto_from_primary(
        primary,
        replica,
        db=db,
        replica_node=replica_node,
    )

    _assert_wg_blocks_reapplied(replica)


def test_antizapret_wireguard_server_config_roundtrip(tmp_path, monkeypatch):
    wg_dir = tmp_path / "wireguard"
    wg_dir.mkdir()
    monkeypatch.setattr(
        "app.services.antizapret.WIREGUARD_SERVER_CONFIG_DIR",
        wg_dir,
    )
    service = AntiZapretService(base_path=tmp_path)

    service.write_wireguard_server_config("antizapret", "[Interface]\nPrivateKey = x\n")
    assert service.read_wireguard_server_config("antizapret") == "[Interface]\nPrivateKey = x\n"

    with pytest.raises(HTTPException):
        service.read_wireguard_server_config("invalid")


def test_antizapret_export_easyrsa3_archive_contains_pki_files(tmp_path, monkeypatch):
    easyrsa_root = tmp_path / "easyrsa3" / "pki"
    easyrsa_root.mkdir(parents=True)
    (easyrsa_root / "ca.crt").write_text("ca-data", encoding="utf-8")
    (easyrsa_root / "index.txt").write_text("V\t123", encoding="utf-8")

    monkeypatch.setattr("app.services.antizapret.EASYRSA3_ROOT", tmp_path / "easyrsa3")
    service = AntiZapretService(base_path=tmp_path)
    archive = service.export_easyrsa3_archive()

    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        names = tar.getnames()

    assert "easyrsa3/pki/ca.crt" in names
    assert "easyrsa3/pki/index.txt" in names


def test_handle_client_create_passes_replica_context_for_awg2_crypto_sync(monkeypatch):
    primary_config = MagicMock()
    primary_config.client_name = "alice"
    primary_config.vpn_type = VpnType.amneziawg2
    primary_config.id = 10
    primary_config.owner_id = 1
    primary_config.cert_expire_days = None
    primary_config.description = None

    group = MagicMock()
    group.id = 1
    group.primary_node_id = 1

    replica_node = MagicMock()
    replica_node.id = 2
    replica_node.name = "replica-1"
    replica_node.openvpn_multihome = False
    replica_adapter = MagicMock()

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    db.get.return_value = replica_node

    primary_adapter = MagicMock()
    monkeypatch.setattr(
        "app.services.node_sync.replicate._primary_adapter",
        lambda _db, _group: primary_adapter,
    )
    monkeypatch.setattr(
        "app.services.node_sync.replicate.get_replica_nodes",
        lambda _db, _group: [replica_node],
    )
    monkeypatch.setattr(
        "app.services.node_sync.replicate.get_adapter_for_node",
        lambda _node: replica_adapter,
    )
    sync_mock = MagicMock()
    monkeypatch.setattr("app.services.node_sync.replicate.sync_vpn_crypto_from_primary", sync_mock)

    result = _handle_client_create(db, group, {"primary_config": primary_config})

    sync_mock.assert_called_once_with(
        primary_adapter,
        replica_adapter,
        VpnType.amneziawg2,
        db=db,
        replica_node=replica_node,
        client_name="alice",
        openvpn_multihome=False,
    )
    assert len(result.successes) == 1
    assert result.successes[0]["node_id"] == 2
    assert result.errors == []


def test_handle_client_delete_syncs_crypto_from_primary(monkeypatch):
    primary_config = MagicMock()
    primary_config.id = 20

    shadow = MagicMock()
    shadow.node_id = 4
    shadow.client_name = "carol"
    shadow.vpn_type = VpnType.wireguard
    shadow.id = 40

    group = MagicMock()
    group.primary_node_id = 1

    replica_node = MagicMock()
    replica_node.id = 4
    replica_node.name = "replica-3"
    replica_node.openvpn_multihome = False
    replica_adapter = MagicMock()

    db = MagicMock()
    db.get.return_value = replica_node

    primary_adapter = MagicMock()
    monkeypatch.setattr(
        "app.services.node_sync.replicate._primary_adapter",
        lambda _db, _group: primary_adapter,
    )
    monkeypatch.setattr(
        "app.services.node_sync.replicate.get_shadow_configs",
        lambda _db, _group, _cfg: [shadow],
    )
    sync_mock = MagicMock()
    monkeypatch.setattr("app.services.node_sync.replicate.sync_vpn_crypto_from_primary", sync_mock)
    monkeypatch.setattr(
        "app.services.node_sync.replicate.get_adapter_for_node",
        lambda _node: replica_adapter,
    )

    result = _handle_client_delete(db, group, {"primary_config": primary_config})

    sync_mock.assert_called_once_with(
        primary_adapter,
        replica_adapter,
        VpnType.wireguard,
        db=db,
        replica_node=replica_node,
        openvpn_multihome=False,
    )
    replica_adapter.delete_wireguard_client.assert_not_called()
    assert result.successes == [{"node_id": 4, "config_id": 40}]
    db.delete.assert_called_once_with(shadow)


def test_handle_client_renew_cert_syncs_openvpn_pki(monkeypatch):
    primary_config = MagicMock()
    primary_config.client_name = "dave"
    primary_config.vpn_type = VpnType.openvpn
    primary_config.id = 30

    shadow = MagicMock()
    shadow.node_id = 5
    shadow.id = 50

    group = MagicMock()
    group.primary_node_id = 1

    replica_node = MagicMock()
    replica_node.id = 5
    replica_node.name = "replica-4"
    replica_node.openvpn_multihome = False

    db = MagicMock()

    primary_adapter = MagicMock()
    replica_adapter = MagicMock()
    monkeypatch.setattr(
        "app.services.node_sync.replicate._primary_adapter",
        lambda _db, _group: primary_adapter,
    )
    monkeypatch.setattr(
        "app.services.node_sync.replicate.get_shadow_configs",
        lambda _db, _group, _cfg: [shadow],
    )
    monkeypatch.setattr(
        "app.services.node_sync.replicate.get_replica_nodes",
        lambda _db, _group: [replica_node],
    )
    monkeypatch.setattr(
        "app.services.node_sync.replicate.get_adapter_for_node",
        lambda _node: replica_adapter,
    )
    sync_mock = MagicMock()
    monkeypatch.setattr("app.services.node_sync.replicate.sync_vpn_crypto_from_primary", sync_mock)

    result = _handle_client_renew_cert(
        db,
        group,
        {"primary_config": primary_config, "cert_expire_days": 180},
    )

    sync_mock.assert_called_once_with(
        primary_adapter,
        replica_adapter,
        VpnType.openvpn,
        openvpn_multihome=False,
        db=db,
        replica_node=replica_node,
        client_name="dave",
    )
    assert result.operation == ReplicateOperation.CLIENT_RENEW_CERT
    assert result.successes == [{"node_id": 5, "config_id": 50}]
    assert shadow.cert_expire_days == 180


def _sample_profile_archive() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        data = b"[Interface]\nPrivateKey = test\n"
        info = tarfile.TarInfo(name="client/wireguard/vpn/vpn-test-wg.conf")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _ha_group(db, primary: Node, replicas: list[Node], *, sync_status: SyncStatus = SyncStatus.synced) -> NodeSyncGroup:
    group = NodeSyncGroup(
        name="ha",
        shared_domain="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids=json.dumps([node.id for node in replicas]),
        sync_mode="auto",
        sync_status=sync_status,
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return group


def _heal_adapters(monkeypatch, primary, replica_nodes: list[Node], replica_adapter) -> None:
    primary_adapter, _ = _wg_sync_adapters()
    primary_adapter.get_awg2_health.return_value = {"installed": False}
    monkeypatch.setattr(
        "app.services.node_sync.replicate._primary_adapter", lambda _db, _group: primary_adapter
    )
    monkeypatch.setattr(
        "app.services.node_manager.get_adapter_for_node", lambda _node: replica_adapter
    )
    monkeypatch.setattr(
        "app.services.node_sync.groups.get_replica_nodes", lambda _db, _group: replica_nodes
    )
    monkeypatch.setattr(
        vpn_state_sync,
        "validate_all_openvpn_profiles",
        lambda _adapter: ProfileValidationResult(ready=True, issues=()),
    )
    monkeypatch.setattr(
        vpn_state_sync,
        "restart_all_openvpn_servers",
        lambda _adapter: {"success": True, "restarted": [], "skipped": [], "failed": []},
    )


def test_heal_crypto_drift_reports_runtime_failure_as_drift(db, tmp_path, monkeypatch):
    primary = _make_node(db, name="primary")
    replica = _make_node(db, name="replica")
    group = _ha_group(db, primary, [replica], sync_status=SyncStatus.drift)
    _, replica_adapter = _wg_sync_adapters()
    replica_adapter.apply_wireguard_runtime.return_value = {
        "success": False,
        "errors": [{"error": "wg syncconf: device busy"}],
    }
    _heal_adapters(monkeypatch, primary, [replica], replica_adapter)
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)

    result = vpn_state_sync.heal_crypto_drift(db, group)

    assert result["errors"] == []
    assert result["success"] is True
    assert [entry["node_id"] for entry in result["drifts"]] == [replica.id]
    assert "device busy" in str(result["drifts"][0]["error"])


def test_heal_crypto_drift_takes_the_group_lock(tmp_path, monkeypatch):
    db = MagicMock()
    db.get.return_value = MagicMock()
    group = SimpleNamespace(id=7, primary_node_id=1)
    replica = SimpleNamespace(id=2, name="replica", openvpn_multihome=False)
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    monkeypatch.setattr("app.services.node_sync.replicate._primary_adapter", lambda _db, _g: MagicMock())
    monkeypatch.setattr("app.services.node_manager.get_adapter_for_node", lambda _node: MagicMock())
    monkeypatch.setattr("app.services.node_sync.groups.get_replica_nodes", lambda _db, _g: [replica])

    order: list[str] = []
    first_inside = threading.Event()
    release_first = threading.Event()

    def fake_sync(*_args, **_kwargs):
        order.append("enter")
        if len(order) == 1:
            first_inside.set()
            release_first.wait(timeout=2)
        order.append("exit")

    monkeypatch.setattr(vpn_state_sync, "sync_all_vpn_crypto_from_primary", MagicMock(side_effect=fake_sync))

    def heal() -> None:
        vpn_state_sync.heal_crypto_drift(db, group)

    first = threading.Thread(target=heal)
    second = threading.Thread(target=heal)
    first.start()
    assert first_inside.wait(timeout=2)
    second.start()
    time.sleep(0.1)
    release_first.set()
    first.join(timeout=3)
    second.join(timeout=3)

    assert order == ["enter", "exit", "enter", "exit"]


def _reconcile_settings() -> SimpleNamespace:
    return SimpleNamespace(node_sync_auto_heal=True, node_sync_auto_heal_max_failures=3)


def _reconcile_once(db, monkeypatch, verify_results) -> dict:
    monkeypatch.setattr(reconcile_worker, "SessionLocal", lambda: db)
    monkeypatch.setattr(reconcile_worker, "settings", _reconcile_settings())
    answers = iter(verify_results)
    monkeypatch.setattr(reconcile_worker, "verify_sync_group", lambda _db, _group: next(answers))
    return reconcile_worker.reconcile_sync_groups_once()


def test_reconcile_offline_replica_does_not_increment_heal_failures(db, monkeypatch):
    primary = _make_node(db, name="primary")
    replica = _make_node(db, name="replica")
    group = _ha_group(db, primary, [replica])
    offline = {
        "ready": False,
        "shared_domain": "vpn.example.com",
        "primary_node_id": primary.id,
        "replicas": [
            {
                "node_id": replica.id,
                "node_name": replica.name,
                "online": False,
                "mismatches": [{"kind": "node_status", "detail": "узел offline"}],
            }
        ],
        "summary": "Расхождения между основным узлом и репликой",
    }
    heal = MagicMock()
    monkeypatch.setattr(reconcile_worker, "heal_crypto_drift", heal)

    result = _reconcile_once(db, monkeypatch, [offline])

    heal.assert_not_called()
    assert result["node_sync_reconcile"] == "ok"
    stored = json.loads(db.get(NodeSyncGroup, group.id).last_verify_result)
    assert stored["auto_heal_failures"] == 0


def test_reconcile_runtime_drift_keeps_group_drift_without_counter(db, monkeypatch):
    primary = _make_node(db, name="primary")
    replica = _make_node(db, name="replica")
    group = _ha_group(db, primary, [replica])
    drifted = {
        "ready": False,
        "shared_domain": "vpn.example.com",
        "primary_node_id": primary.id,
        "replicas": [
            {
                "node_id": replica.id,
                "node_name": replica.name,
                "online": True,
                "mismatches": [{"kind": "wireguard_peers", "only_primary": ["vpn: peer"]}],
            }
        ],
        "summary": "Расхождения между основным узлом и репликой",
    }
    heal = MagicMock(
        return_value={
            "success": True,
            "applied": [replica.id],
            "errors": [],
            "drifts": [
                {
                    "node_id": replica.id,
                    "node_name": replica.name,
                    "error": "WG/AWG 1.5 на реплике не применён (файлы скопированы)",
                }
            ],
        }
    )
    monkeypatch.setattr(reconcile_worker, "heal_crypto_drift", heal)

    _reconcile_once(db, monkeypatch, [drifted, drifted])

    heal.assert_called_once()
    stored_group = db.get(NodeSyncGroup, group.id)
    assert stored_group.sync_status == SyncStatus.drift
    stored = json.loads(stored_group.last_verify_result)
    assert stored["auto_heal_failures"] == 0
    assert stored_group.last_sync_error


@pytest.mark.parametrize(("age_minutes", "checked"), [(1, False), (45, True)], ids=["active", "hung"])
def test_reconcile_waits_for_client_changes_on_their_way(db, monkeypatch, age_minutes, checked):
    from app.services.node_sync import client_sync

    primary, replica = _make_node(db, name="primary"), _make_node(db, name="replica")
    _ha_group(db, primary, [replica])
    task = SimpleNamespace(created_at=datetime.utcnow() - timedelta(minutes=age_minutes))
    monkeypatch.setattr(client_sync.background_task_service, "find_active_task", lambda *_a, **_k: task)
    verify = MagicMock(return_value={"ready": True})
    monkeypatch.setattr(reconcile_worker, "verify_sync_group", verify)
    monkeypatch.setattr(reconcile_worker, "SessionLocal", lambda: db)

    reconcile_worker.reconcile_sync_groups_once()

    assert verify.called is checked


def test_reconcile_continues_after_group_error(db, monkeypatch):
    primary = _make_node(db, name="primary")
    first = _ha_group(db, primary, [], sync_status=SyncStatus.synced)
    second = _ha_group(db, primary, [], sync_status=SyncStatus.synced)
    calls: list[int] = []
    ready = {"ready": True, "replicas": [], "summary": "Готово к DNS-переключению"}

    def verify(_db, group):
        calls.append(group.id)
        if group.id == first.id:
            from app.services.node_http_gate import NodeHttpBusy

            raise NodeHttpBusy("узел занят")
        return dict(ready)

    monkeypatch.setattr(reconcile_worker, "SessionLocal", lambda: db)
    monkeypatch.setattr(reconcile_worker, "settings", _reconcile_settings())
    monkeypatch.setattr(reconcile_worker, "verify_sync_group", verify)

    result = reconcile_worker.reconcile_sync_groups_once()

    assert calls == [first.id, second.id]
    assert result["node_sync_reconcile"] == "ok"
    assert result["checked"] == 2


def _drifted_every_domain(replica: Node) -> dict:
    return {
        "ready": False,
        "shared_domain": "vpn.example.com",
        "primary_node_id": 1,
        "replicas": [
            {
                "node_id": replica.id,
                "node_name": replica.name,
                "online": True,
                "mismatches": [
                    {"kind": "openvpn_clients", "only_primary": ["alice"]},
                    {"kind": "fingerprint", "path": "antizapret/config"},
                ],
            }
        ],
        "summary": "Расхождения между основным узлом и репликой",
    }


def _lock_is_held(lock_dir, group_id: int) -> bool:
    """True when the group flock is held by someone else right now."""
    handle = (lock_dir / f"group-{group_id}.lock").open("a+")
    try:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        handle.close()


def test_reconcile_heal_paths_run_under_the_group_lock(db, tmp_path, monkeypatch):
    primary = _make_node(db, name="primary")
    replica = _make_node(db, name="replica")
    group = _ha_group(db, primary, [replica], sync_status=SyncStatus.failed)
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    locked: dict[str, bool] = {}

    def heal_spy(name: str):
        def heal(_db, _group) -> dict:
            locked[name] = _lock_is_held(tmp_path, group.id)
            return {"success": True, "applied": [], "errors": [], "drifts": []}

        return heal

    for action, name in (
        ("heal_config_drift", "config"),
        ("heal_antizapret_drift", "antizapret"),
        ("heal_policy_drift", "policy"),
    ):
        monkeypatch.setattr(reconcile_worker, action, heal_spy(name))
    crypto = MagicMock(return_value={"success": True, "applied": [], "errors": [], "drifts": []})
    monkeypatch.setattr(reconcile_worker, "heal_crypto_drift", crypto)

    drifted = _drifted_every_domain(replica)
    _reconcile_once(db, monkeypatch, [drifted, drifted])

    crypto.assert_called_once()
    assert locked == {"config": True, "antizapret": True, "policy": True}


def test_reconcile_leaves_the_crypto_heal_to_its_own_lock(db, monkeypatch):
    primary = _make_node(db, name="primary")
    replica = _make_node(db, name="replica")
    _ha_group(db, primary, [replica], sync_status=SyncStatus.failed)
    entered: list[int] = []

    @contextmanager
    def recording_lock(group_id: int):
        entered.append(group_id)
        yield

    monkeypatch.setattr(reconcile_worker, "ha_group_lock", recording_lock)
    monkeypatch.setattr(
        reconcile_worker,
        "heal_crypto_drift",
        MagicMock(return_value={"success": True, "applied": [], "errors": [], "drifts": []}),
    )
    drifted = _drifted_every_domain(replica)
    drifted["replicas"][0]["mismatches"] = [{"kind": "wireguard_peers", "only_primary": ["vpn: peer"]}]

    _reconcile_once(db, monkeypatch, [drifted, drifted])

    # heal_crypto_drift берёт per-group flock сам: внешний захват дал бы дедлок.
    assert entered == []


def _incremental_adapters(monkeypatch, validation: MagicMock) -> tuple[MagicMock, MagicMock]:
    primary = MagicMock(name="primary")
    replica = MagicMock(name="replica")
    primary.export_easyrsa3_archive.return_value = b"archive-bytes"
    primary.get_profile_files.return_value = [
        {"path": "/root/antizapret/client/openvpn/antizapret/antizapret-alice-(198.51.100.7).ovpn"},
        {"path": "/root/antizapret/client/openvpn/antizapret/antizapret-alice-(198.51.100.7)-udp.ovpn"},
    ]
    primary.read_profile_file.side_effect = lambda path: f"content:{path}"
    monkeypatch.setattr(vpn_state_sync, "validate_all_openvpn_profiles", validation)
    monkeypatch.setattr(
        vpn_state_sync,
        "restart_all_openvpn_servers",
        lambda _adapter: {"success": True, "restarted": [], "skipped": [], "failed": []},
    )
    return primary, replica


def test_incremental_openvpn_sync_copies_one_profile_and_validates_only_that_client(monkeypatch):
    validation = MagicMock(return_value=ProfileValidationResult(ready=True, issues=()))
    primary, replica = _incremental_adapters(monkeypatch, validation)

    vpn_state_sync.sync_openvpn_pki_from_primary(primary, replica, client_name="alice")

    primary.export_openvpn_client_profiles_archive.assert_not_called()
    replica.import_openvpn_client_profiles_archive.assert_not_called()
    assert replica.write_profile_file.call_count == 2
    validation.assert_called_once_with(replica, client_names=["alice"])


def test_incremental_openvpn_sync_falls_back_to_the_full_archive_without_profiles(monkeypatch):
    validation = MagicMock(return_value=ProfileValidationResult(ready=True, issues=()))
    primary, replica = _incremental_adapters(monkeypatch, validation)
    primary.get_profile_files.return_value = []
    primary.export_openvpn_client_profiles_archive.return_value = b"ovpn-profiles"

    vpn_state_sync.sync_openvpn_pki_from_primary(primary, replica, client_name="alice")

    primary.export_openvpn_client_profiles_archive.assert_called_once()
    replica.import_openvpn_client_profiles_archive.assert_called_once_with(b"ovpn-profiles")
    replica.write_profile_file.assert_not_called()


def test_full_openvpn_sync_drops_the_full_profile_validation(monkeypatch):
    validation = MagicMock(return_value=ProfileValidationResult(ready=True, issues=()))
    primary, replica = _incremental_adapters(monkeypatch, validation)
    primary.export_openvpn_client_profiles_archive.return_value = b"ovpn-profiles"

    vpn_state_sync.sync_openvpn_pki_from_primary(primary, replica)

    validation.assert_not_called()
    replica.import_openvpn_client_profiles_archive.assert_called_once_with(b"ovpn-profiles")


def test_sync_vpn_crypto_forwards_the_client_name_to_openvpn(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        vpn_state_sync,
        "sync_openvpn_pki_from_primary",
        lambda *_args, **kwargs: calls.append(kwargs),
    )

    vpn_state_sync.sync_vpn_crypto_from_primary(
        MagicMock(), MagicMock(), VpnType.openvpn, client_name="alice"
    )

    assert calls[0]["client_name"] == "alice"


def test_crypto_replication_passes_the_client_name_for_openvpn(monkeypatch):
    config = SimpleNamespace(client_name="alice", vpn_type=VpnType.openvpn)
    group = SimpleNamespace(id=7, sync_status=SyncStatus.synced, last_sync_error=None)
    replica = SimpleNamespace(id=2, name="replica", openvpn_multihome=False)
    monkeypatch.setattr("app.services.node_sync.replicate._primary_adapter", lambda _db, _g: MagicMock())
    monkeypatch.setattr("app.services.node_manager.get_adapter_for_node", lambda _node: MagicMock())
    monkeypatch.setattr("app.services.node_sync.groups.get_replica_nodes", lambda _db, _g: [replica])
    monkeypatch.setattr("app.services.node_sync.group_status.group_is_pending", lambda _db, _g: False)
    calls: list[dict] = []
    monkeypatch.setattr(
        vpn_state_sync,
        "sync_vpn_crypto_from_primary",
        lambda *_args, **kwargs: calls.append(kwargs),
    )

    vpn_state_sync.replicate_primary_crypto_to_replicas(MagicMock(), group, config)

    assert calls[0]["client_name"] == "alice"
