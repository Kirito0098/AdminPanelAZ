"""GET/PATCH /settings: config files of the active node are read only when needed (core-04-F13).

A non-admin GET threw away five file reads, and PATCH re-read the same five files
after writing them. The fake adapter below counts every read and write.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from starlette.requests import Request

from app.routers import settings as settings_router
from app.schemas import AppSettingsUpdate


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "PATCH",
            "path": "/api/settings",
            "headers": [],
            "scheme": "https",
            "server": ("panel.example", 443),
            "client": ("127.0.0.1", 0),
        }
    )


def _user(role: str) -> SimpleNamespace:
    return SimpleNamespace(
        role=SimpleNamespace(value=role),
        username="admin" if role == "admin" else "subscriber",
        theme="dark",
        timezone="",
        noc_daily_time="",
        noc_weekly_dow="",
        noc_weekly_time="",
    )


@pytest.fixture()
def adapter():
    state = SimpleNamespace(reads=[], writes=[])

    def read_config_file(name):
        state.reads.append(name)
        return f"{name}: node content"

    def write_config_file(name, content):
        state.writes.append((name, content))

    state.adapter = SimpleNamespace(read_config_file=read_config_file, write_config_file=write_config_file)
    return state


@pytest.fixture()
def node(monkeypatch, adapter):
    monkeypatch.setattr(settings_router, "get_active_adapter", lambda _db: adapter.adapter)
    monkeypatch.setattr(settings_router, "get_active_node", lambda _db: SimpleNamespace(id=1, name="local"))
    monkeypatch.setattr(settings_router, "get_node_antizapret_path", lambda _db: "/opt/antizapret")


def test_get_settings_non_admin_reads_no_config_files(node, adapter):
    response = settings_router.get_settings(current_user=_user("user"), db=MagicMock())

    assert response.include_hosts == ""
    assert response.antizapret_path == ""
    assert adapter.reads == []


def test_get_settings_admin_reads_all_five_config_files(node, adapter):
    response = settings_router.get_settings(current_user=_user("admin"), db=MagicMock())

    assert response.include_hosts == "include-hosts.txt: node content"
    assert response.antizapret_path == "/opt/antizapret"
    assert sorted(adapter.reads) == sorted(settings_router._CONFIG_FILE_NAMES)


def test_patch_settings_one_file_writes_once_and_reads_nothing(node, adapter, monkeypatch):
    monkeypatch.setattr(settings_router, "require_ha_primary_for_config_ops", lambda _db: None)
    monkeypatch.setattr(
        settings_router,
        "enqueue_doall_and_replicate",
        lambda **_kwargs: SimpleNamespace(id="task-1"),
    )
    monkeypatch.setattr(settings_router.admin_notify_service, "send_settings_change", lambda *_a, **_k: None)

    response = settings_router.update_settings(
        AppSettingsUpdate(include_hosts="1.1.1.1\n"),
        _request(),
        db=MagicMock(),
        current_user=_user("admin"),
    )

    assert adapter.writes == [("include-hosts.txt", "1.1.1.1\n")]
    assert adapter.reads == []
    assert response.include_hosts == "1.1.1.1\n"
    assert response.apply_task_id == "task-1"
