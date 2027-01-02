"""Обход реплик HA идёт фоновой задачей, а не в HTTP-запросе."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.database as database_module
from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, ReplicaPendingChange, SyncStatus
from app.services.background_tasks import background_task_service
from app.services.kresd_dns_choice import ANTIZAPRET_DNS_OPTIONS
from app.services.node_sync import client_sync, replica_apply, verify
from app.services.node_sync.dissolve import clear_shadow_links_for_group
from app.services.node_sync.verify import _replica_change_mismatches
from app.services.openvpn_comparison import OpenVpnBaseline


@pytest.fixture()
def topology(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    primary = Node(
        name="primary",
        host="127.0.0.1",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    replica = Node(
        name="replica",
        host="10.0.0.2",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=False,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add_all([primary, replica])
    db.commit()
    db.add(
        NodeSyncGroup(
            name="main",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=f"[{replica.id}]",
            sync_mode="auto",
        )
    )
    db.commit()
    monkeypatch.setattr(database_module, "SessionLocal", factory)
    try:
        yield SimpleNamespace(db=db, factory=factory, primary=primary, replica=replica)
    finally:
        db.close()
        engine.dispose()


def _capture_task(monkeypatch):
    captured: dict = {}

    def _enqueue(task_type, task_callable, *, created_by_username=None, queued_message=None, subject_key=None):
        captured["task_type"] = task_type
        captured["callable"] = task_callable
        captured["queued_message"] = queued_message
        return SimpleNamespace(id="task-replica")

    monkeypatch.setattr(background_task_service, "enqueue_background_task", _enqueue)
    return captured


class _Adapter:
    """Replica agent that records DNS calls; ``error`` makes them fail."""

    def __init__(self):
        self.calls: list[dict] = []
        self.error: str | None = None
        self.answer: dict = {}
        self.options = [dict(value=v, label=label) for v, label in ANTIZAPRET_DNS_OPTIONS]

    def get_dns_servers(self):
        return {"supported": True, "antizapret_options": self.options}

    def apply_dns_servers(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise RuntimeError(self.error)
        return {"antizapret": str(kwargs["antizapret"]), "antizapret_options": self.options, **self.answer}


@pytest.fixture()
def dns_change(topology, monkeypatch, tmp_path):
    monkeypatch.setattr(client_sync, "HA_GROUP_LOCK_DIR", tmp_path)
    captured = _capture_task(monkeypatch)
    adapter = _Adapter()
    monkeypatch.setattr(replica_apply, "get_adapter_for_node", lambda node: adapter)

    def _change(**params):
        task_id = replica_apply.enqueue_replica_apply(topology.db, topology.primary.id, "dns_servers", params)
        return task_id, captured.get("callable")

    return SimpleNamespace(change=_change, adapter=adapter, captured=captured)


def _unapplied(topology) -> list[tuple[int, str, str | None]]:
    with topology.factory() as fresh:
        return [(row.node_id, row.operation, row.error) for row in fresh.query(ReplicaPendingChange)]


def test_enqueue_returns_before_the_replica_is_touched(topology, dns_change):
    task_id, _run = dns_change.change(antizapret="1", vpn="2")

    assert task_id == "task-replica"
    assert dns_change.captured["task_type"] == "replica_apply"
    assert dns_change.adapter.calls == []


def test_a_change_the_replica_missed_is_kept_until_it_is_applied(topology, dns_change):
    """The nodes cannot be compared by DNS: without the record the group looked ready."""
    dns_change.adapter.error = "узел занят"
    _task_id, run = dns_change.change(antizapret="1", vpn="2")

    result = run()

    assert result["success"] is False
    assert "узел занят" in result["warnings"][0]
    assert _unapplied(topology) == [(topology.replica.id, "dns_servers", "узел занят")]
    with topology.factory() as fresh:
        group = fresh.query(NodeSyncGroup).one()
        assert group.sync_status == SyncStatus.failed
        found = _replica_change_mismatches(fresh, group)
        assert [item["kind"] for item in found[topology.replica.id]] == ["replica_change"]

        dns_change.adapter.error = None
        assert replica_apply.heal_replica_changes(fresh, group)["errors"] == []
    assert _unapplied(topology) == []


def test_a_replica_without_a_connection_does_not_stop_the_others(topology, dns_change, monkeypatch):
    second = Node(name="second", host="10.0.0.3", port=9100, api_key_hash="hash", node_kind="vpn", node_metadata="{}")
    topology.db.add(second)
    topology.db.commit()
    topology.db.query(NodeSyncGroup).one().replica_node_ids = json.dumps([topology.replica.id, second.id])
    topology.db.commit()

    def _connect(node):
        if node.id == topology.replica.id:
            raise HTTPException(status_code=503, detail="нет ключа")
        return dns_change.adapter

    monkeypatch.setattr(replica_apply, "get_adapter_for_node", _connect)
    _task_id, run = dns_change.change(antizapret="1", vpn="2")

    assert run()["success"] is False
    assert dns_change.adapter.calls == [{"antizapret": "1", "vpn": "2"}]
    assert _unapplied(topology) == [(topology.replica.id, "dns_servers", "нет ключа")]


def test_leaving_auto_mode_forgets_missed_changes(topology, dns_change):
    """Kept, the old choice would overwrite the newer one after a return to auto."""
    dns_change.change(antizapret="1", vpn="2")

    clear_shadow_links_for_group(topology.db, topology.db.query(NodeSyncGroup).one())
    topology.db.commit()

    assert _unapplied(topology) == []


def test_background_runner_applies_the_latest_choice_once(topology, dns_change):
    _task_id, first = dns_change.change(antizapret="1", vpn=None)
    _task_id, second = dns_change.change(antizapret=None, vpn="9")

    assert first()["success"] is True
    assert second()["success"] is True
    assert dns_change.adapter.calls == [{"antizapret": "1", "vpn": "9"}]
    assert _unapplied(topology) == []


def test_a_warning_from_the_replica_is_not_a_missed_change(topology, dns_change):
    dns_change.adapter.answer = {"warnings": ["проверьте порт"]}
    _task_id, run = dns_change.change(antizapret="1", vpn="2")

    assert run()["success"] is False
    assert _unapplied(topology) == []


def test_preset_supersedes_custom_after_replica_failure(topology, dns_change):
    dns_change.adapter.error = "offline"
    _, first = dns_change.change(antizapret="custom", vpn=1, custom={"antizapret": ["2001:db8::1"]})
    assert not first()["success"]
    dns_change.adapter.error = None
    _, retry = dns_change.change(antizapret=2, vpn=2)
    assert retry()["success"]
    assert dns_change.adapter.calls[-1] == {"antizapret": 2, "vpn": 2}
    assert _unapplied(topology) == []


@pytest.mark.parametrize("old_primary", [False, True])
def test_dns_retry_resolves_the_original_preset_on_the_current_replica(topology, dns_change, old_primary, monkeypatch):
    from app.routers import dns_servers
    from app.schemas import DnsServersUpdate
    from app.services import dns_restore

    adapter = dns_change.adapter
    old = adapter.options
    new = [*old[:5], dict(old[6], value="6")]
    source, target = (old, new) if old_primary else (new, old)
    addresses = {"vpn": ["192.0.2.1"]}
    payload = DnsServersUpdate(antizapret=int(source[-1]["value"]), vpn="custom", custom=addresses)
    dns_servers._replicate_to_replicas(topology.db, topology.primary.id, payload, {"antizapret_options": source})
    run = dns_change.captured["callable"]
    adapter.options = source
    adapter.error = "offline"
    assert not run()["success"]
    adapter.error = None
    adapter.options = target
    value = target[-1]["value"]
    adapter.answer = {
        "vpn": "custom", "custom": addresses, "applied_vpn_dns": "custom",
        "applied_antizapret": value, "dns_revision": "new", "setup_date": "2027",
    }
    assert run()["success"]
    assert adapter.calls[-1] == {"antizapret": int(value), "vpn": "custom", "custom": addresses}
    assert _unapplied(topology) == []
    saved = json.loads(dns_restore._get_setting(topology.db, dns_restore._key(topology.replica)))
    assert saved["choice"] == adapter.calls[-1]
    assert saved["preset"] == source[-1]["label"]
    preview = {"antizapret_options": source}
    dns_restore.show_saved_dns(topology.db, topology.replica, preview)
    assert preview["antizapret"] == source[-1]["value"]
    # A reinstall can switch the numbering back. Re-resolve the stored identity before replay.
    adapter.options = source
    adapter.get_dns_servers = lambda: {
        "supported": True, "stock_dns": True, "antizapret_options": source,
        "setup_date": "2028", "dns_revision": "next",
    }
    adapter.answer.update(applied_antizapret=source[-1]["value"], setup_date="2028")
    monkeypatch.setattr(dns_restore, "get_adapter_for_node", lambda _: adapter)
    dns_restore._restore(topology.db, topology.replica, json.dumps(saved))
    assert adapter.calls[-1] == {**payload.model_dump(), "expected_revision": "next"}


@pytest.mark.parametrize("case", ["missing", "ambiguous", "legacy6", "legacy7", "unknown", "changed"])
def test_dns_unconfirmed_identity_keeps_pending_change(topology, dns_change, case):
    adapter = dns_change.adapter
    label = adapter.options[5]["label"]
    params = {"antizapret": 7 if case == "legacy7" else 6, "vpn": 2}
    if not case.startswith("legacy"):
        params["preset"] = None if case == "unknown" else label
    if case == "missing":
        adapter.options = [*adapter.options[:5], dict(adapter.options[6], value="6")]
    elif case == "ambiguous":
        adapter.options[6]["label"] = label
    elif case == "changed":
        adapter.answer = {"antizapret_options": []}
    _, run = dns_change.change(**params)
    assert not run()["success"]
    assert len(adapter.calls) == int(case == "changed")
    assert _unapplied(topology)[0][2]
    if case.startswith("legacy"):
        assert not run()["success"]
        assert not adapter.calls
        assert _unapplied(topology)[0][2]


def test_newer_dns_choice_replaces_inflight_replica_preflight(topology, dns_change):
    adapter = dns_change.adapter
    read = adapter.get_dns_servers

    def replace_choice():
        adapter.get_dns_servers = read
        dns_change.change(antizapret=2, vpn=2)
        return read()

    adapter.get_dns_servers = replace_choice
    _, first = dns_change.change(antizapret=1, vpn=2)
    first()
    assert not adapter.calls
    assert dns_change.captured["callable"]()["success"]
    assert adapter.calls == [{"antizapret": 2, "vpn": 2}]
    assert _unapplied(topology) == []


@pytest.mark.parametrize("operation", ["openvpn_mtu", "openvpn_dco"])
@pytest.mark.parametrize("offline", [True, False])
def test_replica_baseline_precedes_the_first_write_and_survives_retry(topology, dns_change, operation, offline):
    adapter = dns_change.adapter
    node_id = topology.replica.id
    state = {"mtu_openvpn": 1380, "dco": "off"}
    reads = []
    writes = []

    def read_state():
        reads.append(True)
        if len(reads) == 1:
            if offline:
                raise HTTPException(503, "offline")
            return {"mtu_openvpn": "mixed", "dco": "unknown"}
        return dict(state)

    def write(*args, **kwargs):
        with topology.factory() as fresh:
            assert fresh.get(OpenVpnBaseline, node_id).values == {"mtu_openvpn": 1380, "dco": "off"}
        writes.append(True)
        state.update(mtu_openvpn=1300, dco="on")
        if len(writes) == 1:
            raise HTTPException(503, "response lost")
        return state

    adapter.get_openvpn_tuning = read_state
    adapter.apply_mtu = adapter.apply_dco = write
    params = {"openvpn_mtu": 1300} if operation == "openvpn_mtu" else {"enabled": True}
    replica_apply.enqueue_replica_apply(topology.db, topology.primary.id, operation, params)
    run = dns_change.captured["callable"]
    assert not run()["success"] and not writes
    assert not run()["success"] and len(writes) == 1
    assert run()["success"] and len(writes) == 2
    assert len(reads) == 2
    assert _unapplied(topology) == []


def test_dns_restore_checks_replica_mode_and_actual_installation(topology, dns_change, monkeypatch):
    from app.services import dns_restore

    custom = {"antizapret": ["2001:db8::1", "192.0.2.1"]}
    adapter = dns_change.adapter
    adapter.answer = {
        "antizapret": "custom", "vpn": "1", "custom": custom, "applied_antizapret": "custom",
        "applied_vpn_dns": "custom", "dns_revision": "a", "setup_date": "2026",
    }
    _, first = dns_change.change(antizapret="custom", vpn=1, custom=custom)
    assert first()["success"]
    monkeypatch.setattr(dns_restore, "is_nodes_enabled", lambda: True)
    monkeypatch.setattr(dns_restore, "is_openvpn_enabled", lambda: True)
    monkeypatch.setattr(dns_restore, "get_adapter_for_node", lambda _: adapter)
    adapter.get_dns_servers = lambda: {
        "supported": True, "stock_dns": True, "dns_revision": "b", "setup_date": "2027",
    }
    topology.db.query(NodeSyncGroup).update({"sync_mode": "manual_full"})
    topology.db.commit()
    dns_restore.check_dns()
    assert len(adapter.calls) == 1
    topology.db.query(NodeSyncGroup).update({"sync_mode": "auto"})
    topology.db.commit()
    adapter.answer["setup_date"] = "2027"
    dns_restore.check_dns()
    assert adapter.calls[1] == {**adapter.calls[0], "expected_revision": "b"}


def test_manual_full_group_is_not_scheduled(topology, dns_change):
    topology.db.query(NodeSyncGroup).update({"sync_mode": "manual_full"})
    topology.db.commit()

    task_id, run = dns_change.change(antizapret="1", vpn="2")

    assert task_id is None
    assert run is None
    assert _unapplied(topology) == []


def test_retry_sends_settings_only_where_they_differ_and_verifies(topology, dns_change, monkeypatch):
    dns_change.change(antizapret="1", vpn="2")
    group = topology.db.query(NodeSyncGroup).one()
    group.last_verify_result = json.dumps(
        {
            "replicas": [
                {"node_id": topology.replica.id, "mismatches": [{"kind": "antizapret_settings"}]},
                {"node_id": 99, "mismatches": [{"kind": "openvpn_clients"}]},
            ]
        }
    )
    topology.db.commit()
    healed = []
    monkeypatch.setattr(
        replica_apply, "heal_antizapret_drift", lambda _db, _group, *, replica_ids: healed.append(replica_ids) or {}
    )
    verified = []
    monkeypatch.setattr(verify, "verify_sync_group", lambda _db, item: verified.append(item.id) or {"summary": "ok"})

    assert replica_apply.make_retry_settings_callable(group.id)()["success"] is True
    assert healed == [{topology.replica.id}]
    assert dns_change.adapter.calls == [{"antizapret": "1", "vpn": "2"}]
    assert verified == [group.id]
