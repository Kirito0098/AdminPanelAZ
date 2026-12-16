"""Единый реестр конфликтов: обновление и публикация видят друг друга и отвечают 409."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import BackgroundTask
from app.routers import security, settings_vpn_network, site_diagnostics, system
from app.schemas import PortalPublishRequest, VpnNetworkPublishRequest
from app.services import (
    background_tasks as background_tasks_module,
    env_file,
    feature_guards,
    ip_restriction,
    panel_publish_info,
    task_conflicts,
)
from app.services.background_tasks import background_task_service
from app.services.nginx_default_deny import DefaultDenyResult
from app.services.process_identity import current_process_owner

EXPECTED_DETAILS = {
    "update_system": "Обновление системы уже выполняется. Дождитесь окончания.",
    "rebuild_frontend": "Пересборка интерфейса уже выполняется. Дождитесь окончания.",
    "server_config": "Обновление настроек сервера уже выполняется. Дождитесь окончания.",
    "vpn_network_publish": "Публикация панели уже выполняется. Дождитесь окончания.",
    "portal_publish": "Настройка портала уже выполняется. Дождитесь окончания.",
    "site_diagnostics_close_ip": "Закрытие доступа по IP уже выполняется. Дождитесь окончания.",
}


def _active_only(monkeypatch, task_types: set[str]) -> None:
    def _find(task_type: str, subject_key: str | None = None):
        if task_type in task_types:
            return SimpleNamespace(id=f"task-{task_type}")
        return None

    monkeypatch.setattr(background_task_service, "find_active_task", _find)


@pytest.fixture
def task_db(tmp_path, monkeypatch):
    db_path = tmp_path / "panel.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(background_tasks_module, "SessionLocal", factory)
    try:
        yield db_path, factory
    finally:
        engine.dispose()


def _add_task(
    factory,
    *,
    task_type: str,
    status: str = "running",
    owner: str | None = None,
    task_id: str = "task-1",
) -> None:
    with factory() as db:
        db.add(
            BackgroundTask(
                id=task_id,
                task_type=task_type,
                status=status,
                message="test",
                owner=owner if owner is not None else current_process_owner(),
            )
        )
        db.commit()


def test_no_active_task_means_no_conflict(monkeypatch):
    _active_only(monkeypatch, set())

    assert task_conflicts.conflict_response() is None


@pytest.mark.parametrize(
    "task_type",
    [
        "update_system",
        "rebuild_frontend",
        "server_config",
        "vpn_network_publish",
        "portal_publish",
        "site_diagnostics_close_ip",
    ],
)
def test_every_panel_op_blocks_the_others(monkeypatch, task_type):
    _active_only(monkeypatch, {task_type})

    conflict = task_conflicts.find_conflict()

    assert conflict is not None
    assert conflict.task_type == task_type
    assert conflict.task_id == f"task-{task_type}"


@pytest.mark.parametrize("task_type", list(EXPECTED_DETAILS))
def test_conflict_details_are_unified_and_actionable(monkeypatch, task_type):
    _active_only(monkeypatch, {task_type})

    conflict = task_conflicts.find_conflict()

    assert conflict is not None
    assert conflict.detail == EXPECTED_DETAILS[task_type]
    assert "Дождитесь окончания" in conflict.detail
    assert "frontend" not in conflict.detail.lower()


def test_conflict_response_carries_active_task_id(monkeypatch):
    _active_only(monkeypatch, {"portal_publish"})

    response = task_conflicts.conflict_response()

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
    body = json.loads(response.body)
    assert body == {
        "detail": EXPECTED_DETAILS["portal_publish"],
        "active_task_id": "task-portal_publish",
    }


def test_system_update_refuses_while_panel_publish_is_running(monkeypatch):
    _active_only(monkeypatch, {"vpn_network_publish"})

    response = system.apply_update(payload=None, db=MagicMock(), user=SimpleNamespace(id=1))

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
    body = json.loads(response.body)
    assert body["detail"] == EXPECTED_DETAILS["vpn_network_publish"]
    assert body["active_task_id"] == "task-vpn_network_publish"


def test_panel_publish_refuses_while_system_update_is_running(monkeypatch):
    _active_only(monkeypatch, {"update_system"})
    monkeypatch.setattr(
        settings_vpn_network,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: True),
    )
    monkeypatch.setattr(settings_vpn_network, "format_az_panel_domain_conflict_message", lambda *a: None)

    response = settings_vpn_network.publish_vpn_network(
        VpnNetworkPublishRequest(mode="http_direct"),
        request=SimpleNamespace(),
        db=MagicMock(),
        admin=SimpleNamespace(id=1, username="admin"),
    )

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
    body = json.loads(response.body)
    assert body["detail"] == EXPECTED_DETAILS["update_system"]
    assert body["active_task_id"] == "task-update_system"


def test_portal_publish_conflict_uses_the_same_registry_text(monkeypatch):
    _active_only(monkeypatch, {"portal_publish"})
    monkeypatch.setattr(
        feature_guards,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _key: True),
    )
    monkeypatch.setattr(
        env_file.EnvFileService,
        "get_env_value",
        lambda self, key, default="": {
            "DOMAIN": "panel.example.com",
            "BEHIND_NGINX": "1",
            "USE_HTTPS": "0",
        }.get(key, default),
    )
    monkeypatch.setattr(panel_publish_info, "require_portal_publish_mode_supported", lambda *_a, **_k: None)

    response = security.post_portal_publish(
        PortalPublishRequest(portal_domain="portal.example.com", save_domain=False),
        request=SimpleNamespace(),
        db=MagicMock(),
        admin=SimpleNamespace(id=1, username="admin"),
    )

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
    body = json.loads(response.body)
    assert body["detail"] == EXPECTED_DETAILS["portal_publish"]
    assert body["active_task_id"] == "task-portal_publish"


def test_dead_owner_running_task_does_not_block_conflict(task_db):
    _, factory = task_db
    _add_task(factory, task_type="update_system", status="running", owner="999999:1")

    assert task_conflicts.find_conflict() is None


def test_live_owner_running_task_still_blocks_conflict(task_db):
    _, factory = task_db
    _add_task(factory, task_type="update_system", status="running")

    conflict = task_conflicts.find_conflict()

    assert conflict is not None
    assert conflict.task_type == "update_system"
    assert conflict.task_id == "task-1"


def test_restart_panel_refuses_while_update_is_running(task_db, monkeypatch):
    _, factory = task_db
    _add_task(factory, task_type="update_system", status="running")
    restarted: list[object] = []
    monkeypatch.setattr(system, "schedule_controller_restart", lambda root: restarted.append(root))
    monkeypatch.setattr(system, "log_action", lambda *a, **k: None)
    db = factory()
    try:
        response = system.restart_panel(db=db, user=SimpleNamespace(id=1, username="admin"))
    finally:
        db.close()

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
    body = json.loads(response.body)
    assert body["detail"] == EXPECTED_DETAILS["update_system"]
    assert body["active_task_id"] == "task-1"
    assert restarted == []


def test_restart_panel_allowed_when_idle(task_db, monkeypatch):
    _, factory = task_db
    restarted: list[object] = []
    monkeypatch.setattr(system, "schedule_controller_restart", lambda root: restarted.append(root))
    monkeypatch.setattr(system, "log_action", lambda *a, **k: None)
    db = factory()
    try:
        response = system.restart_panel(db=db, user=SimpleNamespace(id=1, username="admin"))
    finally:
        db.close()

    assert not isinstance(response, JSONResponse)
    assert len(restarted) == 1


def test_parallel_update_enqueue_creates_only_one_task(task_db, monkeypatch):
    _, factory = task_db
    monkeypatch.setattr(background_tasks_module, "_submit_in_current_context", lambda *a, **k: None)
    monkeypatch.setattr(system, "log_action", lambda *a, **k: None)
    real_find = background_task_service.find_active_task

    def slow_find(task_type: str, subject_key: str | None = None):
        task = real_find(task_type, subject_key=subject_key)
        if task_type == "update_system" and task is None:
            time.sleep(0.2)
        return task

    monkeypatch.setattr(background_task_service, "find_active_task", slow_find)
    start = threading.Barrier(2)
    results: list[object] = []

    def run_one() -> None:
        db = factory()
        try:
            start.wait(timeout=5)
            results.append(
                system.apply_update(
                    payload=None,
                    db=db,
                    user=SimpleNamespace(id=1, username="admin"),
                )
            )
        finally:
            db.close()

    threads = [threading.Thread(target=run_one) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(results) == 2
    rejected = [r for r in results if isinstance(r, JSONResponse) and r.status_code == 409]
    assert len(rejected) == 1
    body = json.loads(rejected[0].body)
    assert body["detail"] == EXPECTED_DETAILS["update_system"]
    with factory() as db:
        active = (
            db.query(BackgroundTask)
            .filter(
                BackgroundTask.task_type == "update_system",
                BackgroundTask.status.in_(["queued", "running"]),
            )
            .all()
        )
    assert len(active) == 1


def test_close_ip_access_registers_conflict_while_running(task_db, monkeypatch, tmp_path):
    _, factory = task_db
    entered = threading.Event()
    release = threading.Event()

    def fake_run(script, mode, **_kwargs):
        if mode == "--check":
            return DefaultDenyResult(ok=True, status="needed", message="")
        entered.set()
        assert release.wait(timeout=5)
        return DefaultDenyResult(ok=True, status="installed", changed=True, message="ok")

    monkeypatch.setattr(site_diagnostics, "resolve_diagnostics_context", lambda: SimpleNamespace(install_dir=tmp_path))
    monkeypatch.setattr(site_diagnostics, "read_diagnostics_env", lambda _ctx: {})
    monkeypatch.setattr(site_diagnostics, "is_nginx_publish_mode", lambda _env: True)
    monkeypatch.setattr(site_diagnostics, "_opened_not_by_domain_detail", lambda *a: None)
    monkeypatch.setattr(site_diagnostics, "_front_proxy_detail", lambda *a: None)
    monkeypatch.setattr(site_diagnostics, "run_default_deny_script", fake_run)
    monkeypatch.setattr(site_diagnostics, "log_action", lambda *a, **k: None)
    monkeypatch.setattr(site_diagnostics, "ip_access_check_result", lambda *a: SimpleNamespace(category="nginx"))
    monkeypatch.setattr(site_diagnostics, "check_result_to_dict", lambda _check: {"ok": True})
    monkeypatch.setattr(
        ip_restriction.ip_restriction_service,
        "get_client_ip",
        lambda _request: "127.0.0.1",
    )

    result: dict[str, object] = {}

    def call_endpoint() -> None:
        db = factory()
        try:
            result["response"] = site_diagnostics.close_ip_access_api(
                request=SimpleNamespace(),
                db=db,
                admin=SimpleNamespace(id=1, username="admin"),
            )
        except Exception as exc:  # noqa: BLE001 - the test inspects the failure
            result["error"] = exc
        finally:
            db.close()

    thread = threading.Thread(target=call_endpoint)
    thread.start()
    try:
        assert entered.wait(timeout=5)
        conflict = task_conflicts.find_conflict()
        assert conflict is not None
        assert conflict.task_type == "site_diagnostics_close_ip"
        assert conflict.detail == EXPECTED_DETAILS["site_diagnostics_close_ip"]
    finally:
        release.set()
        thread.join(timeout=10)

    assert "error" not in result
    response = result.get("response")
    assert isinstance(response, dict)
    assert response["success"] is True
    assert task_conflicts.find_conflict() is None
