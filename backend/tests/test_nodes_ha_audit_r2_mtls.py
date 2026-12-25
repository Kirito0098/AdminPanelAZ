"""Regression tests for nodes/HA audit r2: mTLS provisioning and proxy transport."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Node, NodeStatus
from app.services import node_adapter, node_link_errors, node_mtls_provision
from app.services.proxy_node_adapter import ProxyNodeAdapter


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_proxy_enable_mtls_requires_ready_panel_materials(db, monkeypatch):
    node = Node(
        name="proxy",
        host="10.0.0.9",
        port=9101,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        node_kind="proxy",
        status=NodeStatus.unknown,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    monkeypatch.setattr(node_mtls_provision, "ensure_panel_mtls_materials", lambda: None)
    monkeypatch.setattr(node_mtls_provision, "panel_mtls_ready", lambda: False)
    with pytest.raises(RuntimeError):
        node_mtls_provision.enable_mtls(db, node, SimpleNamespace(id=1, username="admin"))
    db.refresh(node)
    assert node.mtls_enabled is False


def test_disable_mtls_calls_agent_before_switching_transport(db, monkeypatch):
    node = Node(
        name="vpn",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        transport="mtls",
        mtls_enabled=True,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    adapter = MagicMock()
    adapter_factory = MagicMock(return_value=adapter)
    monkeypatch.setattr(node_mtls_provision, "RemoteNodeAdapter", adapter_factory)
    monkeypatch.setattr(node_mtls_provision, "get_api_key_plain", lambda _node: "key")
    monkeypatch.setattr(node_mtls_provision, "_wait_for_http_health", lambda _node: {"status": "online"})
    monkeypatch.setattr(node_mtls_provision, "update_node_from_health", lambda *_a, **_k: None)
    monkeypatch.setattr(node_mtls_provision, "get_settings", lambda: SimpleNamespace(audit_log_enabled=False))

    result = node_mtls_provision.disable_mtls(db, node)

    adapter.disable_mtls.assert_called_once()
    assert result.transport == "http"
    assert result.mtls_enabled is False


def test_proxy_adapter_uses_per_node_gate_and_long_timeouts(monkeypatch):
    adapter = ProxyNodeAdapter("10.0.0.9", 9101, "k" * 32)
    captured: list[dict] = []

    def fake_agent_request(method, url, **kwargs):
        captured.append({"method": method, "url": url, **kwargs})
        return {}

    monkeypatch.setattr(node_adapter, "node_agent_request", fake_agent_request)
    adapter.set_destination("1.2.3.4")
    adapter.proxy_status()

    assert captured[0]["force_slot"] is True
    assert captured[0]["gate_key"] == "10.0.0.9:9101"
    assert captured[0]["timeout"].read > 30 + 60
    assert captured[1]["timeout"].read > 30


def test_proxy_adapter_waits_on_node_http_gate(monkeypatch):
    from app.services import node_http_gate, node_adapter

    monkeypatch.setattr(node_http_gate, "WAIT_TIMEOUT_SECONDS", 0.05)
    adapter = ProxyNodeAdapter("10.0.0.9", 9101, "k" * 32)
    held = threading.Event()
    release = threading.Event()

    def holder():
        with node_http_gate.hold_node_http(adapter._http_gate_key):
            held.set()
            release.wait(2.0)

    thread = threading.Thread(target=holder)
    thread.start()
    assert held.wait(1.0)
    client = httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})))
    monkeypatch.setattr(adapter, "_get_http_client", lambda: client)
    try:
        with pytest.raises(HTTPException) as exc:
            adapter.proxy_status()
        assert exc.value.detail["code"] == node_link_errors.CODE_BUSY
    finally:
        release.set()
        thread.join()
