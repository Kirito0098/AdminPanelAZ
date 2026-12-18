"""CSV import/export works on the node captured for the task, not on the node active right now.

services-04-F1: the import took ``node_id`` of the active node at task start but created every
client through ``get_active_adapter`` — switching the active node in the meantime put clients and
block policies on the wrong node while ``VpnConfig.node_id`` and HA replication pointed elsewhere.
services-04-F2: a row created the client before its policy fields were validated, so an invalid
``block_mode`` left a client behind and skipped HA replication.
services-04-F11: a row with unquoted commas crashed with ``AttributeError`` instead of a 400 with
the line number.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import Node, NodeStatus, OpenVpnAccessPolicy, User, UserRole, VpnConfig, VpnType
from app.routers import configs as configs_router
from app.services import config_csv_ops, node_manager
from app.services.app_setting_store import _set_setting
from app.services.node_manager import ACTIVE_NODE_KEY


@pytest.fixture()
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    try:
        yield sessionmaker(bind=engine)
    finally:
        engine.dispose()


@pytest.fixture()
def db(session_factory):
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


def _make_node(name: str, host: str) -> Node:
    return Node(
        name=name,
        host=host,
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        status=NodeStatus.online,
        is_local=False,
        node_kind="vpn",
        node_metadata="{}",
    )


def _two_nodes(db) -> tuple[Node, Node]:
    config_node = _make_node("Конфиги", "127.0.0.2")
    active_node = _make_node("Активный", "127.0.0.3")
    db.add_all([config_node, active_node])
    db.commit()
    db.refresh(config_node)
    db.refresh(active_node)
    _set_setting(db, ACTIVE_NODE_KEY, str(active_node.id), commit=True)
    return config_node, active_node


def _admin(db) -> User:
    user = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _fake_adapter(label: str) -> MagicMock:
    adapter = MagicMock(name=label)
    adapter.read_config_file.return_value = ""
    adapter.get_profile_files.return_value = []
    return adapter


def _row(**overrides: str) -> dict[str, str]:
    row = {
        "client_name": "ivan",
        "vpn_type": "openvpn",
        "owner_username": "",
        "cert_expire_days": "",
        "description": "",
        "traffic_limit_bytes": "",
        "traffic_limit_days": "",
        "block_mode": "",
        "_line": "2",
    }
    row.update(overrides)
    return row


def _patch_import_seams(monkeypatch, *, adapter_for, fallback_adapter, tmp_path: Path):
    monkeypatch.setattr(config_csv_ops, "get_adapter_for_node", adapter_for, raising=False)
    monkeypatch.setattr(config_csv_ops, "get_active_adapter", lambda _db: fallback_adapter, raising=False)
    monkeypatch.setattr(config_csv_ops, "get_node_antizapret_path", lambda _db: tmp_path, raising=False)
    monkeypatch.setattr(config_csv_ops, "require_vpn_type", lambda *_args, **_kwargs: None)


def test_import_row_creates_client_on_config_node(db, monkeypatch, tmp_path):
    config_node, active_node = _two_nodes(db)
    admin = _admin(db)
    adapter_for_node, active_adapter = _fake_adapter("config-node"), _fake_adapter("active-node")
    _patch_import_seams(
        monkeypatch,
        adapter_for=lambda node: adapter_for_node if node.id == config_node.id else active_adapter,
        fallback_adapter=active_adapter,
        tmp_path=tmp_path,
    )

    result = config_csv_ops._import_single_row(
        db,
        row=_row(),
        node_id=config_node.id,
        default_owner_id=admin.id,
        owner_by_username={},
        actor_username="admin",
    )

    assert result["ok"] is True
    adapter_for_node.add_openvpn_client.assert_called_once_with("ivan", 3650)
    assert active_adapter.mock_calls == []
    assert db.query(VpnConfig).one().node_id == config_node.id


@pytest.mark.parametrize(
    ("override", "message"),
    [({"block_mode": "temp:abc"}, "block_mode"), ({"traffic_limit_bytes": "abc"}, "traffic_limit_bytes")],
)
def test_import_row_validates_policy_fields_before_creating_client(db, monkeypatch, tmp_path, override, message):
    config_node, _ = _two_nodes(db)
    admin = _admin(db)
    adapter_for_node, active_adapter = _fake_adapter("config-node"), _fake_adapter("active-node")
    _patch_import_seams(
        monkeypatch,
        adapter_for=lambda node: adapter_for_node,
        fallback_adapter=active_adapter,
        tmp_path=tmp_path,
    )

    result = config_csv_ops._import_single_row(
        db,
        row=_row(**override),
        node_id=config_node.id,
        default_owner_id=admin.id,
        owner_by_username={},
        actor_username="admin",
    )

    assert result["ok"] is False
    assert message in result["error"]
    adapter_for_node.add_openvpn_client.assert_not_called()
    assert db.query(VpnConfig).count() == 0


def test_import_row_marks_created_client_when_policy_fails_and_queues_replication(db, monkeypatch, tmp_path):
    config_node, _ = _two_nodes(db)
    admin = _admin(db)
    adapter_for_node = _fake_adapter("config-node")
    _patch_import_seams(
        monkeypatch,
        adapter_for=lambda node: adapter_for_node,
        fallback_adapter=_fake_adapter("active-node"),
        tmp_path=tmp_path,
    )

    def policy_factory(*_args, **_kwargs):
        raise RuntimeError("узел недоступен")

    monkeypatch.setattr(config_csv_ops, "policy_service_for_node", policy_factory, raising=False)
    replicated: list[int] = []
    monkeypatch.setattr(
        config_csv_ops,
        "enqueue_maybe_replicate_create",
        lambda _db, **kwargs: replicated.append(kwargs["node_id"]),
    )

    result = config_csv_ops._import_single_row(
        db,
        row=_row(block_mode="permanent"),
        node_id=config_node.id,
        default_owner_id=admin.id,
        owner_by_username={},
        actor_username="admin",
    )

    assert result["ok"] is False
    assert db.query(VpnConfig).count() == 1
    assert replicated == [config_node.id]


def test_parse_import_csv_rejects_extra_values_with_line_number():
    content = b"client_name,vpn_type\nivan,openvpn,oops\n"

    with pytest.raises(ValueError) as exc_info:
        config_csv_ops.parse_import_csv(content)

    assert "2" in str(exc_info.value)


def test_parse_import_csv_skips_blank_row_with_trailing_commas():
    content = b"client_name,vpn_type\n,,,\nivan,openvpn\n"

    rows = config_csv_ops.parse_import_csv(content)

    assert [row["client_name"] for row in rows] == ["ivan"]


def test_export_csv_lists_only_requested_node(db):
    config_node, active_node = _two_nodes(db)
    admin = _admin(db)
    exported = VpnConfig(node_id=config_node.id, client_name="ivan", vpn_type=VpnType.openvpn, owner_id=admin.id)
    db.add(exported)
    db.add(VpnConfig(node_id=active_node.id, client_name="petr", vpn_type=VpnType.wireguard, owner_id=admin.id))
    db.add(
        OpenVpnAccessPolicy(
            node_id=config_node.id,
            client_name="ivan",
            traffic_limit_bytes=1000,
            traffic_limit_period_days=30,
            is_temp_blocked=True,
            block_days=3,
        )
    )
    db.commit()

    chunks = "".join(config_csv_ops.iter_config_export_csv(db, node_id=config_node.id))
    lines = [line for line in chunks.splitlines() if line]

    assert lines[0].startswith("id,client_name,vpn_type")
    assert len(lines) == 2
    assert lines[1].startswith(f"{exported.id},ivan,openvpn,")
    assert ",1000,30,temp:3," in lines[1]


def test_export_csv_query_count_does_not_grow_with_rows(db):
    config_node, _active_node = _two_nodes(db)
    admin = _admin(db)
    db.commit()
    for idx in range(200):
        db.add(
            VpnConfig(
                node_id=config_node.id,
                client_name=f"client-{idx:03d}",
                vpn_type=VpnType.openvpn if idx % 2 else VpnType.wireguard,
                owner_id=admin.id,
            )
        )
    db.add(
        OpenVpnAccessPolicy(
            node_id=config_node.id,
            client_name="client-001",
            traffic_limit_bytes=1000,
            traffic_limit_period_days=30,
            is_temp_blocked=True,
            block_days=3,
        )
    )
    db.commit()

    statements: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", _capture)
    try:
        chunks = list(config_csv_ops.iter_config_export_csv(db, node_id=config_node.id))
    finally:
        event.remove(engine, "before_cursor_execute", _capture)

    lines = [line for line in "".join(chunks).splitlines() if line]
    assert len(lines) == 201
    assert len(statements) <= 6, statements
    row = next(line for line in lines if line.startswith(("1,client-001", "2,client-001")))
    assert ",1000,30,temp:3," in row


def test_run_import_uses_captured_node_id(db, session_factory, monkeypatch):
    config_node, _ = _two_nodes(db)
    admin = _admin(db)
    seen: dict[str, object] = {}

    def fake_import_row(row_db, **kwargs):
        seen["node_id"] = kwargs["node_id"]
        seen["session"] = row_db
        return {"line": kwargs["row"]["_line"], "client_name": "ivan", "vpn_type": "openvpn", "ok": True}

    def no_active_node(_db):  # noqa: ANN001 - test guard, never called
        raise AssertionError("CSV import must not consult the active node")

    monkeypatch.setattr(config_csv_ops, "SessionLocal", session_factory)
    monkeypatch.setattr(config_csv_ops, "_import_single_row", fake_import_row)
    monkeypatch.setattr(config_csv_ops, "_recreate_ovpn_profiles_after_import", lambda *_a, **_k: [])
    monkeypatch.setattr(
        config_csv_ops,
        "require_ha_primary_for_client_ops",
        lambda _db, node=None: seen.setdefault("checked_node", node),
    )
    monkeypatch.setattr(config_csv_ops, "get_active_node", no_active_node, raising=False)

    result = config_csv_ops.run_config_csv_import(
        rows=[_row()],
        actor_username="admin",
        default_owner_id=admin.id,
        node_id=config_node.id,
    )

    assert seen["node_id"] == config_node.id
    assert seen["checked_node"].id == config_node.id
    summary = json.loads(result["output"])
    assert summary["total"] == 1
    assert len(summary["succeeded"]) == 1
    assert summary["failed"] == []


def test_import_endpoint_captures_active_node_at_request_time(db, monkeypatch):
    config_node, active_node = _two_nodes(db)
    admin = _admin(db)
    captured: dict[str, object] = {}

    app = FastAPI()
    app.include_router(configs_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin

    monkeypatch.setattr(configs_router, "require_ha_primary_for_client_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(configs_router, "should_import_async", lambda _count: True)
    monkeypatch.setattr(
        configs_router,
        "enqueue_config_csv_import",
        lambda **kwargs: captured.update(kwargs) or "task-1",
    )
    monkeypatch.setattr(
        configs_router.background_task_service,
        "get_task",
        lambda _task_id: SimpleNamespace(id="task-1"),
    )
    monkeypatch.setattr(
        configs_router.background_task_service,
        "build_accepted_payload",
        lambda _task, _message: {"task_id": "task-1", "status": "queued"},
    )

    response = TestClient(app).post(
        "/api/configs/import",
        files={"file": ("configs.csv", b"client_name,vpn_type\nivan,openvpn\n", "text/csv")},
    )

    assert response.status_code == 200
    assert captured["node_id"] == active_node.id
    assert captured["node_id"] != config_node.id
