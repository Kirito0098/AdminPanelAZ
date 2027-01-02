"""Мутации AZ-AWG2 и Buffer Guard пишутся в журнал действий и уважают HA-primary."""

from __future__ import annotations

import asyncio
import io
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, User, UserRole
from app.routers import awg2 as awg2_router
from app.routers import openvpn_buffer_guard as buffer_guard_router
from app.routers.openvpn_buffer_guard import OpenVpnBufferGuardScanRequest
from app.schemas import (
    Awg2ObfuscationApply,
    Awg2RoutesRefresh,
    OpenVpnBufferGuardSettingsUpdate,
)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _node(db, name: str, *, is_local: bool) -> Node:
    node = Node(
        name=name,
        host="127.0.0.1" if is_local else "10.0.0.2",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=is_local,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


@pytest.fixture()
def topology(db):
    primary = _node(db, "primary", is_local=True)
    replica = _node(db, "replica", is_local=False)
    db.add(
        NodeSyncGroup(
            name="main",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=f"[{replica.id}]",
            sync_mode="auto",
        )
    )
    admin = User(username="admin", password_hash="x", role=UserRole.admin)
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return primary, replica, SimpleNamespace(id=admin.id, username=admin.username)


def _collect_log(monkeypatch):
    calls: list[dict] = []

    def _log(db, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(awg2_router, "log_action", _log)
    monkeypatch.setattr(buffer_guard_router, "log_action", _log)
    return calls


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


def _routes_result() -> dict:
    return {
        "dry_run": False,
        "routes": ["10.0.0.0/8"],
        "clients": [],
        "summary": {"total": 2, "updated": 2, "unchanged": 0, "failed": 0, "routes": 1},
    }


def test_refresh_routes_on_replica_is_forbidden_before_adapter(db, topology, monkeypatch):
    _primary, replica, admin = topology
    adapter = MagicMock()
    adapter.awg2_refresh_client_routes.return_value = _routes_result()
    monkeypatch.setattr(awg2_router, "get_active_node", lambda _db: replica)
    monkeypatch.setattr(awg2_router, "get_active_adapter", lambda _db: adapter)

    with pytest.raises(HTTPException) as exc:
        awg2_router.awg2_refresh_client_routes(
            payload=Awg2RoutesRefresh(dry_run=False),
            db=db,
            admin=admin,
        )

    assert exc.value.status_code == 403
    adapter.awg2_refresh_client_routes.assert_not_called()


def test_refresh_routes_apply_logs_action(db, topology, monkeypatch):
    primary, _replica, admin = topology
    adapter = SimpleNamespace(awg2_refresh_client_routes=lambda **kwargs: _routes_result())
    calls = _collect_log(monkeypatch)
    _trusted_proxy_settings(monkeypatch)
    monkeypatch.setattr(awg2_router, "get_active_node", lambda _db: primary)
    monkeypatch.setattr(awg2_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(
        awg2_router,
        "_enqueue_ha_awg2_from_active",
        lambda *_a, **_k: {"attempted": False, "errors": [], "queued": False},
    )

    result = awg2_router.awg2_refresh_client_routes(
        payload=Awg2RoutesRefresh(dry_run=False),
        db=db,
        admin=admin,
        request=_client_request(),
    )

    assert result["summary"]["updated"] == 2
    assert calls[-1]["action"] == "awg2_routes_refresh"
    assert calls[-1]["remote_addr"] == "203.0.113.5"
    assert "updated=2" in calls[-1]["details"]


def test_refresh_routes_dry_run_does_not_log(db, topology, monkeypatch):
    primary, _replica, admin = topology
    adapter = SimpleNamespace(
        awg2_refresh_client_routes=lambda **kwargs: {**_routes_result(), "dry_run": True}
    )
    calls = _collect_log(monkeypatch)
    monkeypatch.setattr(awg2_router, "get_active_node", lambda _db: primary)
    monkeypatch.setattr(awg2_router, "get_active_adapter", lambda _db: adapter)

    awg2_router.awg2_refresh_client_routes(
        payload=Awg2RoutesRefresh(dry_run=True),
        db=db,
        admin=admin,
    )

    assert calls == []


def test_awg2_restore_obfuscation_mutations_log_action(db, topology, monkeypatch):
    primary, _replica, admin = topology
    calls = _collect_log(monkeypatch)
    _trusted_proxy_settings(monkeypatch)
    adapter = SimpleNamespace(
        restore_awg2_backup=lambda data, name: {"success": True},
        awg2_obfuscation_regenerate=lambda: {"preset": "medium", "template": "web", "fp": "chrome"},
        awg2_obfuscation_apply=lambda **kwargs: {"preset": kwargs["preset"], "template": kwargs["template"]},
    )
    monkeypatch.setattr(awg2_router, "get_active_node", lambda _db: primary)
    monkeypatch.setattr(awg2_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(
        awg2_router,
        "_enqueue_ha_awg2_from_active",
        lambda *_a, **_k: {"attempted": False, "errors": [], "queued": False},
    )
    monkeypatch.setattr(awg2_router, "_refuse_obfuscation_change", lambda: None)
    archive = UploadFile(filename="az-awg2-backup.tar.gz", file=io.BytesIO(b"payload"))
    request = _client_request()

    awg2_router.awg2_restore(archive=archive, db=db, admin=admin, request=request)
    awg2_router.regenerate_obfuscation(db=db, admin=admin, request=request)
    awg2_router.apply_obfuscation(
        payload=Awg2ObfuscationApply(preset="high", template="tls", mtu=1300, host="example.com", fp="firefox"),
        db=db,
        admin=admin,
        request=request,
    )

    actions = [call["action"] for call in calls]
    assert actions == [
        "awg2_restore",
        "awg2_obfuscation_regenerate",
        "awg2_obfuscation_apply",
    ]
    assert [call["remote_addr"] for call in calls] == ["203.0.113.5"] * 3
    apply_details = calls[-1]["details"]
    assert "preset=high" in apply_details
    assert "template=tls" in apply_details
    assert "mtu=1300" in apply_details


class _StreamRequest:
    client = SimpleNamespace(host="127.0.0.1")
    headers = {"x-forwarded-for": "198.51.100.7, 203.0.113.5"}

    async def is_disconnected(self) -> bool:
        return False


async def _consume_awg2_stream(**kwargs):
    response = awg2_router.awg2_install_stream(
        request=_StreamRequest(),
        ticket="ticket",
        **kwargs,
    )
    return [chunk async for chunk in response.body_iterator]


def _wire_install_stream(monkeypatch, db, node, adapter, admin):
    monkeypatch.setattr(awg2_router, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(awg2_router, "admin_from_stream_ticket", lambda _db, _ticket, _stream: admin)
    monkeypatch.setattr(awg2_router, "get_active_node", lambda _db: node)
    monkeypatch.setattr(awg2_router, "get_active_adapter", lambda _db: adapter)


def test_awg2_install_stream_on_replica_is_forbidden(db, topology, monkeypatch):
    _primary, replica, admin = topology
    started: list[dict] = []
    adapter = SimpleNamespace(
        awg2_iter_install_stream=lambda *a, **k: started.append({"event": "start"})
    )
    _wire_install_stream(monkeypatch, db, replica, adapter, admin)

    with pytest.raises(HTTPException) as exc:
        awg2_router.awg2_install_stream(
            request=SimpleNamespace(),
            ticket="ticket",
            mode="install",
            preset=None,
            template=None,
            mtu=None,
        )

    assert exc.value.status_code == 403
    assert started == []


def test_awg2_install_stream_primary_logs_start_and_finish(db, topology, monkeypatch):
    primary, _replica, admin = topology
    calls = _collect_log(monkeypatch)
    _trusted_proxy_settings(monkeypatch)
    adapter = SimpleNamespace(
        awg2_iter_install_stream=lambda *a, **k: iter(
            [{"event": "start"}, {"event": "done", "success": True}]
        )
    )
    _wire_install_stream(monkeypatch, db, primary, adapter, admin)

    chunks = asyncio.run(
        _consume_awg2_stream(mode="update", preset="medium", template="web", mtu=1300)
    )

    assert len(chunks) == 2
    actions = [call["action"] for call in calls]
    assert "awg2_install" in actions
    assert "awg2_install_complete" in actions
    start = next(call for call in calls if call["action"] == "awg2_install")
    assert "mode=update" in start["details"]
    assert "preset=medium" in start["details"]
    assert "mtu=1300" in start["details"]
    assert start["remote_addr"] == "203.0.113.5"
    complete = next(call for call in calls if call["action"] == "awg2_install_complete")
    assert complete["remote_addr"] == "203.0.113.5"
    assert "outcome=completed;operation_continues=false" in complete["details"]


@pytest.mark.parametrize(
    ("events", "close_early", "expected", "continues"),
    [
        ([{"event": "start"}, {"event": "done", "success": True, "return_code": 0}], False, "completed", "false"),
        ([{"event": "done", "success": False, "return_code": 2}], False, "error", "false"),
        ([{"event": "error", "detail": "lock busy"}], False, "error", "false"),
        ([{"event": "error", "code": "node_timeout", "detail": "timeout"}], False, "error", "unknown"),
        ([{"event": "done", "return_code": 0}], False, "completed", "false"),
        ([{"event": "done", "success": False}], False, "error", "false"),
        ([{"event": "done", "return_code": 2}], False, "error", "false"),
        ([{"event": "done", "success": True, "return_code": 2}], False, "error", "false"),
        ([{"event": "done"}], False, "unknown", "unknown"),
        ([{"event": "done", "success": "false"}], False, "unknown", "unknown"),
        ([{"event": "log", "line": "starting"}], False, "unknown", "unknown"),
        ([], False, "unknown", "unknown"),
        ([{"event": "start"}, {"event": "done", "success": True}], True, "cancelled", "true"),
        ([{"event": "done", "success": True, "return_code": 0}], True, "completed", "false"),
        ([{"event": "error", "detail": "failed"}], True, "error", "false"),
    ],
)
def test_awg2_install_audit_preserves_sse(db, topology, monkeypatch, events, close_early, expected, continues):
    primary, _replica, admin = topology
    calls = _collect_log(monkeypatch)
    _trusted_proxy_settings(monkeypatch)
    adapter = SimpleNamespace(awg2_iter_install_stream=lambda *a, **k: iter(events))
    _wire_install_stream(monkeypatch, db, primary, adapter, admin)

    async def consume():
        response = awg2_router.awg2_install_stream(
            request=_StreamRequest(), ticket="ticket", mode="install", preset=None, template=None, mtu=None,
        )
        assert response.media_type == "text/event-stream"
        stream = response.body_iterator
        try:
            if close_early:
                return [await anext(stream)]
            return [chunk async for chunk in stream]
        finally:
            await stream.aclose()

    chunks = asyncio.run(consume())
    assert chunks == [f"data: {json.dumps(event)}\n\n" for event in (events[:1] if close_early else events)]
    assert [call["action"] for call in calls] == ["awg2_install", "awg2_install_complete"]
    assert f"outcome={expected};operation_continues={continues}" in calls[-1]["details"]


def test_awg2_install_stream_access_revoked_logs_outcome_and_continues(db, topology, monkeypatch):
    primary, _replica, admin = topology
    calls = _collect_log(monkeypatch)
    _trusted_proxy_settings(monkeypatch)
    adapter = SimpleNamespace(
        awg2_iter_install_stream=lambda *a, **k: iter(
            [{"event": "start"}, {"event": "done", "success": True}]
        )
    )
    _wire_install_stream(monkeypatch, db, primary, adapter, admin)
    monkeypatch.setattr(awg2_router, "stream_ticket_context", lambda _admin: {"user_id": 1})
    monkeypatch.setattr(awg2_router, "stream_access_allowed", lambda *_a, **_k: False)

    asyncio.run(_consume_awg2_stream(mode="update", preset=None, template=None, mtu=None))

    complete = next(call for call in calls if call["action"] == "awg2_install_complete")
    assert "outcome=access_revoked" in complete["details"]
    assert "operation_continues=true" in complete["details"]
    assert complete["remote_addr"] == "203.0.113.5"


def _buffer_guard_payload(node_id: int) -> OpenVpnBufferGuardSettingsUpdate:
    return OpenVpnBufferGuardSettingsUpdate(
        node_id=node_id,
        enabled=True,
        mode="notify",
        threshold_count=40,
        window_seconds=60,
        escalate_after_seconds=30,
        cooldown_minutes=15,
        temp_ban_minutes=60,
        watch_units=["antizapret-udp"],
    )


def test_buffer_guard_is_configured_on_a_replica_too(db, topology, monkeypatch):
    _primary, replica, admin = topology
    _collect_log(monkeypatch)

    result = buffer_guard_router.update_openvpn_buffer_guard_settings(
        payload=_buffer_guard_payload(replica.id), db=db, current_user=admin
    )

    assert result.node_id == replica.id


def test_buffer_guard_settings_and_scan_log_action(db, topology, monkeypatch):
    primary, _replica, admin = topology
    calls = _collect_log(monkeypatch)
    payload = _buffer_guard_payload(primary.id)

    result = buffer_guard_router.update_openvpn_buffer_guard_settings(
        payload=payload,
        db=db,
        current_user=admin,
    )

    assert result.node_id == primary.id
    assert calls[-1]["action"] == "openvpn_buffer_guard_settings"
    assert f"node_id={primary.id}" in calls[-1]["details"]

    monkeypatch.setattr(buffer_guard_router, "get_adapter_for_node", lambda node: SimpleNamespace())
    monkeypatch.setattr(
        buffer_guard_router,
        "run_guard_pass",
        lambda db, adapter, node_id, manual: [{"action": "notify", "result": "noisy"}],
    )
    scanned = buffer_guard_router.scan_openvpn_buffer_guard(
        payload=OpenVpnBufferGuardScanRequest(node_id=primary.id),
        db=db,
        current_user=admin,
    )

    assert scanned == [{"action": "notify", "result": "noisy"}]
    assert calls[-1]["action"] == "openvpn_buffer_guard_scan"
    assert f"node_id={primary.id}" in calls[-1]["details"]
