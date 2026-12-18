"""Rolling node update: dedup, proxy/offline/local handling, restart wait, task output."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import BackgroundTask, Node, NodeStatus
from app.services import node_update_roll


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


class FakeAdapter:
    def __init__(self, result: dict):
        self.result = result
        self.calls = 0

    def apply_update(self) -> dict:
        self.calls += 1
        return dict(self.result)


def _add_node(db, *, name: str, kind: str = "vpn", local: bool = False, status: str = "online") -> int:
    node = Node(
        name=name,
        host="127.0.0.1" if local else "10.0.0.1",
        port=9100,
        is_local=local,
        node_kind=kind,
        status=NodeStatus[status],
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    return node.id


def _apply_health(node: Node, health: dict, db) -> None:
    node.status = NodeStatus.online if health.get("status") == "online" else NodeStatus.offline
    db.add(node)
    db.commit()


@pytest.fixture()
def rolling(db, monkeypatch):
    monkeypatch.setattr(node_update_roll, "SessionLocal", lambda: db)
    monkeypatch.setattr(node_update_roll.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(node_update_roll, "update_node_from_health", _apply_health)
    monkeypatch.setattr(node_update_roll, "check_node_health", lambda _node: {"status": "online"})
    return db


def _use_adapters(monkeypatch, adapters: dict[int, FakeAdapter]) -> None:
    monkeypatch.setattr(node_update_roll, "get_adapter_for_node", lambda node: adapters[node.id])


def test_roll_deduplicates_ids_and_reports_task_output(rolling, monkeypatch):
    first_id = _add_node(rolling, name="n1")
    second_id = _add_node(rolling, name="n2")
    adapters = {first_id: FakeAdapter({"success": True}), second_id: FakeAdapter({"success": True})}
    _use_adapters(monkeypatch, adapters)

    result = node_update_roll.run_node_update_roll(node_ids=[first_id, second_id, first_id])

    assert adapters[first_id].calls == 1
    assert adapters[second_id].calls == 1
    output = json.loads(result["output"])
    assert output["node_ids"] == [first_id, second_id]
    assert output["total"] == 2
    assert len(output["succeeded"]) == 2
    assert output["failed"] == []
    assert output["skipped"] == []


def test_roll_rejects_proxy_node(rolling, monkeypatch):
    proxy_id = _add_node(rolling, name="proxy-ru", kind="proxy")
    adapter = FakeAdapter({"success": True})
    _use_adapters(monkeypatch, {proxy_id: adapter})

    result = node_update_roll.run_node_update_roll(node_ids=[proxy_id])

    output = json.loads(result["output"])
    assert adapter.calls == 0
    assert output["succeeded"] == []
    assert "узел" in output["failed"][0]["error"]


def test_roll_skips_node_still_offline(rolling, monkeypatch):
    offline_id = _add_node(rolling, name="dead", status="offline")
    adapter = FakeAdapter({"success": True})
    _use_adapters(monkeypatch, {offline_id: adapter})
    monkeypatch.setattr(node_update_roll, "check_node_health", lambda _node: {"status": "offline"})

    result = node_update_roll.run_node_update_roll(node_ids=[offline_id])

    output = json.loads(result["output"])
    assert adapter.calls == 0
    assert output["failed"][0]["error"]


def test_roll_fails_node_whose_agent_does_not_come_back(rolling, monkeypatch):
    node_id = _add_node(rolling, name="slow")
    _use_adapters(monkeypatch, {node_id: FakeAdapter({"success": True, "restarting": True})})
    monkeypatch.setattr(node_update_roll, "check_node_health", lambda _node: {"status": "offline"})

    result = node_update_roll.run_node_update_roll(node_ids=[node_id])

    output = json.loads(result["output"])
    assert output["succeeded"] == []
    assert output["failed"][0]["ok"] is False


def test_roll_waits_until_agent_answers_after_restart(rolling, monkeypatch):
    node_id = _add_node(rolling, name="restarted")
    _use_adapters(monkeypatch, {node_id: FakeAdapter({"success": True, "restarting": True})})
    answers = iter([{"status": "offline"}, {"status": "online"}])
    monkeypatch.setattr(node_update_roll, "check_node_health", lambda _node: next(answers))

    result = node_update_roll.run_node_update_roll(node_ids=[node_id])

    output = json.loads(result["output"])
    assert [entry["node_id"] for entry in output["succeeded"]] == [node_id]
    assert output["failed"] == []
    assert rolling.get(Node, node_id).status == NodeStatus.online


def test_roll_skips_local_node(rolling, monkeypatch):
    local_id = _add_node(rolling, name="panel-host", local=True)
    adapter = FakeAdapter({"success": True})
    _use_adapters(monkeypatch, {local_id: adapter})

    result = node_update_roll.run_node_update_roll(node_ids=[local_id])

    output = json.loads(result["output"])
    assert adapter.calls == 0
    assert output["failed"] == []
    assert [entry["node_id"] for entry in output["skipped"]] == [local_id]


@pytest.mark.parametrize(
    ("name", "kind", "local", "node_ids"),
    [
        ("missing", "vpn", False, [4242]),
        ("panel-host", "vpn", True, None),
        ("proxy-ru", "proxy", False, None),
    ],
    ids=["missing", "local", "proxy"],
)
def test_enqueue_roll_rejects_unusable_nodes(rolling, monkeypatch, name, kind, local, node_ids):
    service = MagicMock()
    monkeypatch.setattr(node_update_roll, "background_task_service", service)
    valid_id = _add_node(rolling, name="vpn-1")
    rejected_id = _add_node(rolling, name=name, kind=kind, local=local)

    ids = [valid_id, rejected_id] if node_ids is None else node_ids
    with pytest.raises(ValueError) as exc:
        node_update_roll.enqueue_node_update_roll(rolling, node_ids=ids, actor_username="admin")

    assert str(rejected_id) in str(exc.value) or name in str(exc.value)
    service.enqueue_background_task.assert_not_called()
    assert rolling.query(BackgroundTask).count() == 0


def test_enqueue_roll_rejects_empty_node_list(rolling):
    with pytest.raises(ValueError):
        node_update_roll.enqueue_node_update_roll(rolling, node_ids=[], actor_username="admin")


def test_concurrent_roll_enqueue_creates_only_one_task(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'panel.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    setup = factory()
    try:
        node_id = _add_node(setup, name="n1")
    finally:
        setup.close()

    barrier = threading.Barrier(2)

    class _ControlledRollService:
        def __init__(self):
            self.created: list[str] = []

        def enqueue_background_task(self, task_type, task_callable, **kwargs):
            try:
                barrier.wait(timeout=1.0)
            except threading.BrokenBarrierError:
                pass
            task_id = f"roll-{threading.get_ident()}"
            with factory() as session:
                session.add(
                    BackgroundTask(
                        id=task_id,
                        task_type=task_type,
                        status="queued",
                        message=kwargs.get("queued_message"),
                        subject_key=kwargs.get("subject_key"),
                    )
                )
                session.commit()
            self.created.append(task_id)
            return SimpleNamespace(id=task_id)

    service = _ControlledRollService()
    monkeypatch.setattr(node_update_roll, "background_task_service", service)
    results: list[str] = []
    start = threading.Barrier(2)

    def run_one():
        session = factory()
        try:
            start.wait(timeout=2)
            try:
                node_update_roll.enqueue_node_update_roll(
                    session, node_ids=[node_id], actor_username="admin"
                )
                results.append("created")
            except Exception as exc:  # noqa: BLE001 - the test inspects the rejection
                results.append(type(exc).__name__)
        finally:
            session.close()

    threads = [threading.Thread(target=run_one) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert sorted(results) == ["NodeUpdateRollConflictError", "created"]
    assert len(service.created) == 1
    engine.dispose()


def test_single_update_rechecks_active_roll_under_node_lock(rolling, monkeypatch):
    from app.routers import nodes as nodes_router

    node_id = _add_node(rolling, name="n1")
    adapter = FakeAdapter({"success": True, "message": "ok"})
    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(nodes_router, "_detach_node_for_network", lambda _db, _node: None)
    monkeypatch.setattr(nodes_router, "check_node_health", lambda _node: {"status": "online"})
    monkeypatch.setattr(nodes_router, "update_node_from_health", lambda _node, _health, _db: None)

    @contextmanager
    def lock_that_queues_roll(_node_id):
        rolling.add(
            BackgroundTask(
                id="race-roll",
                task_type="node_update_roll",
                status="running",
                message="roll",
            )
        )
        rolling.commit()
        yield

    monkeypatch.setattr(nodes_router, "node_update_lock", lock_that_queues_roll)

    with pytest.raises(HTTPException) as exc:
        nodes_router.apply_node_update_endpoint(
            node_id,
            SimpleNamespace(),
            request=SimpleNamespace(),
            admin=SimpleNamespace(id=1, username="admin"),
            db=rolling,
        )

    assert exc.value.status_code == 409
    assert adapter.calls == 0


def test_update_endpoint_rejects_local_node(rolling, monkeypatch):
    from app.routers import nodes as nodes_router

    monkeypatch.setattr(nodes_router, "is_nodes_enabled", lambda _db: True)
    node_id = _add_node(rolling, name="panel-host", local=True)

    with pytest.raises(HTTPException) as exc:
        nodes_router.apply_node_update_endpoint(
            node_id,
            SimpleNamespace(),
            request=SimpleNamespace(),
            admin=SimpleNamespace(id=1, username="admin"),
            db=rolling,
        )

    assert exc.value.status_code == 400
    assert "вместе с панелью" in exc.value.detail
