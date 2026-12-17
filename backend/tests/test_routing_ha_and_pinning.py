"""Routing HA replication and node pinning for queued routing tasks.

* Toggling a provider on the primary must create/remove the ``AP-*-include-ips.txt``
  file on every replica, otherwise failover routes differently.
* A queued routing task must stay on the node it was enqueued for: an active-node
  switch in another tab must not redirect doall to another server.
* ``/routing/sync`` is long-running (reads all lists, pushes to replicas), so it
  runs as a background task and the HTTP response only carries ``task_id``.
"""

from __future__ import annotations

import json
import os
import stat
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException, status
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.cidr_database import get_cidr_db
from app.database import Base, get_db
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus
from app.routers import routing
from app.services.background_tasks import background_task_service as real_task_service
from app.services.node_sync import provider_sync

ADMIN = SimpleNamespace(username="admin", id=1)


def _node(node_id: int, name: str) -> MagicMock:
    node = MagicMock()
    node.id = node_id
    node.name = name
    node.openvpn_multihome = False
    return node


def _queued_task(task_id: str, task_type: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=task_id,
        task_type=task_type,
        status="queued",
        message="queued",
        output=None,
        error=None,
        progress_percent=0,
        progress_stage=None,
        created_at=None,
        started_at=None,
        finished_at=None,
    )


class _FakeTaskService:
    """Records the queued callable instead of running it in the executor thread."""

    def __init__(self, *, task_type: str = "routing_apply", task_id: str = "task-1", active=None) -> None:
        self.task = _queued_task(task_id, task_type)
        self.active = active
        self.calls: list[tuple[str, object, dict]] = []
        self.task_routing_apply = MagicMock(return_value={"message": "ok", "output": ""})

    def find_active_task(self, task_type: str):
        return self.active

    def enqueue_background_task(self, task_type, task_callable, **kwargs):
        self.calls.append((task_type, task_callable, kwargs))
        return self.task

    def build_accepted_payload(self, task, message):
        return real_task_service.build_accepted_payload(task, message)


def _client(monkeypatch, task_service: _FakeTaskService | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(routing.router)
    app.dependency_overrides[require_admin] = lambda: ADMIN
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[get_cidr_db] = lambda: MagicMock()
    if task_service is not None:
        monkeypatch.setattr(routing, "background_task_service", task_service)
    return TestClient(app)


# --- provider toggle replication -------------------------------------------


@pytest.fixture
def ha_toggle(monkeypatch):
    primary = _node(1, "primary")
    down = _node(2, "replica-down")
    up = _node(3, "replica-up")
    primary_adapter = MagicMock(name="primary_adapter")
    up_adapter = MagicMock(name="up_adapter")
    group = MagicMock()

    monkeypatch.setattr(routing, "require_ha_primary_for_config_ops", lambda _db: None)
    monkeypatch.setattr(routing, "get_active_adapter", lambda _db: primary_adapter)
    monkeypatch.setattr(routing, "get_active_node", lambda _db: primary)
    monkeypatch.setattr(routing, "find_sync_group_for_primary", lambda _db, _node_id: group)
    monkeypatch.setattr(routing, "is_auto_sync_enabled", lambda _group: True)
    monkeypatch.setattr(provider_sync, "is_auto_sync_enabled", lambda _group: True)
    monkeypatch.setattr(provider_sync, "get_replica_nodes", lambda _db, _group: [down, up])
    monkeypatch.setattr(provider_sync, "finalize_replicate_outcome", MagicMock())

    def adapter_for(node):
        if node is down:
            raise RuntimeError("SSH-туннель к replica-down не поднялся")
        return up_adapter

    monkeypatch.setattr(provider_sync, "get_adapter_for_node", adapter_for)
    return SimpleNamespace(
        primary_adapter=primary_adapter,
        up_adapter=up_adapter,
        down=down,
        up=up,
    )


def test_provider_toggle_replicates_to_replicas_and_reports_failure(monkeypatch, ha_toggle):
    client = _client(monkeypatch)

    resp = client.post(
        "/routing/providers/AP-1-include-ips.txt/enabled",
        json={"enabled": True},
    )

    assert resp.status_code == 200
    ha_toggle.primary_adapter.set_provider_enabled.assert_called_once_with(
        "AP-1-include-ips.txt", True
    )
    ha_toggle.up_adapter.set_provider_enabled.assert_called_once_with(
        "AP-1-include-ips.txt", True
    )
    body = resp.json()
    assert any("replica-down" in warning for warning in body["warnings"])
    assert any("SSH-туннель" in warning for warning in body["warnings"])


def test_provider_toggle_replica_error_reason_is_reported(monkeypatch, ha_toggle):
    monkeypatch.setattr(provider_sync, "get_replica_nodes", lambda _db, _group: [ha_toggle.down])
    client = _client(monkeypatch)

    resp = client.post(
        "/routing/providers/AP-1-include-ips.txt/enabled",
        json={"enabled": False},
    )

    assert resp.status_code == 200
    assert resp.json()["warnings"][0].startswith("HA replica «replica-down»")
    ha_toggle.up_adapter.set_provider_enabled.assert_not_called()


def test_provider_toggle_requires_primary(monkeypatch):
    def forbid(_db):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="HA replica")

    monkeypatch.setattr(routing, "require_ha_primary_for_config_ops", forbid)
    client = _client(monkeypatch)

    resp = client.post(
        "/routing/providers/AP-1-include-ips.txt/enabled",
        json={"enabled": True},
    )

    assert resp.status_code == 403


def test_provider_save_replicates_content_and_reports_failure(monkeypatch, ha_toggle):
    ha_toggle.primary_adapter.save_provider_content.return_value = {
        "filename": "AP-1-include-ips.txt",
        "cidr_count": 2,
    }
    client = _client(monkeypatch)

    resp = client.put(
        "/routing/providers/AP-1-include-ips.txt",
        json={"content": "203.0.113.0/24\n"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["filename"] == "AP-1-include-ips.txt"
    assert body["cidr_count"] == 2
    assert any("replica-down" in warning for warning in body["warnings"])
    assert any("SSH-туннель" in warning for warning in body["warnings"])
    ha_toggle.primary_adapter.save_provider_content.assert_called_once_with(
        "AP-1-include-ips.txt", "203.0.113.0/24\n"
    )
    ha_toggle.up_adapter.save_provider_content.assert_called_once_with(
        "AP-1-include-ips.txt", "203.0.113.0/24\n"
    )


def test_provider_save_replica_error_uses_toggle_warning_format(monkeypatch, ha_toggle):
    ha_toggle.primary_adapter.save_provider_content.return_value = {
        "filename": "AP-1-include-ips.txt",
        "cidr_count": 1,
    }
    monkeypatch.setattr(provider_sync, "get_replica_nodes", lambda _db, _group: [ha_toggle.down])
    client = _client(monkeypatch)

    resp = client.put(
        "/routing/providers/AP-1-include-ips.txt",
        json={"content": "203.0.113.0/24\n"},
    )

    assert resp.status_code == 200
    assert resp.json()["warnings"] == [
        "HA replica «replica-down»: SSH-туннель к replica-down не поднялся"
    ]
    ha_toggle.up_adapter.save_provider_content.assert_not_called()


def test_provider_save_without_replica_errors_has_no_warnings(monkeypatch, ha_toggle):
    ha_toggle.primary_adapter.save_provider_content.return_value = {
        "filename": "AP-1-include-ips.txt",
        "cidr_count": 1,
    }
    monkeypatch.setattr(provider_sync, "get_replica_nodes", lambda _db, _group: [ha_toggle.up])
    client = _client(monkeypatch)

    resp = client.put(
        "/routing/providers/AP-1-include-ips.txt",
        json={"content": "203.0.113.0/24\n"},
    )

    assert resp.status_code == 200
    assert "warnings" not in resp.json()


def test_apply_routing_returns_ha_replica_apply_tasks(monkeypatch):
    node = _node(5, "primary")
    service = _FakeTaskService(task_type="routing_apply", task_id="apply-1")
    group = MagicMock(id=10)
    replica_tasks: list[dict] = []

    def fake_enqueue_replicas(db, group_arg, *, created_by_username=None, entries=None):
        assert group_arg is group
        assert created_by_username == "admin"
        if entries is not None:
            entries.extend(
                [
                    {"task_id": "rep-1", "node_id": 2, "node_name": "replica-1"},
                    {"task_id": "rep-2", "node_id": 3, "node_name": "replica-2"},
                ]
            )
        replica_tasks.extend(entries or [])
        return [SimpleNamespace(id="rep-1"), SimpleNamespace(id="rep-2")]

    monkeypatch.setattr(routing, "enqueue_ha_routing_apply_replicas", fake_enqueue_replicas)
    monkeypatch.setattr(routing, "require_ha_primary_for_config_ops", lambda _db: None)
    monkeypatch.setattr(routing, "assert_heavy_apply_idle", lambda _db: None)
    monkeypatch.setattr(routing, "find_active_heavy_apply_task", lambda _db, node_id=None: None)
    monkeypatch.setattr(routing, "get_active_node", lambda _db: node)
    monkeypatch.setattr(routing, "find_sync_group_for_primary", lambda _db, _node_id: group)
    monkeypatch.setattr(routing, "is_auto_sync_enabled", lambda _group: True)
    client = _client(monkeypatch, service)

    resp = client.post("/routing/apply")

    assert resp.status_code == 202
    body = resp.json()
    assert body["task_id"] == "apply-1"
    assert body["replica_tasks"] == [
        {"task_id": "rep-1", "node_id": 2, "node_name": "replica-1"},
        {"task_id": "rep-2", "node_id": 3, "node_name": "replica-2"},
    ]
    assert replica_tasks == body["replica_tasks"]


# --- provider list staging failure ------------------------------------------


def _provider_cluster(db):
    primary = Node(
        name="primary", host="127.0.0.1", port=9100, api_key_hash="",
        api_key_encrypted="", status=NodeStatus.online, is_local=True, node_metadata="{}",
    )
    replica = Node(
        name="replica", host="127.0.0.2", port=9100, api_key_hash="",
        api_key_encrypted="", status=NodeStatus.online, is_local=False, node_metadata="{}",
    )
    db.add_all([primary, replica])
    db.commit()
    db.refresh(primary)
    db.refresh(replica)
    group = NodeSyncGroup(
        name="g", shared_domain="vpn.example", primary_node_id=primary.id,
        replica_node_ids=json.dumps([replica.id]), sync_mode="auto",
        sync_status=SyncStatus.synced,
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    return group


@pytest.fixture
def provider_db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def test_provider_deploy_read_failure_is_not_success(provider_db, monkeypatch, tmp_path):
    group = _provider_cluster(provider_db)
    adapter = MagicMock()
    adapter.get_routing_overview.return_value = {
        "providers": [{"filename": "google-ips.txt", "enabled": True, "has_source": True}]
    }
    adapter.get_provider_content.side_effect = RuntimeError("агент занят")
    monkeypatch.setattr(provider_sync, "LIST_DIR", str(tmp_path))

    result = provider_sync.deploy_compiled_providers_to_replicas(provider_db, group, adapter)

    assert result["success"] is False
    assert result["filenames"] == []
    provider_db.refresh(group)
    assert group.sync_status != SyncStatus.synced
    assert group.last_sync_error
    assert "google-ips.txt" in group.last_sync_error


def test_provider_deploy_without_sources_stays_success(provider_db, monkeypatch, tmp_path):
    group = _provider_cluster(provider_db)
    adapter = MagicMock()
    adapter.get_routing_overview.return_value = {
        "providers": [{"filename": "google-ips.txt", "enabled": True, "has_source": False}]
    }
    monkeypatch.setattr(provider_sync, "LIST_DIR", str(tmp_path))

    result = provider_sync.deploy_compiled_providers_to_replicas(provider_db, group, adapter)

    assert result["success"] is True
    provider_db.refresh(group)
    assert group.sync_status == SyncStatus.synced
    adapter.get_provider_content.assert_not_called()


def test_provider_deploy_stages_lists_atomically(provider_db, monkeypatch, tmp_path):
    """LIST_DIR is read by route_budget/deploy: a half-written list must never appear (nodes-02-F13)."""
    group = _provider_cluster(provider_db)
    adapter = MagicMock()
    adapter.get_routing_overview.return_value = {
        "providers": [{"filename": "google-ips.txt", "enabled": True, "has_source": True}]
    }
    adapter.get_provider_content.return_value = {"content": "142.250.0.0/15\n"}
    monkeypatch.setattr(provider_sync, "LIST_DIR", str(tmp_path))
    monkeypatch.setattr(provider_sync, "run_multi_deploy", MagicMock(return_value={"success": True, "per_node": []}))
    writes: list[tuple[str, str]] = []
    real_write = provider_sync.atomic_write_text

    def spy(path, content):
        writes.append((str(path), content))
        real_write(path, content)

    monkeypatch.setattr(provider_sync, "atomic_write_text", spy)

    result = provider_sync.deploy_compiled_providers_to_replicas(provider_db, group, adapter)

    assert result["success"] is True
    staged_path = os.path.join(str(tmp_path), "google-ips.txt")
    assert writes == [(staged_path, "142.250.0.0/15\n")]
    with open(staged_path, encoding="utf-8") as handle:
        assert handle.read() == "142.250.0.0/15\n"
    assert stat.S_IMODE(os.stat(staged_path).st_mode) == 0o600
    assert not [name for name in os.listdir(tmp_path) if name.startswith(".tmp_")]


# --- routing apply node pinning --------------------------------------------


def _pin_apply_env(monkeypatch, *, pinned: MagicMock):
    service = _FakeTaskService()
    adapter = MagicMock(name="pinned_adapter")
    used: dict[str, object] = {}

    def adapter_for(node):
        used["node"] = node
        return adapter

    def task_routing_apply(adapter_arg, progress_updater=None, **kwargs):
        used["adapter"] = adapter_arg
        used["hosts"] = kwargs.get("hosts")
        used["multihome"] = kwargs.get("ensure_openvpn_multihome")
        return {"message": "Маршрутизация применена", "output": ""}

    service.task_routing_apply = task_routing_apply
    worker_db = MagicMock()
    worker_db.get.side_effect = lambda _model, node_id: pinned if node_id == pinned.id else None

    monkeypatch.setattr(routing, "background_task_service", service)
    monkeypatch.setattr(routing, "get_active_node", lambda _db: pinned)
    monkeypatch.setattr(routing, "find_sync_group_for_primary", lambda _db, _node_id: None)
    monkeypatch.setattr(routing, "get_active_adapter", MagicMock(name="get_active_adapter"))
    monkeypatch.setattr(routing, "load_node_remote_hosts", lambda _db, _node_id: ["vpn.example.com"])
    monkeypatch.setattr("app.database.SessionLocal", lambda: worker_db)
    monkeypatch.setattr("app.services.node_manager.get_adapter_for_node", adapter_for)
    return service, used, adapter


def test_routing_apply_task_uses_enqueued_node_after_switch(monkeypatch):
    pinned = _node(7, "pinned-primary")
    switched = _node(9, "other-node")
    service, used, adapter = _pin_apply_env(monkeypatch, pinned=pinned)

    task = routing._enqueue_routing_apply_tasks(MagicMock(), created_by_username="admin")
    assert task is service.task
    assert service.calls[0][0] == "routing_apply"

    # Another tab activated a different node after the task was queued.
    monkeypatch.setattr(routing, "get_active_node", lambda _db: switched)
    result = service.calls[0][1](progress_updater=None)

    assert result == {"message": "Маршрутизация применена", "output": ""}
    assert used["node"] is pinned
    assert used["adapter"] is adapter
    assert used["hosts"] == ["vpn.example.com"]
    routing.get_active_adapter.assert_not_called()


def test_routing_apply_task_fails_when_pinned_node_is_gone(monkeypatch):
    pinned = _node(7, "pinned-primary")
    service, used, _adapter = _pin_apply_env(monkeypatch, pinned=pinned)
    service.calls.clear()

    worker_db = MagicMock()
    worker_db.get.return_value = None
    monkeypatch.setattr("app.database.SessionLocal", lambda: worker_db)

    routing._enqueue_routing_apply_tasks(MagicMock(), created_by_username="admin")
    callable_ = service.calls[0][1]

    with pytest.raises(RuntimeError, match="Узел 7 больше не существует"):
        callable_(progress_updater=None)
    assert "node" not in used
    routing.get_active_adapter.assert_not_called()


# --- /routing/sync background task -----------------------------------------


def test_sync_endpoint_queues_task_without_running_it(monkeypatch):
    node = _node(5, "primary")
    get_active_adapter = MagicMock(name="get_active_adapter")
    service = _FakeTaskService(task_type="routing_sync", task_id="sync-task-1")

    monkeypatch.setattr(routing, "require_ha_primary_for_config_ops", lambda _db: None)
    monkeypatch.setattr(routing, "get_active_adapter", get_active_adapter)
    monkeypatch.setattr(routing, "get_active_node", lambda _db: node)
    monkeypatch.setattr(routing, "find_sync_group_for_primary", lambda _db, _node_id: None)
    client = _client(monkeypatch, service)

    resp = client.post("/routing/sync")

    assert resp.status_code == 202
    body = resp.json()
    assert body["task_id"] == "sync-task-1"
    assert body["queued"] is True
    assert body["success"] is True
    assert service.calls[0][0] == "routing_sync"
    assert service.calls[0][1].__name__ == "_callable"
    get_active_adapter.assert_not_called()


def test_sync_task_callable_syncs_providers_on_pinned_node(monkeypatch):
    node = _node(5, "primary")
    adapter = MagicMock(name="pinned_adapter")
    adapter.sync_cidr_providers.return_value = {"restored": [], "sync": []}
    service = _FakeTaskService(task_type="routing_sync", task_id="sync-task-2")
    worker_db = MagicMock()
    worker_db.get.return_value = node

    monkeypatch.setattr(routing, "require_ha_primary_for_config_ops", lambda _db: None)
    monkeypatch.setattr(routing, "get_active_node", lambda _db: node)
    monkeypatch.setattr(routing, "find_sync_group_for_primary", lambda _db, _node_id: None)
    monkeypatch.setattr(routing, "get_active_adapter", MagicMock(name="get_active_adapter"))
    monkeypatch.setattr("app.database.SessionLocal", lambda: worker_db)
    monkeypatch.setattr(
        "app.services.node_manager.get_adapter_for_node", lambda _node: adapter
    )
    client = _client(monkeypatch, service)

    assert client.post("/routing/sync").status_code == 202
    result = service.calls[0][1](progress_updater=None)

    adapter.sync_cidr_providers.assert_called_once_with()
    assert result["success"] is True
    assert "restored" in result["output"]


def test_sync_endpoint_conflicts_with_running_task(monkeypatch):
    service = _FakeTaskService(
        task_type="routing_sync",
        active=SimpleNamespace(id="running-task"),
    )
    get_active_adapter = MagicMock(name="get_active_adapter")
    monkeypatch.setattr(routing, "require_ha_primary_for_config_ops", lambda _db: None)
    monkeypatch.setattr(routing, "get_active_adapter", get_active_adapter)
    monkeypatch.setattr(routing, "get_active_node", lambda _db: _node(5, "primary"))
    client = _client(monkeypatch, service)

    resp = client.post("/routing/sync")

    assert resp.status_code == 409
    assert resp.json()["active_task_id"] == "running-task"
    assert service.calls == []
    get_active_adapter.assert_not_called()


def test_sync_endpoint_requires_primary(monkeypatch):
    def forbid(_db):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="HA replica")

    monkeypatch.setattr(routing, "require_ha_primary_for_config_ops", forbid)
    client = _client(monkeypatch, _FakeTaskService(task_type="routing_sync"))

    assert client.post("/routing/sync").status_code == 403
