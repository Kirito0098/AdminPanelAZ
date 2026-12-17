"""status_url фоновой задачи несёт runtime API-префикс (ACCESS_PATH), а не литерал /api."""

from __future__ import annotations

from types import SimpleNamespace

from app.routers import configs_bulk
from app.schemas import BulkConfigOpRequest
from app.services.background_tasks import background_task_service


def test_bulk_config_status_url_uses_access_path(monkeypatch):
    monkeypatch.setattr(configs_bulk, "get_settings", lambda: SimpleNamespace(access_path="/panel"))
    monkeypatch.setattr(configs_bulk, "require_ha_primary_for_client_ops", lambda db: None)
    monkeypatch.setattr(configs_bulk, "enqueue_bulk_config_op", lambda db, **kwargs: "abc123")
    monkeypatch.setattr(configs_bulk, "log_action", lambda *_args, **_kwargs: None)

    response = configs_bulk.bulk_config_operation(
        BulkConfigOpRequest(operation="delete", config_ids=[1]),
        db=object(),
        admin=SimpleNamespace(id=1, username="admin"),
    )

    assert response.status_url == "/panel/api/tasks/abc123"


def test_bulk_config_operation_logs_resolved_client_ip(monkeypatch):
    import app.config as config_module

    calls: list[dict] = []
    monkeypatch.setattr(
        config_module,
        "get_settings",
        lambda: SimpleNamespace(trusted_proxy_ip_list=["127.0.0.1"]),
    )
    monkeypatch.setattr(configs_bulk, "get_settings", lambda: SimpleNamespace(access_path=""))
    monkeypatch.setattr(configs_bulk, "require_ha_primary_for_client_ops", lambda db: None)
    monkeypatch.setattr(configs_bulk, "enqueue_bulk_config_op", lambda db, **kwargs: "abc123")
    monkeypatch.setattr(configs_bulk, "log_action", lambda _db, **kwargs: calls.append(kwargs))
    request = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-for": "198.51.100.7, 203.0.113.5"},
    )

    configs_bulk.bulk_config_operation(
        BulkConfigOpRequest(operation="delete", config_ids=[1]),
        db=object(),
        admin=SimpleNamespace(id=1, username="admin"),
        request=request,
    )

    assert calls[0]["remote_addr"] == "203.0.113.5"


def test_accepted_payload_status_url_uses_settings_prefix(monkeypatch):
    task = SimpleNamespace(
        id="task-1",
        task_type="update_system",
        status="queued",
        message="queued",
        progress_percent=0,
        progress_stage="",
        created_at=None,
        started_at=None,
        finished_at=None,
        created_by_username="admin",
        error=None,
        input=None,
        output=None,
        owner=None,
        subject_key=None,
    )
    monkeypatch.setattr(
        background_task_service, "serialize_background_task", lambda current: {"task_id": current.id}
    )

    import app.config as config_module

    monkeypatch.setattr(config_module, "get_settings", lambda: SimpleNamespace(access_path="/panel"))

    payload = background_task_service.build_accepted_payload(task, "готово")

    assert payload["status_url"] == "/panel/api/tasks/task-1"


def test_status_url_without_access_path(monkeypatch):
    import app.config as config_module

    monkeypatch.setattr(config_module, "get_settings", lambda: SimpleNamespace(access_path=""))
    monkeypatch.setattr(
        background_task_service, "serialize_background_task", lambda current: {"task_id": current.id}
    )

    payload = background_task_service.build_accepted_payload(
        SimpleNamespace(id="task-2"), "готово"
    )

    assert payload["status_url"] == "/api/tasks/task-2"
