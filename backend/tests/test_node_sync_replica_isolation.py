"""One unreachable replica must not stop HA replication to the other replicas.

``get_adapter_for_node`` opens the SSH tunnel for ``transport=ssh`` nodes and
raises for a missing API key, so it has to fail per replica like any other call.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.models import SyncStatus, VpnType
from app.services.node_sync import (
    antizapret_sync,
    client_ops_sync,
    client_sync,
    policy_sync,
    provider_sync,
    push_full,
    replicate,
    shared_domain,
    verify,
    vpn_state_sync,
)
from app.services.openvpn_pki import ProfileValidationResult

_DOWN_ERROR = "SSH-туннель к replica-down не поднялся"


def _node(node_id: int, name: str) -> MagicMock:
    node = MagicMock()
    node.id = node_id
    node.name = name
    node.openvpn_multihome = False
    node.openvpn_remote_hosts = None
    return node


def _group(replica_ids: list[int]) -> MagicMock:
    group = MagicMock()
    group.id = 10
    group.primary_node_id = 1
    group.replica_node_ids = replica_ids
    group.sync_mode = "auto"
    group.shared_domain = "vpn.example.com"
    group.shared_domain_wireguard = None
    group.last_verify_result = None
    return group


class _Cluster:
    """Primary 1, unreachable replica 2 listed first, healthy replica 3."""

    def __init__(self) -> None:
        self.primary = _node(1, "primary")
        self.down = _node(2, "replica-down")
        self.up = _node(3, "replica-up")
        self.nodes = {1: self.primary, 2: self.down, 3: self.up}
        self.primary_adapter = MagicMock(name="primary_adapter")
        self.up_adapter = MagicMock(name="up_adapter")
        self.group = _group([2, 3])
        self.db = MagicMock()
        self.db.get.side_effect = lambda _model, node_id: self.nodes.get(node_id)
        self.db.query.return_value.filter.return_value.first.return_value = None

    def adapter_for(self, node):
        if node.id == self.down.id:
            raise RuntimeError(_DOWN_ERROR)
        if node.id == self.primary.id:
            return self.primary_adapter
        return self.up_adapter

    def replicas(self, _db=None, _group=None):
        return [self.down, self.up]


_MODULES = (
    antizapret_sync,
    client_ops_sync,
    client_sync,
    policy_sync,
    provider_sync,
    push_full,
    replicate,
    shared_domain,
    verify,
    vpn_state_sync,
)


@pytest.fixture
def cluster(monkeypatch) -> _Cluster:
    import app.services.node_manager as node_manager
    import app.services.node_sync.groups as groups

    c = _Cluster()
    for module in (*_MODULES, node_manager):
        if hasattr(module, "get_adapter_for_node"):
            monkeypatch.setattr(module, "get_adapter_for_node", c.adapter_for)
    for module in (*_MODULES, groups):
        if hasattr(module, "get_replica_nodes"):
            monkeypatch.setattr(module, "get_replica_nodes", c.replicas)
    monkeypatch.setattr(replicate, "_primary_adapter", lambda _db, _group: c.primary_adapter)
    return c


def _error_ids(errors) -> list[int]:
    return [entry["node_id"] for entry in errors]


def _success_ids(successes) -> list[int]:
    return [entry["node_id"] for entry in successes]


def _primary_config(vpn_type: VpnType = VpnType.wireguard) -> MagicMock:
    config = MagicMock()
    config.id = 100
    config.client_name = "alice"
    config.vpn_type = vpn_type
    return config


def _shadow(node_id: int, vpn_type: VpnType) -> MagicMock:
    shadow = MagicMock()
    shadow.node_id = node_id
    shadow.id = 200 + node_id
    shadow.vpn_type = vpn_type
    return shadow


def test_client_create_reaches_healthy_replica(cluster, monkeypatch):
    sync = MagicMock()
    monkeypatch.setattr(replicate, "sync_vpn_crypto_from_primary", sync)

    result = replicate._handle_client_create(cluster.db, cluster.group, {"primary_config": _primary_config()})

    assert _error_ids(result.errors) == [2]
    assert _DOWN_ERROR in result.errors[0]["error"]
    assert _success_ids(result.successes) == [3]
    assert sync.call_args.args[1] is cluster.up_adapter


def _delete_on_replicas(cluster, monkeypatch, vpn_type: VpnType) -> tuple[dict, MagicMock]:
    """Run the delete job; returns its result and the shadow cleanup mock."""
    cleanup = MagicMock()
    monkeypatch.setattr(client_sync, "_delete_replica_shadow_and_policy", cleanup)
    monkeypatch.setattr(client_sync, "forget_deleted_openvpn_client", MagicMock())
    monkeypatch.setattr(client_sync, "finalize_replicate_outcome", MagicMock())
    result = client_sync._sync_delete_to_replicas_disk(
        cluster.db, cluster.group, node_id=1, client_name="alice", vpn_type=vpn_type
    )
    return result, cleanup


def test_client_delete_reaches_healthy_replica(cluster, monkeypatch):
    monkeypatch.setattr(client_sync, "sync_vpn_crypto_from_primary", MagicMock())

    result, cleanup = _delete_on_replicas(cluster, monkeypatch, VpnType.wireguard)

    assert _error_ids(result["errors"]) == [2]
    assert _success_ids(result["successes"]) == [3]
    assert [call.args[1].id for call in cleanup.call_args_list] == [3]


@pytest.mark.parametrize("with_shadows", [True, False])
def test_client_renew_cert_reaches_healthy_replica(cluster, monkeypatch, with_shadows):
    shadows = [_shadow(2, VpnType.openvpn), _shadow(3, VpnType.openvpn)] if with_shadows else []
    monkeypatch.setattr(replicate, "get_shadow_configs", lambda *_: shadows)
    sync = MagicMock()
    monkeypatch.setattr(replicate, "sync_vpn_crypto_from_primary", sync)

    result = replicate._handle_client_renew_cert(
        cluster.db,
        cluster.group,
        {"primary_config": _primary_config(VpnType.openvpn), "cert_expire_days": 365},
    )

    assert _error_ids(result.errors) == [2]
    assert _success_ids(result.successes) == [3]
    sync.assert_called_once()
    assert sync.call_args.args[1] is cluster.up_adapter


def test_openvpn_disconnect_reaches_healthy_replica(cluster, monkeypatch):
    def disconnect(_db, node, _client, **_kwargs):
        cluster.adapter_for(node)
        return {"success": True}

    apply = MagicMock(side_effect=disconnect)
    monkeypatch.setattr(client_ops_sync, "apply_openvpn_disconnect_on_node", apply)
    monkeypatch.setattr(client_ops_sync, "is_auto_sync_enabled", lambda _group: True)
    monkeypatch.setattr(client_ops_sync, "finalize_replicate_outcome", MagicMock())

    result = client_ops_sync.replicate_openvpn_disconnect(cluster.db, cluster.group, "alice")

    assert _error_ids(result.errors) == [2]
    assert _success_ids(result.successes) == [3]


def test_policy_op_reaches_healthy_replica(cluster, monkeypatch):
    shadows = [_shadow(2, VpnType.wireguard), _shadow(3, VpnType.wireguard)]
    monkeypatch.setattr(policy_sync, "get_shadow_configs", lambda *_: shadows)
    monkeypatch.setattr(policy_sync, "is_auto_sync_enabled", lambda _group: True)
    monkeypatch.setattr(
        policy_sync, "get_settings", lambda: MagicMock(node_sync_auto_replicate_policies=True)
    )
    service = MagicMock()
    monkeypatch.setattr(policy_sync, "_policy_service", service)
    monkeypatch.setattr(policy_sync, "_apply_policy_op", MagicMock())
    monkeypatch.setattr(policy_sync, "finalize_replicate_outcome", MagicMock())

    result = policy_sync.replicate_policy_op(cluster.db, cluster.group, _primary_config(), "block_permanent")

    assert _error_ids(result["errors"]) == [2]
    assert _success_ids(result["applied"]) == [3]
    assert service.call_args.args[2] is cluster.up_adapter


def test_verify_reports_unreachable_replica_and_checks_the_rest(cluster, monkeypatch):
    for adapter in (cluster.primary_adapter, cluster.up_adapter):
        adapter.list_openvpn_clients.return_value = ["alice"]
        adapter.list_wireguard_clients.return_value = []
        adapter.get_antizapret_fingerprints.return_value = {}
        adapter.get_config_file_fingerprints.return_value = {}
    monkeypatch.setattr(verify, "_refresh_node_online", lambda _db, _node: True)
    monkeypatch.setattr(
        verify, "validate_all_openvpn_profiles", lambda _adapter, client_names=None: ProfileValidationResult(ready=True, issues=())
    )

    result = verify.verify_sync_group(cluster.db, cluster.group)

    assert result["ready"] is False
    down, up = result["replicas"]
    assert down["node_id"] == 2
    assert down["online"] is False
    assert down["mismatches"][0]["kind"] == "node_status"
    assert _DOWN_ERROR in down["mismatches"][0]["detail"]
    assert up == {"node_id": 3, "node_name": "replica-up", "online": True, "mismatches": []}


def test_shared_domain_apply_continues_after_unreachable_replica(cluster, monkeypatch):
    for adapter in (cluster.primary_adapter, cluster.up_adapter):
        adapter.apply_config_changes.return_value = "doall ok"
        adapter.recreate_profiles.return_value = "recreate ok"
    group = cluster.group
    monkeypatch.setattr(
        shared_domain, "get_member_nodes", lambda _db, _group: [cluster.primary, cluster.down, cluster.up]
    )
    copy_profiles = MagicMock()
    monkeypatch.setattr(shared_domain, "copy_openvpn_profiles_from_primary", copy_profiles)
    monkeypatch.setattr(
        shared_domain,
        "restart_all_openvpn_servers",
        lambda _adapter: {"restarted": [], "failed": [], "skipped": [], "success": True},
    )

    result = shared_domain.apply_shared_domain_to_members(cluster.db, group)

    assert [(e["node_id"], e["stage"]) for e in result["errors"]] == [(2, "setup"), (2, "apply")]
    assert _success_ids(result["applied"]) == [1, 3]
    copy_profiles.assert_called_once_with(cluster.primary_adapter, cluster.up_adapter)


def test_verify_primary_endpoint_failure_returns_result_instead_of_raising(cluster, monkeypatch):
    cluster.primary_adapter.list_openvpn_clients.side_effect = HTTPException(
        status_code=503, detail="агент занят другим запросом"
    )
    monkeypatch.setattr(verify, "_refresh_node_online", lambda _db, _node: True)

    result = verify.verify_sync_group(cluster.db, cluster.group)

    assert result["ready"] is False
    assert result["replicas"] == []
    assert result["summary"]
    assert json.loads(cluster.group.last_verify_result)["ready"] is False
    cluster.db.commit.assert_called()


def test_verify_busy_health_probe_becomes_a_result(cluster, monkeypatch):
    from app.services.node_http_gate import NodeHttpBusy

    cluster.db.get.side_effect = lambda _model, node_id: cluster.primary if node_id == 1 else cluster.up

    def refresh(_db, node):
        if node.id == 1:
            raise NodeHttpBusy("127.0.0.1:9100")
        return True

    monkeypatch.setattr(verify, "_refresh_node_online", refresh)

    result = verify.verify_sync_group(cluster.db, cluster.group)

    assert result["ready"] is False
    assert result["replicas"] == []
    assert result["summary"]
    assert json.loads(cluster.group.last_verify_result)["ready"] is False


def test_verify_busy_replica_probe_does_not_stop_the_other_replicas(cluster, monkeypatch):
    from app.services.node_http_gate import NodeHttpBusy

    _healthy_adapters(cluster, monkeypatch)

    def refresh(_db, node):
        if node is not None and node.id == 2:
            raise NodeHttpBusy("127.0.0.1:9100")
        return True

    monkeypatch.setattr(verify, "_refresh_node_online", refresh)

    result = verify.verify_sync_group(cluster.db, cluster.group)

    down, up = result["replicas"]
    assert down["online"] is False
    assert down["mismatches"][0]["kind"] == "node_status"
    assert down["mismatches"][0]["detail"]
    assert up["online"] is True
    assert up["mismatches"] == []
    assert result["ready"] is False


def _healthy_adapters(cluster, monkeypatch) -> None:
    for adapter in (cluster.primary_adapter, cluster.up_adapter):
        adapter.list_openvpn_clients.return_value = []
        adapter.list_wireguard_clients.return_value = []
        adapter.parse_wireguard_status.return_value = []
        adapter.get_awg2_health.return_value = {"installed": False}
        adapter.get_antizapret_fingerprints.return_value = {}
        adapter.get_config_file_fingerprints.return_value = {}
    monkeypatch.setattr(verify, "_refresh_node_online", lambda _db, _node: True)
    monkeypatch.setattr(
        verify,
        "validate_all_openvpn_profiles",
        lambda _adapter, client_names=None: ProfileValidationResult(ready=True, issues=()),
    )


class _TxTrackingSession:
    """Session wrapper: ORM use opens a transaction, commit closes it."""

    def __init__(self, inner):
        self._inner = inner
        self.in_tx = False

    def get(self, *args, **kwargs):
        self.in_tx = True
        return self._inner.get(*args, **kwargs)

    def query(self, *args, **kwargs):
        self.in_tx = True
        return self._inner.query(*args, **kwargs)

    def commit(self):
        self.in_tx = False
        return self._inner.commit()

    def __getattr__(self, name):
        return getattr(self._inner, name)


def test_verify_commits_between_node_network_calls(cluster, monkeypatch):
    _healthy_adapters(cluster, monkeypatch)
    db = _TxTrackingSession(cluster.db)
    seen_tx: list[bool] = []

    def adapter_for(node):
        seen_tx.append(db.in_tx)
        return cluster.primary_adapter if node.id == cluster.primary.id else cluster.up_adapter

    for adapter in (cluster.primary_adapter, cluster.up_adapter):
        for name in (
            "list_openvpn_clients",
            "list_wireguard_clients",
            "parse_wireguard_status",
            "get_awg2_health",
            "get_antizapret_settings",
            "get_antizapret_fingerprints",
            "get_config_file_fingerprints",
        ):
            original = getattr(adapter, name)
            setattr(adapter, name, lambda original=original: seen_tx.append(db.in_tx) or original())

    monkeypatch.setattr(verify, "get_adapter_for_node", adapter_for)

    result = verify.verify_sync_group(db, cluster.group)

    assert result["ready"] is True
    assert seen_tx and not any(seen_tx)


def test_verify_equal_config_aggregate_without_replica_detail_is_ready(cluster, monkeypatch):
    _healthy_adapters(cluster, monkeypatch)
    cluster.group.replica_node_ids = [3]
    cluster.primary_adapter.get_antizapret_fingerprints.return_value = {
        "antizapret/config": "aggregate-hash",
        "antizapret/config/include-hosts.txt": "file-hash",
    }
    cluster.up_adapter.get_antizapret_fingerprints.return_value = {"antizapret/config": "aggregate-hash"}

    result = verify.verify_sync_group(cluster.db, cluster.group)

    assert result["ready"] is True
    online_replica = result["replicas"][0]
    assert online_replica["node_id"] == 3
    assert online_replica["mismatches"] == []
    note = result["file_detail_unavailable"][0]
    assert note["node_id"] == 3
    assert note["detail"]


def _reachable_replicas(cluster, monkeypatch) -> None:
    monkeypatch.setattr(replicate, "get_adapter_for_node", lambda _node: cluster.up_adapter)
    monkeypatch.setattr(replicate, "copy_single_client_policy", MagicMock())


def test_client_runtime_failure_is_drift_in_all_client_handlers(cluster, monkeypatch):
    runtime_error = vpn_state_sync.ReplicaRuntimeError("файлы скопированы, runtime не применён")
    monkeypatch.setattr(replicate, "sync_vpn_crypto_from_primary", MagicMock(side_effect=runtime_error))
    shadows = [_shadow(2, VpnType.openvpn), _shadow(3, VpnType.openvpn)]
    monkeypatch.setattr(replicate, "get_shadow_configs", lambda *_: shadows)
    _reachable_replicas(cluster, monkeypatch)

    create = replicate._handle_client_create(
        cluster.db, cluster.group, {"primary_config": _primary_config(VpnType.openvpn)}
    )
    renew = replicate._handle_client_renew_cert(
        cluster.db,
        cluster.group,
        {"primary_config": _primary_config(VpnType.openvpn), "cert_expire_days": 365},
    )

    for result in (create, renew):
        assert result.errors == [], (result.operation, result.errors)
        assert [entry["node_id"] for entry in result.drifts] == [2, 3], result.operation

    monkeypatch.setattr(client_sync, "sync_vpn_crypto_from_primary", MagicMock(side_effect=runtime_error))
    monkeypatch.setattr(client_sync, "get_adapter_for_node", lambda _node: cluster.up_adapter)
    deleted, cleanup = _delete_on_replicas(cluster, monkeypatch, VpnType.openvpn)
    assert deleted["errors"] == []
    assert [entry["node_id"] for entry in deleted["drifts"]] == [2, 3]
    # Файлы на реплике уже без клиента, поэтому его строки в базе тоже уходят.
    assert cleanup.call_count == 2


def test_renew_cert_runtime_failure_sets_group_drift(cluster, monkeypatch):
    runtime_error = vpn_state_sync.ReplicaRuntimeError("файлы скопированы, runtime не применён")
    monkeypatch.setattr(replicate, "sync_vpn_crypto_from_primary", MagicMock(side_effect=runtime_error))
    monkeypatch.setattr(replicate, "get_shadow_configs", lambda *_: [_shadow(2, VpnType.openvpn)])
    monkeypatch.setattr(replicate, "group_is_pending", lambda _db, _group: False)
    monkeypatch.setattr(replicate, "notify_replica_drift", MagicMock())
    _reachable_replicas(cluster, monkeypatch)
    cluster.group.sync_status = SyncStatus.synced

    result = replicate.replicate_to_replicas(
        cluster.db,
        cluster.group,
        replicate.ReplicateOperation.CLIENT_RENEW_CERT,
        {"primary_config": _primary_config(VpnType.openvpn), "cert_expire_days": 365},
    )

    assert result.errors == []
    assert cluster.group.sync_status == SyncStatus.drift


def test_client_create_and_delete_pass_replica_openvpn_multihome(cluster, monkeypatch):
    for node in (cluster.down, cluster.up):
        node.openvpn_multihome = True
    sync_crypto = MagicMock()
    monkeypatch.setattr(replicate, "sync_vpn_crypto_from_primary", sync_crypto)
    monkeypatch.setattr(replicate, "get_shadow_configs", lambda *_: [_shadow(3, VpnType.openvpn)])
    _reachable_replicas(cluster, monkeypatch)

    replicate._handle_client_create(
        cluster.db, cluster.group, {"primary_config": _primary_config(VpnType.openvpn)}
    )
    assert sync_crypto.call_args_list[0].kwargs["openvpn_multihome"] is True

    sync_crypto.reset_mock()
    monkeypatch.setattr(client_sync, "sync_vpn_crypto_from_primary", sync_crypto)
    _delete_on_replicas(cluster, monkeypatch, VpnType.openvpn)
    assert sync_crypto.call_args_list[0].kwargs["openvpn_multihome"] is True


def _push_full_with_replicas(cluster, monkeypatch, replica_order: list[int]):
    cluster.group.replica_node_ids = replica_order
    cluster.primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    cluster.primary_adapter.download_antizapret_backup.return_value = b"archive"
    cluster.primary_adapter.get_awg2_health.return_value = {"installed": False}
    extra_up = _node(4, "replica-up-2")
    extra_adapter = MagicMock(name="extra_up_adapter")
    cluster.nodes[4] = extra_up
    base_adapter_for = cluster.adapter_for

    def adapter_for(node):
        return extra_adapter if node.id == 4 else base_adapter_for(node)

    for adapter in (cluster.up_adapter, extra_adapter):
        adapter.restore_antizapret_backup.return_value = {"detail": "ok", "ha_replica": True}
        adapter.apply_wireguard_runtime.return_value = {"success": True}
    admin = MagicMock()
    cluster.db.query.return_value.filter.return_value.first.return_value = admin

    reblock = MagicMock()
    for name, value in {
        "get_adapter_for_node": adapter_for,
        "preflight_push_full_links": lambda _db, _group: [],
        "validate_sync_group_payload": lambda *_a, **_k: [],
        "parse_replica_node_ids": lambda ids: list(ids),
        "read_primary_host_settings": lambda _adapter: {},
        "copy_openvpn_profiles_from_primary": MagicMock(),
        "validate_all_openvpn_profiles": lambda _adapter: ProfileValidationResult(ready=True, issues=()),
        "prune_replica_vpn_clients": lambda *_a: {"success": True, "errors": []},
        "restart_all_openvpn_servers": lambda _adapter: {
            "restarted": [],
            "failed": [],
            "skipped": [],
            "success": True,
        },
        "import_clients_from_disk": MagicMock(),
        "copy_access_policies_from_node": MagicMock(),
        "collect_traffic_snapshot_for_node": MagicMock(),
        "reapply_blocked_runtime_policies": reblock,
        "is_auto_sync_enabled": lambda _group: True,
    }.items():
        monkeypatch.setattr(push_full, name, value)

    result = push_full.run_push_full(cluster.db, cluster.group, auto_verify=False)
    adapters_by_node = {3: cluster.up_adapter, 4: extra_adapter}
    return result, reblock, adapters_by_node


@pytest.mark.parametrize("replica_order", [[2, 3, 4], [3, 2, 4]])
def test_push_full_continues_after_unreachable_replica(cluster, monkeypatch, replica_order):
    result, reblock, adapters_by_node = _push_full_with_replicas(cluster, monkeypatch, replica_order)

    assert sorted(item["node_id"] for item in result["restored"]) == [3, 4]
    assert [(f["node_id"], f["failed_step"]) for f in result["failed"]] == [(2, "restore_replica")]
    assert _DOWN_ERROR in result["failed"][0]["error"]
    assert result["success"] is False
    for call in reblock.call_args_list:
        node, adapter = call.args[1], call.args[2]
        assert adapters_by_node[node.id] is adapter


@pytest.mark.parametrize("status", [SyncStatus.failed, SyncStatus.drift])
def test_a_client_operation_does_not_clear_an_earlier_failure(cluster, monkeypatch, status):
    monkeypatch.setattr(replicate, "group_is_pending", lambda _db, _group: False)
    cluster.group.sync_status = status
    cluster.group.last_sync_error = "DNS не применён"

    replicate.finalize_replicate_outcome(
        cluster.db,
        cluster.group,
        replicate.ReplicateResult(operation=replicate.ReplicateOperation.CLIENT_CREATE),
    )

    assert (cluster.group.sync_status, cluster.group.last_sync_error) == (status, "DNS не применён")


@pytest.mark.parametrize(
    ("sync_mode", "replica_settings", "expected"),
    [
        ("auto", {"route_all": "y", "torrent_guard": "y"}, ["torrent_guard"]),
        ("auto", {"route_all": "y", "torrent_guard": "n"}, None),
        # An older agent does not report the key: unknown is not a difference.
        ("auto", {"route_all": "y"}, None),
        # The panel does not copy settings in this mode, so they may differ on purpose.
        ("manual_full", {"route_all": "y", "torrent_guard": "y"}, None),
    ],
    ids=["differs", "same", "old-agent", "manual"],
)
def test_verify_compares_the_settings_the_panel_replicates(cluster, sync_mode, replica_settings, expected):
    cluster.group.sync_mode = sync_mode
    env_of = {param["key"]: param["env"] for param in verify.ANTIZAPRET_PARAMS}

    found = verify._setup_settings_mismatch(
        cluster.group, {"route_all": "y", "torrent_guard": "n"}, replica_settings
    )

    assert (found and found["path"].split(",")) == (expected and [env_of[key] for key in expected])
