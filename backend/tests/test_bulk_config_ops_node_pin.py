"""Bulk config operations run on the node that owns each config, not on the node active during the task.

services-03-F1: ``run_bulk_config_op`` remembered the active node at start but ``_run_single_op``
took the adapter, the AntiZapret path and the delete/notify node from the *current* active node —
switching the active node mid-task deleted and blocked clients on a foreign node.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import ConfigTag, Node, NodeStatus, User, UserRole, VpnConfig, VpnConfigTagLink, VpnType
from app.schemas import BulkConfigSelection, BulkConfigTarget
from app.services import bulk_config_ops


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


@pytest.fixture()
def nodes(db) -> tuple[Node, Node]:
    config_node = Node(
        name="Конфиги",
        host="127.0.0.2",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    active_node = Node(
        name="Активный",
        host="127.0.0.3",
        port=9100,
        api_key_hash="h2",
        api_key_encrypted="e2",
        status=NodeStatus.online,
        is_local=False,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add_all([config_node, active_node])
    db.commit()
    db.refresh(config_node)
    db.refresh(active_node)
    return config_node, active_node


def _config(db, node: Node, name: str, vpn_type: VpnType) -> VpnConfig:
    owner = User(username=f"owner-{name}", password_hash="x", role=UserRole.admin)
    db.add(owner)
    db.commit()
    config = VpnConfig(node_id=node.id, client_name=name, vpn_type=vpn_type, owner_id=owner.id)
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


def _fake_adapter(label: str) -> MagicMock:
    adapter = MagicMock(name=label)
    adapter.read_config_file.return_value = ""
    adapter.get_profile_files.return_value = []
    return adapter


@pytest.mark.parametrize("change", ["node", "protocol", "after_queue", "partial_owner", "complete_owner", "timeout"])
def test_confirmed_selection_is_checked_before_queue_and_at_dispatch(db, session_factory, nodes, monkeypatch, change):
    node, other = nodes
    config = _config(db, node, "ivan", VpnType.openvpn)
    owner = db.get(User, config.owner_id)
    targets = [BulkConfigTarget.model_validate(config)]
    if change.endswith("owner"):
        sibling = VpnConfig(node_id=node.id, client_name="ivan", vpn_type=VpnType.wireguard, owner_id=owner.id)
        db.add(sibling)
        db.commit()
        if change == "complete_owner":
            targets.append(BulkConfigTarget.model_validate(sibling))
    expected = BulkConfigSelection(node_id=node.id, targets=targets)
    if change == "protocol":
        config.vpn_type = VpnType.wireguard
        db.commit()
    queued = []
    adapter = _fake_adapter("node")
    adapter.add_openvpn_client.side_effect = TimeoutError("unknown outcome")
    transfer = MagicMock()
    monkeypatch.setattr(bulk_config_ops, "SessionLocal", session_factory)
    monkeypatch.setattr(bulk_config_ops, "get_active_node", lambda _: other if change == "node" else node)
    monkeypatch.setattr(bulk_config_ops, "get_adapter_for_node", lambda _: adapter)
    monkeypatch.setattr(bulk_config_ops, "hand_over_client", transfer)
    monkeypatch.setattr(
        bulk_config_ops.background_task_service, "enqueue_background_task",
        lambda _, task, **kw: queued.append(task) or SimpleNamespace(id="t"),
    )

    def enqueue():
        return bulk_config_ops.enqueue_bulk_config_op(
            db, operation="change_owner" if change.endswith("owner") else "renew_cert",
            config_ids=[t.id for t in targets], tag_ids=[], block_days=1, renew_cert_days=30,
            owner_id=owner.id, actor=owner, expected=expected,
        )

    if change in {"node", "protocol", "partial_owner"}:
        with pytest.raises(HTTPException) as exc:
            enqueue()
        assert exc.value.status_code == 409
        assert not queued
        return
    assert enqueue() == "t"
    if change == "after_queue":
        config.client_name = "replacement"
        db.commit()
    result = json.loads(queued[0]()["output"])
    assert result["node_id"] == node.id
    if change == "complete_owner":
        transfer.assert_called_once()
        assert {row["config_id"] for row in result["succeeded"]} == {t.id for t in targets}
    else:
        assert result["failed"][0]["retryable"] is False
        assert adapter.add_openvpn_client.call_count == int(change == "timeout")


def _patch_node_seams(monkeypatch, session_factory, *, adapter_for, active_adapter, active_node, tmp_path: Path):
    monkeypatch.setattr(bulk_config_ops, "SessionLocal", session_factory)
    monkeypatch.setattr(bulk_config_ops, "get_adapter_for_node", adapter_for, raising=False)
    monkeypatch.setattr(bulk_config_ops, "get_active_adapter", lambda _db: active_adapter, raising=False)
    monkeypatch.setattr(bulk_config_ops, "get_node_antizapret_path", lambda _db: tmp_path, raising=False)
    monkeypatch.setattr(
        bulk_config_ops,
        "get_active_node",
        lambda _db: SimpleNamespace(id=active_node.id, name=active_node.name),
        raising=False,
    )
    monkeypatch.setattr("app.services.config_provisioning.get_adapter_for_node", adapter_for)
    monkeypatch.setattr("app.services.config_provisioning.find_sync_group_for_primary", lambda *_a, **_k: None)


def test_bulk_delete_uses_config_node_adapter(db, session_factory, monkeypatch, nodes, tmp_path):
    config_node, active_node = nodes
    config = _config(db, config_node, "ivan", VpnType.openvpn)
    config_adapter, active_adapter = _fake_adapter("config-node"), _fake_adapter("active-node")
    _patch_node_seams(
        monkeypatch,
        session_factory,
        adapter_for=lambda node: config_adapter if node.id == config_node.id else active_adapter,
        active_adapter=active_adapter,
        active_node=active_node,
        tmp_path=tmp_path,
    )

    result = bulk_config_ops._run_single_op(
        operation="delete",
        config_id=config.id,
        node_id=config_node.id,
        block_days=3,
        renew_cert_days=3650,
        owner_id=None,
        actor_username="admin",
    )

    assert result["ok"] is True
    config_adapter.delete_openvpn_client.assert_called_once_with("ivan")
    assert active_adapter.mock_calls == []


def test_bulk_delete_sends_one_notice_and_drops_clients_missing_on_the_node(
    db, session_factory, monkeypatch, nodes, tmp_path
):
    config_node, active_node = nodes
    ids = [_config(db, config_node, name, VpnType.openvpn).id for name in ("anna", "ivan")]
    adapter = _fake_adapter("config-node")
    adapter.delete_openvpn_client.side_effect = lambda name: (
        (_ for _ in ()).throw(HTTPException(status_code=404, detail="нет клиента")) if name == "ivan" else None
    )
    _patch_node_seams(
        monkeypatch,
        session_factory,
        adapter_for=lambda _node: adapter,
        active_adapter=_fake_adapter("active-node"),
        active_node=active_node,
        tmp_path=tmp_path,
    )
    notify = MagicMock()
    monkeypatch.setattr(bulk_config_ops.admin_notify_service, "send_config_delete", notify)
    # The in-memory test database is one shared connection, unsafe for parallel workers.
    monkeypatch.setattr(bulk_config_ops, "get_settings", lambda: SimpleNamespace(bulk_config_op_max_workers=1))

    result = bulk_config_ops.run_bulk_config_op(
        operation="delete",
        config_ids=ids,
        tag_ids=[],
        node_id=config_node.id,
        block_days=3,
        renew_cert_days=3650,
        owner_id=None,
        actor_username="admin",
    )

    assert json.loads(result["output"])["failed"] == []
    db.expire_all()
    assert db.query(VpnConfig).count() == 0
    notify.assert_called_once()
    target = notify.call_args.kwargs["target_name"]
    assert "anna" in target and "ivan" in target
    assert notify.call_args.kwargs["node_id"] == config_node.id


def test_bulk_policy_op_builds_policy_service_for_config_node(db, session_factory, monkeypatch, nodes, tmp_path):
    config_node, active_node = nodes
    config = _config(db, config_node, "ivan", VpnType.wireguard)
    config_adapter, active_adapter = _fake_adapter("config-node"), _fake_adapter("active-node")
    _patch_node_seams(
        monkeypatch,
        session_factory,
        adapter_for=lambda node: config_adapter,
        active_adapter=active_adapter,
        active_node=active_node,
        tmp_path=tmp_path,
    )
    policy_service = MagicMock()
    policy_factory = MagicMock(return_value=policy_service)
    monkeypatch.setattr(bulk_config_ops, "policy_service_for_node", policy_factory, raising=False)
    replicate_policy = MagicMock()
    monkeypatch.setattr(bulk_config_ops, "maybe_replicate_policy_op", replicate_policy)

    result = bulk_config_ops._run_single_op(
        operation="block_temp",
        config_id=config.id,
        node_id=config_node.id,
        block_days=3,
        renew_cert_days=3650,
        owner_id=None,
        actor_username="admin",
    )

    assert result["ok"] is True
    policy_service.wg_temp_block.assert_called_once_with("ivan", 3, actor="admin")
    assert policy_factory.call_args.args[1].id == config_node.id
    assert policy_factory.call_args.kwargs["adapter"] is config_adapter
    assert active_adapter.mock_calls == []
    assert replicate_policy.call_args.kwargs["node_id"] == config_node.id


def test_bulk_task_uses_node_captured_at_request(db, session_factory, monkeypatch, nodes):
    config_node, active_node = nodes
    config = _config(db, config_node, "ivan", VpnType.openvpn)
    seen: list[int] = []

    def fake_single_op(**kwargs):
        seen.append(kwargs["node_id"])
        return {"config_id": kwargs["config_id"], "client_name": "ivan", "ok": True}

    monkeypatch.setattr(bulk_config_ops, "SessionLocal", session_factory)
    monkeypatch.setattr(bulk_config_ops, "_run_single_op", fake_single_op)
    monkeypatch.setattr(bulk_config_ops, "get_active_node", lambda _db: active_node)

    result = bulk_config_ops.run_bulk_config_op(
        operation="block_temp",
        config_ids=[config.id],
        tag_ids=[],
        node_id=config_node.id,
        block_days=3,
        renew_cert_days=3650,
        owner_id=None,
        actor_username="admin",
    )

    assert seen == [config_node.id]
    assert json.loads(result["output"])["total"] == 1


def test_bulk_task_resolves_tags_on_captured_node(db, session_factory, monkeypatch, nodes):
    config_node, active_node = nodes
    config = _config(db, config_node, "ivan", VpnType.wireguard)
    tag = ConfigTag(node_id=config_node.id, name="VIP", color="#fff")
    db.add(tag)
    db.commit()
    db.refresh(tag)
    db.add(VpnConfigTagLink(vpn_config_id=config.id, tag_id=tag.id))
    db.commit()
    seen: list[tuple[int, int]] = []

    def fake_single_op(**kwargs):
        seen.append((kwargs["config_id"], kwargs["node_id"]))
        return {"config_id": kwargs["config_id"], "ok": True}

    monkeypatch.setattr(bulk_config_ops, "SessionLocal", session_factory)
    monkeypatch.setattr(bulk_config_ops, "_run_single_op", fake_single_op)
    monkeypatch.setattr(bulk_config_ops, "get_active_node", lambda _db: active_node)

    result = bulk_config_ops.run_bulk_config_op(
        operation="unblock",
        config_ids=[],
        tag_ids=[tag.id],
        node_id=config_node.id,
        block_days=3,
        renew_cert_days=3650,
        owner_id=None,
        actor_username="admin",
    )

    assert seen == [(config.id, config_node.id)]
    assert json.loads(result["output"])["total"] == 1


def test_bulk_op_reports_missing_node_as_failed_row(db, session_factory, monkeypatch, nodes, tmp_path):
    config_node, active_node = nodes
    config = _config(db, config_node, "ivan", VpnType.openvpn)
    node_id = config_node.id
    db.query(Node).filter(Node.id == node_id).delete()
    db.commit()
    active_adapter = _fake_adapter("active-node")
    _patch_node_seams(
        monkeypatch,
        session_factory,
        adapter_for=lambda node: _fake_adapter("config-node"),
        active_adapter=active_adapter,
        active_node=active_node,
        tmp_path=tmp_path,
    )

    result = bulk_config_ops._run_single_op(
        operation="block_perm",
        config_id=config.id,
        node_id=node_id,
        block_days=3,
        renew_cert_days=3650,
        owner_id=None,
        actor_username="admin",
    )

    assert result["ok"] is False
    assert result["error"]
    assert active_adapter.mock_calls == []


@pytest.mark.parametrize("revoked, expect_warning", [(1, False), (None, True)])
def test_bulk_renew_revokes_superseded_certs(
    db, session_factory, monkeypatch, nodes, tmp_path, revoked, expect_warning
):
    """Fider #31: a bulk renewal must retire the old certificate like the single renewal does."""
    config_node, active_node = nodes
    config = _config(db, config_node, "ivan", VpnType.openvpn)
    config_adapter = _fake_adapter("config-node")
    config_adapter.revoke_superseded_openvpn_certs.return_value = revoked
    _patch_node_seams(
        monkeypatch,
        session_factory,
        adapter_for=lambda node: config_adapter,
        active_adapter=_fake_adapter("active-node"),
        active_node=active_node,
        tmp_path=tmp_path,
    )
    monkeypatch.setattr(bulk_config_ops, "finalize_openvpn_profiles_after_add", MagicMock())
    monkeypatch.setattr(bulk_config_ops, "load_node_remote_hosts", lambda *_a, **_k: [])
    monkeypatch.setattr(bulk_config_ops, "refresh_config_cert_expiry", MagicMock())
    monkeypatch.setattr(bulk_config_ops, "enqueue_maybe_replicate_cert_renew", MagicMock())

    result = bulk_config_ops._run_single_op(
        operation="renew_cert",
        config_id=config.id,
        node_id=config_node.id,
        block_days=3,
        renew_cert_days=30,
        owner_id=None,
        actor_username="admin",
    )

    assert result["ok"] is True
    config_adapter.add_openvpn_client.assert_called_once_with("ivan", 30)
    config_adapter.revoke_superseded_openvpn_certs.assert_called_once_with("ivan")
    assert bool(result.get("warning")) is expect_warning


@pytest.mark.parametrize("operation", ["bulk", "csv"])
def test_queued_task_works_after_the_request_session_is_closed(session_factory, monkeypatch, nodes, operation):
    """The worker thread may start after the request committed (expiring its objects) and closed the session."""
    from app.services import config_csv_ops

    session = session_factory()
    actor = User(username="boss", password_hash="x", role=UserRole.admin)
    session.add(actor)
    session.commit()
    actor_id = actor.id
    node = session.get(Node, nodes[0].id)
    node_id = node.id
    config = _config(session, node, "ivan", VpnType.wireguard)
    module = bulk_config_ops if operation == "bulk" else config_csv_ops
    queued: list = []
    ran: list[dict] = []
    monkeypatch.setattr(
        module.background_task_service,
        "enqueue_background_task",
        lambda _type, task, **_kw: queued.append(task) or SimpleNamespace(id="t1"),
    )
    if operation == "bulk":
        monkeypatch.setattr(module, "get_active_node", lambda _db: node)
        monkeypatch.setattr(module, "run_bulk_config_op", lambda **kw: ran.append(kw))
        module.enqueue_bulk_config_op(
            session, operation="block_perm", config_ids=[config.id], tag_ids=[], block_days=1,
            renew_cert_days=1, owner_id=None, actor=actor,
        )
    else:
        monkeypatch.setattr(module, "run_config_csv_import", lambda **kw: ran.append(kw))
        module.enqueue_config_csv_import(rows=[{}], node_id=node_id, actor=actor)
    session.commit()
    session.close()

    queued[0]()

    assert ran[0]["node_id"] == node_id
    assert ran[0]["actor_username"] == "boss"
    if operation == "csv":
        assert ran[0]["default_owner_id"] == actor_id
