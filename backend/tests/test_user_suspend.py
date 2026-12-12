"""Suspend / resume API + create-while-suspended (Stage 3, Task 4)."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.models import (
    Node,
    NodeStatus,
    NodeSyncGroup,
    OpenVpnAccessPolicy,
    User,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.routers import users as users_router
from app.routers.users import require_admin
from app.services.user_blocks import apply_user_block, lift_user_block, reconcile_user_blocks_for_node


class _FeatureService:
    def is_enabled(self, key: str) -> bool:
        return True


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


@pytest.fixture(autouse=True)
def _patch_services(monkeypatch):
    """user_provisioning enabled; real node adapters hidden behind fakes."""
    monkeypatch.setattr("app.routers.users.get_feature_service", lambda: _FeatureService())
    monkeypatch.setattr(
        "app.services.config_provisioning.get_feature_service", lambda: _FeatureService()
    )

    adapter = MagicMock()
    adapter.read_config_file.return_value = ""
    adapter.read_profile_file.return_value = ""
    adapter.get_profile_files.return_value = []
    adapter.write_config_file.return_value = None
    adapter.ensure_openvpn_ban_check.return_value = None
    adapter.add_openvpn_client.return_value = None
    adapter.delete_openvpn_client.return_value = None
    adapter.awg2_add_client.return_value = None
    adapter.awg2_delete_client.return_value = None
    adapter.add_wireguard_client.return_value = None
    adapter.delete_wireguard_client.return_value = None
    monkeypatch.setattr("app.services.user_blocks.get_adapter_for_node", lambda node: adapter)
    monkeypatch.setattr(
        "app.services.config_provisioning.get_adapter_for_node", lambda node: adapter
    )


@pytest.fixture
def node(db):
    n = Node(
        name="node-1",
        host="127.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        status=NodeStatus.online,
        is_local=True,
        node_metadata="{}",
    )
    db.add(n)
    db.commit()
    db.refresh(n)
    return n


@pytest.fixture
def admin_user(db):
    u = User(
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        theme="dark",
        timezone="",
        last_client_timezone="",
        noc_daily_time="",
        noc_weekly_dow="",
        noc_weekly_time="",
        can_create_configs=True,
        can_manage_configs=True,
        panel_login_enabled=True,
        provision_state="unmanaged",
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


@pytest.fixture
def regular_user(db):
    u = User(
        username="alice",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        theme="dark",
        timezone="",
        last_client_timezone="",
        noc_daily_time="",
        noc_weekly_dow="",
        noc_weekly_time="",
        can_create_configs=True,
        can_manage_configs=False,
        panel_login_enabled=True,
        provision_state="unmanaged",
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


@pytest.fixture
def api(db, admin_user):
    app = FastAPI()
    app.include_router(users_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin_user
    return TestClient(app)


def _make_config(db, node, owner, client_name="cfg-1", vpn_type=VpnType.openvpn):
    c = VpnConfig(
        node_id=node.id,
        client_name=client_name,
        vpn_type=vpn_type,
        owner_id=owner.id,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


def _policy_row(db, node, client_name, vpn_type=VpnType.openvpn):
    return (
        db.query(OpenVpnAccessPolicy)
        .filter_by(node_id=node.id, client_name=client_name)
        .first()
    )


def test_suspend_blocks_all_configs(api, db, node, regular_user):
    _make_config(db, node, regular_user, "cfg-1")
    _make_config(db, node, regular_user, "cfg-2")
    r = api.post(
        f"/api/users/{regular_user.id}/suspend",
        json={"reason": "неоплата", "show_reason": True, "notify_telegram": False},
    )
    assert r.status_code == 200, r.text
    db.refresh(regular_user)
    assert regular_user.suspended_at is not None
    assert regular_user.suspend_reason == "неоплата"
    for config in regular_user.vpn_configs:
        row = _policy_row(db, node, config.client_name)
        assert row.is_permanent_blocked is True
        assert row.block_reason == "user_suspended"


def test_resume_lifts_only_user_suspended(api, db, node, regular_user, admin_user):
    _make_config(db, node, regular_user, "cfg-1")
    regular_user.suspended_at = datetime.now(timezone.utc).replace(tzinfo=None)
    regular_user.traffic_limit_blocked = True
    db.commit()
    apply_user_block(db, regular_user, "user_suspended", actor=admin_user.username)
    r = api.post(f"/api/users/{regular_user.id}/resume", json={})
    assert r.status_code == 200, r.text
    db.refresh(regular_user)
    assert regular_user.suspended_at is None
    row = _policy_row(db, node, "cfg-1")
    assert row.block_reason == "user_traffic_limit"


def test_suspend_notifies_user_with_reason(api, db, regular_user, monkeypatch):
    """Приостановка с notify_telegram пишет абоненту причину и что делать."""
    regular_user.telegram_id = "555"
    db.commit()
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "app.routers.users.send_tg_message",
        lambda token, chat_id, text: sent.append((chat_id, text)),
    )
    monkeypatch.setattr(
        "app.routers.users._get_setting", lambda db, key, default=None: "bot-token"
    )

    r = api.post(
        f"/api/users/{regular_user.id}/suspend",
        json={"reason": "неоплата", "show_reason": True, "notify_telegram": True},
    )

    assert r.status_code == 200, r.text
    assert sent and sent[0][0] == "555"
    assert "Причина: неоплата" in sent[0][1]
    assert "напишите администратору" in sent[0][1]


def test_suspend_hides_reason_when_not_visible(api, db, regular_user, monkeypatch):
    """show_reason=False — причина остаётся внутренней и в Telegram не уходит."""
    regular_user.telegram_id = "556"
    db.commit()
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "app.routers.users.send_tg_message",
        lambda token, chat_id, text: sent.append((chat_id, text)),
    )
    monkeypatch.setattr(
        "app.routers.users._get_setting", lambda db, key, default=None: "bot-token"
    )

    r = api.post(
        f"/api/users/{regular_user.id}/suspend",
        json={"reason": "внутренняя заметка", "show_reason": False, "notify_telegram": True},
    )

    assert r.status_code == 200, r.text
    assert sent
    assert "внутренняя заметка" not in sent[0][1]
    assert "Доступ приостановлен администратором." in sent[0][1]


def test_provision_config_while_suspended_creates_blocked(db, node, regular_user, admin_user):
    regular_user.suspended_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    from app.services.config_provisioning import provision_config

    config, _warning, _ha_task = provision_config(
        db,
        node=node,
        client_name="ivan",
        vpn_type=VpnType.openvpn,
        owner=regular_user,
        actor=admin_user,
        notify=False,
    )
    row = _policy_row(db, node, "ivan")
    assert row.block_reason == "user_suspended"
    assert config.owner_id == regular_user.id


def _set_node_status(db, node, status):
    node.status = status
    db.commit()


def test_suspend_on_offline_node_warns_and_replays_when_node_returns(api, db, node, regular_user):
    _make_config(db, node, regular_user, "cfg-1")
    _set_node_status(db, node, NodeStatus.offline)

    r = api.post(f"/api/users/{regular_user.id}/suspend", json={"notify_telegram": False})

    assert r.status_code == 200, r.text
    assert "недоступных узлах (1)" in r.json()["access_cascade_warning"]
    assert _policy_row(db, node, "cfg-1") is None

    _set_node_status(db, node, NodeStatus.online)
    result = reconcile_user_blocks_for_node(db, node)

    assert result["applied"] == 1 and not result["errors"]
    row = _policy_row(db, node, "cfg-1")
    assert row.is_permanent_blocked is True
    assert row.block_reason == "user_suspended"
    assert reconcile_user_blocks_for_node(db, node) == {"applied": 0, "lifted": 0, "errors": []}


def test_resume_on_offline_node_warns_and_lifts_when_node_returns(api, db, node, regular_user):
    _make_config(db, node, regular_user, "cfg-1")
    api.post(f"/api/users/{regular_user.id}/suspend", json={"notify_telegram": False})
    _set_node_status(db, node, NodeStatus.offline)

    r = api.post(f"/api/users/{regular_user.id}/resume", json={})

    assert r.status_code == 200, r.text
    assert "недоступных узлах (1)" in r.json()["access_cascade_warning"]
    assert _policy_row(db, node, "cfg-1").block_reason == "user_suspended"

    _set_node_status(db, node, NodeStatus.online)
    result = reconcile_user_blocks_for_node(db, node)

    assert result["lifted"] == 1
    row = _policy_row(db, node, "cfg-1")
    assert row.is_permanent_blocked is False
    assert row.block_reason is None


def test_traffic_limit_block_skipped_offline_is_replayed(db, node, regular_user):
    _make_config(db, node, regular_user, "cfg-1")
    _set_node_status(db, node, NodeStatus.offline)
    regular_user.traffic_limit_blocked = True
    db.commit()
    assert apply_user_block(db, regular_user, "user_traffic_limit", actor="t")["skipped_offline"] == 1

    _set_node_status(db, node, NodeStatus.online)
    reconcile_user_blocks_for_node(db, node)

    assert _policy_row(db, node, "cfg-1").block_reason == "user_traffic_limit"


def test_reconcile_ignores_offline_node(db, node, regular_user):
    _make_config(db, node, regular_user, "cfg-1")
    regular_user.suspended_at = datetime.now(timezone.utc).replace(tzinfo=None)
    _set_node_status(db, node, NodeStatus.offline)

    assert reconcile_user_blocks_for_node(db, node) == {"applied": 0, "lifted": 0, "errors": []}
    assert _policy_row(db, node, "cfg-1") is None


def test_user_blocks_never_overwrite_or_lift_manual_permanent_ban(db, node, regular_user):
    _make_config(db, node, regular_user, "cfg-1")
    db.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="cfg-1",
            is_permanent_blocked=True,
            block_reason="manual_permanent",
            updated_by="admin",
        )
    )
    regular_user.suspended_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()

    apply_user_block(db, regular_user, "user_suspended", actor="t")
    reconcile_user_blocks_for_node(db, node)
    lift_user_block(db, regular_user, "user_suspended", actor="t")
    reconcile_user_blocks_for_node(db, node)

    row = _policy_row(db, node, "cfg-1")
    assert row.is_permanent_blocked is True
    assert row.block_reason == "manual_permanent"


def _ha_group(db, primary, *, sync_mode):
    replica = Node(
        name="node-2",
        host="127.0.0.2",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(replica)
    db.commit()
    group = NodeSyncGroup(
        name="ha",
        shared_domain="vpn.example.com",
        primary_node_id=primary.id,
        replica_node_ids=f"[{replica.id}]",
        sync_mode=sync_mode,
    )
    db.add(group)
    db.commit()
    return group


@pytest.fixture
def replicated(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def fake_replicate(db, group, primary_config, op, **kwargs):
        calls.append((op, {"client": primary_config.client_name, **kwargs}))
        return {"success": True}

    monkeypatch.setattr("app.services.node_sync.policy_sync.replicate_policy_op", fake_replicate)
    adapter = MagicMock()
    adapter.read_config_file.return_value = ""
    adapter.ensure_openvpn_ban_check.return_value = None
    monkeypatch.setattr("app.routers.users.get_adapter_for_node", lambda node: adapter)
    return calls


@pytest.mark.parametrize(
    ("body", "expected_op", "expected_extra"),
    [
        ({"op": "block_temp", "days": 3}, "block_temp", {"days": 3}),
        ({"op": "block_perm"}, "block_permanent", {}),
        ({"op": "unblock"}, "unblock", {}),
    ],
)
def test_card_block_is_replicated_in_auto_ha(api, db, node, regular_user, replicated, body, expected_op, expected_extra):
    config = _make_config(db, node, regular_user, "cfg-1")
    _ha_group(db, node, sync_mode="auto")

    r = api.post(f"/api/users/{regular_user.id}/configs/{config.id}/access", json=body)

    assert r.status_code == 200, r.text
    assert replicated == [(expected_op, {"client": "cfg-1", "actor": "admin", **expected_extra})]


def test_card_block_is_not_replicated_in_manual_ha(api, db, node, regular_user, replicated):
    config = _make_config(db, node, regular_user, "cfg-1")
    _ha_group(db, node, sync_mode="manual_full")

    r = api.post(f"/api/users/{regular_user.id}/configs/{config.id}/access", json={"op": "block_perm"})

    assert r.status_code == 200, r.text
    assert replicated == []
