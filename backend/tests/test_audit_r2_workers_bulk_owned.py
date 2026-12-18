from __future__ import annotations

import asyncio
import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, User, UserNodeAssignment, UserRole, VpnConfig, VpnType
from app.services import admin_notify, background_gate, bulk_user_nodes, bulk_user_nodes_notify, lifespan_workers, worker_lifecycle
from app.services.bulk_user_nodes import (
    BulkNodesScope,
    apply_bulk_user_node,
    build_bulk_nodes_preview,
    enqueue_bulk_user_nodes,
)


class _FeatureService:
    def is_enabled(self, key: str) -> bool:
        return True


class _TaskService:
    def find_active_task(self, task_type: str, subject_key: str | None = None):
        return None

    def find_active_subject_keys(self, task_type: str, subject_keys: list[str]) -> set[str]:
        return set()

    def create_queued_task(self, *args, **kwargs) -> str:
        return "task-1"

    def get_task(self, task_id: str):
        return SimpleNamespace(id=task_id)

    def run_background_task(self, task_id: str, task_callable) -> None:
        raise AssertionError("background task must not run in tests")


@pytest.fixture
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


@pytest.fixture(autouse=True)
def _patch(monkeypatch):
    monkeypatch.setattr(bulk_user_nodes, "forget_confirmed_node", lambda: None)
    monkeypatch.setattr(bulk_user_nodes, "get_feature_service", lambda: _FeatureService())
    monkeypatch.setattr(bulk_user_nodes, "background_task_service", _TaskService())
    monkeypatch.setattr(
        "app.services.user_provisioning.get_feature_service", lambda: _FeatureService()
    )
    monkeypatch.setattr(bulk_user_nodes, "_notify_admin", lambda **_kwargs: None)
    monkeypatch.setattr(
        bulk_user_nodes, "_submit_in_current_context", lambda *_args, **_kwargs: None
    )


def _node(db, name: str, host: str, *, status: NodeStatus = NodeStatus.online) -> Node:
    node = Node(
        name=name,
        host=host,
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        status=status,
        is_local=False,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _user(
    db,
    username: str,
    *,
    base: str | None = None,
    protocols: tuple[str, ...] = ("wireguard",),
    telegram_id: str | None = None,
) -> User:
    user = User(
        username=username,
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        client_base_name=base or username,
        plan_config_indexes="[1]",
        desired_protocols=json.dumps(list(protocols)),
        telegram_id=telegram_id,
        provision_state="ok",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _assign(db, user: User, node: Node) -> None:
    db.add(UserNodeAssignment(user_id=user.id, node_id=node.id))
    db.commit()


def _config(
    db, node: Node, user: User, name: str, vpn_type: VpnType = VpnType.wireguard
) -> VpnConfig:
    config = VpnConfig(
        node_id=node.id,
        client_name=name,
        vpn_type=vpn_type,
        owner_id=user.id,
        cert_expire_days=3650,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


def test_failed_add_keeps_retry_creating_missing_plan_configs(db, monkeypatch):
    new = _node(db, "new", "127.0.0.2")
    alice = _user(db, "alice", base="ivan")
    monkeypatch.setattr(
        bulk_user_nodes,
        "provision_config",
        MagicMock(side_effect=RuntimeError("узел занят")),
    )

    first = apply_bulk_user_node(
        db, user=alice, action="add", node=new, to_node=None, actor=alice
    )

    assert first.status == "failed"
    assert db.query(UserNodeAssignment).filter_by(user_id=alice.id, node_id=new.id).first()

    preview = build_bulk_nodes_preview(
        db,
        action="add",
        node_id=new.id,
        to_node_id=None,
        scope=BulkNodesScope(mode="all"),
    )
    assert [row["user_id"] for row in preview.affected] == [alice.id]
    assert not preview.skipped.get("already_assigned")

    def fake_provision(_db, *, node, client_name, vpn_type, owner, **_kwargs):
        cfg = VpnConfig(
            node_id=node.id,
            client_name=client_name,
            vpn_type=vpn_type,
            owner_id=owner.id,
        )
        _db.add(cfg)
        _db.commit()
        return cfg, None, None

    monkeypatch.setattr(bulk_user_nodes, "provision_config", fake_provision)

    second = apply_bulk_user_node(
        db, user=alice, action="add", node=new, to_node=None, actor=alice
    )

    assert second.status == "ok"
    assert second.created == 1
    assert db.query(VpnConfig).filter_by(node_id=new.id, client_name="ivan").first()


def test_create_plan_configs_rolls_back_failed_session_between_items(db, monkeypatch):
    node = _node(db, "node", "127.0.0.1")
    alice = _user(db, "alice", base="ivan", protocols=("openvpn", "wireguard"))
    bob = _user(db, "bob", base="bob")
    _config(db, node, bob, "foreign", VpnType.openvpn)

    def fake_provision(session, *, node, client_name, vpn_type, owner, **_kwargs):
        if vpn_type == VpnType.openvpn:
            session.add(
                VpnConfig(
                    node_id=node.id,
                    client_name="foreign",
                    vpn_type=VpnType.openvpn,
                    owner_id=owner.id,
                )
            )
            session.flush()
        cfg = VpnConfig(
            node_id=node.id,
            client_name=client_name,
            vpn_type=vpn_type,
            owner_id=owner.id,
        )
        session.add(cfg)
        session.commit()
        return cfg, None, None

    monkeypatch.setattr(bulk_user_nodes, "provision_config", fake_provision)

    created, errors = bulk_user_nodes._create_plan_configs(
        db, user=alice, node=node, actor=alice
    )

    assert created == 1
    assert len(errors) == 1
    assert (
        db.query(VpnConfig)
        .filter_by(node_id=node.id, client_name="ivan", vpn_type=VpnType.wireguard)
        .first()
    )


def test_apply_remove_rolls_back_failed_session_between_configs(db, monkeypatch):
    old = _node(db, "old", "127.0.0.1")
    other = _node(db, "other", "127.0.0.3")
    alice = _user(db, "alice", base="ivan", protocols=("openvpn", "wireguard"))
    bob = _user(db, "bob", base="bob")
    _assign(db, alice, old)
    _assign(db, alice, other)
    _config(db, old, alice, "ivan", VpnType.openvpn)
    _config(db, old, alice, "ivan", VpnType.wireguard)
    _config(db, old, bob, "foreign", VpnType.openvpn)

    def fake_deprovision(session, *, config, actor, notify):
        if config.vpn_type == VpnType.openvpn:
            session.add(
                VpnConfig(
                    node_id=old.id,
                    client_name="foreign",
                    vpn_type=VpnType.openvpn,
                    owner_id=alice.id,
                )
            )
            session.flush()
        session.delete(config)
        session.commit()
        return None

    monkeypatch.setattr(bulk_user_nodes, "deprovision_config", fake_deprovision)

    result = apply_bulk_user_node(
        db, user=alice, action="remove", node=old, to_node=None, actor=alice
    )

    assert result.status == "failed"
    assert result.deleted == 1
    assert len(result.error.split(";")) == 1


def test_concurrent_bulk_enqueue_creates_only_one_task(db, monkeypatch):
    class _SlowTaskService:
        def __init__(self):
            self.guard = threading.Lock()
            self.active: str | None = None
            self.created = 0

        def find_active_task(self, task_type, subject_key=None):
            with self.guard:
                current = self.active
            time.sleep(0.2)
            return SimpleNamespace(id=current) if current else None

        def create_queued_task(self, *args, **kwargs):
            with self.guard:
                self.active = "task-1"
                self.created += 1
            return "task-1"

        def get_task(self, task_id):
            return SimpleNamespace(id=task_id)

        def run_background_task(self, task_id, task_callable):
            raise AssertionError("background task must not run in tests")

    service = _SlowTaskService()
    monkeypatch.setattr(bulk_user_nodes, "background_task_service", service)
    monkeypatch.setattr(bulk_user_nodes, "_bulk_enqueue_lock_path", lambda _db: None)
    monkeypatch.setattr(
        bulk_user_nodes,
        "build_bulk_nodes_preview",
        lambda *_args, **_kwargs: SimpleNamespace(
            node_label="node", affected=[{"user_id": 1}], skipped={}
        ),
    )
    body = bulk_user_nodes.BulkNodesRequest(action="add", node_id=1)
    actor = SimpleNamespace(id=1, username="admin")
    results: list[str] = []
    start_barrier = threading.Barrier(2)

    def run_one():
        start_barrier.wait(timeout=2)
        try:
            enqueue_bulk_user_nodes(db, body=body, actor=actor)
            results.append("created")
        except Exception as exc:  # noqa: BLE001 - the test inspects the rejection
            results.append(f"{type(exc).__name__}:{getattr(exc, 'status_code', '')}")

    threads = [threading.Thread(target=run_one) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert sorted(results) == ["HTTPException:409", "created"]
    assert service.created == 1


def test_seed_database_releases_migrations_lock_and_closes_session_before_adapter(tmp_path, monkeypatch):
    import app.main as main

    db_path = tmp_path / "adminpanel.db"
    engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    seed = factory()
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    node = Node(
        name="node",
        host="127.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        status=NodeStatus.online,
        is_local=False,
        node_metadata="{}",
    )
    seed.add_all([admin, node])
    seed.commit()
    admin_id = admin.id
    node_id = node.id
    seed.close()

    open_sessions: set[int] = set()

    class _TrackedSession:
        def __init__(self):
            self._session = factory()
            self._key = id(self)
            open_sessions.add(self._key)

        def close(self):
            open_sessions.discard(self._key)
            self._session.close()

        def __getattr__(self, name):
            return getattr(self._session, name)

    depth = {"lock": 0}
    observed: dict[str, object] = {}

    @contextmanager
    def fake_migrations_lock():
        depth["lock"] += 1
        try:
            yield
        finally:
            depth["lock"] -= 1

    class _FakeAdapter:
        def list_openvpn_clients(self):
            observed["lock_depth"] = depth["lock"]
            observed["sessions_open"] = len(open_sessions)
            return ["alice", "bob"]

        def list_wireguard_clients(self):
            observed["lock_depth"] = depth["lock"]
            observed["sessions_open"] = len(open_sessions)
            return ["alice"]

    adapter = _FakeAdapter()
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", _TrackedSession)
    monkeypatch.setattr(main, "migrations_lock", fake_migrations_lock)
    monkeypatch.setattr(main.Base.metadata, "create_all", lambda bind: None)
    monkeypatch.setattr(main, "run_db_migrations", lambda: None)
    monkeypatch.setattr(main, "run_cidr_db_migrations", lambda: None)
    monkeypatch.setattr(main, "upsert_bootstrap_admin", lambda *_a, **_k: "skipped")
    monkeypatch.setattr(main, "sync_local_node", lambda _db: None)
    monkeypatch.setattr(main, "repair_stale_active_node", lambda _db: None)
    monkeypatch.setattr(main, "get_active_node", lambda _db: SimpleNamespace(id=node_id))
    monkeypatch.setattr(main, "get_active_adapter", lambda _db: adapter)

    statements: list[str] = []

    def _record(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _record)
    try:
        main.seed_database()
        first_pass = list(statements)
        statements.clear()
        main.seed_database()
        second_pass = list(statements)
    finally:
        event.remove(engine, "before_cursor_execute", _record)
        engine.dispose()

    assert observed == {"lock_depth": 0, "sessions_open": 0}
    assert len([sql for sql in first_pass if "FROM vpn_configs" in sql]) <= 1
    assert second_pass == []
    check = factory()
    try:
        names = {
            (row.client_name, row.vpn_type.value)
            for row in check.query(VpnConfig).filter_by(node_id=node_id).all()
        }
        assert names == {("alice", "openvpn"), ("bob", "openvpn"), ("alice", "wireguard")}
        assert all(row.owner_id == admin_id for row in check.query(VpnConfig).all())
    finally:
        check.close()


def test_takeover_retries_start_failure_after_releasing_lock(monkeypatch):
    class _Lock:
        def __init__(self):
            self.held = False
            self.releases = 0

        def try_acquire(self):
            self.held = True
            return True

        def release(self):
            self.held = False
            self.releases += 1

    monkeypatch.setattr(lifespan_workers, "LEADER_RETRY_SECONDS", 0)
    monkeypatch.setattr(lifespan_workers, "_recover_after_takeover", lambda: None)
    lock = _Lock()
    start = MagicMock(side_effect=[RuntimeError("boom"), {"node_health": None}])

    asyncio.run(
        lifespan_workers._take_over_leadership(
            lock, {"leader_takeover": None}, start
        )
    )

    assert start.call_count == 2
    assert lock.releases == 1
    assert lock.held is True


def test_spawn_background_tasks_cancels_started_tasks_when_spawn_fails(monkeypatch):
    monkeypatch.setattr(
        lifespan_workers, "get_worker_startup_plan", lambda: {"traffic_collector": True, "cert_sync": True}
    )
    created: list[SimpleNamespace] = []

    def fake_create_task(coro):
        task = SimpleNamespace(cancelled=False)
        task.cancel = lambda: setattr(task, "cancelled", True)
        created.append(task)
        coro.close()
        if len(created) == 2:
            raise RuntimeError("loop closed")
        return task

    with pytest.raises(RuntimeError):
        lifespan_workers.spawn_background_tasks(
            app_root=SimpleNamespace(),
            db_path=SimpleNamespace(),
            env_path=SimpleNamespace(),
            create_task=fake_create_task,
        )

    assert created[0].cancelled is True


def test_expired_replace_does_not_promise_missing_new_config(db, monkeypatch):
    old = _node(db, "old", "127.0.0.1")
    new = _node(db, "new", "127.0.0.2")
    alice = _user(db, "alice", base="ivan", telegram_id="123")
    alice.access_until = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)
    db.commit()
    _assign(db, alice, old)
    _config(db, old, alice, "ivan")
    provision = MagicMock()
    deprovision = MagicMock()
    monkeypatch.setattr(bulk_user_nodes, "provision_config", provision)
    monkeypatch.setattr(bulk_user_nodes, "deprovision_config", deprovision)
    monkeypatch.setattr(
        bulk_user_nodes_notify,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: True),
    )
    send = MagicMock(return_value="sent")
    monkeypatch.setattr(bulk_user_nodes_notify, "send_bulk_user_notify", send)

    result = apply_bulk_user_node(
        db, user=alice, action="replace", node=old, to_node=new, actor=alice
    )
    status = bulk_user_nodes_notify.maybe_notify_after_user(
        enabled=True,
        user=alice,
        result=result,
        action="replace",
        node_label="old",
        to_node_label="new",
        bot_token="token",
        db=db,
    )

    assert result.status == "ok"
    assert result.replaced is True
    assert result.created == 0
    assert result.expired_no_create is True
    assert status == "skipped_no_create"
    provision.assert_not_called()
    send.assert_not_called()


def test_stop_leader_workers_waits_for_gated_thread_before_lock_release(tmp_path):
    db_path = tmp_path / "panel.db"
    background_gate.configure_background_gate(db_path)
    started = threading.Event()
    release = threading.Event()

    def blocking_step():
        started.set()
        release.wait(2)

    worker = threading.Thread(
        target=background_gate._run_gated, args=(blocking_step, (), {})
    )
    worker.start()
    assert started.wait(1)

    class _Lock:
        held = True
        released = False

        def release(self):
            self.released = True
            self.held = False

    lock = _Lock()

    async def scenario():
        stop_task = asyncio.create_task(
            lifespan_workers.stop_leader_workers(
                lock, {}, db_path=db_path, wait_timeout=2
            )
        )
        await asyncio.sleep(0.1)
        assert lock.released is False
        release.set()
        await stop_task

    try:
        asyncio.run(scenario())
    finally:
        release.set()
        worker.join(timeout=2)
        background_gate.configure_background_gate(None)

    assert lock.released is True


def test_resource_monitor_is_always_spawned_and_reevaluated_per_tick(tmp_path, monkeypatch):
    monkeypatch.setattr(
        worker_lifecycle,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _key: False),
    )
    assert worker_lifecycle.should_start_resource_monitor() is True

    monkeypatch.setattr(
        lifespan_workers, "get_worker_startup_plan", lambda: {"resource_monitor": True}
    )
    created = []

    def fake_create_task(coro):
        created.append(coro)
        coro.close()
        return SimpleNamespace(cancelled=False)

    tasks = lifespan_workers.spawn_background_tasks(
        app_root=tmp_path,
        db_path=tmp_path / "panel.db",
        env_path=tmp_path / ".env",
        create_task=fake_create_task,
    )
    assert "resource_monitor" in tasks

    calls = []

    async def fake_step(fn, *args, **kwargs):
        calls.append(fn)

    async def stop_sleep(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(admin_notify, "run_background_step", fake_step)
    monkeypatch.setattr(admin_notify.asyncio, "sleep", stop_sleep)
    monkeypatch.setattr(
        admin_notify,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _key: False),
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(admin_notify.run_resource_monitor_loop())
    assert calls == []

    monkeypatch.setattr(
        admin_notify,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _key: True),
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(admin_notify.run_resource_monitor_loop())
    assert calls == [admin_notify._collect_host_monitor_sample]
