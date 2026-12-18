"""Мониторинг: ошибки узла доходят до фронта с code/hint, выключение модуля закрывает весь роутер."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.auth import require_admin
from app.database import get_db
from app.routers import monitoring
from app.schemas import MonitoringOverview
from app.services.feature_guards import check_path_access


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(monitoring.router, prefix="/api")
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    return TestClient(app)


@pytest.mark.parametrize(
    ("path", "target", "status_code", "code"),
    [
        ("/api/monitoring/overview", "_build_monitoring_overview", 502, "node_unreachable"),
        ("/api/monitoring/incidents", "build_noc_incidents", 504, "node_timeout"),
    ],
)
def test_node_errors_pass_through_with_code(monkeypatch, path, target, status_code, code):
    def _boom(db, **kwargs):
        raise HTTPException(
            status_code=status_code, detail={"code": code, "message": "node error", "hint": "h"}
        )

    monkeypatch.setattr(monitoring, target, _boom)

    response = _client().get(path)

    assert response.status_code == status_code
    assert response.json()["detail"]["code"] == code


def test_overview_bypass_cache_query_is_forwarded(monkeypatch):
    seen: dict = {}

    def fake_build(_db, **kwargs):
        seen.update(kwargs)
        return MonitoringOverview(
            timestamp=datetime.utcnow(),
            services=[],
            openvpn_clients=[],
            wireguard_peers=[],
        )

    monkeypatch.setattr(monitoring, "_build_monitoring_overview", fake_build)

    response = _client().get("/api/monitoring/overview?scope=all&ha_mode=raw&bypass_cache=true")

    assert response.status_code == 200, response.text
    assert seen == {"scope": "all", "ha_mode": "raw", "bypass_cache": True}


def test_unexpected_error_hides_internals(monkeypatch):
    def _boom(db, **kwargs):
        raise RuntimeError("секретный путь /root/antizapret")

    monkeypatch.setattr(monitoring, "_build_monitoring_overview", _boom)

    response = _client().get("/api/monitoring/overview")

    assert response.status_code == 500
    detail = response.json()["detail"]
    assert isinstance(detail, str) and detail
    assert "antizapret" not in response.text
    assert "секретный" not in response.text


@pytest.mark.parametrize(
    ("path", "disabled", "expected_module"),
    [
        ("/api/monitoring/overview", {"logs_dashboard"}, "logs_dashboard"),
        ("/api/monitoring/stream", {"logs_dashboard"}, "logs_dashboard"),
        ("/api/monitoring/incidents", {"logs_dashboard"}, "logs_dashboard"),
        ("/api/monitoring/connection-history", {"logs_dashboard"}, "logs_dashboard"),
        ("/api/monitoring/panel-resource-current", {"logs_dashboard"}, "logs_dashboard"),
        ("/api/monitoring/resource-history", set(), None),
        ("/api/monitoring/resource-history", {"logs_dashboard"}, None),
        ("/api/monitoring/resource-history", {"logs_dashboard", "server_monitor"}, "logs_dashboard"),
    ],
)
def test_monitoring_path_feature_guard(path, disabled, expected_module):
    service = SimpleNamespace(is_enabled=lambda key: key not in disabled)

    blocked = check_path_access(path, service=service)

    if expected_module is None:
        assert blocked is None
    else:
        assert blocked is not None
        assert blocked[0] == expected_module
