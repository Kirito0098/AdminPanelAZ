"""Regression tests for nodes/HA audit r2: timeout budgets, updates, streams."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Node, NodeStatus
from app.services import awg2, node_update, node_update_roll, warper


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


def test_awg2_and_update_panel_timeouts_outlive_agent_budgets():
    assert awg2.awg2_client_agent_timeout_seconds() > 2 * 2 * 120
    assert awg2.awg2_obfuscation_agent_timeout_seconds() > 180 + 120
    assert awg2.awg2_runtime_agent_timeout_seconds() > 2 * (30 + 30 + 30)
    assert node_update.node_update_agent_timeout_seconds() > 600
    assert node_update.check_updates_agent_timeout_seconds() > 130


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
    assert events[-1]["detail"]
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
    assert events[-1]["detail"]
    handle = service._acquire_update_lock()
    assert handle is not None
    handle.close()
