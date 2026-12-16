from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.models import SyncStatus
from app.services.node_http_gate import NodeHttpBusy
from app.services.node_link_errors import CODE_BUSY, link_error_detail
from app.services.node_sync import push_full
from app.services.node_sync.vpn_state_sync import Awg2NotInstalledError
from app.services.openvpn_pki import ProfileValidationResult


def _make_node(node_id: int, name: str) -> MagicMock:
    node = MagicMock()
    node.id = node_id
    node.name = name
    return node


def _make_group(*, primary_id: int = 1, replica_ids: list[int] | None = None) -> MagicMock:
    group = MagicMock()
    group.id = 10
    group.primary_node_id = primary_id
    group.replica_node_ids = replica_ids or [2, 3, 4]
    group.sync_mode = "auto"
    group.sync_status = SyncStatus.pending
    group.last_sync_error = None
    group.last_sync_at = None
    return group


def _successful_replica_adapter():
    adapter = MagicMock()
    adapter.restore_antizapret_backup.return_value = {"detail": "ok", "ha_replica": True}
    adapter.apply_wireguard_runtime.return_value = {"success": True, "synced": ["antizapret", "vpn"]}
    return adapter


def _ready_profile_validation() -> ProfileValidationResult:
    return ProfileValidationResult(ready=True, issues=())


def _run_push_full(*args, **kwargs):
    """Skip live link preflight — these unit tests mock adapters, not node health."""
    with patch.object(push_full, "preflight_push_full_links", return_value=[]):
        return push_full.run_push_full(*args, **kwargs)


def test_push_full_continue_on_error_processes_all_replicas():
    group = _make_group(replica_ids=[2, 3, 4])
    primary = _make_node(1, "primary-1")
    replica_ok_1 = _make_node(2, "replica-ok-1")
    replica_fail = _make_node(3, "replica-fail")
    replica_ok_2 = _make_node(4, "replica-ok-2")
    admin = MagicMock()

    db = MagicMock()

    def fake_get(model, node_id):
        return {
            1: primary,
            2: replica_ok_1,
            3: replica_fail,
            4: replica_ok_2,
        }.get(node_id)

    db.get.side_effect = fake_get
    db.query.return_value.filter.return_value.first.return_value = admin

    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive-bytes"

    adapter_ok_1 = _successful_replica_adapter()
    adapter_ok_2 = _successful_replica_adapter()
    adapter_fail = MagicMock()
    adapter_fail.restore_antizapret_backup.side_effect = RuntimeError("restore failed")

    adapters = {
        1: primary_adapter,
        2: adapter_ok_1,
        3: adapter_fail,
        4: adapter_ok_2,
    }

    copy_profiles = MagicMock()
    prune_mock = MagicMock(return_value={"success": True, "removed_ovpn": [], "removed_wg": [], "errors": []})

    with patch.object(push_full, "validate_sync_group_payload", return_value=[]):
        with patch.object(push_full, "parse_replica_node_ids", return_value=[2, 3, 4]):
            with patch.object(push_full, "get_adapter_for_node", side_effect=lambda node: adapters[node.id]):
                with patch.object(push_full, "read_primary_host_settings", return_value={}):
                    with patch.object(push_full, "copy_openvpn_profiles_from_primary", copy_profiles):
                        with patch.object(
                            push_full,
                            "validate_all_openvpn_profiles",
                            return_value=_ready_profile_validation(),
                        ):
                            with patch.object(push_full, "prune_replica_vpn_clients", prune_mock):
                                with patch.object(
                                    push_full,
                                    "restart_all_openvpn_servers",
                                    return_value={"restarted": [], "failed": [], "skipped": [], "success": True},
                                ):
                                    with patch.object(push_full, "import_clients_from_disk"):
                                        with patch.object(push_full, "copy_access_policies_from_node"):
                                            with patch.object(push_full, "collect_traffic_snapshot_for_node"):
                                                with patch.object(push_full, "is_auto_sync_enabled", return_value=True):
                                                    with patch.object(
                                                        push_full,
                                                        "link_shadow_configs_for_group",
                                                        return_value={"linked": [], "conflicts": [], "orphan_replica": []},
                                                    ) as link_shadow:
                                                        result = _run_push_full(db, group, auto_verify=False)

    assert len(result["restored"]) == 2
    assert {item["node_id"] for item in result["restored"]} == {2, 4}
    assert len(result["failed"]) == 1
    assert result["failed"][0]["node_id"] == 3
    assert "restore failed" in result["failed"][0]["error"]
    assert result["success"] is False
    # Успешно восстановленные реплики линкуются даже при падении другой.
    link_shadow.assert_called_once_with(db, group, only_replica_ids={2, 4})
    assert copy_profiles.call_count == 2
    assert prune_mock.call_count == 2
    for adapter in (adapter_ok_1, adapter_ok_2):
        adapter.restore_antizapret_backup.assert_called_once()
        assert adapter.restore_antizapret_backup.call_args.kwargs.get("ha_replica") is True


def test_push_full_uses_ha_restore_and_prune():
    group = _make_group(replica_ids=[2])
    primary = _make_node(1, "primary-1")
    replica = _make_node(2, "replica-1")
    admin = MagicMock()

    db = MagicMock()
    db.get.side_effect = lambda model, node_id: {1: primary, 2: replica}.get(node_id)
    db.query.return_value.filter.return_value.first.return_value = admin

    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive-bytes"
    replica_adapter = _successful_replica_adapter()

    copy_profiles = MagicMock()
    prune_mock = MagicMock(
        return_value={
            "success": True,
            "removed_ovpn": ["orphan-ovpn"],
            "removed_wg": [],
            "errors": [],
        }
    )

    with patch.object(push_full, "validate_sync_group_payload", return_value=[]):
        with patch.object(push_full, "parse_replica_node_ids", return_value=[2]):
            with patch.object(
                push_full,
                "get_adapter_for_node",
                side_effect=lambda node: primary_adapter if node.id == 1 else replica_adapter,
            ):
                with patch.object(push_full, "read_primary_host_settings", return_value={}):
                    with patch.object(push_full, "copy_openvpn_profiles_from_primary", copy_profiles):
                        with patch.object(
                            push_full,
                            "validate_all_openvpn_profiles",
                            return_value=_ready_profile_validation(),
                        ):
                            with patch.object(push_full, "prune_replica_vpn_clients", prune_mock):
                                with patch.object(
                                    push_full,
                                    "restart_all_openvpn_servers",
                                    return_value={"restarted": ["openvpn-server@vpn-udp"], "failed": [], "skipped": [], "success": True},
                                ):
                                    with patch.object(push_full, "import_clients_from_disk"):
                                        with patch.object(push_full, "copy_access_policies_from_node"):
                                            with patch.object(push_full, "collect_traffic_snapshot_for_node"):
                                                with patch.object(push_full, "is_auto_sync_enabled", return_value=False):
                                                    with patch.object(push_full, "link_primary_configs_to_group"):
                                                        result = _run_push_full(db, group, auto_verify=False)

    replica_adapter.restore_antizapret_backup.assert_called_once()
    assert replica_adapter.restore_antizapret_backup.call_args.kwargs.get("ha_replica") is True
    copy_profiles.assert_called_once_with(primary_adapter, replica_adapter)
    prune_mock.assert_called_once_with(primary_adapter, replica_adapter)
    assert result["replica_prune"][0]["removed_ovpn"] == ["orphan-ovpn"]
    assert result["success"] is True


def _run_single_replica_push(
    *,
    primary_adapter,
    replica_adapter,
    awg2_sync=None,
    copy_policies=None,
    reapply=None,
):
    copy_policies = MagicMock() if copy_policies is None else copy_policies
    reapply = MagicMock() if reapply is None else reapply
    group = _make_group(replica_ids=[2])
    primary = _make_node(1, "primary-1")
    replica = _make_node(2, "replica-1")
    admin = MagicMock()
    db = MagicMock()
    db.get.side_effect = lambda model, node_id: {1: primary, 2: replica}.get(node_id)
    db.query.return_value.filter.return_value.first.return_value = admin

    extra = {}
    if awg2_sync is not None:
        extra["sync"] = patch.object(push_full, "sync_amneziawg2_state_from_primary", awg2_sync)

    with patch.object(push_full, "validate_sync_group_payload", return_value=[]):
        with patch.object(push_full, "parse_replica_node_ids", return_value=[2]):
            with patch.object(
                push_full,
                "get_adapter_for_node",
                side_effect=lambda node: primary_adapter if node.id == 1 else replica_adapter,
            ):
                with patch.object(push_full, "read_primary_host_settings", return_value={}):
                    with patch.object(push_full, "copy_openvpn_profiles_from_primary"):
                        with patch.object(
                            push_full,
                            "validate_all_openvpn_profiles",
                            return_value=_ready_profile_validation(),
                        ):
                            with patch.object(
                                push_full,
                                "prune_replica_vpn_clients",
                                MagicMock(return_value={"success": True, "removed_ovpn": [], "removed_wg": [], "errors": []}),
                            ):
                                with patch.object(
                                    push_full,
                                    "restart_all_openvpn_servers",
                                    return_value={"restarted": [], "failed": [], "skipped": [], "success": True},
                                ):
                                    with patch.object(push_full, "import_clients_from_disk"):
                                        with patch.object(push_full, "copy_access_policies_from_node", copy_policies), \
                                                patch.object(push_full, "reapply_blocked_runtime_policies", reapply):
                                            with patch.object(push_full, "collect_traffic_snapshot_for_node"):
                                                with patch.object(push_full, "is_auto_sync_enabled", return_value=False):
                                                    with patch.object(push_full, "link_primary_configs_to_group"):
                                                        if awg2_sync is not None:
                                                            with extra["sync"]:
                                                                return _run_push_full(db, group, auto_verify=False)
                                                        return _run_push_full(db, group, auto_verify=False)


def test_push_full_reapplies_runtime_blocks_after_copying_policies():
    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive-bytes"
    primary_adapter.get_awg2_health.return_value = {"installed": True}
    replica_adapter = _successful_replica_adapter()
    order = MagicMock()
    copy_policies = MagicMock()
    reapply = MagicMock()
    order.attach_mock(copy_policies, "copy")
    order.attach_mock(reapply, "reapply")

    result = _run_single_replica_push(
        primary_adapter=primary_adapter,
        replica_adapter=replica_adapter,
        awg2_sync=MagicMock(),
        copy_policies=copy_policies,
        reapply=reapply,
    )

    assert result["success"] is True
    assert [c[0] for c in order.mock_calls] == ["copy", "reapply"]
    assert reapply.call_args.args[2] is replica_adapter
    assert reapply.call_args.kwargs == {"awg2": True}


def test_push_full_reblocks_wireguard_when_later_step_fails():
    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive-bytes"
    primary_adapter.get_awg2_health.return_value = {"installed": True}
    replica_adapter = _successful_replica_adapter()
    reapply = MagicMock()

    result = _run_single_replica_push(
        primary_adapter=primary_adapter,
        replica_adapter=replica_adapter,
        awg2_sync=MagicMock(side_effect=Awg2NotInstalledError("AZ-AWG2 не установлен на replica")),
        reapply=reapply,
    )

    assert result["success"] is False
    reapply.assert_called_once()
    assert reapply.call_args.args[2] is replica_adapter
    assert reapply.call_args.kwargs == {"awg2": False}


def _awg2_primary_adapter() -> MagicMock:
    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive-bytes"
    primary_adapter.get_awg2_health.return_value = {"installed": True}
    return primary_adapter


def test_push_full_reblocks_awg2_when_step_after_awg2_sync_fails():
    replica_adapter = _successful_replica_adapter()
    reapply = MagicMock()

    result = _run_single_replica_push(
        primary_adapter=_awg2_primary_adapter(),
        replica_adapter=replica_adapter,
        awg2_sync=MagicMock(),
        copy_policies=MagicMock(side_effect=RuntimeError("database is locked")),
        reapply=reapply,
    )

    assert result["failed"][0]["failed_step"] == "access_policies"
    reapply.assert_called_once()
    assert reapply.call_args.args[2] is replica_adapter
    assert reapply.call_args.kwargs == {"awg2": True}


def test_push_full_reblocks_awg2_when_awg2_sync_fails_after_import():
    reapply = MagicMock()

    result = _run_single_replica_push(
        primary_adapter=_awg2_primary_adapter(),
        replica_adapter=_successful_replica_adapter(),
        awg2_sync=MagicMock(side_effect=RuntimeError("apply_awg2_runtime: agent timeout")),
        reapply=reapply,
    )

    assert result["failed"][0]["failed_step"] == "sync_awg2"
    reapply.assert_called_once()
    assert reapply.call_args.kwargs == {"awg2": True}


def test_push_full_without_awg2_on_primary_reblocks_only_wireguard():
    primary_adapter = _awg2_primary_adapter()
    primary_adapter.get_awg2_health.return_value = {"installed": False}
    reapply = MagicMock()

    _run_single_replica_push(
        primary_adapter=primary_adapter,
        replica_adapter=_successful_replica_adapter(),
        copy_policies=MagicMock(side_effect=RuntimeError("database is locked")),
        reapply=reapply,
    )

    assert reapply.call_args.kwargs == {"awg2": False}


def test_push_full_does_not_retry_failed_reblock():
    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive-bytes"
    primary_adapter.get_awg2_health.return_value = {"installed": False}
    reapply = MagicMock(side_effect=RuntimeError("wg set peer failed"))

    result = _run_single_replica_push(
        primary_adapter=primary_adapter,
        replica_adapter=_successful_replica_adapter(),
        reapply=reapply,
    )

    assert result["success"] is False
    reapply.assert_called_once()


def test_push_full_syncs_awg2_when_primary_has_layer():
    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive-bytes"
    primary_adapter.get_awg2_health.return_value = {"installed": True}
    replica_adapter = _successful_replica_adapter()
    sync = MagicMock()

    result = _run_single_replica_push(
        primary_adapter=primary_adapter,
        replica_adapter=replica_adapter,
        awg2_sync=sync,
    )

    assert result["success"] is True
    sync.assert_called_once()
    assert sync.call_args.args[0] is primary_adapter
    assert sync.call_args.args[1] is replica_adapter


def test_push_full_skips_awg2_when_layer_missing():
    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive-bytes"
    primary_adapter.get_awg2_health.return_value = {"installed": False}
    replica_adapter = _successful_replica_adapter()
    sync = MagicMock()

    result = _run_single_replica_push(
        primary_adapter=primary_adapter,
        replica_adapter=replica_adapter,
        awg2_sync=sync,
    )

    assert result["success"] is True
    sync.assert_not_called()


def test_push_full_failed_later_replica_is_not_also_in_restored():
    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive-bytes"
    primary_adapter.get_awg2_health.return_value = {"installed": False}
    replica_adapter = _successful_replica_adapter()
    reapply = MagicMock(side_effect=RuntimeError("reblock boom"))

    result = _run_single_replica_push(
        primary_adapter=primary_adapter,
        replica_adapter=replica_adapter,
        reapply=reapply,
    )

    assert result["success"] is False
    assert result["restored"] == []
    assert len(result["failed"]) == 1
    assert result["failed"][0]["node_id"] == 2
    assert result["failed"][0]["failed_step"] == "reblock"
    assert "reblock boom" in result["failed"][0]["error"]


def test_push_full_fails_when_profile_copy_raises():
    group = _make_group(replica_ids=[2])
    primary = _make_node(1, "primary-1")
    replica = _make_node(2, "replica-1")
    admin = MagicMock()

    db = MagicMock()
    db.get.side_effect = lambda model, node_id: {1: primary, 2: replica}.get(node_id)
    db.query.return_value.filter.return_value.first.return_value = admin

    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {"archive_name": "b.tar.gz", "archive_path": "/tmp/b.tar.gz"}
    primary_adapter.download_antizapret_backup.return_value = b"bytes"
    replica_adapter = _successful_replica_adapter()

    with patch.object(push_full, "validate_sync_group_payload", return_value=[]):
        with patch.object(push_full, "parse_replica_node_ids", return_value=[2]):
            with patch.object(
                push_full,
                "get_adapter_for_node",
                side_effect=lambda node: primary_adapter if node.id == 1 else replica_adapter,
            ):
                with patch.object(push_full, "read_primary_host_settings", return_value={}):
                    with patch.object(
                        push_full,
                        "copy_openvpn_profiles_from_primary",
                        MagicMock(side_effect=RuntimeError("profile copy failed")),
                    ):
                        with patch.object(push_full, "is_auto_sync_enabled", return_value=False):
                            result = _run_push_full(db, group, auto_verify=False)

    assert result["success"] is False
    assert len(result["failed"]) == 1
    assert "profile copy failed" in result["failed"][0]["error"]


def test_push_full_fails_when_replica_profile_certs_invalid():
    from app.services.openvpn_pki import ProfileCertIssue

    group = _make_group(replica_ids=[2])
    primary = _make_node(1, "primary-1")
    replica = _make_node(2, "replica-1")
    admin = MagicMock()

    db = MagicMock()
    db.get.side_effect = lambda model, node_id: {1: primary, 2: replica}.get(node_id)
    db.query.return_value.filter.return_value.first.return_value = admin

    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive-bytes"
    replica_adapter = _successful_replica_adapter()

    bad_validation = ProfileValidationResult(
        ready=False,
        issues=(
            ProfileCertIssue(
                client_name="client-a",
                path="/tmp/a.ovpn",
                filename="a.ovpn",
                serial_hex="AA",
                status="revoked",
            ),
        ),
    )

    with patch.object(push_full, "validate_sync_group_payload", return_value=[]):
        with patch.object(push_full, "parse_replica_node_ids", return_value=[2]):
            with patch.object(
                push_full,
                "get_adapter_for_node",
                side_effect=lambda node: primary_adapter if node.id == 1 else replica_adapter,
            ):
                with patch.object(push_full, "read_primary_host_settings", return_value={}):
                    with patch.object(push_full, "copy_openvpn_profiles_from_primary"):
                        with patch.object(
                            push_full,
                            "validate_all_openvpn_profiles",
                            return_value=bad_validation,
                        ):
                            with patch.object(push_full, "is_auto_sync_enabled", return_value=False):
                                result = _run_push_full(db, group, auto_verify=False)

    assert result["success"] is False
    assert "client-a:revoked" in result["failed"][0]["error"]
    assert "После копии .ovpn" in result["failed"][0]["error"]


def test_local_primary_archive_reaches_replica_as_a_path(tmp_path):
    from app.services.antizapret import AntiZapretService
    from app.services.node_adapter import LocalNodeAdapter

    archive = tmp_path / "backup-1.2.3.4.tar.gz"
    archive.write_bytes(b"archive-payload")
    primary_adapter = LocalNodeAdapter(AntiZapretService(base_path=tmp_path))
    download = MagicMock(side_effect=AssertionError("локальный архив не копируется"))
    replica_adapter = _successful_replica_adapter()

    with patch.object(
        primary_adapter,
        "create_antizapret_backup",
        return_value={"archive_name": archive.name, "archive_path": str(archive)},
    ), patch.object(primary_adapter, "download_antizapret_backup", download):
        result = _run_single_replica_push(primary_adapter=primary_adapter, replica_adapter=replica_adapter)

    assert result["success"] is True
    download.assert_not_called()
    args = replica_adapter.restore_antizapret_backup.call_args.args
    assert args == (str(archive), archive.name)
    assert replica_adapter.restore_antizapret_backup.call_args.kwargs == {"ha_replica": True}


def test_remote_primary_archive_is_streamed_and_cleaned_up():
    from pathlib import Path

    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/root/backup.tar.gz",
    }
    streamed: dict[str, object] = {}

    def fake_download_to(path, archive_name):
        streamed["path"] = Path(path)
        streamed["archive_name"] = archive_name
        Path(path).write_bytes(b"archive-payload")
        return Path(path)

    primary_adapter.download_antizapret_backup_to.side_effect = fake_download_to
    replica_adapter = _successful_replica_adapter()

    result = _run_single_replica_push(primary_adapter=primary_adapter, replica_adapter=replica_adapter)

    assert result["success"] is True
    assert streamed["archive_name"] == "backup.tar.gz"
    assert replica_adapter.restore_antizapret_backup.call_args.args[0] == str(streamed["path"])
    primary_adapter.download_antizapret_backup.assert_not_called()
    assert not streamed["path"].exists()


# --- preflight: busy is retryable, offline still blocks (nodes-02-F12) -------


def _preflight_env(monkeypatch, health):
    node = _make_node(1, "primary")
    db = MagicMock()
    db.get.return_value = node
    group = _make_group(primary_id=1)
    group.replica_node_ids = "[]"

    def fake_health(_node):
        if isinstance(health, Exception):
            raise health
        return health

    monkeypatch.setattr("app.services.node_manager.check_node_health", fake_health)
    return db, group


def test_preflight_busy_agent_returns_retryable_blocker(monkeypatch):
    """A held per-node slot must reach the admin as «повторите позже», not a raw exception."""
    db, group = _preflight_env(monkeypatch, NodeHttpBusy("127.0.0.1:9100"))

    blockers = push_full.preflight_push_full_links(db, group)

    assert [item["code"] for item in blockers] == [CODE_BUSY]
    assert "повторите" in blockers[0]["hint"].lower()
    assert blockers[0]["node_name"] == "primary"


def test_preflight_agent_busy_http_error_returns_retryable_blocker(monkeypatch):
    """The agent's own 503 node_busy is re-raised by check_node_health and must not abort Setup."""
    exc = HTTPException(status_code=503, detail=link_error_detail(CODE_BUSY, "Агент узла занят другой операцией"))
    db, group = _preflight_env(monkeypatch, exc)

    blockers = push_full.preflight_push_full_links(db, group)

    assert [item["code"] for item in blockers] == [CODE_BUSY]


def test_preflight_offline_node_still_blocks_push_full(monkeypatch):
    health = {
        "status": "offline",
        "link_error": {"code": "node_timeout", "message": "Таймаут", "hint": "Проверьте сеть"},
    }
    db, group = _preflight_env(monkeypatch, health)

    blockers = push_full.preflight_push_full_links(db, group)

    assert [item["code"] for item in blockers] == ["node_timeout"]


def test_preflight_unexpected_http_error_still_aborts(monkeypatch):
    db, group = _preflight_env(monkeypatch, HTTPException(status_code=502, detail="agent exploded"))

    with pytest.raises(HTTPException):
        push_full.preflight_push_full_links(db, group)

