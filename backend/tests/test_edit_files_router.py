"""Medium follow-ups for AntiZapret config, setup locking, and Edit files transfer."""

from __future__ import annotations

import fcntl
import os
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.routers import edit_files as edit_files_router
from app.routers import routing as routing_router
from app.routers.edit_files import BatchUpdate, FileContentUpdate, TransferRequest
from app.services import antizapret as antizapret_module
from app.services import antizapret_settings, config_apply_queue, edit_files_transfer
from app.services.antizapret import AntiZapretService
from app.services.file_editor import ConfigFileUnsupportedError


def _collect_log(monkeypatch, module):
    calls: list[dict] = []

    def _log(_db, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(module, "log_action", _log, raising=False)
    return calls


def _patch_routing_put(monkeypatch, *, replication_result):
    calls = _collect_log(monkeypatch, routing_router)
    adapter = SimpleNamespace(
        update_antizapret_settings=lambda _filtered: {
            "success": True,
            "message": "Настройки сохранены",
            "changes": 1,
            "needs_apply": True,
            "warnings": [],
        }
    )
    monkeypatch.setattr(routing_router, "require_ha_primary_for_config_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(routing_router, "EnvFileService", lambda *_a, **_k: SimpleNamespace(get_env_value=lambda _k, d="": d))
    monkeypatch.setattr(routing_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(
        routing_router,
        "get_active_node",
        lambda _db: SimpleNamespace(id=1, name="primary"),
    )
    monkeypatch.setattr(routing_router, "find_sync_group_for_primary", lambda *_a, **_k: SimpleNamespace(id=1))
    monkeypatch.setattr(routing_router, "is_auto_sync_enabled", lambda _group: True)
    monkeypatch.setattr(
        routing_router,
        "replicate_antizapret_settings",
        lambda *_a, **_k: replication_result,
    )
    monkeypatch.setattr(
        routing_router,
        "apply_antizapret_runtime_changes",
        lambda _adapter, _filtered, result, **_kwargs: result,
    )
    return calls


def test_put_antizapret_settings_reports_ha_replication_errors(monkeypatch):
    replication = SimpleNamespace(
        errors=[{"node_name": "replica", "node_id": 2, "error": "node offline"}]
    )
    _patch_routing_put(monkeypatch, replication_result=replication)

    result = routing_router.put_antizapret_settings(
        payload={"route_all": "y"},
        apply=False,
        admin=SimpleNamespace(id=1, username="admin"),
        db=SimpleNamespace(),
    )

    assert result.warnings
    assert any("replica" in warning and "node offline" in warning for warning in result.warnings)


def test_put_antizapret_settings_logs_action(monkeypatch):
    calls = _patch_routing_put(monkeypatch, replication_result=SimpleNamespace(errors=[]))

    routing_router.put_antizapret_settings(
        payload={"route_all": "y"},
        apply=False,
        admin=SimpleNamespace(id=7, username="admin"),
        db=SimpleNamespace(),
    )

    assert calls
    assert calls[-1]["action"] == "routing_antizapret_settings_update"
    assert "route_all" in calls[-1]["details"]
    assert calls[-1]["user_id"] == 7


def test_apply_routing_logs_action(monkeypatch):
    calls = _collect_log(monkeypatch, routing_router)
    monkeypatch.setattr(routing_router, "require_ha_primary_for_config_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(routing_router, "assert_heavy_apply_idle", lambda _db: None)
    monkeypatch.setattr(
        routing_router.background_task_service,
        "find_active_task",
        lambda _task_type: None,
    )
    monkeypatch.setattr(
        routing_router,
        "_enqueue_routing_apply_tasks",
        lambda *_a, **_k: SimpleNamespace(id="task-1"),
    )
    monkeypatch.setattr(
        routing_router.background_task_service,
        "build_accepted_payload",
        lambda task, _msg: {"task_id": task.id},
    )
    monkeypatch.setattr(
        routing_router,
        "get_active_node",
        lambda _db: SimpleNamespace(id=1, name="primary"),
    )

    result = routing_router.apply_routing(
        admin=SimpleNamespace(id=7, username="admin"),
        db=SimpleNamespace(),
    )

    assert result == {"task_id": "task-1"}
    assert calls[-1]["action"] == "routing_apply_queued"
    assert "task_id=task-1" in calls[-1]["details"]


def test_edit_files_handlers_log_actions(monkeypatch):
    calls = _collect_log(monkeypatch, edit_files_router)
    adapter = SimpleNamespace(write_config_file=lambda *_a, **_k: None)
    monkeypatch.setattr(edit_files_router, "require_ha_primary_for_config_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(
        edit_files_router,
        "get_active_node",
        lambda _db: SimpleNamespace(id=1, name="primary"),
    )
    monkeypatch.setattr(edit_files_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(
        edit_files_router,
        "enqueue_doall_and_replicate",
        lambda **kwargs: SimpleNamespace(id="task-2", **kwargs),
    )
    admin = SimpleNamespace(id=7, username="admin")

    edit_files_router.save_edit_file(
        file_key="include_hosts",
        payload=FileContentUpdate(content="a.example\n"),
        db=SimpleNamespace(),
        current_user=admin,
    )
    edit_files_router.save_batch(
        payload=BatchUpdate(files={"include_hosts": "b.example\n"}),
        db=SimpleNamespace(),
        current_user=admin,
    )

    actions = [call["action"] for call in calls]
    assert actions == ["edit_file_save", "edit_files_batch_save"]
    assert "key=include_hosts" in calls[0]["details"]
    assert "file=include-hosts.txt" in calls[0]["details"]
    assert "include_hosts" in calls[1]["details"]


def test_config_apply_queue_fails_when_ha_replication_has_errors(monkeypatch):
    node = SimpleNamespace(id=3, name="primary", openvpn_multihome=False)
    adapter = MagicMock()
    db = MagicMock()
    db.get.return_value = node
    captured_callable = {}

    def _enqueue(_task_type, callable_fn, **_kwargs):
        captured_callable["fn"] = callable_fn
        return SimpleNamespace(id="cfg-1")

    monkeypatch.setattr(config_apply_queue, "SessionLocal", lambda: db)
    monkeypatch.setattr(config_apply_queue, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(
        config_apply_queue,
        "maybe_replicate_config_files",
        lambda *_a, **_k: {
            "skipped": False,
            "success": False,
            "replicated": [],
            "errors": [{"node_name": "replica", "error": "node offline"}],
        },
    )
    monkeypatch.setattr(
        config_apply_queue.background_task_service,
        "enqueue_background_task",
        _enqueue,
    )

    config_apply_queue.enqueue_doall_and_replicate(
        node_id=3,
        file_keys=["include_hosts"],
        content_overrides={"include_hosts": "a"},
        created_by_username="admin",
        run_doall=False,
        run_replicate=True,
    )
    result = captured_callable["fn"](None)

    assert result.get("success") is False
    assert "replica" in str(result.get("error") or result.get("message"))


def test_transfer_skips_unsupported_source_file_and_continues(monkeypatch):
    source_node = SimpleNamespace(id=1, name="primary")
    replica = SimpleNamespace(id=2, name="replica")

    class _Source:
        def read_config_file(self, filename: str) -> str:
            if filename == "deny3-rpz.txt":
                raise ConfigFileUnsupportedError(filename)
            return f"content:{filename}\n"

    class _Target:
        def __init__(self) -> None:
            self.written: list[tuple[str, str]] = []

        def write_config_file(self, filename: str, content: str) -> None:
            self.written.append((filename, content))

    target = _Target()
    monkeypatch.setattr(edit_files_transfer, "get_active_node", lambda _db: source_node)
    monkeypatch.setattr(
        edit_files_transfer,
        "get_adapter_for_node",
        lambda node: _Source() if node is source_node else target,
    )
    monkeypatch.setattr(
        edit_files_transfer,
        "resolve_deploy_targets",
        lambda _db, **_kwargs: ([replica], []),
    )
    monkeypatch.setattr(edit_files_transfer, "is_vpn_node", lambda _node: True)

    result = edit_files_transfer.run_edit_files_transfer(
        MagicMock(),
        file_keys=["deny3_rpz", "include_hosts"],
        target_node_ids=[2],
        skip_unsupported=True,
    )

    assert result["success"] is True
    assert target.written == [("include-hosts.txt", "content:include-hosts.txt\n")]
    assert result["unsupported_files"] == ["deny3-rpz.txt"]
    assert "deny3-rpz.txt" in result["message"]


def test_manual_transfer_confirms_disk_contents_and_leaves_source_intact(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.models import Node, NodeStatus

    engine = create_engine("sqlite://")
    Node.__table__.create(engine)
    services = {}
    for node_id in (1, 2, 3):
        service = AntiZapretService(base_path=tmp_path / str(node_id))
        service.config_dir.mkdir(parents=True, exist_ok=True)
        services[node_id] = service
    filename = "include-hosts.txt"
    services[1].write_config_file(filename, "source.example\n")
    original_write = services[3].write_config_file
    monkeypatch.setattr(services[3], "write_config_file", lambda name, _: original_write(name, "stale.example\n"))
    with Session(engine) as db:
        db.add_all([Node(id=i, name=str(i), host="localhost", status=NodeStatus.online) for i in services])
        db.commit()

        def adapter(node):
            assert not db.in_transaction()
            return services[node.id]

        monkeypatch.setattr(edit_files_transfer, "get_adapter_for_node", adapter)
        result = edit_files_transfer.run_edit_files_transfer(
            db, source_node_id=1, target_node_ids=[2, 3], file_keys=["include_hosts"],
            content_overrides={"include_hosts": "draft.example\n"}, verify_writes=True,
        )
        assert [(r["node_id"], r["status"]) for r in result["per_node"]] == [(2, "success"), (3, "failed")]
        assert result["total_transferred"] == 1
        assert services[2].read_config_file(filename) == "draft.example\n"
        assert services[1].read_config_file(filename) == "source.example\n"
        assert services[3].read_config_file(filename) == "stale.example\n"
    engine.dispose()


def test_manual_transfer_route_allows_unsupported_files(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(edit_files_router, "require_ha_primary_for_config_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(edit_files_router, "log_action", lambda *_a, **_k: None, raising=False)

    def _transfer(_db, **kwargs):
        captured.update(kwargs)
        return {
            "success": True,
            "message": "ok",
            "source_node_id": 1,
            "source_node_name": "primary",
            "files": ["include-hosts.txt"],
            "file_keys": ["include_hosts"],
            "run_doall": False,
            "nodes_success": 1,
            "nodes_failed": 0,
            "nodes_skipped": 0,
            "total_transferred": 1,
            "per_node": [],
            "unsupported_files": [],
        }

    monkeypatch.setattr(edit_files_router, "run_edit_files_transfer", _transfer)

    result = edit_files_router.transfer_edit_files(
        payload=TransferRequest(file_keys=["include_hosts"], target_node_ids=[2]),
        db=SimpleNamespace(),
        user=SimpleNamespace(id=1, username="admin"),
    )

    assert result["success"] is True
    assert captured["skip_unsupported"] is True


def test_apply_client_subnets_skips_missing_kresd3(tmp_path, monkeypatch):
    knot = tmp_path / "knot-resolver"
    knot.mkdir()
    base = tmp_path / "antizapret"
    base.mkdir()
    (knot / "kresd.conf").write_text("view:addr(10.29.0.1)\n", encoding="utf-8")

    original_path = antizapret_module.Path
    monkeypatch.setattr(
        "app.services.antizapret.Path",
        lambda value="": (
            tmp_path / "missing-services.env"
            if str(value) == "/etc/amnezia/amneziawg/services.env"
            else original_path(value)
        ),
    )
    svc = AntiZapretService(base_path=base)
    svc.knot_resolver_dir = knot
    restarted: list[str] = []

    def _restart(unit: str) -> str | None:
        if unit == "kresd@3":
            return "Unit kresd@3.service not found."
        restarted.append(unit)
        return None

    monkeypatch.setattr(svc, "_restart_kresd", _restart)

    result = svc.apply_client_subnets(alternative_client_ip=True, alternative_fake_ip=False)

    assert (knot / "kresd.conf").read_text(encoding="utf-8") == "view:addr(172.29.0.1)\n"
    assert restarted == ["kresd@1", "kresd@2"]
    assert result["restarted"] == ["kresd@1", "kresd@2"]
    assert any("kresd@3" in warning for warning in result["warnings"])


def test_update_antizapret_settings_locks_and_writes_atomically(tmp_path, monkeypatch):
    setup = tmp_path / "setup"
    setup.write_text("ROUTE_ALL=n\n", encoding="utf-8")

    entered = threading.Event()
    release = threading.Event()
    original_write = antizapret_settings.atomic_write_text

    def slow_write(path, text):
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
        return original_write(path, text)

    monkeypatch.setattr(antizapret_settings, "atomic_write_text", slow_write, raising=False)

    first: dict = {}
    second: dict = {}
    t1 = threading.Thread(
        target=lambda: first.update(
            antizapret_settings.update_antizapret_settings(setup, {"route_all": "y"})
        )
    )
    t2 = threading.Thread(
        target=lambda: second.update(
            antizapret_settings.update_antizapret_settings(setup, {"clear_hosts": "y"})
        )
    )

    t1.start()
    assert entered.wait(5)
    lock_path = tmp_path / "setup.lock"
    assert lock_path.exists()
    fd = os.open(lock_path, os.O_RDWR)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)

    t2.start()
    release.set()
    t1.join(5)
    t2.join(5)
    assert not t1.is_alive() and not t2.is_alive()

    content = setup.read_text(encoding="utf-8")
    assert "ROUTE_ALL=y\n" in content
    assert "CLEAR_HOSTS=y\n" in content
    assert first["changes"] == 1
    assert second["changes"] == 1


def test_write_protocol_enable_flags_uses_atomic_write(tmp_path, monkeypatch):
    setup = tmp_path / "setup"
    original = "OPENVPN_UDP_ENABLE=y\n"
    setup.write_text(original, encoding="utf-8")

    def fail_write(_path, _text):
        raise OSError("disk full")

    monkeypatch.setattr(antizapret_settings, "atomic_write_text", fail_write, raising=False)

    with pytest.raises(OSError):
        antizapret_settings.write_protocol_enable_flags(setup, {"OPENVPN_UDP_ENABLE": "n"})

    assert setup.read_text(encoding="utf-8") == original


def test_save_edit_file_keeps_adapter_http_exception_status(monkeypatch):
    def _write(filename, _content):
        raise ConfigFileUnsupportedError(filename)

    monkeypatch.setattr(edit_files_router, "require_ha_primary_for_config_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(edit_files_router, "get_active_node", lambda _db: SimpleNamespace(id=1, name="primary"))
    monkeypatch.setattr(
        edit_files_router,
        "get_active_adapter",
        lambda _db: SimpleNamespace(write_config_file=_write),
    )

    with pytest.raises(HTTPException) as exc_info:
        edit_files_router.save_edit_file(
            file_key="include_hosts",
            payload=FileContentUpdate(content="a.example\n"),
            db=SimpleNamespace(),
            current_user=SimpleNamespace(id=7, username="admin"),
        )

    assert exc_info.value.status_code == 503


def test_ip_lists_are_brought_to_the_form_antizapret_reads():
    from app.services.file_editor import excluded_inside_routes, normalize_edit_file

    text = "# note\n203.0.113.5\n10.0.0.0/255.0.0.0\n1.2.3.4/24 # office\n"
    assert normalize_edit_file("allow_ips", text) == "# note\n203.0.113.5/32\n10.0.0.0/8\n# office\n1.2.3.0/24\n"
    assert normalize_edit_file("include_hosts", "0.0.0.0/0") == "0.0.0.0/0"
    for bad in ("0.0.0.0/0", "2001:db8::/32", "AS13335", "example.com"):
        with pytest.raises(HTTPException) as exc:
            normalize_edit_file("include_ips", f"1.1.1.0/24\n{bad}")
        assert exc.value.status_code == 400
    assert excluded_inside_routes("1.2.0.0/16\n5.5.5.0/24", "1.2.3.4/32\n5.5.5.0/24") == ["1.2.3.4/32"]


@pytest.mark.parametrize(("task", "warned"), [(None, True), (SimpleNamespace(id="apply-1"), False)])
def test_put_antizapret_settings_tells_when_apply_was_not_started(monkeypatch, task, warned):
    _patch_routing_put(monkeypatch, replication_result=SimpleNamespace(errors=[]))
    monkeypatch.setattr(routing_router, "_enqueue_routing_apply_tasks", lambda *_a, **_k: task)

    result = routing_router.put_antizapret_settings(
        payload={"route_all": "y"},
        apply=True,
        admin=SimpleNamespace(id=1, username="admin"),
        db=object(),
    )

    assert bool(result.warnings) is warned
