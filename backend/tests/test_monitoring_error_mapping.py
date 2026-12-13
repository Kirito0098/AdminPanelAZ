"""Мониторинг: ошибки узла доходят до фронта с code/hint, выключение модуля закрывает весь роутер."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.auth import require_admin
from app.database import get_db
from app.routers import monitoring
from app.services.feature_guards import check_path_access


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(monitoring.router, prefix="/api")
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    return TestClient(app)


def test_overview_passes_node_error_with_code(monkeypatch):
    def _boom(db, **kwargs):
        raise HTTPException(
            status_code=502, detail={"code": "node_unreachable", "message": "нет связи", "hint": "h"}
        )

    monkeypatch.setattr(monitoring, "_build_monitoring_overview", _boom)

    response = _client().get("/api/monitoring/overview")

    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "node_unreachable"


def test_incidents_passes_node_timeout(monkeypatch):
    def _boom(db, **kwargs):
        raise HTTPException(
            status_code=504, detail={"code": "node_timeout", "message": "таймаут", "hint": "h"}
        )

    monkeypatch.setattr(monitoring, "build_noc_incidents", _boom)

    response = _client().get("/api/monitoring/incidents")

    assert response.status_code == 504
    assert response.json()["detail"]["code"] == "node_timeout"


def test_unexpected_error_hides_internals(monkeypatch):
    def _boom(db, **kwargs):
        raise RuntimeError("секретный путь /root/antizapret")

    monkeypatch.setattr(monitoring, "_build_monitoring_overview", _boom)

    response = _client().get("/api/monitoring/overview")

    assert response.status_code == 500
    assert response.json()["detail"] == "Ошибка сборки мониторинга"


@pytest.mark.parametrize(
    "path",
    [
        "/api/monitoring/overview",
        "/api/monitoring/stream",
        "/api/monitoring/incidents",
        "/api/monitoring/resource-history",
        "/api/monitoring/connection-history",
        "/api/monitoring/panel-resource-current",
    ],
)
def test_watch_module_off_closes_whole_router(path):
    service = SimpleNamespace(is_enabled=lambda key: key != "logs_dashboard")

    blocked = check_path_access(path, service=service)

    assert blocked is not None
    assert blocked[0] == "logs_dashboard"


def test_watch_module_on_leaves_router_open():
    service = SimpleNamespace(is_enabled=lambda key: True)

    assert check_path_access("/api/monitoring/resource-history", service=service) is None
