"""AZ-WARP: toggle is idempotent by desired state, subnets pass route_mode through."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import require_admin
from app.database import get_db
from app.routers import warper as warper_router


@pytest.fixture()
def adapter():
    return SimpleNamespace(
        get_warper_health=lambda: {"installed": True, "active": True},
        warper_toggle=MagicMock(return_value={"message": "AZ-WARP выключен"}),
        get_warper_subnets=lambda: {
            "antizapret": "10.8.0.0/24",
            "fullvpn": "10.9.0.0/24",
            "all": "10.8.0.0/23",
            "route_mode": "all_vpn",
        },
    )


@pytest.fixture()
def client(adapter, monkeypatch):
    monkeypatch.setattr(warper_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(
        warper_router,
        "get_active_node",
        lambda _db: SimpleNamespace(id=1, name="node", host="10.0.0.1"),
    )
    monkeypatch.setattr(warper_router, "require_ha_primary_for_config_ops", lambda _db, **kw: None)
    app = FastAPI()
    app.include_router(warper_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")
    return TestClient(app)


def test_toggle_to_current_state_does_not_flip(client, adapter):
    response = client.post("/api/warper/toggle", json={"enable": True})

    assert response.status_code == 200, response.text
    adapter.warper_toggle.assert_not_called()
    assert "уже включ" in response.json()["message"]


def test_toggle_without_desired_state_still_flips(client, adapter):
    response = client.post("/api/warper/toggle")

    assert response.status_code == 200, response.text
    adapter.warper_toggle.assert_called_once()


def test_subnets_expose_route_mode(client):
    response = client.get("/api/warper/subnets")

    assert response.status_code == 200, response.text
    assert response.json()["subnets"]["route_mode"] == "all_vpn"
