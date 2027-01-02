"""AZ-WARP: диспетчер режима slave по ссылке и allow-list sing-box (core-05-F13).

`POST /warper/settings/mode/slave` выбирает метод адаптера по префиксу ссылки.
Ошибка в этой развилке молча переключает WARP в чужой режим на живом узле,
поэтому каждая ветка закреплена отдельно; роутер тестов не меняется.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_current_user, require_admin
from app.database import get_db
from app.models import Node, UserRole, WarperDoctorRun
from app.services import warper_history
from app.routers import warper as warper_router
from app.services.warper import SINGBOX_ACTIONS, extract_proxy_link

NODE = SimpleNamespace(id=7, name="Германия", host="10.0.0.7")

SS_LINK = "ss://YWVzLTI1Ni1nY206cGFzcw@host.example:8388#donor"
VLESS_LINK = "vless://uuid-1@host.example:443?security=reality&type=tcp"
HY2_LINK = "hy2://password@host.example:443"
HYSTERIA2_LINK = "hysteria2://password@host.example:443?insecure=1"


@pytest.fixture()
def adapter():
    adapter = MagicMock()
    for method in (
        "set_warper_mode_vless",
        "set_warper_mode_hy2",
        "set_warper_mode_slave",
        "warper_singbox_action",
    ):
        getattr(adapter, method).return_value = {"message": f"{method}: ok", "success": True}
    return adapter


@pytest.fixture()
def client(adapter, monkeypatch):
    monkeypatch.setattr(warper_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(warper_router, "get_active_node", lambda _db: NODE)
    app = FastAPI()
    app.include_router(warper_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")
    return TestClient(app)


# ── /settings/mode/slave ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("link", "expected_method", "expected_call"),
    [
        (VLESS_LINK, "set_warper_mode_vless", {"args": (VLESS_LINK,)}),
        (HY2_LINK, "set_warper_mode_hy2", {"args": (HY2_LINK,)}),
        (HYSTERIA2_LINK, "set_warper_mode_hy2", {"args": (HYSTERIA2_LINK,)}),
        (SS_LINK, "set_warper_mode_slave", {"kwargs": {"link": SS_LINK}}),
        (
            "VLESS://uuid-1@host.example:443?security=reality&type=tcp",
            "set_warper_mode_vless",
            {"args": (VLESS_LINK,)}
        ),
        (
            "HY2://password@host.example:443",
            "set_warper_mode_hy2",
            {"args": (HY2_LINK,)}
        ),
        (
            "SS://YWVzLTI1Ni1nY206cGFzcw@host.example:8388#donor",
            "set_warper_mode_slave",
            {"kwargs": {"link": SS_LINK}},
        ),
        (
            "trojan://secret@host.example:443",
            "set_warper_mode_slave",
            {"kwargs": {"link": "trojan://secret@host.example:443"}},
        ),
    ],
)
def test_link_dispatch_picks_exactly_one_adapter_method(
    client, adapter, link, expected_method, expected_call
):
    response = client.post("/api/warper/settings/mode/slave", json={"link": link})

    assert response.status_code == 200, response.text
    getattr(adapter, expected_method).assert_called_once_with(
        *expected_call.get("args", ()), **expected_call.get("kwargs", {})
    )
    for method in ("set_warper_mode_vless", "set_warper_mode_hy2", "set_warper_mode_slave"):
        if method != expected_method:
            getattr(adapter, method).assert_not_called()


def test_pasted_warper_output_is_reduced_to_the_link(client, adapter):
    pasted = f"warper mode slave '{SS_LINK}'\n"

    response = client.post("/api/warper/settings/mode/slave", json={"link": pasted})

    assert response.status_code == 200, response.text
    adapter.set_warper_mode_slave.assert_called_once_with(link=SS_LINK)
    adapter.set_warper_mode_vless.assert_not_called()
    adapter.set_warper_mode_hy2.assert_not_called()


def test_extract_proxy_link_lowercases_only_the_scheme():
    assert (
        extract_proxy_link("VLESS://Uuid@Host:443/Path?security=Reality")
        == "vless://Uuid@Host:443/Path?security=Reality"
    )
    assert (
        extract_proxy_link("run: SS://AbC@Host:8388#Donor")
        == "ss://AbC@Host:8388#Donor"
    )


def test_host_port_key_goes_to_slave_without_link(client, adapter):
    response = client.post(
        "/api/warper/settings/mode/slave",
        json={"host": "donor.example", "port": 8388, "key": "secret"},
    )

    assert response.status_code == 200, response.text
    adapter.set_warper_mode_slave.assert_called_once_with("donor.example", 8388, "secret")
    adapter.set_warper_mode_vless.assert_not_called()
    adapter.set_warper_mode_hy2.assert_not_called()


def test_empty_payload_is_422_and_touches_no_adapter_method(client, adapter):
    response = client.post("/api/warper/settings/mode/slave", json={})

    assert response.status_code == 422, response.text
    adapter.set_warper_mode_slave.assert_not_called()
    adapter.set_warper_mode_vless.assert_not_called()
    adapter.set_warper_mode_hy2.assert_not_called()


def test_action_response_carries_agent_message_and_node_meta(client):
    response = client.post("/api/warper/settings/mode/slave", json={"link": SS_LINK})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message"] == "set_warper_mode_slave: ok"
    assert body["success"] is True
    assert body["node_id"] == NODE.id
    assert body["node_name"] == NODE.name


# ── /singbox/{action} ────────────────────────────────────────────────────


@pytest.mark.parametrize("action", SINGBOX_ACTIONS)
def test_singbox_accepts_every_listed_action(client, adapter, action):
    response = client.post(f"/api/warper/singbox/{action}")

    assert response.status_code == 200, response.text
    adapter.warper_singbox_action.assert_called_once_with(action)


@pytest.mark.parametrize("action", ["reload", "start ", "START", "upgrade-all"])
def test_singbox_rejects_actions_outside_the_allow_list(client, adapter, action):
    response = client.post(f"/api/warper/singbox/{action}")

    assert response.status_code == 400, response.text
    assert response.json().get("detail")
    adapter.warper_singbox_action.assert_not_called()


def test_singbox_without_action_is_404(client):
    assert client.post("/api/warper/singbox/").status_code == 404


def test_exits_admin_boundary_and_active_node(client, adapter, monkeypatch):
    monkeypatch.setattr(warper_router, "get_adapter_for_node", lambda node: adapter)
    monkeypatch.setattr(warper_router, "is_ha_replica_node", lambda db, node: True)
    adapter.warper_exits_action.return_value = {"data": [], "message": "ok"}
    path = "/api/warper/exits/"
    assert client.post(path + "toggle", json={}).status_code == 400
    assert client.post(path + "test_exit", json={"url": "https://example.test"}).status_code == 422
    assert client.post(path + "disable_exit", json={"exit_id": "test"}).status_code == 409
    adapter.warper_exits_action.assert_not_called()
    response = client.post(path + "list_exits", json={})
    assert response.status_code == 200 and response.json()["node_id"] == NODE.id
    adapter.warper_exits_action.assert_called_once_with("list_exits", {})


def test_exits_reject_non_admin_before_accessing_node(client, adapter, monkeypatch):
    client.app.dependency_overrides.pop(require_admin)
    client.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(role=UserRole.user)
    lookup = MagicMock(return_value=adapter)
    monkeypatch.setattr(warper_router, "get_adapter_for_node", lookup)
    for action in ("list_exits", "add_exit"):
        assert client.post("/api/warper/exits/" + action, json={}).status_code == 403
    lookup.assert_not_called()


def test_doctor_history_is_private_bounded_and_scoped_to_node(client, adapter, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Node.__table__.create(engine)
    WarperDoctorRun.__table__.create(engine)
    sessions = sessionmaker(bind=engine)
    selected = 2
    clock = datetime(2027, 1, 1)
    path = "/api/warper/doctor"

    def database():
        with sessions() as db:
            yield db

    client.app.dependency_overrides[get_db] = database
    monkeypatch.setattr(warper_router, "get_active_node", lambda db: db.get(Node, selected))
    monkeypatch.setattr(warper_history, "get_adapter_for_node", lambda node: adapter)
    monkeypatch.setattr(warper_history, "utcnow_naive", lambda: clock)
    adapter.get_warper_health.return_value = {"version": "1.6.1"}
    adapter.get_warper_doctor.return_value = [
        {"status": "ok", "text": "PRIVATE-CONFIG"}, {"status": "error", "text": "private address"},
    ]
    with sessions.begin() as db:
        db.add_all([Node(id=i, name=f"node-{i}", host="localhost") for i in (2, 3)])
    assert client.get(path + "/history").json() == []
    assert client.get(path).json()["history_saved"]
    row = client.get(path + "/history").json()[0]
    assert row["node_id"] == 2 and row["ok"] == row["error"] == 1 and row["version"] == "1.6.1"
    assert "PRIVATE-CONFIG" not in str(row) and "private address" not in str(row)
    selected = 3
    assert client.get(path + "/history").json() == []
    selected = 2
    clock += timedelta(days=31)
    assert client.get(path + "/history").json() == []
    adapter.get_warper_health.side_effect = RuntimeError("offline")
    adapter.get_warper_doctor.return_value = []
    for _ in range(31):
        assert client.get(path).json()["history_saved"]
    history = client.get(path + "/history").json()
    assert len(history) == 30 and history[0]["version"] is None
    assert history[0]["id"] > history[-1]["id"] > row["id"]
    with sessions() as db:
        assert db.query(WarperDoctorRun).count() == 30
    client.app.dependency_overrides.pop(require_admin)
    client.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(role=UserRole.user)
    assert client.get(path + "/history").status_code == 403
    engine.dispose()
