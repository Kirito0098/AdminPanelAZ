"""Единый реестр конфликтов: обновление и публикация видят друг друга и отвечают 409."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.responses import JSONResponse

from app.routers import settings_vpn_network, system
from app.schemas import VpnNetworkPublishRequest
from app.services import task_conflicts
from app.services.background_tasks import background_task_service


def _active_only(monkeypatch, task_types: set[str]) -> None:
    def _find(task_type: str, subject_key: str | None = None):
        if task_type in task_types:
            return SimpleNamespace(id=f"task-{task_type}")
        return None

    monkeypatch.setattr(background_task_service, "find_active_task", _find)


def test_no_active_task_means_no_conflict(monkeypatch):
    _active_only(monkeypatch, set())

    assert task_conflicts.conflict_response() is None


@pytest.mark.parametrize(
    "task_type",
    ["update_system", "rebuild_frontend", "server_config", "vpn_network_publish", "portal_publish"],
)
def test_every_panel_op_blocks_the_others(monkeypatch, task_type):
    _active_only(monkeypatch, {task_type})

    conflict = task_conflicts.find_conflict()

    assert conflict is not None
    assert conflict.task_type == task_type
    assert conflict.task_id == f"task-{task_type}"


def test_conflict_response_carries_active_task_id(monkeypatch):
    _active_only(monkeypatch, {"portal_publish"})

    response = task_conflicts.conflict_response(overrides={"portal_publish": "Настройка портала уже идёт"})

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
    body = json.loads(response.body)
    assert body == {"detail": "Настройка портала уже идёт", "active_task_id": "task-portal_publish"}


def test_system_update_refuses_while_panel_publish_is_running(monkeypatch):
    _active_only(monkeypatch, {"vpn_network_publish"})

    response = system.apply_update(payload=None, db=MagicMock(), user=SimpleNamespace(id=1))

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
    body = json.loads(response.body)
    assert body["detail"] == "Публикация панели уже выполняется"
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
    assert body["detail"] == "Обновление системы уже выполняется"
    assert body["active_task_id"] == "task-update_system"
