"""/server-monitor/ws accepts only one-time stream tickets of active admins."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect

import app.database as database_module
from app.auth import create_access_token
from app.database import Base, get_db
from app.models import Node, User, UserRole
from app.routers import server_monitor, session
from app.services.app_setting_store import _set_setting
from app.services.expected_node import ExpectedNodeMiddleware
from app.services.node_manager import ACTIVE_NODE_KEY, get_active_node
from app.services.stream_ticket import issue_stream_ticket


@pytest.fixture
def ws(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    db.add_all(
        [
            User(username="admin", password_hash="x", role=UserRole.admin, is_active=True),
            User(username="alice", password_hash="x", role=UserRole.user, is_active=True),
            User(username="retired", password_hash="x", role=UserRole.admin, is_active=False),
        ]
    )
    db.commit()
    db.close()

    adapter = MagicMock()
    adapter.get_server_metrics.return_value = {"cpu_percent": 1.0, "memory_percent": 2.0, "timestamp": "t"}
    adapter.get_server_live_throughput.return_value = {"interfaces": []}
    monkeypatch.setattr(database_module, "SessionLocal", factory)
    monkeypatch.setattr(server_monitor, "_is_server_monitor_enabled", lambda: True)
    monkeypatch.setattr(server_monitor, "get_active_adapter", lambda db: adapter)
    monkeypatch.setattr(server_monitor, "_WS_TICK_SLEEP_S", 0)

    app = FastAPI()
    app.include_router(server_monitor.router)
    yield SimpleNamespace(client=TestClient(app), factory=factory, adapter=adapter)
    engine.dispose()


def _ticket(ws, username: str, stream: str = "server_monitor") -> str:
    with ws.factory() as db:
        return issue_stream_ticket(db.query(User).filter(User.username == username).one(), stream)


def _assert_rejected(client: TestClient, query: str) -> None:
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(f"/server-monitor/ws?{query}") as conn:
            conn.receive_json()
    assert exc_info.value.code == 1008


def test_ws_rejects_missing_ticket(ws):
    _assert_rejected(ws.client, "iface=eth0")


def test_ws_rejects_access_token_in_query(ws):
    token = create_access_token({"sub": "admin"})
    _assert_rejected(ws.client, f"token={token}")
    _assert_rejected(ws.client, f"ticket={token}")


def test_ws_rejects_non_admin_ticket(ws):
    _assert_rejected(ws.client, f"ticket={_ticket(ws, 'alice')}")


def test_ws_rejects_inactive_admin_ticket(ws):
    _assert_rejected(ws.client, f"ticket={_ticket(ws, 'retired')}")


def test_ws_reports_a_failed_tick_and_keeps_streaming(monkeypatch):
    sent: list[dict] = []

    class FakeSocket:
        query_params = {"ticket": "ticket", "iface": "eth0"}

        async def accept(self) -> None:
            return None

        async def close(self, code: int = 1000) -> None:
            return None

        async def send_text(self, text: str) -> None:
            sent.append(json.loads(text))
            if len(sent) >= 3:
                raise WebSocketDisconnect(1000)

    adapter = MagicMock()
    adapter.get_server_metrics.side_effect = [
        RuntimeError("node agent restarting"),
        {"cpu_percent": 7.0, "memory_percent": 8.0, "timestamp": "t2"},
        {"cpu_percent": 9.0, "memory_percent": 10.0, "timestamp": "t3"},
    ]
    adapter.get_server_live_throughput.return_value = {"interfaces": []}
    monkeypatch.setattr(server_monitor, "_is_server_monitor_enabled", lambda: True)
    monkeypatch.setattr(server_monitor, "get_active_adapter", lambda db: adapter)
    monkeypatch.setattr(server_monitor, "admin_from_stream_ticket", lambda *a, **k: None)
    monkeypatch.setattr(server_monitor, "_WS_TICK_SLEEP_S", 0)
    monkeypatch.setattr(database_module, "SessionLocal", lambda: MagicMock())

    asyncio.run(server_monitor.monitor_ws(FakeSocket()))

    assert "error" in sent[0]
    assert sent[1]["cpu_percent"] == 7.0
    assert sent[2]["cpu_percent"] == 9.0


def test_ws_rejects_ticket_for_another_stream(ws):
    _assert_rejected(ws.client, f"ticket={_ticket(ws, 'admin', 'monitoring')}")


def test_ws_streams_metrics_once_per_ticket(ws):
    ticket = _ticket(ws, "admin")
    with ws.client.websocket_connect(f"/server-monitor/ws?ticket={ticket}") as conn:
        assert conn.receive_json()["cpu_percent"] == 1.0

    _assert_rejected(ws.client, f"ticket={ticket}")


def test_ws_payload_includes_host_snapshot_fields(ws):
    ws.adapter.get_server_metrics.return_value = {
        "cpu_percent": 7.0,
        "memory_percent": 8.0,
        "memory_used": 1024,
        "memory_total": 4096,
        "disk_percent": 42.5,
        "load_average": {"load_1m": 0.5, "load_5m": 0.4, "load_15m": 0.3},
        "uptime": "1д 2ч 3м",
        "timestamp": "2026-12-17T10:00:00+00:00",
    }
    ticket = _ticket(ws, "admin")
    with ws.client.websocket_connect(f"/server-monitor/ws?ticket={ticket}") as conn:
        payload = conn.receive_json()

    assert payload["disk_percent"] == 42.5
    assert payload["load_average"] == {"load_1m": 0.5, "load_5m": 0.4, "load_15m": 0.3}
    assert payload["uptime"] == "1д 2ч 3м"
    assert payload["memory_used"] == 1024
    assert payload["memory_total"] == 4096
    assert payload["timestamp"] == "2026-12-17T10:00:00+00:00"


def test_ws_reads_the_node_the_ticket_was_issued_for(ws, monkeypatch):
    with ws.factory() as db:
        main, chosen = (
            Node(name=name, host=host, port=9100, api_key_hash="h", api_key_encrypted="e", node_kind="vpn")
            for name, host in (("main", "127.0.0.2"), ("chosen", "127.0.0.3"))
        )
        db.add_all([main, chosen])
        db.commit()
        _set_setting(db, ACTIVE_NODE_KEY, str(main.id), commit=True)
        chosen_id = chosen.id

    def adapter_of_active_node(db):
        ws.adapter.get_server_metrics.return_value = {"cpu_percent": get_active_node(db).id, "memory_percent": 0}
        return ws.adapter

    def _db():
        with ws.factory() as db:
            yield db

    monkeypatch.setattr(server_monitor, "get_active_adapter", adapter_of_active_node)
    ws.client.app.add_middleware(ExpectedNodeMiddleware)
    ws.client.app.include_router(session.router)
    ws.client.app.dependency_overrides[get_db] = _db
    ticket = ws.client.post(
        "/stream-ticket",
        json={"stream": "server_monitor"},
        headers={"Authorization": f"Bearer {create_access_token({'sub': 'admin'})}", "X-Work-Node-Id": str(chosen_id)},
    ).json()["ticket"]

    with ws.client.websocket_connect(f"/server-monitor/ws?ticket={ticket}") as conn:
        assert [conn.receive_json()["cpu_percent"] for _ in range(2)] == [chosen_id, chosen_id]
