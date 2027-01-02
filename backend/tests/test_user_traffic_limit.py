"""Per-user traffic accounting: the counter on the user row and its enforcement (Stage 3, Task 5).

Also covers the admin traffic-limit API (PATCH /users/{id} + traffic-counter reset) —
Stage 3, Task 11.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database
from app.auth import get_current_user, require_admin
from app.database import Base, get_db
from app.models import (
    Node,
    NodeStatus,
    OpenVpnAccessPolicy,
    User,
    UserReminderLog,
    UserRole,
    UserTrafficSample,
    UserTrafficStatProtocol,
    VpnConfig,
    VpnType,
)
from app.routers import users as users_router
from app.routers.users import require_admin
from app.services import user_traffic_limit
from app.services.feature_toggles import FeatureToggleService
from app.services.traffic.collector import TrafficCollectorService, record_traffic_poll
from app.services.user_traffic_limit import (
    reset_user_traffic_counter,
    reconcile_user_traffic_limits,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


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


def _make_config(db, node, user, client_name, vpn_type=VpnType.openvpn):
    c = VpnConfig(
        node_id=node.id,
        client_name=client_name,
        vpn_type=vpn_type,
        owner_id=user.id,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


class _FeatureService:
    def __init__(self, traffic_sync: bool = True):
        self.traffic_sync = traffic_sync

    def is_enabled(self, key: str) -> bool:
        if key == "traffic_sync":
            return self.traffic_sync
        return True


def _make_policy_row(db, node, client_name, reason=None, permanent=False):
    row = OpenVpnAccessPolicy(
        node_id=node.id,
        client_name=client_name,
        is_temp_blocked=False,
        is_permanent_blocked=permanent,
        block_reason=reason,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_enforce_blocks_when_consumed_ge_limit(db, node, monkeypatch):
    monkeypatch.setattr("app.services.user_traffic_limit.get_feature_service", lambda: _FeatureService(True))
    u = User(
        username="dave",
        password_hash="x",
        role="user",
        is_active=True,
        can_create_configs=True,
        panel_login_enabled=True,
        provision_state="unmanaged",
        traffic_limit_bytes=1000,
        traffic_counter_reset_at=datetime.now(timezone.utc) - timedelta(days=1),
    )
    db.add(u)
    db.commit()
    cfg = _make_config(db, node, u, "dave")
    _make_policy_row(db, node, "dave")
    u.traffic_used_bytes = 1000
    db.commit()

    result = reconcile_user_traffic_limits(db)
    db.refresh(u)
    db.refresh(cfg)
    assert result["blocked"] == 1, result
    assert u.traffic_limit_blocked is True
    row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="dave").one()
    assert row.block_reason == "user_traffic_limit"


def test_enforce_unblocks_only_user_traffic_limit_keeps_manual(db, node, monkeypatch):
    monkeypatch.setattr("app.services.user_traffic_limit.get_feature_service", lambda: _FeatureService(True))
    u = User(
        username="eve",
        password_hash="x",
        role="user",
        is_active=True,
        can_create_configs=True,
        panel_login_enabled=True,
        provision_state="unmanaged",
        traffic_limit_bytes=100,
        traffic_limit_blocked=True,
        traffic_counter_reset_at=datetime.now(timezone.utc) - timedelta(days=1),
    )
    db.add(u)
    db.commit()
    _make_config(db, node, u, "eve-a")
    _make_config(db, node, u, "eve-b")
    _make_policy_row(db, node, "eve-a", reason="user_traffic_limit", permanent=True)
    _make_policy_row(db, node, "eve-b", reason="manual_permanent", permanent=True)
    db.commit()

    u.traffic_limit_bytes = 10**12
    db.commit()
    result = reconcile_user_traffic_limits(db)
    db.refresh(u)
    assert result["unblocked"] == 1, result
    assert u.traffic_limit_blocked is False
    row_a = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="eve-a").one()
    row_b = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="eve-b").one()
    assert row_a.block_reason != "user_traffic_limit"
    assert row_b.block_reason == "manual_permanent" and row_b.is_permanent_blocked


def test_traffic_sync_off_reconcile_lifts_blocks(db, node, monkeypatch):
    monkeypatch.setattr("app.services.user_traffic_limit.get_feature_service", lambda: _FeatureService(False))
    u = User(
        username="gus",
        password_hash="x",
        role="user",
        is_active=True,
        can_create_configs=True,
        panel_login_enabled=True,
        provision_state="unmanaged",
        traffic_limit_bytes=100,
        traffic_limit_blocked=True,
    )
    db.add(u)
    db.commit()
    _make_config(db, node, u, "gus")
    _make_policy_row(db, node, "gus", reason="user_traffic_limit", permanent=True)

    result = reconcile_user_traffic_limits(db)
    db.refresh(u)
    assert result["unblocked"] == 1, result
    assert u.traffic_limit_blocked is False
    row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="gus").one()
    assert row.block_reason != "user_traffic_limit"


def test_reset_user_traffic_counter(db, node, monkeypatch):
    monkeypatch.setattr("app.services.user_traffic_limit.get_feature_service", lambda: _FeatureService(True))
    u = User(
        username="hal",
        password_hash="x",
        role="user",
        is_active=True,
        can_create_configs=True,
        panel_login_enabled=True,
        provision_state="unmanaged",
        traffic_limit_bytes=100,
        traffic_limit_blocked=True,
        traffic_counter_reset_at=datetime.now(timezone.utc) - timedelta(days=10),
    )
    db.add(u)
    db.commit()
    _make_config(db, node, u, "hal")
    _make_policy_row(db, node, "hal", reason="user_traffic_limit", permanent=True)

    before = u.traffic_counter_reset_at
    reset_user_traffic_counter(db, user=u, actor="admin")
    db.refresh(u)
    assert u.traffic_counter_reset_at is not None
    assert u.traffic_counter_reset_at > before
    assert u.traffic_limit_blocked is False
    row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="hal").one()
    assert row.block_reason != "user_traffic_limit"


# ---------------------------------------------------------------------------
# Task 11: админский API лимита трафика (PATCH /users/{id}, сброс счётчика)
# ---------------------------------------------------------------------------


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
        username="ivan",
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
def api(db, admin_user, monkeypatch):
    monkeypatch.setattr("app.routers.users.get_feature_service", lambda: _FeatureService(True))
    adapter = MagicMock()
    adapter.read_config_file.return_value = ""
    adapter.write_config_file.return_value = None
    adapter.get_profile_files.return_value = []
    monkeypatch.setattr("app.services.user_blocks.get_adapter_for_node", lambda node: adapter)
    app = FastAPI()
    app.include_router(users_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin_user
    app.dependency_overrides[get_current_user] = lambda: admin_user
    return TestClient(app)


def test_patch_sets_limit_and_reset_at(api, db, regular_user):
    r = api.patch(
        f"/api/users/{regular_user.id}",
        json={"traffic_limit_bytes": 100_000_000_000},
    )
    assert r.status_code == 200, r.text
    db.refresh(regular_user)
    assert regular_user.traffic_limit_bytes == 100_000_000_000
    assert regular_user.traffic_counter_reset_at is not None


def test_patch_null_clears_limit_and_lifts_block(api, db, node, regular_user):
    _make_config(db, node, regular_user, "ivan")
    _make_policy_row(db, node, "ivan", reason="user_traffic_limit", permanent=True)
    regular_user.traffic_limit_bytes = 1000
    regular_user.traffic_limit_blocked = True
    db.commit()

    r = api.patch(f"/api/users/{regular_user.id}", json={"traffic_limit_bytes": None})
    assert r.status_code == 200, r.text
    db.refresh(regular_user)
    assert regular_user.traffic_limit_bytes is None
    assert regular_user.traffic_limit_blocked is False
    row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="ivan").one()
    assert row.block_reason != "user_traffic_limit"


def test_reminder_is_sent_outside_transaction_and_persisted(db, node, monkeypatch):
    class _Features:
        def is_enabled(self, key):
            return True

    u = User(
        username="carol",
        password_hash="x",
        role="user",
        is_active=True,
        can_create_configs=True,
        panel_login_enabled=True,
        provision_state="unmanaged",
        traffic_limit_bytes=100,
        traffic_counter_reset_at=datetime.now(timezone.utc).replace(tzinfo=None),
        telegram_id="777",
    )
    db.add(u)
    db.commit()
    monkeypatch.setattr("app.services.user_traffic_limit.get_feature_service", lambda: _Features())
    consumed = {"value": 90}
    monkeypatch.setattr("app.services.user_traffic_limit.user_consumed_bytes", lambda user: consumed["value"])
    in_transaction: list[bool] = []
    monkeypatch.setattr(
        "app.services.user_traffic_limit._notify_owner",
        lambda db, user, text: in_transaction.append(db.in_transaction()),
    )

    reconcile_user_traffic_limits(db)
    db.rollback()

    assert in_transaction == [False]

    # Через двое суток тот же порог не повторяется, 95% приходит один раз и без 80% следом.
    db.query(UserReminderLog).update({UserReminderLog.sent_at: datetime.utcnow() - timedelta(days=2)})
    db.commit()
    assert reconcile_user_traffic_limits(db)["reminded"] == 0
    consumed["value"] = 96
    assert reconcile_user_traffic_limits(db)["reminded"] == 1
    consumed["value"] = 85
    assert reconcile_user_traffic_limits(db)["reminded"] == 0


def test_patch_zero_clears_limit_instead_of_storing_zero(api, db, regular_user):
    regular_user.traffic_limit_bytes = 1000
    db.commit()

    r = api.patch(f"/api/users/{regular_user.id}", json={"traffic_limit_bytes": 0})

    assert r.status_code == 200, r.text
    db.refresh(regular_user)
    assert regular_user.traffic_limit_bytes is None


def test_reconcile_treats_legacy_zero_limit_as_no_limit(db, node, monkeypatch):
    monkeypatch.setattr(
        "app.services.user_traffic_limit.get_feature_service", lambda: _FeatureService(True)
    )
    user = User(
        username="zero-limit",
        password_hash="x",
        role="user",
        is_active=True,
        can_create_configs=True,
        panel_login_enabled=True,
        provision_state="unmanaged",
        traffic_limit_bytes=0,
        traffic_limit_blocked=True,
        traffic_counter_reset_at=datetime.now(timezone.utc) - timedelta(days=1),
    )
    db.add(user)
    db.commit()
    cfg = _make_config(db, node, user, "zero-limit")
    _make_policy_row(db, node, "zero-limit", reason="user_traffic_limit", permanent=True)

    result = reconcile_user_traffic_limits(db)
    db.refresh(user)
    db.refresh(cfg)

    assert result["blocked"] == 0, result
    assert result["unblocked"] == 1, result
    assert user.traffic_limit_bytes is None
    assert user.traffic_limit_blocked is False
    row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="zero-limit").one()
    assert row.block_reason != "user_traffic_limit"


def _user_with_limit(db, name: str) -> User:
    user = User(
        username=name,
        password_hash="x",
        role="user",
        traffic_limit_bytes=10_000,
        traffic_counter_reset_at=datetime(2026, 1, 10),
    )
    db.add(user)
    db.commit()
    return user


def _collect(db, node: Node, received: int) -> None:
    client = {"common_name": "Ivan", "bytes_received": received, "bytes_sent": 0, "connected_since_ts": 1}
    TrafficCollectorService(db, node.id).persist_snapshot([{"profile": "vpn-udp", "traffic_clients": [client]}])


def test_collector_counts_traffic_to_the_owner_on_that_node_and_keeps_it(db, node):
    other_node = Node(name="node-2", host="127.0.0.2", port=9100, api_key_hash="", api_key_encrypted="")
    db.add(other_node)
    db.commit()
    alice, bob = _user_with_limit(db, "alice"), _user_with_limit(db, "bob")
    config = _make_config(db, node, alice, "ivan")
    _make_config(db, node, bob, "ivan", vpn_type=VpnType.wireguard)
    _make_config(db, other_node, bob, "ivan")

    _collect(db, node, 300)
    _collect(db, node, 500)
    db.delete(config)
    db.query(UserTrafficSample).delete()
    db.commit()

    assert (alice.traffic_used_bytes, bob.traffic_used_bytes) == (500, 0)
    alice.traffic_counter_reset_at = datetime(2026, 1, 20)
    db.commit()
    assert alice.traffic_used_bytes == 0


def test_migration_fills_the_counter_from_statistics_once(db, node, monkeypatch):
    user = _user_with_limit(db, "alice")
    for vpn_type in (VpnType.openvpn, VpnType.wireguard):
        _make_config(db, node, user, "ivan", vpn_type=vpn_type)
    for protocol in ("openvpn-udp", "wireguard"):
        db.add(UserTrafficStatProtocol(node_id=node.id, common_name="Ivan", protocol_type=protocol))
    for day, name in ((11, "Ivan"), (9, "Ivan"), (11, "petr")):
        db.add(
            UserTrafficSample(
                node_id=node.id, common_name=name, delta_received=300, delta_sent=40, created_at=datetime(2026, 1, day)
            )
        )
    db.commit()
    db.execute(text("ALTER TABLE users DROP COLUMN traffic_used_bytes"))
    db.commit()
    monkeypatch.setattr(database, "engine", db.get_bind())

    database._migrate_users_traffic_used_bytes()
    database._migrate_users_traffic_used_bytes()

    db.expire_all()
    assert user.traffic_used_bytes == 340


def _snapshot(db, node, profile, rx, *, connected_since_ts=0, name="alice"):
    client = {
        "common_name": name,
        "real_address": "203.0.113.7:1194",
        "bytes_received": rx,
        "bytes_sent": 0,
        "connected_since_ts": connected_since_ts,
    }
    TrafficCollectorService(db, node.id).persist_snapshot([{"profile": profile, "traffic_clients": [client]}])


def test_late_openvpn_snapshot_does_not_count_the_session_again(db, node):
    for received in (10_000, 9_900, 10_100):
        _snapshot(db, node, "vpn-udp", received, connected_since_ts=1_700_000_000)

    assert db.query(UserTrafficStatProtocol).one().total_received == 10_100


def test_first_poll_counts_a_wireguard_client_created_after_the_previous_one(db, node):
    record_traffic_poll(db, [node.id])
    owner = _user_with_limit(db, "owner")
    for name, created_ago in (("old", timedelta(days=1)), ("new", timedelta(seconds=-5))):
        config = _make_config(db, node, owner, name, vpn_type=VpnType.wireguard)
        config.created_at = datetime.utcnow() - created_ago
        db.commit()
        _snapshot(db, node, "vpn-wg", 500, name=name)

    totals = {row.common_name: row.total_received for row in db.query(UserTrafficStatProtocol)}
    assert totals == {"old": 0, "new": 500}


def test_turning_off_traffic_sync_lifts_only_traffic_blocks(db, node, regular_user, tmp_path, monkeypatch):
    adapter = MagicMock()
    adapter.read_config_file.return_value = ""
    monkeypatch.setattr("app.services.user_blocks.get_adapter_for_node", lambda node: adapter)
    env = tmp_path / ".env"
    env.write_text("TRAFFIC_SYNC_ENABLED=true\n", encoding="utf-8")
    service = FeatureToggleService(env)
    regular_user.traffic_limit_bytes = 100
    regular_user.traffic_limit_blocked = True
    _make_config(db, node, regular_user, "limited")
    _make_config(db, node, regular_user, "manual")
    limited = _make_policy_row(db, node, "limited", reason="user_traffic_limit", permanent=True)
    manual = _make_policy_row(db, node, "manual", reason="manual_permanent", permanent=True)

    service.update_toggles({"traffic_sync": False}, db=db)

    db.expire_all()
    assert not service.is_enabled("traffic_sync")
    assert not regular_user.traffic_limit_blocked
    assert regular_user.traffic_limit_bytes == 100
    assert not limited.is_permanent_blocked
    assert manual.is_permanent_blocked and manual.block_reason == "manual_permanent"


def test_admin_switch_mutes_traffic_messages_of_the_subscriber(api, db, regular_user, monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(user_traffic_limit, "_get_setting", lambda *_a, **_k: "token")
    monkeypatch.setattr(user_traffic_limit, "send_tg_message", lambda _token, _chat, text: sent.append(text))
    regular_user.telegram_id = "777"
    db.commit()

    for enabled in (False, True):
        r = api.patch(f"/api/users/{regular_user.id}", json={"tg_reminders_enabled": enabled})
        assert r.status_code == 200, r.text
        db.refresh(regular_user)
        assert regular_user.has_tg_notify_event("access_expiry_reminder") is enabled
        user_traffic_limit._notify_owner(db, regular_user, f"enabled={enabled}")

    assert sent == ["enabled=True"]
