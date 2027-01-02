from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AppSetting, BackgroundTask
from app.services import background_tasks as bg_tasks
from app.services import publication, publication_watchdog as watch


@pytest.fixture()
def task_factory(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine)
    monkeypatch.setattr(bg_tasks, "SessionLocal", make)
    try:
        yield make
    finally:
        engine.dispose()


def _create_task(make, *, task_type: str = "server_config", task_id: str = "task-1") -> str:
    with make() as db:
        db.add(
            BackgroundTask(
                id=task_id,
                task_type=task_type,
                status="queued",
                message="Задача поставлена в очередь",
                progress_percent=0,
            )
        )
        db.commit()
    return task_id


def test_callable_returning_success_false_marks_task_failed_and_keeps_message(task_factory):
    task_id = _create_task(task_factory, task_type="server_config")
    failure_message = "Шаги не выполнялись — подробности в журнале задачи"

    def _callable():
        return {"success": False, "message": failure_message, "rows": []}

    bg_tasks.background_task_service.run_background_task(task_id, _callable)

    with task_factory() as db:
        task = db.get(BackgroundTask, task_id)
        assert task is not None
        assert task.status == "failed"
        assert task.message == failure_message
        assert task.error == failure_message
        assert task.finished_at is not None
        assert task.progress_percent == 100
        assert json.loads(task.output) == {"success": False, "message": failure_message, "rows": []}


def test_already_failed_task_keeps_callable_fields_and_gets_finished_at(task_factory):
    task_id = _create_task(task_factory, task_type="user_delete_cleanup")
    callable_output = json.dumps({"success": False, "errors": ["cw (node 1): boom"]}, ensure_ascii=False)

    def _callable():
        bg_tasks.background_task_service.update_background_task(
            task_id,
            status="failed",
            progress_percent=100,
            progress_stage="Ошибка очистки",
            message="Очистка не завершена: ошибок 1",
            error="deprovision failed: boom",
            output=callable_output,
        )
        return {"success": False, "errors": ["cw (node 1): boom"]}

    bg_tasks.background_task_service.run_background_task(task_id, _callable)

    with task_factory() as db:
        task = db.get(BackgroundTask, task_id)
        assert task is not None
        assert task.status == "failed"
        assert task.message == "Очистка не завершена: ошибок 1"
        assert task.error == "deprovision failed: boom"
        assert task.progress_stage == "Ошибка очистки"
        assert task.output == callable_output
        assert task.finished_at is not None
        assert task.progress_percent == 100


def test_already_failed_task_is_not_overwritten_by_success_result(task_factory):
    task_id = _create_task(task_factory, task_type="user_provision")

    def _callable():
        bg_tasks.background_task_service.update_background_task(
            task_id,
            status="failed",
            progress_percent=100,
            progress_stage="Ошибка выполнения",
            message="Пользователь не найден",
            error="пользователь не найден",
        )
        return {"success": True, "message": "Готово", "items": []}

    bg_tasks.background_task_service.run_background_task(task_id, _callable)

    with task_factory() as db:
        task = db.get(BackgroundTask, task_id)
        assert task is not None
        assert task.status == "failed"
        assert task.message == "Пользователь не найден"
        assert task.error == "пользователь не найден"
        assert task.finished_at is not None


def test_result_without_success_key_still_completes(task_factory):
    task_id = _create_task(task_factory, task_type="vpn_network_publish")

    def _callable():
        return {
            "message": "Публикация применена",
            "log": "script output",
            "panel_restarted": False,
            "requires_manual_restart": True,
            "restart_command": "systemctl restart adminpanelaz",
            "resolved_ssl_cert": "",
            "resolved_ssl_key": "",
            "access_url": "http://example.org",
            "publish_mode": "http_direct",
        }

    bg_tasks.background_task_service.run_background_task(task_id, _callable)

    with task_factory() as db:
        task = db.get(BackgroundTask, task_id)
        assert task is not None
        assert task.status == "completed"
        assert task.message == "Публикация применена"
        assert task.error is None
        assert task.finished_at is not None
        assert task.progress_percent == 100


def test_oversized_result_stays_readable_and_keeps_failures(task_factory):
    task_id = _create_task(task_factory, task_type="config_bulk_op")
    failed = [{"client_name": f"bad{i}", "ok": False, "error": "узел недоступен"} for i in range(3)]
    succeeded = [{"client_name": f"client{i}", "ok": True, "config_id": i} for i in range(3000)]
    summary = {"total": 3003, "succeeded": succeeded, "failed": failed}

    bg_tasks.background_task_service.run_background_task(
        task_id, lambda: {"message": "готово", "output": json.dumps(summary, ensure_ascii=False)}
    )

    with task_factory() as db:
        output = db.get(BackgroundTask, task_id).output
    assert len(output) <= bg_tasks.MAX_OUTPUT_CHARS
    result = json.loads(output)
    assert result["failed"] == failed
    assert result["total"] == 3003
    assert len(result["succeeded"]) + result["truncated"]["succeeded"] == 3000


@pytest.fixture
def publication_host(monkeypatch, tmp_path):
    database = tmp_path / "panel.db"
    engine = create_engine(f"sqlite:///{database}")
    AppSetting.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    host = SimpleNamespace(steps=[], clock=100, boot="boot", factory=factory, fail=None, calls=[])
    monkeypatch.setenv("INVOCATION_ID", "old")
    monkeypatch.setattr(publication, "SessionLocal", factory)
    monkeypatch.setattr(publication, "resolve_main_db_path", lambda: database)
    monkeypatch.setattr(publication, "time", SimpleNamespace(sleep=lambda _: watch.tick()))
    monkeypatch.setattr(watch, "STATE", tmp_path / "custom" / "publication")
    monkeypatch.setattr(watch, "ROOT", tmp_path)
    monkeypatch.setattr(watch, "boot_id", lambda: host.boot)
    monkeypatch.setattr(watch, "now", lambda: host.clock)
    monkeypatch.setattr(bg_tasks, "APP_ROOT", tmp_path)
    (tmp_path / ".env").write_text("", encoding="utf-8")

    def run(args, **kwargs):
        if args[0] == "systemctl":
            name = args[1] if args[2] == watch.PANEL else "watch-" + args[1]
        else:
            name = args[-1] if args[1] == str(watch.JOURNAL) else args[1].rsplit("/", 1)[-1]
            env = kwargs["env"]
            host.calls.append((env["APAZ_PUBLISH_JOURNAL"], env["ENV_FILE"]))
        host.steps.append(name)
        if host.fail == name:
            raise subprocess.CalledProcessError(1, args)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(watch, "subprocess", SimpleNamespace(run=run, DEVNULL=-3, SubprocessError=subprocess.SubprocessError))
    monkeypatch.setattr(bg_tasks, "subprocess", SimpleNamespace(run=run))
    try:
        yield host
    finally:
        engine.dispose()


@pytest.mark.parametrize("mode", ["nginx_le", "uvicorn_le"])
def test_publish_restarts_the_panel_once_after_the_portal_script(monkeypatch, tmp_path, mode, publication_host):
    """systemd would kill a portal script still running when the panel restarts."""
    host = publication_host
    service = bg_tasks.BackgroundTaskService()
    with host.factory() as db:
        db.add(AppSetting(key="portal_domain", value="old.example.com"))
        db.commit()

    result = service.task_vpn_network_publish(
        {"mode": mode, "domain": "vpn.example.com", "configure_portal": True, "portal_domain": "my.example.com"}
    )

    host.clock += 2
    watch.tick()
    assert host.steps == ["watch-is-enabled", "is-active", "watch-restart", "prepare",
                          "nginx-setup.sh", "nginx-setup-portal.sh", "restart"]
    assert result["panel_restarted"] is True
    with host.factory() as db:
        assert db.query(AppSetting).one().value == "my.example.com"
    watch.panel_started()
    assert watch.load()["phase"] == "starting"
    monkeypatch.setenv("INVOCATION_ID", "new")
    watch.panel_started()
    host.clock += 119
    watch.panel_started()
    watch.tick()
    assert watch.load()["phase"] == "pending"
    assert watch.journal_dir(watch.load()).stat().st_mode & 0o777 == 0o700
    host.clock += 1
    watch.tick()
    assert host.steps[-4:] == ["stop", "rollback", "reset-failed", "start"]
    assert not watch.load()
    assert len(set(host.calls)) == 1
    assert host.calls[0][1] == str(tmp_path / "backend/.env")
    with host.factory() as db:
        assert db.query(AppSetting).one().value == "old.example.com"


@pytest.mark.parametrize("mode", [
    "http_direct", "uvicorn_le", "uvicorn_selfsigned", "uvicorn_custom",
    "nginx_le", "nginx_selfsigned", "nginx_custom",
])
def test_publication_confirmation_bound_to_new_address(monkeypatch, publication_host, mode):
    from app.routers import settings_vpn_network as router
    from app.services.task_conflicts import conflict_response

    host = publication_host
    proxy = mode.startswith("nginx_")
    prefix = "/private" if proxy else ""
    port = 8443 if proxy else 9000
    scheme = "http" if mode == "http_direct" else "https"
    direct_host = "192.0.2.1" if mode == "http_direct" else None
    origin = f"{scheme}://{direct_host or 'panel.example.com'}:{port}"
    settings = SimpleNamespace(access_path=prefix, behind_nginx=proxy, https_public_port=8443, audit_log_enabled=False)
    monkeypatch.setattr(publication, "get_settings", lambda: settings)
    monkeypatch.setattr(router, "get_settings", lambda: settings)
    monkeypatch.setattr(router, "_require_vpn_network_feature", lambda: None)
    app = FastAPI()
    app.include_router(router.router, prefix=prefix + "/api")
    app.dependency_overrides[router.get_db] = lambda: None
    app.dependency_overrides[router.require_admin] = lambda: object()
    path = prefix + "/api/settings/vpn-network/publication/"
    client = TestClient(app, base_url=origin)
    assert not watch.tick()
    bg_tasks.BackgroundTaskService().task_vpn_network_publish({
        "mode": mode, "backend_port": 9000, "domain": "panel.example.com", "https_public_port": 8443,
        "direct_host": direct_host,
        "access_path": prefix, "ssl_cert": "/tls/cert.pem", "ssl_key": "/tls/key.pem",
    })
    host.clock += 2
    watch.tick()
    monkeypatch.setenv("INVOCATION_ID", "next")
    watch.panel_started()
    assert conflict_response().status_code == 409
    headers = {"host": "panel.example.com"} if proxy else {}
    pending = client.get(path + "pending", headers=headers).json()
    body = {"operation_id": pending["operation_id"]}
    assert pending == {**body, "remaining_seconds": 120, "access_url": origin + prefix + "/", "can_confirm": True}
    for bad in [{"origin": "https://panel.example.com"}, {"origin": origin, "host": "other.example.com",
                "x-forwarded-host": "panel.example.com"}, {}]:
        assert client.post(path + "confirm", headers=bad, json=body).status_code == 403
    if proxy:
        untrusted = TestClient(app, base_url="http://panel.example.com", client=("192.0.2.10", 1234))
        assert untrusted.post(path + "confirm", headers={
            "origin": origin, "x-forwarded-proto": "https", "x-forwarded-port": "8443",
        }, json=body).status_code == 403
        settings.access_path = "/old"
        assert client.post(path + "confirm", headers={"origin": origin}, json=body).status_code == 403
        settings.access_path = prefix
    headers["origin"] = origin
    assert client.post(path + "confirm", headers=headers, json={"operation_id": "a" * 32}).status_code == 409
    assert client.post(path + "confirm", headers=headers, json=body).status_code == 200
    assert client.post(path + "cancel", json=body).status_code == 409
    host.clock += 150
    watch.tick()
    assert host.steps[-1] == "commit"
    assert client.get(path + "pending").json() is None


@pytest.mark.parametrize("failure", ["watch-is-enabled", "watch-restart", "prepare", "nginx-setup.sh", "nginx-setup-portal.sh"])
def test_publication_refuses_unguarded_writes_or_rolls_back(publication_host, failure):
    host = publication_host
    host.fail = failure
    with pytest.raises(subprocess.CalledProcessError):
        bg_tasks.BackgroundTaskService().task_vpn_network_publish({
            "mode": "nginx_le", "domain": "vpn.example.com", "configure_portal": True, "portal_domain": "my.example.com",
        })
    watch.tick()
    if failure.startswith("nginx-"):
        assert "rollback" in host.steps
    else:
        assert "nginx-setup.sh" not in host.steps
    assert not watch.load()
    with host.factory() as db:
        assert db.query(AppSetting).count() == 0


@pytest.mark.parametrize("cause", ["cancel", "reboot", "startup_timeout", "rollback_failure", "restart_failure"])
def test_watchdog_recovers_without_browser_and_never_loops(monkeypatch, publication_host, cause):
    host = publication_host
    bg_tasks.BackgroundTaskService().task_vpn_network_publish({"mode": "http_direct", "direct_host": "192.0.2.1"})
    host.clock += 2
    if cause == "restart_failure":
        host.fail = "restart"
    watch.tick()
    if cause == "reboot":
        host.boot = "different"
        host.clock = 1
    elif cause == "startup_timeout":
        host.clock += 91
    elif cause != "restart_failure":
        monkeypatch.setenv("INVOCATION_ID", "next")
        watch.panel_started()
        operation = watch.load()["operation_id"]
        publication.decide(None, operation, confirm=False)
        with pytest.raises(HTTPException) as stale:
            publication.decide(None, operation, confirm=True)
        assert stale.value.status_code == 409
        if cause == "rollback_failure":
            host.fail = "rollback"
    watch.tick()
    watch.tick()
    assert host.steps.count("stop") == host.steps.count("rollback") == host.steps.count("start") == 1
    if cause == "rollback_failure":
        assert watch.load()["phase"] == "rollback_failed"
        assert watch.load()["failures"] and watch.journal_dir(watch.load()).exists()
    else:
        assert not watch.load()
