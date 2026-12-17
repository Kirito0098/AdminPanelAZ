"""Regression tests for nodes/HA audit r2: timeout budgets, updates, streams."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Node, NodeStatus
from app.services import antizapret, awg2, node_update, node_update_roll, warper
from app.services.node_adapter import RemoteNodeAdapter


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _add_node(db, *, name="n1", status="online", kind="vpn") -> int:
    node = Node(
        name=name,
        host="10.0.0.1",
        port=9100,
        is_local=False,
        node_kind=kind,
        status=NodeStatus[status],
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    return node.id


def test_antizapret_panel_timeouts_outlive_agent_budgets():
    assert antizapret.recreate_profiles_agent_timeout_seconds() > antizapret.RECREATE_PROFILES_TIMEOUT_SECONDS
    assert antizapret.dns_servers_agent_timeout_seconds() > 240
    assert antizapret.client_subnets_agent_timeout_seconds() > 600
    assert antizapret.openvpn_conf_patch_agent_timeout_seconds(units=6) > 6 * 60 * 2
    assert antizapret.openvpn_protocols_agent_timeout_seconds() > 6 * 120
    assert antizapret.openvpn_multihome_agent_timeout_seconds() > 4 * 60
    assert antizapret.openvpn_patch_build_agent_timeout_seconds() > 1800


def test_awg2_and_update_panel_timeouts_outlive_agent_budgets():
    assert awg2.awg2_client_agent_timeout_seconds() > 2 * 2 * 120
    assert awg2.awg2_obfuscation_agent_timeout_seconds() > 180 + 120
    assert awg2.awg2_runtime_agent_timeout_seconds() > 2 * (30 + 30 + 30)
    assert node_update.node_update_agent_timeout_seconds() > 600
    assert node_update.check_updates_agent_timeout_seconds() > 130


def test_node_adapter_uses_panel_timeout_budgets(monkeypatch):
    adapter = RemoteNodeAdapter("10.0.0.5", 9100, "k" * 32)
    timeouts: dict[str, float] = {}

    def fake_request(method, path, **kwargs):
        timeouts[path] = kwargs.get("timeout", 0.0)
        return {}

    monkeypatch.setattr(adapter, "_request", fake_request)
    monkeypatch.setattr(adapter, "_request_bytes", lambda method, path, **kw: timeouts.setdefault(path, kw.get("timeout", 0.0)) or b"")

    adapter.recreate_profiles()
    adapter.apply_dns_servers(antizapret=1, vpn=1)
    adapter.apply_client_subnets(alternative_client_ip=False, alternative_fake_ip=False)
    adapter.apply_openvpn_tuning(duplicate=True, logs=True)
    adapter.apply_protocols({"openvpn-server@antizapret-udp": True})
    adapter.apply_openvpn_patch(2)
    adapter.ensure_openvpn_multihome(True)
    adapter.check_updates()
    adapter.apply_update()
    adapter.awg2_add_client("ivan")
    adapter.awg2_obfuscation_regenerate()
    adapter.apply_awg2_runtime()

    assert timeouts["/configs/recreate-profiles"] == antizapret.recreate_profiles_agent_timeout_seconds()
    assert timeouts["/configs/dns-servers"] == antizapret.dns_servers_agent_timeout_seconds()
    assert timeouts["/configs/client-subnets"] == antizapret.client_subnets_agent_timeout_seconds()
    assert timeouts["/openvpn/tuning"] == antizapret.openvpn_conf_patch_agent_timeout_seconds(units=4)
    assert timeouts["/openvpn/protocols"] == antizapret.openvpn_protocols_agent_timeout_seconds()
    assert timeouts["/openvpn/patch"] == antizapret.openvpn_patch_build_agent_timeout_seconds()
    assert timeouts["/openvpn/multihome"] == antizapret.openvpn_multihome_agent_timeout_seconds()
    assert timeouts["/system/updates"] == node_update.check_updates_agent_timeout_seconds()
    assert timeouts["/system/update"] == node_update.node_update_agent_timeout_seconds()
    assert timeouts["/clients/amneziawg2"] == awg2.awg2_client_agent_timeout_seconds()
    assert timeouts["/awg2/obfuscation/regenerate"] == awg2.awg2_obfuscation_agent_timeout_seconds()
    assert timeouts["/awg2/runtime/apply"] == awg2.awg2_runtime_agent_timeout_seconds()


def test_git_pull_reports_updated_on_success(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    calls: list[list[str]] = []

    def fake_git_run(args, _cwd, *, timeout=120.0):
        calls.append(args)
        if args[:1] == ["fetch"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[:1] == ["symbolic-ref"]:
            return subprocess.CompletedProcess(args, 0, "main\n", "")
        if args[:3] == ["rev-parse", "--abbrev-ref", "@{upstream}"]:
            return subprocess.CompletedProcess(args, 1, "", "")
        if args == ["rev-parse", "origin/main"]:
            return subprocess.CompletedProcess(args, 0, "a" * 40, "")
        if args == ["rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(args, 0, "a" * 40, "")
        if args[:1] == ["merge"]:
            return subprocess.CompletedProcess(args, 0, "Already up to date.", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(node_update, "_git_run", fake_git_run)
    result = node_update.git_pull(repo)
    assert result["success"] is True
    assert result["updated"] is False


def test_apply_node_update_skips_pip_and_restart_when_up_to_date(monkeypatch):
    steps: list[str] = []
    monkeypatch.setattr(node_update, "_missing_mtls_files_for_restart", lambda: [])
    monkeypatch.setattr(
        node_update,
        "git_pull",
        lambda _root: steps.append("pull") or {"success": True, "updated": False, "output": "", "error": None},
    )
    monkeypatch.setattr(node_update, "_pip_install", lambda _root: steps.append("pip") or {"skipped": True})
    monkeypatch.setattr(node_update, "schedule_agent_restart", lambda _root: steps.append("restart"))
    monkeypatch.setattr(
        "app.services.systemd_refresh.refresh_installed_systemd_units",
        lambda *_a, **_k: steps.append("refresh") or {"success": True},
    )

    result = node_update.apply_node_update(agent_version="1.18.1", repo_root=Path("/tmp/repo"))

    assert result["success"] is True
    assert result["updated"] is False
    assert result["restarting"] is False
    assert steps == ["pull"]


class _FakeAdapter:
    def __init__(self, result: dict, *, on_apply=None):
        self.result = result
        self.calls = 0
        self.on_apply = on_apply

    def apply_update(self) -> dict:
        self.calls += 1
        if self.on_apply:
            self.on_apply()
        return dict(self.result)


def _roll_env(db, monkeypatch):
    monkeypatch.setattr(node_update_roll, "SessionLocal", lambda: db)
    monkeypatch.setattr(node_update_roll.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        node_update_roll,
        "update_node_from_health",
        lambda node, health, session: (
            setattr(node, "status", NodeStatus.online if health.get("status") == "online" else NodeStatus.offline),
            session.add(node),
            session.commit(),
        ),
    )
    monkeypatch.setattr(node_update_roll, "check_node_health", lambda _node: {"status": "online"})


def test_rolling_update_skips_up_to_date_node(db, monkeypatch):
    _roll_env(db, monkeypatch)
    node_id = _add_node(db)
    adapter = _FakeAdapter({"success": True, "updated": False, "message": "Узел уже на актуальной версии"})
    monkeypatch.setattr(node_update_roll, "get_adapter_for_node", lambda _node: adapter)

    result = node_update_roll.run_node_update_roll(node_ids=[node_id])

    output = json.loads(result["output"])
    assert adapter.calls == 1
    assert [entry["node_id"] for entry in output["skipped"]] == [node_id]
    assert output["succeeded"] == []


def test_rolling_update_releases_session_before_network_call(db, monkeypatch):
    _roll_env(db, monkeypatch)
    node_id = _add_node(db)
    observed: list[bool] = []

    def check_session():
        observed.append(db.in_transaction())

    adapter = _FakeAdapter({"success": True}, on_apply=check_session)
    monkeypatch.setattr(node_update_roll, "get_adapter_for_node", lambda _node: adapter)

    node_update_roll.run_node_update_roll(node_ids=[node_id])

    assert observed == [False]


def test_enqueue_roll_refuses_when_another_roll_is_active(db):
    from app.models import BackgroundTask

    node_id = _add_node(db)
    db.add(BackgroundTask(id="active", task_type="node_update_roll", status="running", message="roll"))
    db.commit()
    with pytest.raises(node_update_roll.NodeUpdateRollConflictError):
        node_update_roll.enqueue_node_update_roll(db, node_ids=[node_id], actor_username="admin")


def test_rolling_endpoint_maps_conflict_to_409(db, monkeypatch):
    from app.routers import nodes as nodes_router

    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(
        nodes_router,
        "enqueue_node_update_roll",
        MagicMock(side_effect=node_update_roll.NodeUpdateRollConflictError("already running")),
    )
    with pytest.raises(HTTPException) as exc:
        nodes_router.rolling_node_update(
            SimpleNamespace(node_ids=[1]),
            request=SimpleNamespace(),
            admin=SimpleNamespace(id=1, username="admin"),
            db=db,
        )
    assert exc.value.status_code == 409


def test_single_update_endpoint_refuses_while_roll_is_active(db, monkeypatch):
    from app.routers import nodes as nodes_router
    from app.models import BackgroundTask

    node_id = _add_node(db)
    db.add(
        BackgroundTask(
            id="t1",
            task_type="node_update_roll",
            status="running",
            message="roll",
        )
    )
    db.commit()
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    with pytest.raises(HTTPException) as exc:
        nodes_router.apply_node_update_endpoint(
            node_id,
            SimpleNamespace(),
            request=SimpleNamespace(),
            admin=SimpleNamespace(id=1, username="admin"),
            db=db,
        )
    assert exc.value.status_code == 409


def test_single_update_endpoint_refuses_while_node_lock_held(db, monkeypatch):
    from app.routers import nodes as nodes_router

    node_id = _add_node(db)
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "_detach_node_for_network", lambda _db, _node: None)
    monkeypatch.setattr(nodes_router, "get_adapter_for_node", lambda _node: MagicMock())
    held = threading.Event()
    release = threading.Event()

    def hold():
        with node_update_roll.node_update_lock(node_id):
            held.set()
            release.wait(2.0)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(1.0)
    try:
        with pytest.raises(HTTPException) as exc:
            nodes_router.apply_node_update_endpoint(
                node_id,
                SimpleNamespace(),
                request=SimpleNamespace(),
                admin=SimpleNamespace(id=1, username="admin"),
                db=db,
            )
        assert exc.value.status_code == 409
    finally:
        release.set()
        thread.join()


def test_awg2_install_stream_timeout_kills_process_and_releases_lock(tmp_path, monkeypatch):
    lock_path = tmp_path / "awg2.lock"
    monkeypatch.setattr(awg2, "AWG2_INSTALL_LOCK", lock_path)
    monkeypatch.setattr(awg2, "AWG2_INSTALL_STREAM_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(awg2, "build_install_argv", lambda *_a, **_k: ["sleep", "5"])

    events = list(awg2.iter_install_stream_events("update"))

    assert events[-1]["event"] == "error"
    assert "Таймаут" in events[-1]["detail"]
    handle = awg2._acquire_install_lock()
    assert handle is not None
    handle.close()


def test_awg2_install_stream_close_does_not_kill_running_process(tmp_path, monkeypatch):
    lock_path = tmp_path / "awg2.lock"
    monkeypatch.setattr(awg2, "AWG2_INSTALL_LOCK", lock_path)
    monkeypatch.setattr(awg2, "AWG2_INSTALL_STREAM_TIMEOUT_SECONDS", 10.0)
    monkeypatch.setattr(awg2, "build_install_argv", lambda *_a, **_k: ["sleep", "0.8"])

    events = awg2.iter_install_stream_events("update")
    first = next(events)
    assert first["event"] == "start"
    # Закрытие просмотра (обрыв SSE) не должно останавливать операцию на узле.
    events.close()

    handle = awg2._acquire_install_lock()
    if handle is not None:
        handle.close()
        raise AssertionError("install lock released right after the stream viewer closed")

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        handle = awg2._acquire_install_lock()
        if handle is not None:
            handle.close()
            break
        time.sleep(0.05)
    else:
        raise AssertionError("install job did not release lock after process exit")


def test_warper_update_stream_timeout_releases_lock(tmp_path, monkeypatch):
    lock_path = tmp_path / "warper.lock"
    monkeypatch.setattr(warper, "WARPER_UPDATE_LOCK", lock_path)
    monkeypatch.setattr(warper, "WARPER_UPDATE_STREAM_TIMEOUT_SECONDS", 0.05)
    service = warper.WarperService.__new__(warper.WarperService)
    proc = subprocess.Popen(
        ["sleep", "5"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    monkeypatch.setattr(service, "_updates_method", lambda _name: (lambda: (proc, None)))
    try:
        events = list(service.iter_update_stream_events())
    finally:
        if proc.poll() is None:
            proc.kill()
    assert events[-1]["event"] == "error"
    assert "Таймаут" in events[-1]["detail"]
    handle = service._acquire_update_lock()
    assert handle is not None
    handle.close()
