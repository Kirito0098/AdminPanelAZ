"""Ошибки узла в /awg2/* и /client-access/openvpn/disconnect не превращаются в 500.

Адаптер бросает типизированные HTTPException из node_link_errors (502/503/504/401 +
detail={code,message,hint}); catch-all в роутере раньше заворачивал их в 500 со
строкой "504: {...}", и фронт терял код ошибки.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.auth import require_admin
from app.database import get_db
from app.routers import awg2, client_access


def _client(router_module) -> TestClient:
    app = FastAPI()
    app.include_router(router_module.router, prefix="/api")
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    return TestClient(app)


def _node():
    return SimpleNamespace(id=1, name="primary", host="10.0.0.2")


def _link_error(code: str = "node_timeout", message: str = "Таймаут узла") -> HTTPException:
    return HTTPException(status_code=504, detail={"code": code, "message": message, "hint": "h"})


def test_awg2_backup_passes_node_timeout(monkeypatch):
    adapter = MagicMock()
    adapter.export_awg2_backup.side_effect = _link_error()
    monkeypatch.setattr(awg2, "get_active_adapter", lambda db: adapter)
    monkeypatch.setattr(awg2, "get_active_node", lambda db: _node())

    response = _client(awg2).post("/api/awg2/backup")

    assert response.status_code == 504
    assert response.json()["detail"]["code"] == "node_timeout"


def test_awg2_obfuscation_passes_node_unreachable(monkeypatch):
    adapter = MagicMock()
    adapter.get_awg2_obfuscation.side_effect = HTTPException(
        status_code=502, detail={"code": "node_unreachable", "message": "нет связи", "hint": "h"}
    )
    monkeypatch.setattr(awg2, "get_active_adapter", lambda db: adapter)
    monkeypatch.setattr(awg2, "get_active_node", lambda db: _node())

    response = _client(awg2).get("/api/awg2/obfuscation")

    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "node_unreachable"


def test_awg2_restore_passes_node_busy_and_keeps_known_mapping(monkeypatch):
    adapter = MagicMock()
    adapter.restore_awg2_backup.side_effect = HTTPException(
        status_code=503, detail={"code": "node_busy", "message": "занят", "hint": "h"}
    )
    monkeypatch.setattr(awg2, "get_active_adapter", lambda db: adapter)
    monkeypatch.setattr(awg2, "get_active_node", lambda db: _node())
    monkeypatch.setattr(awg2, "require_ha_primary_for_config_ops", lambda db, **kw: None)

    response = _client(awg2).post(
        "/api/awg2/restore", files={"archive": ("backup.tar.gz", b"data", "application/gzip")}
    )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "node_busy"


def test_awg2_unknown_error_is_still_500(monkeypatch):
    adapter = MagicMock()
    adapter.export_awg2_backup.side_effect = RuntimeError("неожиданный сбой")
    monkeypatch.setattr(awg2, "get_active_adapter", lambda db: adapter)
    monkeypatch.setattr(awg2, "get_active_node", lambda db: _node())

    response = _client(awg2).post("/api/awg2/backup")

    assert response.status_code == 500


@pytest.mark.parametrize(
    ("status_code", "code"),
    [(504, "node_timeout"), (503, "node_busy"), (502, "node_unreachable"), (401, "node_auth")],
)
def test_openvpn_disconnect_passes_node_error(monkeypatch, status_code, code):
    def _boom(*args, **kwargs):
        raise HTTPException(status_code=status_code, detail={"code": code, "message": "m", "hint": "h"})

    monkeypatch.setattr(client_access, "get_active_node", lambda db: _node())
    monkeypatch.setattr(client_access, "apply_openvpn_disconnect_on_node", _boom)

    response = _client(client_access).post(
        "/api/client-access/openvpn/disconnect", json={"client_name": "ivan"}
    )

    assert response.status_code == status_code
    assert response.json()["detail"]["code"] == code
