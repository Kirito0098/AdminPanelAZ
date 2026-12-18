"""Mutating routing / CIDR-DB handlers append to the action log."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.routers import cidr_db, routing

ADMIN = SimpleNamespace(id=7, username="admin")


def _recorder(monkeypatch, module):
    calls: list[dict] = []
    monkeypatch.setattr(
        module,
        "log_action",
        lambda _db, **kwargs: calls.append(kwargs),
        raising=False,
    )
    return calls


def _no_ha(monkeypatch, module):
    monkeypatch.setattr(module, "require_ha_primary_for_config_ops", lambda _db: None)


def _client_request():
    return SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-for": "198.51.100.7, 203.0.113.5"},
    )


def _trusted_proxy_settings(monkeypatch):
    import app.config as config_module

    monkeypatch.setattr(
        config_module,
        "get_settings",
        lambda: SimpleNamespace(trusted_proxy_ip_list=["127.0.0.1"]),
    )


def _save_provider_call(monkeypatch):
    adapter = MagicMock()
    adapter.save_provider_content.return_value = {"filename": "ripe-ips.txt", "cidr_count": 3}
    monkeypatch.setattr(routing, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(routing, "get_active_node", lambda _db: SimpleNamespace(id=1))
    monkeypatch.setattr(routing, "find_sync_group_for_primary", lambda _db, _nid: None)
    return lambda: routing.save_provider(
        "ripe-ips.txt",
        routing.ContentUpdate(content="1.1.1.0/24\n"),
        _=ADMIN,
        db=MagicMock(),
        cidr_db=MagicMock(),
        request=_client_request(),
    )


def _toggle_provider_call(monkeypatch):
    adapter = MagicMock()
    adapter.set_provider_enabled.return_value = {"filename": "ripe-ips.txt", "enabled": True}
    monkeypatch.setattr(routing, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(routing, "get_active_node", lambda _db: SimpleNamespace(id=1))
    monkeypatch.setattr(routing, "find_sync_group_for_primary", lambda _db, _nid: None)
    return lambda: routing.toggle_provider(
        "ripe-ips.txt",
        routing.ProviderEnabledUpdate(enabled=True),
        _=ADMIN,
        db=MagicMock(),
        request=_client_request(),
    )


def _put_antizapret_settings_call(monkeypatch):
    monkeypatch.setattr(routing, "filter_known_keys", lambda payload: dict(payload))
    monkeypatch.setattr(routing, "az_host_updates_conflict_with_panel_domain", lambda *_a: None)
    env = MagicMock()
    env.get_env_value.return_value = "443"
    monkeypatch.setattr(routing, "EnvFileService", lambda _path: env)
    adapter = MagicMock()
    adapter.update_antizapret_settings.return_value = {
        "success": True,
        "message": "Сохранено",
        "changes": 1,
        "needs_apply": False,
        "warnings": [],
    }
    monkeypatch.setattr(routing, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(routing, "get_active_node", lambda _db: SimpleNamespace(id=1))
    monkeypatch.setattr(routing, "find_sync_group_for_primary", lambda _db, _nid: None)
    return lambda: routing.put_antizapret_settings(
        {"OPENVPN_HOST": "vpn.example.com"},
        apply=False,
        admin=ADMIN,
        db=MagicMock(),
        request=_client_request(),
    )


def _sync_providers_call(monkeypatch):
    monkeypatch.setattr(routing.background_task_service, "find_active_task", lambda _type: None)
    monkeypatch.setattr(
        routing,
        "_enqueue_routing_sync_task",
        lambda _db, *, created_by_username: SimpleNamespace(id="sync-1"),
    )
    monkeypatch.setattr(
        routing.background_task_service,
        "build_accepted_payload",
        lambda task, message: {"task_id": task.id, "message": message},
    )
    return lambda: routing.sync_providers(admin=ADMIN, db=MagicMock(), request=_client_request())


def _apply_routing_call(monkeypatch):
    monkeypatch.setattr(routing, "assert_heavy_apply_idle", lambda _db: None)
    monkeypatch.setattr(routing.background_task_service, "find_active_task", lambda _type: None)
    monkeypatch.setattr(
        routing,
        "_enqueue_routing_apply_tasks",
        lambda _db, *, created_by_username, replica_entries=None: SimpleNamespace(id="apply-1"),
    )
    monkeypatch.setattr(
        routing.background_task_service,
        "build_accepted_payload",
        lambda task, message: {"task_id": task.id, "message": message},
    )
    return lambda: routing.apply_routing(admin=ADMIN, db=MagicMock(), request=_client_request())


ROUTING_LOG_CASES = [
    (
        "routing_provider_save",
        _save_provider_call,
        {"user_id": ADMIN.id, "details_contains": "ripe-ips.txt"},
    ),
    ("routing_provider_toggle", _toggle_provider_call, {"details_contains": "ripe-ips.txt"}),
    ("routing_antizapret_settings_update", _put_antizapret_settings_call, {}),
    ("routing_sync_queued", _sync_providers_call, {}),
    ("routing_apply_queued", _apply_routing_call, {}),
]


@pytest.mark.parametrize(
    ("action", "build_call", "extra"),
    ROUTING_LOG_CASES,
    ids=[case[0] for case in ROUTING_LOG_CASES],
)
def test_routing_mutation_logs_action(monkeypatch, action, build_call, extra):
    calls = _recorder(monkeypatch, routing)
    _no_ha(monkeypatch, routing)
    _trusted_proxy_settings(monkeypatch)

    build_call(monkeypatch)()

    assert calls
    entry = calls[0]
    assert entry["action"] == action
    assert entry["username"] == ADMIN.username
    assert entry["remote_addr"] == "203.0.113.5"
    if "user_id" in extra:
        assert entry["user_id"] == extra["user_id"]
    if "details_contains" in extra:
        assert extra["details_contains"] in (entry.get("details") or "")


def _patch_cidr_task_start(monkeypatch):
    monkeypatch.setattr(cidr_db, "start_pipeline_task", lambda _type, _msg: ("task-1", None))
    monkeypatch.setattr(cidr_db, "start_cidr_task", lambda _task_id, _runner: None)


def _cidr_refresh_call(monkeypatch):
    _patch_cidr_task_start(monkeypatch)
    return lambda: cidr_db.cidr_db_refresh(
        cidr_db.CidrDbRefreshRequest(selected_files=["ripe-ips.txt"]),
        user=ADMIN,
        db=MagicMock(),
        cidr_db=MagicMock(),
    )


def _cidr_generate_call(monkeypatch):
    _patch_cidr_task_start(monkeypatch)
    return lambda: cidr_db.cidr_db_generate(
        cidr_db.CidrDbGenerateRequest(action="generate", sync_after=False, deploy_after=False),
        _=ADMIN,
        db=MagicMock(),
    )


def _cidr_clear_call(monkeypatch):
    monkeypatch.setattr(cidr_db, "assert_pipeline_idle", lambda: None)
    svc = MagicMock()
    svc.clear_provider_data.return_value = {"success": True, "message": "Очищено"}
    monkeypatch.setattr(cidr_db, "_svc", lambda _db, _cidr_db: svc)
    return lambda: cidr_db.cidr_db_clear(
        cidr_db.CidrDbClearRequest(selected_files=["ripe-ips.txt"]),
        user=ADMIN,
        db=MagicMock(),
        cidr_db=MagicMock(),
    )


def _antifilter_refresh_call(monkeypatch):
    _patch_cidr_task_start(monkeypatch)
    monkeypatch.setattr(
        cidr_db,
        "CidrDbUpdaterService",
        lambda **_kwargs: MagicMock(),
        raising=False,
    )
    return lambda: cidr_db.antifilter_refresh(user=ADMIN, db=MagicMock())


CIDR_LOG_CASES = [
    ("settings_cidr_db_refresh_queued", _cidr_refresh_call),
    ("settings_cidr_db_generate_queued", _cidr_generate_call),
    ("settings_cidr_db_clear", _cidr_clear_call),
    ("settings_cidr_antifilter_refresh_queued", _antifilter_refresh_call),
]


@pytest.mark.parametrize(
    ("action", "build_call"),
    CIDR_LOG_CASES,
    ids=[case[0] for case in CIDR_LOG_CASES],
)
def test_cidr_db_mutation_logs_action(monkeypatch, action, build_call):
    calls = _recorder(monkeypatch, cidr_db)
    _no_ha(monkeypatch, cidr_db)

    build_call(monkeypatch)()

    assert calls
    assert calls[0]["action"] == action
    assert calls[0]["username"] == ADMIN.username
