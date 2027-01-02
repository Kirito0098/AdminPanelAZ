"""Regression tests for the HA/node-sync audit findings (r2)."""

from __future__ import annotations

import asyncio
import fcntl
import json
import threading
import time
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.database as database_module
from app.database import Base
from app.models import (
    BackgroundTask,
    ClientPortalToken,
    ConfigTag,
    Node,
    NodeStatus,
    NodeSyncGroup,
    OpenVpnAccessPolicy,
    SyncStatus,
    User,
    UserRole,
    VpnConfig,
    VpnConfigTagLink,
    VpnType,
    WgAccessPolicy,
)
from app.routers import node_sync as node_sync_router
from app.schemas import NodeSyncGroupCreate, NodeSyncGroupUpdate
from app.services import config_apply_queue, node_manager
from app.services.background_tasks import background_task_service
from app.services.file_editor import EDITABLE_FILES, is_kresd_custom_key
from app.services.node_sync import (
    client_sync,
    group_status,
    groups,
    policy_sync,
    provider_sync,
    push_full,
    reconcile_worker,
    replica_apply,
    replica_copy,
    replicate,
    setup,
    shared_domain,
    shadow_link,
    verify,
)
from app.services.openvpn_pki import ProfileValidationResult
from app.services.openvpn_comparison import OpenVpnBaseline
from app.services.access_policy import AccessPolicyService


@pytest.fixture(autouse=True)
def _no_replica_sync_in_progress(monkeypatch):
    """Reconcile looks for running tasks through the global SessionLocal, i.e. in the panel's real database."""
    monkeypatch.setattr(background_task_service, "find_active_task", lambda *_a, **_k: None)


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


def _node(
    db,
    name: str = "node",
    *,
    host: str | None = None,
    is_local: bool = False,
    status: NodeStatus = NodeStatus.online,
) -> Node:
    node = Node(
        name=name,
        host=host or f"127.0.0.{abs(hash(name)) % 200 + 1}",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=status,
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


def _group(
    db,
    primary: Node,
    replicas: list[Node],
    *,
    sync_mode: str = "auto",
    status: SyncStatus = SyncStatus.synced,
    name: str | None = None,
) -> NodeSyncGroup:
    group = NodeSyncGroup(
        name=name or "g",
        shared_domain="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids=json.dumps([node.id for node in replicas]),
        sync_mode=sync_mode,
        sync_status=status,
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return group


def _adapter(**overrides) -> MagicMock:
    adapter = MagicMock()
    adapter.read_config_file.return_value = ""
    adapter.write_config_file.return_value = None
    adapter.ensure_openvpn_ban_check.return_value = None
    for key, value in overrides.items():
        setattr(adapter, key, value)
    return adapter


def test_try_claim_pending_clears_old_task_id_and_recovery_skips_fresh_claim(db):
    primary = _node(db, "primary")
    group = _group(db, primary, [], status=SyncStatus.synced)
    db.add(BackgroundTask(id="old-task", task_type="node_sync_setup", status="completed"))
    group.last_sync_task_id = "old-task"
    db.commit()

    assert group_status.try_claim_pending(db, group.id) is True
    db.refresh(group)
    assert group.sync_status == SyncStatus.pending
    assert group.last_sync_task_id is None

    assert group_status.recover_stuck_pending_groups(db) == 0
    db.refresh(group)
    assert group.sync_status == SyncStatus.pending


def test_mark_group_sync_failed_respects_pending_and_generation(db):
    primary = _node(db, "primary")
    group = _group(db, primary, [], status=SyncStatus.synced)
    group.last_sync_task_id = "old-task"
    db.commit()

    assert (
        group_status.mark_group_sync_failed(
            db, group.id, "late warning", expected_task_id="new-task"
        )
        is False
    )
    db.refresh(group)
    assert group.sync_status == SyncStatus.synced
    assert group.last_sync_error is None

    group.sync_status = SyncStatus.pending
    group.last_sync_task_id = "new-task"
    db.commit()
    assert (
        group_status.mark_group_sync_failed(
            db,
            group.id,
            "late warning",
            expected_task_id="new-task",
            skip_if_pending=True,
        )
        is False
    )
    db.refresh(group)
    assert group.sync_status == SyncStatus.pending

    assert group_status.mark_group_sync_failed(db, group.id, "real failure") is True
    db.refresh(group)
    assert group.sync_status == SyncStatus.failed
    assert group.last_sync_error == "real failure"


def test_replica_apply_late_warning_does_not_overwrite_newer_sync(db, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica")
    group = _group(db, primary, [replica], status=SyncStatus.synced)
    group.last_sync_task_id = "old-task"
    db.commit()
    factory = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(database_module, "SessionLocal", factory)
    captured: dict = {}

    def fake_enqueue(task_type, task_callable, **kwargs):
        captured["callable"] = task_callable
        return SimpleNamespace(id="replica-task")

    monkeypatch.setattr(background_task_service, "enqueue_background_task", fake_enqueue)
    adapter = MagicMock()
    adapter.get_openvpn_tuning.return_value = {"dco": "off"}
    adapter.apply_dco.side_effect = RuntimeError("late replica warning")
    monkeypatch.setattr(replica_apply, "get_adapter_for_node", lambda _node: adapter)

    replica_apply.enqueue_replica_apply(db, primary.id, "openvpn_dco", {"enabled": True})
    with factory() as fresh:
        g = fresh.get(NodeSyncGroup, group.id)
        g.sync_status = SyncStatus.synced
        g.last_sync_task_id = "new-task"
        g.last_sync_error = None
        fresh.commit()

    result = captured["callable"]()

    adapter.apply_dco.assert_called_once_with(True)
    assert result["success"] is False
    with factory() as fresh:
        assert fresh.get(OpenVpnBaseline, replica.id).values["dco"] == "off"
        g = fresh.get(NodeSyncGroup, group.id)
        assert g.sync_status == SyncStatus.synced
        assert g.last_sync_error is None


def test_replica_apply_warnings_mark_group_failed(db, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica")
    group = _group(db, primary, [replica], status=SyncStatus.synced)
    factory = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(database_module, "SessionLocal", factory)
    captured: dict = {}

    def fake_enqueue(task_type, task_callable, **kwargs):
        captured["callable"] = task_callable
        return SimpleNamespace(id="replica-task")

    monkeypatch.setattr(background_task_service, "enqueue_background_task", fake_enqueue)
    adapter = MagicMock()
    adapter.get_openvpn_tuning.return_value = {"dco": "off"}
    adapter.apply_dco.return_value = {
        "success": True,
        "warnings": ["warn-200"],
        "applied": [{"ok": False, "unit": "u1", "error": "boom"}],
    }
    monkeypatch.setattr(replica_apply, "get_adapter_for_node", lambda _node: adapter)

    replica_apply.enqueue_replica_apply(db, primary.id, "openvpn_dco", {"enabled": True})
    result = captured["callable"]()

    assert result["success"] is False
    with factory() as fresh:
        stored = fresh.get(NodeSyncGroup, group.id)
        assert stored.sync_status == SyncStatus.failed
        assert "warn-200" in (stored.last_sync_error or "")
        assert "boom" in (stored.last_sync_error or "")


def _reconcile_settings(max_failures: int = 3) -> SimpleNamespace:
    return SimpleNamespace(node_sync_auto_heal=True, node_sync_auto_heal_max_failures=max_failures)


def test_reconcile_heal_exception_continues_and_counts(db, tmp_path, monkeypatch):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    group = _group(db, primary, [replica], status=SyncStatus.failed)
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    monkeypatch.setattr(reconcile_worker, "settings", _reconcile_settings())
    drifted = {
        "ready": False,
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
        "summary": "drift",
    }
    monkeypatch.setattr(reconcile_worker, "verify_sync_group", lambda _db, _group: drifted)
    called: list[str] = []

    def failing_crypto(_db, _group):
        called.append("crypto")
        raise RuntimeError("crypto boom")

    def ok_heal(name):
        def _heal(_db, _group, **_kwargs):
            called.append(name)
            return {"success": True, "applied": [], "errors": [], "drifts": []}

        return _heal

    monkeypatch.setattr(reconcile_worker, "heal_crypto_drift", failing_crypto)
    monkeypatch.setattr(reconcile_worker, "heal_config_drift", ok_heal("config"))
    monkeypatch.setattr(reconcile_worker, "heal_antizapret_drift", ok_heal("antizapret"))
    monkeypatch.setattr(reconcile_worker, "heal_policy_drift", ok_heal("policy"))

    drift_item, _stop = reconcile_worker._reconcile_group(db, group)

    assert called == ["crypto", "config", "antizapret", "policy"]
    assert drift_item is not None
    assert drift_item["auto_heal_failures"] == 1
    fresh = db.get(NodeSyncGroup, group.id)
    assert fresh.sync_status == SyncStatus.failed
    assert "crypto boom" in (fresh.last_sync_error or "")


def test_mixed_offline_and_drift_targets_only_online_and_keeps_counter(db, monkeypatch):
    primary = _node(db, "primary")
    online_replica = _node(db, "replica-a")
    offline_replica = _node(db, "replica-b", status=NodeStatus.offline)
    group = _group(db, primary, [online_replica, offline_replica], status=SyncStatus.synced)
    monkeypatch.setattr(reconcile_worker, "settings", _reconcile_settings())
    results = iter(
        [
            {
                "ready": False,
                "replicas": [
                    {
                        "node_id": online_replica.id,
                        "node_name": online_replica.name,
                        "online": True,
                        "mismatches": [{"kind": "wireguard_peers", "only_primary": ["vpn: peer"]}],
                    },
                    {
                        "node_id": offline_replica.id,
                        "node_name": offline_replica.name,
                        "online": False,
                        "mismatches": [{"kind": "node_status", "detail": "offline"}],
                    },
                ],
                "summary": "drift",
            },
            {
                "ready": False,
                "replicas": [
                    {
                        "node_id": offline_replica.id,
                        "node_name": offline_replica.name,
                        "online": False,
                        "mismatches": [{"kind": "node_status", "detail": "offline"}],
                    }
                ],
                "summary": "offline",
            },
        ]
    )
    monkeypatch.setattr(reconcile_worker, "verify_sync_group", lambda _db, _group: next(results))
    seen_replica_ids: list[set[int] | None] = []

    def heal_spy(_db, _group, *, replica_ids=None):
        seen_replica_ids.append(replica_ids)
        return {"success": True, "applied": [online_replica.id], "errors": [], "drifts": []}

    monkeypatch.setattr(reconcile_worker, "heal_crypto_drift", heal_spy)

    drift_item, _stop = reconcile_worker._reconcile_group(db, group)

    assert seen_replica_ids == [{online_replica.id}]
    assert drift_item is not None
    assert drift_item["auto_heal_failures"] == 0
    stored = json.loads(db.get(NodeSyncGroup, group.id).last_verify_result)
    assert stored["auto_heal_failures"] == 0


def test_classify_heal_actions_maps_ovpn_profiles_and_does_not_heal_unknown():
    actions, unhealable_only = reconcile_worker.classify_heal_actions(
        {
            "replicas": [
                {
                    "online": True,
                    "mismatches": [
                        {"kind": "fingerprint", "path": "openvpn/client_profiles"}
                    ],
                }
            ]
        }
    )
    assert "crypto_sync" in actions
    assert "config" not in actions
    assert unhealable_only is False

    actions, unhealable_only = reconcile_worker.classify_heal_actions(
        {"replicas": [{"online": True, "mismatches": [{"kind": "fingerprint", "path": "unknown/path"}]}]}
    )
    assert actions == set()
    assert unhealable_only is True

    host_actions, _ = reconcile_worker.classify_heal_actions(
        {"replicas": [{"online": True, "mismatches": [{"kind": "host_settings", "path": "openvpn_host"}]}]}
    )
    assert host_actions == {"antizapret"}
    shadow_actions, _ = reconcile_worker.classify_heal_actions(
        {"replicas": [{"online": True, "mismatches": [{"kind": "shadow_configs"}]}]}
    )
    assert shadow_actions == {"policy"}


class _VerifyAdapter:
    def __init__(
        self,
        *,
        hosts: dict[str, str] | None = None,
        awg2_health=None,
        awg2_error: Exception | None = None,
        awg2_clients=(),
        label: str = "adapter",
    ):
        self.hosts = hosts or {"openvpn_host": "vpn.example.com", "wireguard_host": "vpn.example.com"}
        self.awg2_health = awg2_health if awg2_health is not None else {"installed": False}
        self.awg2_error = awg2_error
        self.awg2_clients = list(awg2_clients)
        self.calls: list[str] = []
        self.label = label
        self.restart_pending = False

    def list_openvpn_clients(self):
        self.calls.append("list_openvpn_clients")
        return []

    def list_wireguard_clients(self):
        self.calls.append("list_wireguard_clients")
        return []

    def parse_wireguard_status(self):
        return []

    def get_awg2_health(self):
        if self.awg2_error is not None:
            raise self.awg2_error
        return self.awg2_health

    def list_amneziawg2_clients(self):
        self.calls.append("list_amneziawg2_clients")
        return list(self.awg2_clients)

    def get_antizapret_fingerprints(self):
        return {}

    def get_config_file_fingerprints(self):
        return {}

    def get_antizapret_settings(self):
        return dict(self.hosts)


def _verify_fixture(db, monkeypatch, primary_adapter, replica_adapter, *, status=SyncStatus.synced):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica")
    group = _group(db, primary, [replica], status=status)
    group.last_sync_error = "старая ошибка"
    db.commit()
    adapters = {primary.id: primary_adapter, replica.id: replica_adapter}
    monkeypatch.setattr(verify, "_refresh_node_online", lambda _db, _node: True)
    monkeypatch.setattr(verify, "get_adapter_for_node", lambda node: adapters[node.id])
    monkeypatch.setattr(
        verify,
        "validate_all_openvpn_profiles",
        lambda _adapter, client_names=None: ProfileValidationResult(ready=True, issues=()),
    )
    return group, primary, replica


def test_verify_health_probes_close_transaction_before_network(db, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])
    db.commit()
    adapters = {
        primary.id: _VerifyAdapter(label="primary"),
        replica.id: _VerifyAdapter(label="replica"),
    }
    monkeypatch.setattr(verify, "get_adapter_for_node", lambda node: adapters[node.id])
    monkeypatch.setattr(
        verify,
        "validate_all_openvpn_profiles",
        lambda _adapter, client_names=None: ProfileValidationResult(ready=True, issues=()),
    )
    observed: list[tuple[str, bool]] = []

    def fake_health(node):
        _ = node.host
        observed.append((node.name, db.in_transaction()))
        return {"status": "online"}

    def fake_update(node, health, session):
        node.status = NodeStatus.online if health.get("status") == "online" else NodeStatus.offline
        session.add(node)
        session.commit()

    monkeypatch.setattr(verify, "check_node_health", fake_health)
    monkeypatch.setattr(verify, "update_node_from_health", fake_update)

    result = verify.verify_sync_group(db, group)

    assert result["ready"] is True
    assert observed == [("primary", False), ("replica", False)]


@pytest.mark.parametrize("initial_status", [SyncStatus.failed, SyncStatus.unknown])
def test_verify_ready_resets_status(db, monkeypatch, initial_status):
    group, _primary, _replica = _verify_fixture(
        db,
        monkeypatch,
        _VerifyAdapter(label="primary"),
        _VerifyAdapter(label="replica"),
        status=initial_status,
    )

    result = verify.verify_sync_group(db, group)

    assert result["ready"] is True
    db.refresh(group)
    assert group.sync_status == SyncStatus.synced
    assert group.last_sync_error is None


def test_verify_detects_missing_shadow_config_on_auto_replica(db, monkeypatch):
    group, primary, replica = _verify_fixture(
        db,
        monkeypatch,
        _VerifyAdapter(label="primary"),
        _VerifyAdapter(label="replica"),
    )
    owner = _owner(db)
    config = VpnConfig(
        node_id=primary.id,
        client_name="alice",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        cert_expire_days=30,
    )
    db.add(config)
    db.commit()
    db.refresh(config)

    result = verify.verify_sync_group(db, group)

    assert result["ready"] is False
    mismatches = result["replicas"][0]["mismatches"]
    shadow_mismatch = next(item for item in mismatches if item["kind"] == "shadow_configs")
    assert shadow_mismatch["only_primary"] == ["alice"]

    db.add(
        VpnConfig(
            node_id=replica.id,
            client_name="alice",
            vpn_type=VpnType.openvpn,
            owner_id=owner.id,
            sync_group_id=group.id,
            ha_primary_config_id=config.id,
        )
    )
    db.commit()
    result = verify.verify_sync_group(db, group)
    assert result["ready"] is True


def test_verify_host_settings_mismatch_not_ready(db, monkeypatch):
    group, _primary, replica = _verify_fixture(
        db,
        monkeypatch,
        _VerifyAdapter(hosts={"openvpn_host": "a.example.com", "wireguard_host": "a.example.com"}),
        _VerifyAdapter(hosts={"openvpn_host": "b.example.com", "wireguard_host": "b.example.com"}),
    )

    result = verify.verify_sync_group(db, group)

    assert result["ready"] is False
    mismatches = result["replicas"][0]["mismatches"]
    assert any(item["kind"] == "host_settings" for item in mismatches)


def test_verify_primary_awg2_probe_failure_is_not_ready(db, monkeypatch):
    group, _primary, _replica = _verify_fixture(
        db,
        monkeypatch,
        _VerifyAdapter(awg2_error=RuntimeError("probe failed")),
        _VerifyAdapter(),
    )

    result = verify.verify_sync_group(db, group)

    assert result["ready"] is False


def test_verify_replica_awg2_probe_failure_keeps_replica_online_and_checks_rest(db, monkeypatch):
    primary_adapter = _VerifyAdapter(
        awg2_health={"installed": True},
        awg2_clients=["ivan"],
    )
    replica_adapter = _VerifyAdapter(awg2_error=HTTPException(status_code=404, detail="Not Found"))
    group, _primary, replica = _verify_fixture(db, monkeypatch, primary_adapter, replica_adapter)

    result = verify.verify_sync_group(db, group)

    assert result["ready"] is False
    entry = result["replicas"][0]
    assert entry["online"] is True
    assert any(item["kind"] == "awg2_probe" for item in entry["mismatches"])
    assert "list_openvpn_clients" in replica_adapter.calls


def test_push_full_host_settings_read_failure_is_a_step_error(db):
    group = MagicMock()
    group.id = 10
    group.primary_node_id = 1
    group.replica_node_ids = [2]
    group.sync_mode = "auto"
    group.sync_status = SyncStatus.pending
    group.last_sync_error = None
    group.last_sync_at = None
    primary = _node(db, "primary", is_local=True)
    group.primary_node_id = primary.id
    replica = _node(db, "replica")
    group.replica_node_ids = [replica.id]
    group_mock = group

    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive"
    primary_adapter.get_antizapret_settings.side_effect = RuntimeError("settings endpoint down")

    with ExitStack() as stack:
        stack.enter_context(patch.object(push_full, "validate_sync_group_payload", return_value=[]))
        stack.enter_context(patch.object(push_full, "preflight_push_full_links", return_value=[]))
        stack.enter_context(patch.object(push_full, "parse_replica_node_ids", return_value=[replica.id]))
        stack.enter_context(patch.object(push_full, "get_adapter_for_node", return_value=primary_adapter))
        stack.enter_context(patch.object(push_full, "is_auto_sync_enabled", return_value=True))
        with pytest.raises(RuntimeError):
            push_full.run_push_full(db, group_mock, auto_verify=False)


def test_push_full_host_settings_write_failure_marks_replica_failed(db):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica")
    group = _group(db, primary, [replica], status=SyncStatus.pending)
    primary_adapter = MagicMock()
    primary_adapter.create_antizapret_backup.return_value = {
        "archive_name": "backup.tar.gz",
        "archive_path": "/tmp/backup.tar.gz",
    }
    primary_adapter.download_antizapret_backup.return_value = b"archive"
    primary_adapter.get_antizapret_settings.return_value = {"openvpn_host": "vpn.example.com"}
    replica_adapter = MagicMock()
    replica_adapter.restore_antizapret_backup.return_value = {"detail": "ok"}
    replica_adapter.apply_wireguard_runtime.return_value = {"success": True}
    replica_adapter.update_antizapret_settings.side_effect = RuntimeError("write boom")

    with ExitStack() as stack:
        stack.enter_context(patch.object(push_full, "validate_sync_group_payload", return_value=[]))
        stack.enter_context(patch.object(push_full, "preflight_push_full_links", return_value=[]))
        stack.enter_context(
            patch.object(
                push_full,
                "get_adapter_for_node",
                side_effect=lambda node: primary_adapter if node.id == primary.id else replica_adapter,
            )
        )
        stack.enter_context(patch.object(push_full, "is_auto_sync_enabled", return_value=True))
        result = push_full.run_push_full(db, group, auto_verify=False)

    assert result["success"] is False
    assert result["failed"][0]["failed_step"] == "host_copy"
    assert "write boom" in result["failed"][0]["error"]
    assert result["restored"] == []


def test_replica_answer_parses_warnings_and_tuple():
    answer = (
        {
            "success": True,
            "warnings": ["warn-1"],
            "applied": [{"unit": "u1", "ok": False, "error": "bad unit"}],
        },
        {"success": False, "message": "second failed"},
    )

    assert replica_apply._result_warnings(answer) == ["warn-1", "u1: bad unit", "second failed"]
    assert replica_apply._result_warnings(answer, failures_only=True) == ["u1: bad unit", "second failed"]


def test_provider_deploy_keeps_partial_stage_errors(db, monkeypatch):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])
    monkeypatch.setattr(provider_sync, "get_replica_nodes", lambda _db, _group: [replica])
    monkeypatch.setattr(provider_sync, "_filenames_to_deploy", lambda _adapter: ["a.txt", "b.txt"])
    monkeypatch.setattr(
        provider_sync,
        "_read_primary_lists",
        lambda _adapter, _filenames: ({"a.txt": "10.0.0.0/8"}, ["b.txt"]),
    )
    monkeypatch.setattr(
        provider_sync,
        "run_multi_deploy",
        lambda *_a, **_k: {
            "success": True,
            "per_node": [
                {
                    "node_id": replica.id,
                    "node_name": replica.name,
                    "status": "success",
                    "pushed_files": ["a.txt"],
                }
            ],
        },
    )

    result = provider_sync.deploy_compiled_providers_to_replicas(db, group, MagicMock())

    assert result["success"] is False
    db.refresh(group)
    assert group.sync_status == SyncStatus.failed
    assert "b.txt" in (group.last_sync_error or "")


def test_provider_deploy_overview_failure_finalizes_group_status(db, monkeypatch):
    primary = _node(db, "primary")
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])
    monkeypatch.setattr(provider_sync, "get_replica_nodes", lambda _db, _group: [replica])
    monkeypatch.setattr(
        provider_sync,
        "_filenames_to_deploy",
        MagicMock(side_effect=RuntimeError("overview down")),
    )

    result = provider_sync.deploy_compiled_providers_to_replicas(db, group, MagicMock())

    assert result["success"] is False
    db.refresh(group)
    assert group.sync_status == SyncStatus.failed
    assert "overview down" in (group.last_sync_error or "")


def test_shared_domain_does_not_hold_transaction_and_takes_group_lock(db, tmp_path, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    group = _group(db, primary, [])
    primary.openvpn_multihome = False
    primary.openvpn_remote_hosts = None
    primary.openvpn_restart_pending = False
    group_id = group.id
    db.commit()
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    monkeypatch.setattr(shared_domain, "get_member_nodes", lambda _db, _group: [primary])
    states: list[tuple[bool, bool]] = []

    def _lock_held() -> bool:
        handle = (tmp_path / f"group-{group_id}.lock").open("a+")
        try:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            return False
        finally:
            handle.close()

    adapter = MagicMock()
    adapter.apply_config_changes.return_value = "doall ok"
    adapter.recreate_profiles.return_value = "recreate ok"

    def _settings_write(_updates):
        states.append((_lock_held(), db.in_transaction()))
        return {"success": True, "changes": 1}

    def _doall():
        states.append((_lock_held(), db.in_transaction()))
        return "doall ok"

    adapter.update_antizapret_settings.side_effect = _settings_write
    adapter.apply_config_changes.side_effect = _doall
    monkeypatch.setattr(shared_domain, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(shared_domain, "patch_openvpn_profiles_on_node", MagicMock())
    monkeypatch.setattr(
        shared_domain,
        "restart_all_openvpn_servers",
        lambda _adapter: {"restarted": [], "failed": [], "skipped": [], "success": True},
    )

    result = shared_domain.apply_shared_domain_to_members(db, group)

    assert result["success"] is True
    assert states and all(held and not in_tx for held, in_tx in states)


def test_preflight_422_carries_readable_message_and_errors():
    with pytest.raises(HTTPException) as excinfo:
        groups.raise_if_preflight_errors(["Причина 1", "Причина 2"])

    detail = excinfo.value.detail
    assert excinfo.value.status_code == 422
    assert detail["errors"] == ["Причина 1", "Причина 2"]


def test_setup_domain_failure_overrides_successful_push(db, tmp_path, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    group = _group(db, primary, [], status=SyncStatus.pending)
    factory = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(database_module, "SessionLocal", factory)
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    monkeypatch.setattr(
        setup,
        "apply_shared_domain_to_members",
        lambda *_a, **_k: {"success": False, "errors": [{"error": "domain boom"}]},
    )
    monkeypatch.setattr(setup, "run_push_full", lambda *_a, **_k: {"success": True})

    result = setup.make_group_setup_callable(group.id)()

    assert result["success"] is False
    with factory() as fresh:
        stored = fresh.get(NodeSyncGroup, group.id)
        assert stored.sync_status == SyncStatus.failed
        assert "domain boom" in (stored.last_sync_error or "")


def test_setup_enqueue_failure_marks_group_failed_instead_of_pending(db, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    group = _group(db, primary, [], status=SyncStatus.synced)
    monkeypatch.setattr(node_sync_router, "validate_sync_group_payload", lambda *_a, **_k: [])
    monkeypatch.setattr(node_sync_router, "raise_if_preflight_errors", lambda _e: None)
    monkeypatch.setattr(
        background_task_service,
        "enqueue_background_task",
        MagicMock(side_effect=RuntimeError("queue down")),
    )

    with pytest.raises(HTTPException) as excinfo:
        node_sync_router.setup_sync_group(group.id, SimpleNamespace(username="admin"), db=db)

    assert excinfo.value.status_code == 500
    db.refresh(group)
    assert group.sync_status == SyncStatus.failed
    assert "queue down" in (group.last_sync_error or "")


def test_router_moves_active_node_to_primary_on_create_and_update(db, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    replica1 = _node(db, "replica-1")
    replica2 = _node(db, "replica-2")
    monkeypatch.setattr(node_sync_router, "validate_sync_group_payload", lambda *_a, **_k: [])
    monkeypatch.setattr(node_sync_router, "raise_if_preflight_errors", lambda _e: None)
    monkeypatch.setattr(node_sync_router, "_reject_shared_domains_panel_conflict", lambda *_a: None)
    monkeypatch.setattr(node_sync_router, "link_primary_configs_to_group", lambda *_a, **_k: None)
    monkeypatch.setattr(node_sync_router, "link_shadow_configs_for_group", lambda *_a, **_k: None)

    node_manager.set_active_node_id(db, replica1.id)
    db.commit()
    payload = NodeSyncGroupCreate(
        name="ha",
        shared_domain="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids=[replica1.id],
        sync_mode="manual_full",
    )
    node_sync_router.create_sync_group(payload, SimpleNamespace(username="admin"), db=db)
    assert node_manager.get_active_node_id(db) == primary.id

    node_manager.set_active_node_id(db, replica2.id)
    db.commit()
    updated = node_sync_router.update_sync_group(
        db.query(NodeSyncGroup).one().id,
        NodeSyncGroupUpdate(replica_node_ids=[replica1.id, replica2.id]),
        SimpleNamespace(username="admin"),
        db=db,
    )
    assert updated.replica_node_ids == [replica1.id, replica2.id]
    assert node_manager.get_active_node_id(db) == primary.id


def test_wg_policy_sync_startup_retries_until_all_nodes_ok(monkeypatch):
    from app.services import wg_policy_sync_worker as worker

    monkeypatch.setattr(worker, "_is_wg_policy_sync_enabled", lambda: True)
    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: SimpleNamespace(wg_policy_sync_interval_seconds=30),
    )
    monkeypatch.setattr(worker, "_startup_full_sync_done", False)
    monkeypatch.setattr(worker, "_startup_full_sync_pending", None)
    results = iter(
        [
            None,
            {"wg_policy_sync": "ok", "nodes_failed": 1, "pending_node_ids": [2]},
            None,
            {"wg_policy_sync": "ok", "nodes_failed": 0, "pending_node_ids": []},
        ]
    )
    calls: list[dict] = []

    async def fake_step(_fn, /, *args, **kwargs):
        calls.append(dict(kwargs))
        return next(results)

    async def fake_sleep(_seconds):
        if len(calls) >= 4:
            raise asyncio.CancelledError()

    monkeypatch.setattr(worker, "run_background_step", fake_step)
    monkeypatch.setattr(worker.asyncio, "sleep", fake_sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker.run_wg_policy_sync_loop())

    assert calls == [
        {"sync_all_runtime": True, "node_ids": None},
        {"sync_all_runtime": True, "node_ids": None},
        {"sync_all_runtime": False, "exclude_node_ids": {2}},
        {"sync_all_runtime": True, "node_ids": {2}},
    ]
    assert worker._startup_full_sync_done is True


def test_wg_policy_sync_counts_busy_node_as_pending(monkeypatch):
    from app.services import wg_policy_sync_worker as worker
    from app.services.node_http_gate import NodeHttpBusy

    db = MagicMock()
    db.get.return_value = SimpleNamespace(id=5)
    monkeypatch.setattr(worker, "_candidate_node_ids", lambda *_a, **_k: ([5], 0))

    def _busy(*_a, **_k):
        raise NodeHttpBusy("127.0.0.1:9100")

    monkeypatch.setattr(worker, "_reconcile_for_node", _busy)

    result = worker.reconcile_wg_policies_for_all_nodes(db, sync_all_runtime=True)

    assert result["wg_policy_sync"] == "ok"
    assert result["nodes_busy"] == 1
    assert result["pending_node_ids"] == [5]


def test_wg_reconcile_commits_before_runtime_even_without_row_changes(db):
    node = _node(db, "node", is_local=True)
    db.add(
        WgAccessPolicy(
            node_id=node.id,
            client_name="blocked",
            is_permanent_blocked=True,
            block_reason="manual_permanent",
        )
    )
    db.commit()
    in_tx: list[bool] = []
    adapter = MagicMock()

    def _block(client_names):
        in_tx.append(db.in_transaction())
        return {name: {"success": True} for name in client_names}

    adapter.block_wireguard_clients_runtime.side_effect = _block
    svc = AccessPolicyService(
        db,
        antizapret_path=MagicMock(),
        node_id=node.id,
        adapter=adapter,
    )

    svc.reconcile_all_wg_policies(node_id=node.id, apply_runtime=True, sync_all_runtime=True)

    assert in_tx and all(flag is False for flag in in_tx)
    assert db.in_transaction() is False


def test_handle_client_renew_cert_creates_missing_shadow(db, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])
    owner = _owner(db)
    config = VpnConfig(
        node_id=primary.id,
        client_name="alice",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        cert_expire_days=365,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    monkeypatch.setattr(replicate, "get_adapter_for_node", lambda _node: MagicMock())
    monkeypatch.setattr(replicate, "sync_vpn_crypto_from_primary", MagicMock())

    result = replicate._handle_client_renew_cert(
        db,
        group,
        {"primary_config": config, "cert_expire_days": 30},
    )
    db.flush()

    assert result.errors == []
    shadow = (
        db.query(VpnConfig)
        .filter_by(node_id=replica.id, ha_primary_config_id=config.id)
        .first()
    )
    assert shadow is not None
    assert shadow.cert_expire_days == 30


def test_heal_restores_shadow_and_policy_op_reaches_replica(db, tmp_path, monkeypatch):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica")
    group = _group(db, primary, [replica])
    owner = _owner(db)
    config = VpnConfig(
        node_id=primary.id,
        client_name="alice",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        cert_expire_days=365,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    adapter = _adapter()
    monkeypatch.setenv("ACCESS_POLICY_LOCK_DIR", str(tmp_path))
    monkeypatch.setattr(policy_sync, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(policy_sync, "is_auto_sync_enabled", lambda _g: True)
    monkeypatch.setattr(
        policy_sync,
        "get_settings",
        lambda: SimpleNamespace(node_sync_auto_replicate_policies=True),
    )

    heal = policy_sync.heal_policy_drift(db, group)
    assert heal["success"] is True
    shadow = (
        db.query(VpnConfig)
        .filter_by(node_id=replica.id, ha_primary_config_id=config.id)
        .first()
    )
    assert shadow is not None

    result = policy_sync.replicate_policy_op(db, group, config, "block_permanent", actor="admin")

    assert result["errors"] == []
    assert result["applied"][0]["node_id"] == replica.id
    row = (
        db.query(OpenVpnAccessPolicy)
        .filter_by(node_id=replica.id, client_name="alice")
        .first()
    )
    assert row is not None
    assert row.is_permanent_blocked is True
    assert adapter.write_config_file.called
    assert "alice" in adapter.write_config_file.call_args.args[1]


def test_client_sync_waits_for_pending_and_then_replicates(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'ha.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as seed:
        primary = Node(
            name="primary", host="127.0.0.1", port=9100, api_key_hash="h",
            api_key_encrypted="e", status=NodeStatus.online, is_local=True,
            node_kind="vpn", node_metadata="{}",
        )
        replica = Node(
            name="replica", host="127.0.0.2", port=9100, api_key_hash="h",
            api_key_encrypted="e", status=NodeStatus.online, is_local=False,
            node_kind="vpn", node_metadata="{}",
        )
        seed.add_all([primary, replica])
        seed.commit()
        group = NodeSyncGroup(
            name="g", shared_domain="vpn.example.com", primary_node_id=primary.id,
            replica_node_ids=json.dumps([replica.id]), sync_mode="auto",
            sync_status=SyncStatus.pending,
        )
        owner = User(username="owner", password_hash="x", role=UserRole.user)
        seed.add(owner)
        seed.flush()
        config = VpnConfig(
            node_id=primary.id,
            client_name="alice",
            vpn_type=VpnType.openvpn,
            owner_id=owner.id,
            cert_expire_days=30,
        )
        seed.add_all([group, config])
        seed.commit()
        group_id = group.id
        config_id = config.id
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    monkeypatch.setattr(client_sync, "SessionLocal", factory)
    captured: dict = {}

    def fake_enqueue(task_type, task_callable, **kwargs):
        captured["callable"] = task_callable
        return SimpleNamespace(id="task-ha")

    monkeypatch.setattr(background_task_service, "enqueue_background_task", fake_enqueue)
    replicated: list[int] = []

    def fake_replicate(_db, _group, config):
        replicated.append(config.id)
        return {"replicated": [], "errors": [], "skipped": False}

    monkeypatch.setattr(client_sync, "replicate_client_create", fake_replicate)
    client_sync._enqueue_ha_client_sync(
        group_id=group_id,
        op="create",
        created_by_username="admin",
        queued_message="HA sync",
        payload={"op": "create", "group_id": group_id, "primary_config_id": config_id},
    )
    result: dict = {}

    def _run() -> None:
        result.update(captured["callable"]())

    thread = threading.Thread(target=_run)
    thread.start()
    time.sleep(0.3)
    with factory() as fresh:
        stored = fresh.get(NodeSyncGroup, group_id)
        stored.sync_status = SyncStatus.synced
        fresh.commit()
    thread.join(timeout=5)

    assert replicated == [config_id]
    assert result.get("ok") is True
    assert "skipped_pending" not in result
    engine.dispose()


def test_push_full_takes_the_group_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    group = SimpleNamespace(id=42)
    held_states: list[bool] = []

    def _lock_held() -> bool:
        handle = (tmp_path / "group-42.lock").open("a+")
        try:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            return False
        finally:
            handle.close()

    def fake_impl(_db, _group, **_kwargs):
        held_states.append(_lock_held())
        return {"success": True}

    monkeypatch.setattr(push_full, "_run_push_full_impl", fake_impl)

    assert push_full.run_push_full(MagicMock(), group, auto_verify=False) == {"success": True}
    assert held_states == [True]


def test_shadow_link_updates_primary_metadata(db):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica")
    owner = User(username="owner", password_hash="x", role=UserRole.user)
    db.add(owner)
    db.commit()
    db.refresh(owner)
    group = _group(db, primary, [replica])
    expires = datetime(2036, 1, 1, 0, 0, 0)
    primary_config = VpnConfig(
        node_id=primary.id,
        client_name="alice",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        description="primary description",
        cert_expire_days=90,
        cert_expires_at=expires,
        expires_at=expires,
    )
    db.add(primary_config)
    db.commit()
    db.refresh(primary_config)
    shadow = VpnConfig(
        node_id=replica.id,
        client_name="alice",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        description="old",
        cert_expire_days=1,
        sync_group_id=group.id,
        ha_primary_config_id=primary_config.id,
    )
    db.add(shadow)
    db.commit()

    shadow_link.link_shadow_configs_for_group(db, group)
    db.commit()
    db.refresh(shadow)

    assert shadow.owner_id == owner.id
    assert shadow.description == "primary description"
    assert shadow.cert_expire_days == 90
    assert shadow.cert_expires_at == expires
    assert shadow.expires_at == expires


# --- before the first full sync nothing reaches a replica ----------------------------------------


@pytest.mark.parametrize("sync_mode", ["auto", "manual_full"])
def test_client_change_is_not_sent_before_the_first_sync(db, monkeypatch, sync_mode):
    primary, replica = _node(db, "primary"), _node(db, "replica")
    group = _group(db, primary, [replica], sync_mode=sync_mode, status=SyncStatus.unknown)
    group.awaiting_first_sync = True
    config = VpnConfig(node_id=primary.id, client_name="ivan", vpn_type=VpnType.openvpn, owner_id=_owner(db).id)
    db.add(config)
    db.commit()
    enqueue = MagicMock(return_value=SimpleNamespace(id="t"))
    monkeypatch.setattr(client_sync, "_enqueue_ha_client_sync", enqueue)

    def _send_all():
        return [
            client_sync.enqueue_maybe_replicate_create(db, node_id=primary.id, primary_config=config),
            client_sync.enqueue_maybe_replicate_delete(db, node_id=primary.id, primary_config=config),
            client_sync.enqueue_maybe_replicate_cert_renew(
                db, node_id=primary.id, primary_config=config, cert_expire_days=30
            ),
        ]

    assert _send_all() == [None, None, None]
    enqueue.assert_not_called()
    assert config_apply_queue.run_ha_awg2_sync(db, primary_node_id=primary.id)["attempted"] is False

    # The first sync is running: its archive may already be taken, so the change waits for its end.
    group.sync_status = SyncStatus.pending
    db.commit()
    assert all(_send_all())


def test_replica_is_copied_before_the_first_sync_changes_it(db, tmp_path, monkeypatch):
    primary, replica = _node(db, "primary"), _node(db, "replica")
    group = _group(db, primary, [replica], status=SyncStatus.pending)
    group.awaiting_first_sync = True
    db.commit()
    archive = tmp_path / "backup.tar.gz"
    archive.write_bytes(b"old replica keys")
    adapter = MagicMock()
    adapter.antizapret_backup_file.return_value.__enter__.return_value = archive
    adapter.get_awg2_health.side_effect = HTTPException(status_code=404)
    monkeypatch.setattr(replica_copy, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(replica_copy, "get_settings", lambda: SimpleNamespace(backup_root=str(tmp_path / "b")))
    monkeypatch.setattr(database_module, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    changed = MagicMock(return_value={"success": True})
    monkeypatch.setattr(setup, "apply_shared_domain_to_members", changed)
    monkeypatch.setattr(setup, "run_push_full", changed)

    adapter.create_antizapret_backup.side_effect = RuntimeError("disk full")
    with pytest.raises(RuntimeError, match="disk full"):
        setup.make_group_setup_callable(group.id)()
    changed.assert_not_called()

    adapter.create_antizapret_backup.side_effect = None
    result = setup.make_group_setup_callable(group.id)()
    [saved] = json.loads(result["output"])["replica_copies"]
    assert (Path(saved) / "antizapret.tar.gz").read_bytes() == b"old replica keys"
    assert changed.call_count == 2


def test_awg2_failure_marks_the_group_until_the_replica_takes_it(db, monkeypatch):
    primary, replica = _node(db, "primary"), _node(db, "replica")
    group = _group(db, primary, [replica])
    monkeypatch.setattr(config_apply_queue, "get_adapter_for_node", lambda _node: MagicMock())
    copy = MagicMock(side_effect=HTTPException(status_code=502, detail="нет связи"))
    monkeypatch.setattr(config_apply_queue, "sync_amneziawg2_state_from_primary", copy)

    result = config_apply_queue.run_ha_awg2_sync(db, primary_node_id=primary.id)

    assert result["success"] is False
    assert "нет связи" in result["message"]
    db.refresh(group)
    assert group.sync_status == SyncStatus.failed
    assert [row.operation for row in replica_apply.pending_changes(db, group)] == ["awg2_state"]

    copy.side_effect = None
    assert config_apply_queue.run_ha_awg2_sync(db, primary_node_id=primary.id).get("success") is not False
    assert replica_apply.pending_changes(db, group) == []


def test_unsent_knot_resolver_file_and_failed_apply_are_remembered(db):
    primary, replica = _node(db, "primary"), _node(db, "replica")
    group = _group(db, primary, [replica])
    lua = next(key for key in EDITABLE_FILES if is_kresd_custom_key(key))
    plain = next(key for key in EDITABLE_FILES if not is_kresd_custom_key(key))

    def _transfer(status, sent):
        entry = {"node_id": replica.id, "status": status, "transferred_files": sent, "error": "нет связи"}
        replica_apply.record_file_transfer(db, group, {"per_node": [entry]}, [lua, plain], run_doall=True)
        return sorted(row.operation for row in replica_apply.pending_changes(db, group))

    assert _transfer("failed", [EDITABLE_FILES[plain]]) == ["kresd_files", "routing_apply"]
    assert _transfer("success", [EDITABLE_FILES[plain], EDITABLE_FILES[lua]]) == []


def test_verify_reports_group_domain_not_applied(db, monkeypatch):
    old = {"openvpn_host": "old.example.com", "wireguard_host": "vpn.example.com"}
    group, _primary, _replica = _verify_fixture(
        db, monkeypatch, _VerifyAdapter(hosts=old), _VerifyAdapter(hosts=dict(old))
    )

    result = verify.verify_sync_group(db, group)

    assert result["ready"] is False
    [mismatch] = result["replicas"][0]["mismatches"]
    assert (mismatch["kind"], mismatch["path"]) == ("group_domain", "openvpn_host")
    assert reconcile_worker.classify_heal_actions(result) == (set(), True)


@pytest.mark.parametrize("sync_mode", ["auto", "manual_full"])
def test_verify_compares_blocks_and_terms(db, monkeypatch, sync_mode):
    group, primary, replica = _verify_fixture(db, monkeypatch, _VerifyAdapter(), _VerifyAdapter())
    group.sync_mode = sync_mode
    owner = _owner(db)
    config = VpnConfig(node_id=primary.id, client_name="ivan", vpn_type=VpnType.openvpn, owner_id=owner.id)
    db.add(config)
    db.flush()
    shadow = VpnConfig(
        node_id=replica.id,
        client_name="ivan",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
        ha_primary_config_id=config.id,
    )
    term = datetime(2027, 1, 1)
    # A few seconds between the nodes are normal: each counts the days from its own moment.
    policy = OpenVpnAccessPolicy(node_id=replica.id, client_name="ivan", access_until=term + timedelta(seconds=5))
    db.add_all([shadow, OpenVpnAccessPolicy(node_id=primary.id, client_name="ivan", access_until=term), policy])
    db.commit()
    assert verify.verify_sync_group(db, group)["ready"] is True

    policy.is_permanent_blocked = True
    db.commit()
    result = verify.verify_sync_group(db, group)

    if sync_mode == "auto":
        assert result["ready"] is False
        assert reconcile_worker.classify_heal_actions(result) == ({"policy"}, False)
    else:
        assert result["ready"] is True
        assert result["policy_differences"][0]["clients"] == ["ivan"]


@pytest.mark.parametrize(("status_code", "ready"), [(404, True), (502, False)])
def test_verify_unreadable_settings_are_not_parity(db, monkeypatch, status_code, ready):
    replica_adapter = _VerifyAdapter()
    replica_adapter.get_antizapret_settings = MagicMock(side_effect=HTTPException(status_code=status_code))
    group, _primary, _replica = _verify_fixture(db, monkeypatch, _VerifyAdapter(), replica_adapter)

    assert verify.verify_sync_group(db, group)["ready"] is ready


def test_verify_keeps_a_failure_recorded_while_it_ran(db, monkeypatch):
    group, _primary, _replica = _verify_fixture(db, monkeypatch, _VerifyAdapter(), _VerifyAdapter())
    validate = verify.validate_all_openvpn_profiles

    def _fail_meanwhile(adapter, client_names=None):
        db.query(NodeSyncGroup).update({"sync_status": SyncStatus.failed, "updated_at": datetime(2030, 1, 1)})
        db.commit()
        return validate(adapter, client_names)

    monkeypatch.setattr(verify, "validate_all_openvpn_profiles", _fail_meanwhile)

    verify.verify_sync_group(db, group)

    db.refresh(group)
    assert group.sync_status == SyncStatus.failed


def test_shared_domain_success_does_not_hide_a_mismatch(db, tmp_path, monkeypatch):
    group = _group(db, _node(db, "primary"), [], status=SyncStatus.pending)
    monkeypatch.setattr(database_module, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    monkeypatch.setattr(shared_domain, "apply_shared_domain_to_members", lambda *_a, **_k: {"success": True})
    monkeypatch.setattr(shared_domain, "verify_sync_group", lambda *_a: {"ready": False, "summary": "расхождение"})

    shared_domain.make_shared_domain_callable(group.id)()

    db.refresh(group)
    assert (group.sync_status, group.last_sync_error) == (SyncStatus.failed, "расхождение")


def test_interrupted_change_marks_the_group_failed(db):
    primary, replica = _node(db, "primary"), _node(db, "replica")
    group = _group(db, primary, [replica])
    task = BackgroundTask(id="t1", task_type="ha_awg2_sync", status="failed", subject_key=f"ha-group:{group.id}")

    group_status.mark_interrupted_ha_syncs(db, [task, task])
    db.commit()

    assert group.sync_status == SyncStatus.failed
    assert [row.operation for row in replica_apply.pending_changes(db, group)] == ["awg2_state"]


def test_new_primary_keeps_owners_terms_tags_and_portal_links(db):
    old, new = _node(db, "old"), _node(db, "new")
    admin = User(username="root", password_hash="x", role=UserRole.admin)
    db.add(admin)
    db.commit()
    owner, manual_owner = _owner(db, "owner"), _owner(db, "manual")
    group = _group(db, old, [new], sync_mode="manual_full")
    configs = {
        (node.id, name): VpnConfig(node_id=node.id, client_name=name, vpn_type=VpnType.openvpn, owner_id=owner_id)
        for node, name, owner_id in (
            (old, "ivan", owner.id),
            (new, "ivan", admin.id),
            (old, "petr", owner.id),
            (new, "petr", manual_owner.id),
        )
    }
    configs[(old.id, "ivan")].description = "ноутбук"
    tag = ConfigTag(node_id=old.id, name="vip")
    link = ClientPortalToken(token="c_1", node_id=old.id, client_name="ivan")
    db.add_all([*configs.values(), tag, link])
    db.add(OpenVpnAccessPolicy(node_id=old.id, client_name="ivan", is_permanent_blocked=True))
    db.flush()
    db.add(VpnConfigTagLink(vpn_config_id=configs[(old.id, "ivan")].id, tag_id=tag.id))
    db.commit()

    node_sync_router.update_sync_group(
        group.id, NodeSyncGroupUpdate(primary_node_id=new.id, replica_node_ids=[old.id]), None, db=db
    )

    db.expire_all()
    ivan = configs[(new.id, "ivan")]
    assert (ivan.owner_id, ivan.description) == (owner.id, "ноутбук")
    assert configs[(new.id, "petr")].owner_id == manual_owner.id
    assert [(item.tag.node_id, item.tag.name) for item in ivan.tag_links] == [(new.id, "vip")]
    assert link.node_id == new.id
    assert db.query(OpenVpnAccessPolicy).filter_by(node_id=new.id, client_name="ivan").one().is_permanent_blocked
    assert group.awaiting_first_sync is True
