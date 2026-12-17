from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app import database
from app.database import Base, get_db, run_db_migrations
from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    NodeStatus,
    OpenVpnAccessPolicy,
    UnlockCode,
    UnlockCodeRedemption,
    User,
    UserActionLog,
    UserRole,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.routers import unlock_codes as unlock_codes_router
from app.services.feature_guards import check_path_access, module_disabled_message
from app.services.feature_toggles import FeatureToggleService
from app.services.unlock_codes import (
    create_unlock_code,
    list_unlock_codes,
    redeem_unlock_code,
    redeem_unlock_code_for_user,
    revoke_user_bound_unlock_codes,
)



def _create_legacy_schema(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE users (
                    id INTEGER NOT NULL PRIMARY KEY,
                    username VARCHAR(64),
                    role VARCHAR(16) NOT NULL,
                    telegram_id VARCHAR(32),
                    can_create_configs INTEGER
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE openvpn_access_policy (
                    id INTEGER NOT NULL PRIMARY KEY,
                    node_id INTEGER NOT NULL,
                    client_name VARCHAR(64) NOT NULL,
                    is_temp_blocked BOOLEAN,
                    is_permanent_blocked BOOLEAN,
                    block_reason VARCHAR(32),
                    block_started_at DATETIME,
                    block_days INTEGER,
                    block_until DATETIME,
                    traffic_limit_bytes BIGINT,
                    traffic_limit_period_days INTEGER,
                    updated_by VARCHAR(64),
                    updated_at DATETIME,
                    UNIQUE (node_id, client_name),
                    FOREIGN KEY(node_id) REFERENCES nodes (id)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE amneziawg2_access_policies (
                    id INTEGER NOT NULL PRIMARY KEY,
                    node_id INTEGER NOT NULL,
                    client_name VARCHAR(64) NOT NULL,
                    is_temp_blocked BOOLEAN,
                    is_permanent_blocked BOOLEAN,
                    block_reason VARCHAR(32),
                    block_started_at DATETIME,
                    block_days INTEGER,
                    block_until DATETIME,
                    traffic_limit_bytes BIGINT,
                    traffic_limit_period_days INTEGER,
                    updated_by VARCHAR(64),
                    updated_at DATETIME,
                    UNIQUE (node_id, client_name),
                    FOREIGN KEY(node_id) REFERENCES nodes (id)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE wg_access_policy (
                    id INTEGER NOT NULL PRIMARY KEY,
                    node_id INTEGER NOT NULL,
                    client_name VARCHAR(64) NOT NULL,
                    expires_at DATETIME,
                    is_temp_blocked BOOLEAN,
                    is_permanent_blocked BOOLEAN,
                    block_reason VARCHAR(32),
                    block_started_at DATETIME,
                    block_days INTEGER,
                    block_until DATETIME,
                    traffic_limit_bytes BIGINT,
                    traffic_limit_period_days INTEGER,
                    updated_by VARCHAR(64),
                    updated_at DATETIME,
                    UNIQUE (node_id, client_name),
                    FOREIGN KEY(node_id) REFERENCES nodes (id)
                )
                """
            )
        )



def _make_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    return engine, Session



def _make_node(db, *, name: str = "node-1", is_local: bool = True) -> Node:
    node = Node(
        name=name,
        host="127.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        status=NodeStatus.online,
        is_local=is_local,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node



def _make_user(db, *, username: str = "admin", role: UserRole = UserRole.admin) -> User:
    user = User(username=username, password_hash="hash", role=role, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _adapter():
    adapter = MagicMock()
    adapter.read_config_file.return_value = ""
    adapter.write_config_file.return_value = None
    adapter.ensure_openvpn_ban_check.return_value = None
    adapter.block_wireguard_client_runtime.return_value = {"success": True}
    adapter.unblock_wireguard_client_runtime.return_value = {"success": True}
    adapter.block_awg2_client_runtime.return_value = {"success": True}
    adapter.unblock_awg2_client_runtime.return_value = {"success": True}
    return adapter



def _make_configs(db, node_id: int, user_id: int, client_name: str, protocols: list[VpnType]) -> None:
    for vpn_type in protocols:
        db.add(
            VpnConfig(
                node_id=node_id,
                client_name=client_name,
                vpn_type=vpn_type,
                owner_id=user_id,
            )
        )
    db.commit()



def _make_policy_rows(db, node_id: int, client_name: str, *, blocked: bool = True) -> None:
    db.add(
        OpenVpnAccessPolicy(
            node_id=node_id,
            client_name=client_name,
            is_temp_blocked=blocked,
            is_permanent_blocked=False,
            block_reason="manual_temp" if blocked else None,
        )
    )
    db.add(
        WgAccessPolicy(
            node_id=node_id,
            client_name=client_name,
            expires_at=None,
            is_temp_blocked=blocked,
            is_permanent_blocked=False,
            block_reason="manual_temp" if blocked else None,
        )
    )
    db.add(
        AmneziaWg2AccessPolicy(
            node_id=node_id,
            client_name=client_name,
            is_temp_blocked=blocked,
            is_permanent_blocked=False,
            block_reason="manual_temp" if blocked else None,
        )
    )
    db.commit()


def _make_orphan_client_policies(
    db,
    node_id: int,
    client_name: str,
    protocols: list[VpnType],
    *,
    blocked: bool = False,
) -> None:
    if VpnType.openvpn in protocols:
        db.add(
            OpenVpnAccessPolicy(
                node_id=node_id,
                client_name=client_name,
                is_temp_blocked=blocked,
                is_permanent_blocked=False,
                block_reason="manual_temp" if blocked else None,
            )
        )
    if VpnType.wireguard in protocols:
        db.add(
            WgAccessPolicy(
                node_id=node_id,
                client_name=client_name.lower(),
                expires_at=None,
                is_temp_blocked=blocked,
                is_permanent_blocked=False,
                block_reason="manual_temp" if blocked else None,
            )
        )
    if VpnType.amneziawg2 in protocols:
        db.add(
            AmneziaWg2AccessPolicy(
                node_id=node_id,
                client_name=client_name.lower(),
                is_temp_blocked=blocked,
                is_permanent_blocked=False,
                block_reason="manual_temp" if blocked else None,
            )
        )
    db.commit()


@pytest.fixture()
def db():
    engine, Session = _make_db()
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()



def test_unlock_code_models_and_migrations_smoke(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    _create_legacy_schema(engine)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))

    run_db_migrations()

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert UnlockCode.__tablename__ == "unlock_codes"
    assert UnlockCodeRedemption.__tablename__ == "unlock_code_redemptions"
    assert {"unlock_codes", "unlock_code_redemptions"}.issubset(tables)
    assert "access_until" in {col["name"] for col in inspector.get_columns("openvpn_access_policy")}
    assert "access_until" in {col["name"] for col in inspector.get_columns("amneziawg2_access_policies")}
    assert "access_until" not in {col["name"] for col in inspector.get_columns("wg_access_policy")}
    assert "redemption_count" in {col["name"] for col in inspector.get_columns("unlock_codes")}
    assert "allowed_client_names" in {col["name"] for col in inspector.get_columns("unlock_codes")}
    redemption_cols = {col["name"] for col in inspector.get_columns("unlock_code_redemptions")}
    assert "user_id" in redemption_cols
    redemption_indexes = {index.get("name") for index in inspector.get_indexes("unlock_code_redemptions")}
    assert {
        "uq_unlock_code_redemptions_code_user",
        "uq_unlock_code_redemptions_code_client_node_orphan",
    }.issubset(redemption_indexes)

    engine.dispose()



def test_redeem_unlock_code_rejects_feature_off(db):
    node = _make_node(db)
    admin = _make_user(db)
    _make_configs(db, node.id, admin.id, "alice", [VpnType.openvpn])
    create_unlock_code(
        db,
        grant_days=3,
        protocols=["openvpn"],
        mode="single",
        max_redemptions=1,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="FEATURE-OFF-1",
    )

    with patch(
        "app.services.unlock_codes.get_feature_service",
        return_value=SimpleNamespace(is_enabled=lambda key: False),
    ):
        with pytest.raises(ValueError, match="отключён"):
            redeem_unlock_code(db, code="feature-off-1", client_name="Alice", node_id=node.id)



def test_redeem_unlock_code_applies_protocols_and_extends_from_current(db):
    node = _make_node(db)
    admin = _make_user(db)
    _make_orphan_client_policies(db, node.id, "alice", [VpnType.openvpn, VpnType.wireguard], blocked=False)
    create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn", "wireguard"],
        mode="multi",
        max_redemptions=3,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="ABCD-EFGH-IJKL",
    )

    fixed_now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    current_values = {
        "openvpn": fixed_now + timedelta(days=2),
        "wireguard": None,
    }
    calls: list[tuple[str, int, str, datetime]] = []

    def _fake_get_access_until(_db, protocol, _node_id, _client_name):
        return current_values[protocol]

    def _fake_set_access_until(_db, protocol, node_id, client_name, access_until, *, actor, commit):
        calls.append((protocol, node_id, client_name, access_until))
        current_values[protocol] = access_until
        return {"access_until": access_until.isoformat()}

    with (
        patch("app.services.unlock_codes._now", return_value=fixed_now),
        patch("app.services.unlock_codes.get_access_until", side_effect=_fake_get_access_until),
        patch("app.services.unlock_codes.set_access_until", side_effect=_fake_set_access_until),
        patch("app.services.unlock_codes._reconcile_access_until", return_value=None),
        patch.object(db, "commit", wraps=db.commit) as commit_spy,
    ):
        result = redeem_unlock_code(db, code="abcd-efgh-ijkl", client_name="Alice", node_id=node.id)

    assert result["grant_days"] == 7
    assert result["protocols_applied"] == ["openvpn", "wireguard"]
    assert result["access_until_by_protocol"]["openvpn"] == (fixed_now + timedelta(days=9)).isoformat()
    assert result["access_until_by_protocol"]["wireguard"] == (fixed_now + timedelta(days=7)).isoformat()
    assert calls == [
        ("openvpn", node.id, "alice", fixed_now + timedelta(days=9)),
        ("wireguard", node.id, "alice", fixed_now + timedelta(days=7)),
    ]
    assert commit_spy.call_count == 1

    openvpn_row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="alice").first()
    wg_row = db.query(WgAccessPolicy).filter_by(node_id=node.id, client_name="alice").first()
    redemption = db.query(UnlockCodeRedemption).filter_by(client_name="alice", node_id=node.id).first()
    assert openvpn_row is not None and openvpn_row.is_temp_blocked is False and openvpn_row.block_reason is None
    assert wg_row is not None and wg_row.is_temp_blocked is False and wg_row.block_reason is None
    assert redemption is not None and redemption.code_id == 1


def test_redeem_unlock_code_replicates_access_until_to_ha(db):
    node = _make_node(db)
    owner = _make_user(db, username="owner-ha", role=UserRole.user)
    _make_configs(db, node.id, owner.id, "alice", [VpnType.openvpn, VpnType.wireguard])
    create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn", "wireguard"],
        mode="single",
        max_redemptions=1,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=owner,
        code="HA-REDEEM-01",
    )

    fixed_now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    replicate_calls: list[dict] = []

    def _fake_replicate(_db, *, node_id, client_name, vpn_type, op, **kwargs):
        replicate_calls.append(
            {
                "node_id": node_id,
                "client_name": client_name,
                "vpn_type": vpn_type,
                "op": op,
                "access_until": kwargs.get("access_until"),
                "actor": kwargs.get("actor"),
            }
        )
        return {"applied": [], "errors": [], "skipped": False}

    with (
        patch("app.services.unlock_codes._now", return_value=fixed_now),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
        patch(
            "app.services.node_sync.policy_sync.maybe_replicate_policy_op",
            side_effect=_fake_replicate,
        ),
    ):
        redeem_unlock_code(db, code="HA-REDEEM-01", client_name="Alice", node_id=node.id)

    assert len(replicate_calls) == 2
    assert {call["vpn_type"] for call in replicate_calls} == {VpnType.openvpn, VpnType.wireguard}
    assert all(call["op"] == "set_access_until" for call in replicate_calls)
    assert all(call["actor"] == "unlock_codes" for call in replicate_calls)
    assert all(call["node_id"] == node.id for call in replicate_calls)
    assert all(call["access_until"] == fixed_now + timedelta(days=7) for call in replicate_calls)


def test_redeem_unlock_code_same_client_twice_fails(db):
    node = _make_node(db)
    admin = _make_user(db)
    _make_orphan_client_policies(db, node.id, "alice", [VpnType.openvpn], blocked=False)
    create_unlock_code(
        db,
        grant_days=5,
        protocols=["openvpn"],
        mode="multi",
        max_redemptions=2,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="SAME-CLIENT-01",
    )

    with (
        patch("app.services.unlock_codes._now", return_value=datetime(2030, 1, 1, tzinfo=timezone.utc)),
        patch("app.services.unlock_codes.get_access_until", return_value=None),
        patch(
            "app.services.unlock_codes.set_access_until",
            return_value={"access_until": datetime(2030, 1, 6, tzinfo=timezone.utc).isoformat()},
        ),
        patch("app.services.unlock_codes._reconcile_access_until", return_value=None),
    ):
        redeem_unlock_code(db, code="same-client-01", client_name="Alice", node_id=node.id)
        with pytest.raises(ValueError, match="уже активировали"):
            redeem_unlock_code(db, code="same-client-01", client_name="alice", node_id=node.id)


def test_redeem_unlock_code_same_client_name_on_different_nodes_ok(db):
    node_a = _make_node(db, name="node-a")
    node_b = _make_node(db, name="node-b")
    owner_a = _make_user(db, username="owner-a", role=UserRole.user)
    owner_b = _make_user(db, username="owner-b", role=UserRole.user)
    _make_configs(db, node_a.id, owner_a.id, "alice", [VpnType.openvpn])
    _make_configs(db, node_b.id, owner_b.id, "alice", [VpnType.openvpn])
    create_unlock_code(
        db,
        grant_days=5,
        protocols=["openvpn"],
        mode="multi",
        max_redemptions=5,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=owner_a,
        code="CROSS-NODE-01",
    )

    with (
        patch("app.services.unlock_codes._now", return_value=datetime(2030, 1, 1, tzinfo=timezone.utc)),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
    ):
        first = redeem_unlock_code(db, code="CROSS-NODE-01", client_name="Alice", node_id=node_a.id)
        second = redeem_unlock_code(db, code="CROSS-NODE-01", client_name="Alice", node_id=node_b.id)

    assert first["grant_days"] == 5
    assert second["grant_days"] == 5
    assert db.query(UnlockCodeRedemption).filter_by(client_name="alice").count() == 2
    # Погашение из портала клиента записывается на клиента, а не на владельца.
    assert db.query(UnlockCodeRedemption).filter_by(client_name="alice", node_id=node_a.id, user_id=None).count() == 1
    assert db.query(UnlockCodeRedemption).filter_by(client_name="alice", node_id=node_b.id, user_id=None).count() == 1


def test_redeem_unlock_code_rolls_back_on_protocol_failure(db):
    node = _make_node(db)
    admin = _make_user(db)
    _make_orphan_client_policies(db, node.id, "alice", [VpnType.openvpn, VpnType.wireguard], blocked=False)
    create_unlock_code(
        db,
        grant_days=5,
        protocols=["openvpn", "wireguard"],
        mode="multi",
        max_redemptions=2,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="ROLLBACK-01",
    )

    calls = 0

    def _fake_set_access_until(_db, protocol, node_id, client_name, access_until, *, actor, commit):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("boom")
        return {"access_until": access_until.isoformat()}

    with (
        patch("app.services.unlock_codes._now", return_value=datetime(2030, 1, 1, tzinfo=timezone.utc)),
        patch("app.services.unlock_codes.get_access_until", return_value=None),
        patch("app.services.unlock_codes.set_access_until", side_effect=_fake_set_access_until),
        patch("app.services.unlock_codes._reconcile_access_until", return_value=None),
        patch.object(db, "commit", wraps=db.commit) as commit_spy,
    ):
        with pytest.raises(RuntimeError, match="boom"):
            redeem_unlock_code(db, code="rollback-01", client_name="Alice", node_id=node.id)

    db.rollback()
    assert commit_spy.call_count == 0
    assert db.query(UnlockCodeRedemption).filter_by(client_name="alice", node_id=node.id).count() == 0
    openvpn_row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="alice").first()
    assert openvpn_row is not None and openvpn_row.is_temp_blocked is False


def test_redeem_unlock_code_rejects_revoked(db):
    node = _make_node(db)
    admin = _make_user(db)
    _make_configs(db, node.id, admin.id, "alice", [VpnType.openvpn])
    row = create_unlock_code(
        db,
        grant_days=3,
        protocols=["openvpn"],
        mode="single",
        max_redemptions=1,
        code_expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        creator=admin,
        code="REVOKE-0001",
    )
    row.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()

    with pytest.raises(ValueError, match="отозван"):
        redeem_unlock_code(db, code="revoke-0001", client_name="Alice", node_id=node.id)



def test_redeem_single_code_second_client_hits_atomic_limit(db):
    node = _make_node(db)
    owner_a = _make_user(db, username="owner-a", role=UserRole.user)
    owner_b = _make_user(db, username="owner-b", role=UserRole.user)
    _make_configs(db, node.id, owner_a.id, "alice", [VpnType.openvpn])
    _make_configs(db, node.id, owner_b.id, "bob", [VpnType.openvpn])
    create_unlock_code(
        db,
        grant_days=3,
        protocols=["openvpn"],
        mode="single",
        max_redemptions=1,
        code_expires_at=datetime(2040, 1, 1, tzinfo=timezone.utc),
        creator=owner_a,
        code="LIMIT-0001",
    )

    with (
        patch("app.services.unlock_codes._now", return_value=datetime(2030, 1, 1, tzinfo=timezone.utc)),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
    ):
        redeem_unlock_code(db, code="LIMIT-0001", client_name="Alice", node_id=node.id)
        with pytest.raises(ValueError, match="максимальное число раз"):
            redeem_unlock_code(db, code="LIMIT-0001", client_name="Bob", node_id=node.id)

    row = db.query(UnlockCode).filter_by(code="LIMIT-0001").one()
    assert row.redemption_count == 1
    assert db.query(UnlockCodeRedemption).filter_by(code_id=row.id).count() == 1


def test_redeem_unlock_code_respects_client_allowlist(db):
    node = _make_node(db)
    admin = _make_user(db)
    _make_orphan_client_policies(db, node.id, "alice", [VpnType.openvpn], blocked=False)
    _make_orphan_client_policies(db, node.id, "bob", [VpnType.openvpn], blocked=False)
    create_unlock_code(
        db,
        grant_days=5,
        protocols=["openvpn"],
        mode="multi",
        max_redemptions=5,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="ALLOW-LIST1",
        allowed_client_names=["Alice"],
    )

    with (
        patch("app.services.unlock_codes._now", return_value=datetime(2030, 1, 1, tzinfo=timezone.utc)),
        patch("app.services.unlock_codes.get_access_until", return_value=None),
        patch(
            "app.services.unlock_codes.set_access_until",
            return_value={"access_until": datetime(2030, 1, 6, tzinfo=timezone.utc).isoformat()},
        ),
        patch("app.services.unlock_codes._reconcile_access_until", return_value=None),
        patch("app.services.unlock_codes._policy_service_for_node", return_value=SimpleNamespace()),
    ):
        ok = redeem_unlock_code(db, code="ALLOW-LIST1", client_name="Alice", node_id=node.id)
        with pytest.raises(ValueError, match="выдан для другого конфига"):
            redeem_unlock_code(db, code="ALLOW-LIST1", client_name="Bob", node_id=node.id)

    assert ok["grant_days"] == 5
    from app.services.unlock_codes import list_unlock_codes

    listed = list_unlock_codes(db)
    assert listed[0]["allowed_client_names"] == ["alice"]


def test_redeem_profile_bound_code_extends_all_client_protocols(db):
    node = _make_node(db)
    admin = _make_user(db)
    _make_orphan_client_policies(
        db,
        node.id,
        "alice",
        [VpnType.openvpn, VpnType.wireguard, VpnType.amneziawg2],
        blocked=False,
    )
    create_unlock_code(
        db,
        grant_days=10,
        protocols=["amneziawg2"],  # stored protocol ignored for allowlisted codes
        mode="single",
        max_redemptions=1,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="PROFILE-01",
        allowed_client_names=["alice"],
    )

    fixed_now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    current = {
        "openvpn": datetime(2030, 1, 20, tzinfo=timezone.utc),
        "wireguard": datetime(2030, 1, 10, tzinfo=timezone.utc),
        "amneziawg2": datetime(2030, 2, 1, tzinfo=timezone.utc),
    }
    set_calls: list[tuple] = []

    def _fake_get(_db, protocol, _node_id, _client_name):
        return current[protocol]

    def _fake_set(_db, protocol, node_id, client_name, access_until, *, actor, commit):
        set_calls.append((protocol, access_until))
        current[protocol] = access_until
        return {"access_until": access_until.isoformat()}

    with (
        patch("app.services.unlock_codes._now", return_value=fixed_now),
        patch("app.services.unlock_codes.get_access_until", side_effect=_fake_get),
        patch("app.services.unlock_codes.set_access_until", side_effect=_fake_set),
        patch("app.services.unlock_codes._reconcile_access_until", return_value=None),
        patch("app.services.unlock_codes._policy_service_for_node", return_value=SimpleNamespace()),
    ):
        result = redeem_unlock_code(db, code="PROFILE-01", client_name="Alice", node_id=node.id)

    assert set(result["protocols_applied"]) == {"openvpn", "wireguard", "amneziawg2"}
    # Shared profile deadline: earliest current (Jan 10) + 10 days.
    expected = datetime(2030, 1, 20, tzinfo=timezone.utc)
    assert {until for _, until in set_calls} == {expected}
    assert len(set_calls) == 3


def test_redeem_unlock_rejects_manual_permanent_ban_with_message(db):
    node = _make_node(db)
    admin = _make_user(db)
    _make_configs(db, node.id, admin.id, "alice", [VpnType.openvpn, VpnType.wireguard])
    db.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="alice",
            is_temp_blocked=False,
            is_permanent_blocked=True,
            block_reason="manual_permanent",
        )
    )
    db.add(
        WgAccessPolicy(
            node_id=node.id,
            client_name="alice",
            expires_at=None,
            is_temp_blocked=False,
            is_permanent_blocked=True,
            block_reason="manual_permanent",
        )
    )
    db.commit()
    created = create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn", "wireguard"],
        mode="multi",
        max_redemptions=3,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="PERM-BAN-01",
    )

    with (
        patch("app.services.unlock_codes._now", return_value=datetime(2030, 1, 1, tzinfo=timezone.utc)),
        patch("app.services.unlock_codes._policy_service_for_node", return_value=SimpleNamespace()),
    ):
        with pytest.raises(ValueError, match="заблокирован администратором"):
            redeem_unlock_code(db, code="PERM-BAN-01", client_name="Alice", node_id=node.id)

    ovpn = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="alice").one()
    wg = db.query(WgAccessPolicy).filter_by(node_id=node.id, client_name="alice").one()
    assert ovpn.is_permanent_blocked is True
    assert ovpn.block_reason == "manual_permanent"
    assert wg.is_permanent_blocked is True
    assert wg.block_reason == "manual_permanent"
    db.refresh(created)
    assert created.redemption_count == 0
    assert db.query(UnlockCodeRedemption).filter_by(code_id=created.id).count() == 0


def test_redeem_unlock_rejects_permanent_ban_when_reason_rewritten_to_access_expired(db):
    """Reconcile may set block_reason=access_expired while is_permanent_blocked stays true."""
    node = _make_node(db)
    admin = _make_user(db)
    _make_configs(db, node.id, admin.id, "alice", [VpnType.openvpn, VpnType.wireguard])
    past = datetime(2029, 1, 1, tzinfo=timezone.utc)
    db.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="alice",
            access_until=past,
            is_temp_blocked=False,
            is_permanent_blocked=True,
            block_reason="access_expired",
        )
    )
    db.add(
        WgAccessPolicy(
            node_id=node.id,
            client_name="alice",
            expires_at=past,
            is_temp_blocked=False,
            is_permanent_blocked=True,
            block_reason="access_expired",
        )
    )
    db.commit()
    create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn", "wireguard"],
        mode="multi",
        max_redemptions=3,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="PERM-BAN-EXPIRED-REASON",
    )

    with (
        patch("app.services.unlock_codes._now", return_value=datetime(2030, 1, 1, tzinfo=timezone.utc)),
        patch("app.services.unlock_codes._policy_service_for_node", return_value=SimpleNamespace()),
    ):
        with pytest.raises(ValueError, match="заблокирован администратором"):
            redeem_unlock_code(db, code="PERM-BAN-EXPIRED-REASON", client_name="Alice", node_id=node.id)

    ovpn = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="alice").one()
    wg = db.query(WgAccessPolicy).filter_by(node_id=node.id, client_name="alice").one()
    assert ovpn.is_permanent_blocked is True
    assert wg.is_permanent_blocked is True


def test_redeem_owner_extends_user_and_all_owned_clients(db):
    node = _make_node(db)
    owner = _make_user(db, username="owner-main", role=UserRole.user)
    _make_configs(db, node.id, owner.id, "Alice", [VpnType.openvpn, VpnType.wireguard])
    _make_configs(db, node.id, owner.id, "Bob", [VpnType.openvpn, VpnType.wireguard])
    fixed_now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    current_until = fixed_now + timedelta(days=2)
    owner.access_until = current_until.replace(tzinfo=None)
    db.add(owner)
    db.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="Alice",
            access_until=(fixed_now - timedelta(days=1)).replace(tzinfo=None),
            is_temp_blocked=True,
            block_reason="access_expired",
        )
    )
    db.add(
        WgAccessPolicy(
            node_id=node.id,
            client_name="alice",
            expires_at=(fixed_now - timedelta(days=1)).replace(tzinfo=None),
            is_temp_blocked=True,
            block_reason="access_expired",
        )
    )
    db.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="Bob",
            access_until=(fixed_now - timedelta(days=1)).replace(tzinfo=None),
            is_temp_blocked=True,
            block_reason="access_expired",
        )
    )
    db.add(
        WgAccessPolicy(
            node_id=node.id,
            client_name="bob",
            expires_at=(fixed_now - timedelta(days=1)).replace(tzinfo=None),
            is_temp_blocked=False,
            is_permanent_blocked=True,
            block_reason="manual_permanent",
        )
    )
    db.commit()
    create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn", "wireguard"],
        mode="multi",
        max_redemptions=2,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=owner,
        code="OWNER-LVL-01",
    )

    with (
        patch("app.services.unlock_codes._now", return_value=fixed_now),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
    ):
        result = redeem_unlock_code(db, code="OWNER-LVL-01", client_name="Alice", node_id=node.id, user_id=owner.id)

    expected_until = fixed_now + timedelta(days=9)
    db.refresh(owner)
    redemption = db.query(UnlockCodeRedemption).filter_by(code_id=1, user_id=owner.id).one()
    alice_ovpn = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="Alice").one()
    alice_wg = db.query(WgAccessPolicy).filter_by(node_id=node.id, client_name="alice").one()
    bob_ovpn = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="Bob").one()
    bob_wg = db.query(WgAccessPolicy).filter_by(node_id=node.id, client_name="bob").one()

    assert owner.access_until == expected_until.replace(tzinfo=None)
    assert result["protocols_applied"] == ["openvpn", "wireguard"]
    assert set(result["access_until_by_protocol"].values()) == {expected_until.isoformat()}
    assert redemption.client_name == "alice"
    assert alice_ovpn.access_until == expected_until.replace(tzinfo=None)
    assert alice_ovpn.block_reason is None
    assert alice_wg.expires_at == expected_until.replace(tzinfo=None)
    assert alice_wg.block_reason is None
    assert bob_ovpn.access_until == expected_until.replace(tzinfo=None)
    assert bob_ovpn.block_reason is None
    assert bob_wg.expires_at == expected_until.replace(tzinfo=None)
    assert bob_wg.is_permanent_blocked is True
    assert bob_wg.block_reason == "manual_permanent"


def test_redeem_owner_refused_when_user_suspended(db):
    """Stage 3, Task 13: приостановка администратором — отказ с понятным сообщением."""
    node = _make_node(db)
    owner = _make_user(db, username="owner-suspended", role=UserRole.user)
    _make_configs(db, node.id, owner.id, "Alice", [VpnType.openvpn])
    fixed_now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    owner.suspended_at = (fixed_now - timedelta(days=1)).replace(tzinfo=None)
    db.add(owner)
    db.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="Alice",
            is_temp_blocked=False,
            is_permanent_blocked=True,
            block_reason="user_suspended",
        )
    )
    db.commit()
    create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn"],
        mode="multi",
        max_redemptions=2,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=owner,
        code="SUSP-RED-01",
    )

    with (
        patch("app.services.unlock_codes._now", return_value=fixed_now),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
        patch("app.services.user_blocks.get_adapter_for_node", return_value=_adapter()),
    ):
        with pytest.raises(ValueError, match="Доступ приостановлен администратором"):
            redeem_unlock_code(db, code="SUSP-RED-01", client_name="Alice", node_id=node.id, user_id=owner.id)

    row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="Alice").one()
    assert row.block_reason == "user_suspended"
    assert row.is_permanent_blocked is True


def test_redeem_owner_allowed_under_user_traffic_limit(db):
    """Stage 3, Task 13: под user_traffic_limit активация разрешена, блок снимается."""
    node = _make_node(db)
    owner = _make_user(db, username="owner-traffic", role=UserRole.user)
    _make_configs(db, node.id, owner.id, "Alice", [VpnType.openvpn])
    fixed_now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    owner.access_until = (fixed_now + timedelta(days=2)).replace(tzinfo=None)
    owner.traffic_limit_bytes = 1000
    owner.traffic_limit_blocked = True
    owner.traffic_counter_reset_at = (fixed_now - timedelta(days=1)).replace(tzinfo=None)
    db.add(owner)
    db.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="Alice",
            is_temp_blocked=False,
            is_permanent_blocked=True,
            block_reason="user_traffic_limit",
        )
    )
    db.commit()
    create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn"],
        mode="multi",
        max_redemptions=2,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=owner,
        code="TRAFFIC-RED-01",
    )

    with (
        patch("app.services.unlock_codes._now", return_value=fixed_now),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
        patch("app.services.user_blocks.get_adapter_for_node", return_value=_adapter()),
    ):
        result = redeem_unlock_code(db, code="TRAFFIC-RED-01", client_name="Alice", node_id=node.id, user_id=owner.id)

    assert result["grant_days"] == 7
    db.refresh(owner)
    row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="Alice").one()
    assert row.block_reason != "user_traffic_limit"
    assert row.is_permanent_blocked is False
    assert owner.traffic_limit_blocked is False
    assert owner.traffic_counter_reset_at is not None


def test_redeem_owner_rollback_defers_reconcile_until_commit(db):
    node = _make_node(db)
    owner = _make_user(db, username="owner-rollback", role=UserRole.user)
    _make_configs(db, node.id, owner.id, "Alice", [VpnType.openvpn, VpnType.wireguard])
    fixed_now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    current_until = fixed_now + timedelta(days=2)
    expired_until = fixed_now - timedelta(days=1)
    owner.access_until = current_until.replace(tzinfo=None)
    db.add(owner)
    db.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="Alice",
            access_until=expired_until.replace(tzinfo=None),
            is_temp_blocked=True,
            block_reason="access_expired",
        )
    )
    db.add(
        WgAccessPolicy(
            node_id=node.id,
            client_name="alice",
            expires_at=expired_until.replace(tzinfo=None),
            is_temp_blocked=True,
            block_reason="access_expired",
        )
    )
    db.commit()
    created = create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn", "wireguard"],
        mode="multi",
        max_redemptions=2,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=owner,
        code="OWNER-ROLLBACK",
    )

    orig_commit = db.commit

    def fail_commit():
        raise IntegrityError("commit failed", None, Exception("boom"))

    db.commit = fail_commit  # type: ignore[method-assign]
    try:
        with (
            patch("app.services.unlock_codes._now", return_value=fixed_now),
            patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
            patch("app.services.user_subscription._reconcile_access_until") as reconcile,
        ):
            with pytest.raises(ValueError, match="Не удалось активировать ключ"):
                redeem_unlock_code(db, code="OWNER-ROLLBACK", client_name="Alice", node_id=node.id, user_id=owner.id)
    finally:
        db.commit = orig_commit  # type: ignore[method-assign]

    db.refresh(owner)
    db.refresh(created)
    alice_ovpn = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="Alice").one()
    alice_wg = db.query(WgAccessPolicy).filter_by(node_id=node.id, client_name="alice").one()

    assert reconcile.call_count == 0
    assert owner.access_until == current_until.replace(tzinfo=None)
    assert created.redemption_count == 0
    assert db.query(UnlockCodeRedemption).filter_by(code_id=created.id, user_id=owner.id).count() == 0
    assert alice_ovpn.access_until == expired_until.replace(tzinfo=None)
    assert alice_ovpn.block_reason == "access_expired"
    assert alice_wg.expires_at == expired_until.replace(tzinfo=None)
    assert alice_wg.block_reason == "access_expired"


def test_unlock_codes_routes_and_feature_guard(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("FEATURE_UNLOCK_CODES_ENABLED=false\n", encoding="utf-8")
    service = FeatureToggleService(env_file)
    assert check_path_access("/api/unlock-codes", service=service)[0] == "unlock_codes"
    assert module_disabled_message("unlock_codes")



def test_unlock_codes_admin_routes():
    engine, Session = _make_db()
    db = Session()
    _make_node(db)
    admin = _make_user(db)
    app = FastAPI()
    app.include_router(unlock_codes_router.router, prefix="/api")

    def _override_db():
        request_db = Session()
        try:
            yield request_db
        finally:
            request_db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[require_admin] = lambda: admin
    app.dependency_overrides[unlock_codes_router.get_feature_service] = lambda: SimpleNamespace(
        is_enabled=lambda key: True
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/unlock-codes",
            json={
                "grant_days": 10,
                "protocols": ["openvpn", "wireguard"],
                "mode": "multi",
                "max_redemptions": 2,
                "code": "ADMIN-0001",
            },
        )
        assert created.status_code == 200
        body = created.json()
        assert body["code"] == "ADMIN-0001"
        assert body["grant_days"] == 10
        assert body["exhausted"] is False
        assert body["redemption_count"] == 0
        assert body["redemptions"] == []
        assert body["allowed_client_names"] == []

        listed = client.get("/api/unlock-codes")
        assert listed.status_code == 200
        assert len(listed.json()) == 1
        assert listed.json()[0]["exhausted"] is False
        assert listed.json()[0]["redemptions"] == []
        assert listed.json()[0]["allowed_client_names"] == []

        revoked = client.post(f"/api/unlock-codes/{body['id']}/revoke")
        assert revoked.status_code == 200
        assert revoked.json()["ok"] is True

        active = client.get("/api/unlock-codes")
        assert active.status_code == 200
        assert active.json() == []

        all_codes = client.get("/api/unlock-codes", params={"include_revoked": True})
        assert all_codes.status_code == 200
        assert all_codes.json()[0]["revoked_at"] is not None

    db.close()
    engine.dispose()


def test_unlock_codes_limit_is_optional_and_keeps_default_full_list():
    engine, Session = _make_db()
    db = Session()
    _make_node(db)
    admin = _make_user(db)
    for index in range(3):
        create_unlock_code(
            db,
            grant_days=10,
            protocols=["openvpn"],
            mode="single",
            max_redemptions=1,
            code_expires_at=None,
            creator=admin,
            code=f"LIMIT-{index:04d}",
        )

    assert len(list_unlock_codes(db)) == 3
    assert len(list_unlock_codes(db, limit=2)) == 2

    app = FastAPI()
    app.include_router(unlock_codes_router.router, prefix="/api")

    def _override_db():
        request_db = Session()
        try:
            yield request_db
        finally:
            request_db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[require_admin] = lambda: admin
    app.dependency_overrides[unlock_codes_router.get_feature_service] = lambda: SimpleNamespace(
        is_enabled=lambda key: True
    )

    with TestClient(app) as client:
        assert len(client.get("/api/unlock-codes").json()) == 3
        assert len(client.get("/api/unlock-codes", params={"limit": 2}).json()) == 2

    db.close()
    engine.dispose()


def test_unlock_codes_admin_routes_rejects_short_custom_code():
    engine, Session = _make_db()
    db = Session()
    _make_node(db)
    admin = _make_user(db)
    app = FastAPI()
    app.include_router(unlock_codes_router.router, prefix="/api")

    def _override_db():
        request_db = Session()
        try:
            yield request_db
        finally:
            request_db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[require_admin] = lambda: admin
    app.dependency_overrides[unlock_codes_router.get_feature_service] = lambda: SimpleNamespace(
        is_enabled=lambda key: True
    )

    with TestClient(app) as client:
        resp = client.post(
            "/api/unlock-codes",
            json={
                "grant_days": 10,
                "protocols": ["openvpn"],
                "mode": "single",
                "code": "SHORT7",
            },
        )
        assert resp.status_code == 400
        assert "between 8 and 32" in resp.json()["detail"]

    db.close()
    engine.dispose()


_OWNER_NOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)


def _naive(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=None) if value is not None else None


def _owned_client(db, node_id: int, owner_id: int, name: str, until: datetime | None, **block) -> None:
    _make_configs(db, node_id, owner_id, name, [VpnType.openvpn])
    db.add(OpenVpnAccessPolicy(node_id=node_id, client_name=name, access_until=_naive(until), **block))
    db.commit()


def _ovpn_until(db, node_id: int, name: str) -> datetime | None:
    return db.query(OpenVpnAccessPolicy).filter_by(node_id=node_id, client_name=name).one().access_until


def _owner_code(db, creator, code: str, *, days: int = 30, max_redemptions: int = 5) -> UnlockCode:
    return create_unlock_code(
        db,
        grant_days=days,
        protocols=["openvpn"],
        mode="multi",
        max_redemptions=max_redemptions,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=creator,
        code=code,
    )


def _redeem_at_owner_now(db, **kwargs):
    with (
        patch("app.services.unlock_codes._now", return_value=_OWNER_NOW),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
    ):
        return redeem_unlock_code(db, **kwargs)


def test_client_portal_redeem_extends_only_that_client_of_an_owner(db):
    node = _make_node(db)
    owner = _make_user(db, username="owner_admin")
    owner.access_until = _naive(_OWNER_NOW + timedelta(days=100))
    db.commit()
    _owned_client(db, node.id, owner.id, "Mira", _OWNER_NOW + timedelta(days=2))
    _owned_client(db, node.id, owner.id, "Unlimited", None)
    _owned_client(db, node.id, owner.id, "Longer", _OWNER_NOW + timedelta(days=200))
    code = _owner_code(db, owner, "CLIENT-ONLY-01")

    _redeem_at_owner_now(db, code="CLIENT-ONLY-01", client_name="Mira", node_id=node.id)

    db.refresh(owner)
    assert owner.access_until == _naive(_OWNER_NOW + timedelta(days=100))
    assert _ovpn_until(db, node.id, "Mira") == _naive(_OWNER_NOW + timedelta(days=32))
    assert _ovpn_until(db, node.id, "Unlimited") is None
    assert _ovpn_until(db, node.id, "Longer") == _naive(_OWNER_NOW + timedelta(days=200))
    redemption = db.query(UnlockCodeRedemption).filter_by(code_id=code.id).one()
    assert (redemption.user_id, redemption.client_name) == (None, "mira")

    # Другой клиент того же владельца погашает тот же многоразовый код.
    _redeem_at_owner_now(db, code="CLIENT-ONLY-01", client_name="Longer", node_id=node.id)
    assert _ovpn_until(db, node.id, "Longer") == _naive(_OWNER_NOW + timedelta(days=230))


def test_user_portal_redeem_extends_subscription_without_shortening_clients(db):
    node = _make_node(db)
    owner = _make_user(db, username="bob", role=UserRole.user)
    owner.access_until = _naive(_OWNER_NOW + timedelta(days=2))
    db.commit()
    _owned_client(
        db, node.id, owner.id, "Expired", _OWNER_NOW - timedelta(days=1), is_temp_blocked=True,
        block_reason="access_expired",
    )
    _owned_client(db, node.id, owner.id, "Unlimited", None)
    _owned_client(db, node.id, owner.id, "Longer", _OWNER_NOW + timedelta(days=200))
    _owner_code(db, owner, "USER-SUB-01", days=7)

    with patch("app.services.node_sync.policy_sync.maybe_replicate_policy_op") as replicate:
        result = _redeem_at_owner_now(
            db, code="USER-SUB-01", client_name="Expired", node_id=node.id, user_id=owner.id
        )

    expected = _OWNER_NOW + timedelta(days=9)
    assert [(c.kwargs["client_name"], c.kwargs["access_until"]) for c in replicate.call_args_list] == [
        ("Expired", expected)
    ]
    db.refresh(owner)
    assert owner.access_until == _naive(expected)
    assert result["access_until_by_protocol"] == {"openvpn": expected.isoformat()}
    expired_row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="Expired").one()
    assert (expired_row.access_until, expired_row.block_reason) == (_naive(expected), None)
    assert _ovpn_until(db, node.id, "Unlimited") is None
    assert _ovpn_until(db, node.id, "Longer") == _naive(_OWNER_NOW + timedelta(days=200))
    assert db.query(UnlockCodeRedemption).one().user_id == owner.id


def test_user_portal_redeem_without_subscription_extends_limited_clients(db):
    node = _make_node(db)
    owner = _make_user(db, username="bob", role=UserRole.user)
    _owned_client(db, node.id, owner.id, "Limited", _OWNER_NOW + timedelta(days=10))
    _owned_client(db, node.id, owner.id, "Unlimited", None)
    _make_configs(db, node.id, owner.id, "WgOnly", [VpnType.wireguard])
    db.add(WgAccessPolicy(node_id=node.id, client_name="wgonly", expires_at=_naive(_OWNER_NOW + timedelta(days=10))))
    db.commit()
    _owner_code(db, owner, "USER-NOSUB-01", days=7)

    _redeem_at_owner_now(db, code="USER-NOSUB-01", client_name="Unlimited", node_id=node.id, user_id=owner.id)

    db.refresh(owner)
    assert owner.access_until is None
    assert _ovpn_until(db, node.id, "Limited") == _naive(_OWNER_NOW + timedelta(days=17))
    assert _ovpn_until(db, node.id, "Unlimited") is None
    # Код только на OpenVPN: срок WireGuard без подписки не трогается.
    wg_row = db.query(WgAccessPolicy).filter_by(node_id=node.id, client_name="wgonly").one()
    assert wg_row.expires_at == _naive(_OWNER_NOW + timedelta(days=10))


def test_user_portal_redeem_with_only_unlimited_clients_keeps_code_unused(db):
    node = _make_node(db)
    owner = _make_user(db, username="andrew", role=UserRole.user)
    _owned_client(db, node.id, owner.id, "Unlimited", None)
    code = _owner_code(db, owner, "USER-NOTHING-01")

    with pytest.raises(ValueError, match="не ограничен"):
        _redeem_at_owner_now(db, code="USER-NOTHING-01", client_name="Unlimited", node_id=node.id, user_id=owner.id)

    db.refresh(code)
    assert code.redemption_count == 0
    assert db.query(UnlockCodeRedemption).count() == 0
    assert _ovpn_until(db, node.id, "Unlimited") is None


def test_user_portal_client_bound_code_extends_only_allowed_clients(db):
    node = _make_node(db)
    owner = _make_user(db, username="carol", role=UserRole.user)
    owner.access_until = _naive(_OWNER_NOW + timedelta(days=2))
    db.commit()
    _owned_client(db, node.id, owner.id, "Alice", _OWNER_NOW + timedelta(days=2))
    _owned_client(db, node.id, owner.id, "Bob", _OWNER_NOW + timedelta(days=5))
    _owned_client(db, node.id, owner.id, "Other", _OWNER_NOW + timedelta(days=2))
    create_unlock_code(
        db,
        grant_days=30,
        protocols=["openvpn"],
        mode="multi",
        max_redemptions=5,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=owner,
        code="ONLY-ALICE-BOB",
        allowed_client_names=["alice", "bob"],
    )

    _redeem_at_owner_now(db, code="ONLY-ALICE-BOB", client_name="Alice", node_id=node.id, user_id=owner.id)

    db.refresh(owner)
    assert owner.access_until == _naive(_OWNER_NOW + timedelta(days=2))
    assert _ovpn_until(db, node.id, "Alice") == _naive(_OWNER_NOW + timedelta(days=32))
    assert _ovpn_until(db, node.id, "Bob") == _naive(_OWNER_NOW + timedelta(days=35))
    assert _ovpn_until(db, node.id, "Other") == _naive(_OWNER_NOW + timedelta(days=2))
    assert db.query(UnlockCodeRedemption).one().user_id == owner.id


def test_client_name_underscore_is_not_a_wildcard(db):
    from app.routers.client_access import _owner_for_client as router_owner_for_client
    from app.services.unlock_codes import _client_config_name_and_protocols

    node = _make_node(db)
    owner = _make_user(db, username="owner-x", role=UserRole.user)
    _make_configs(db, node.id, owner.id, "axb", [VpnType.openvpn])
    db.add(WgAccessPolicy(node_id=node.id, client_name="a%b", expires_at=None))
    db.commit()

    assert _client_config_name_and_protocols(db, node.id, "a_b") == ("a_b", set())
    assert router_owner_for_client(db, node_id=node.id, client_name="a_b") is None
    assert router_owner_for_client(db, node_id=node.id, client_name="AXB").id == owner.id


def test_list_unlock_codes_comment_filter_case_insensitive(db):
    admin = _make_user(db)
    create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn"],
        mode="single",
        max_redemptions=1,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="COMMENT-010",
        comment="наличные, друг",
    )
    create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn"],
        mode="single",
        max_redemptions=1,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="COMMENT-011",
        comment="подарок сотрудникам",
    )
    create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn"],
        mode="single",
        max_redemptions=1,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="COMMENT-012",
        comment=None,
    )
    listed = list_unlock_codes(db)
    assert len(listed) == 3

    def codes(q: str) -> list[str]:
        return [item["code"] for item in list_unlock_codes(db, comment_query=q)]

    assert codes("наличные") == ["COMMENT-010"]
    assert codes("НАЛИЧНЫЕ") == ["COMMENT-010"]
    assert codes("сотруд") == ["COMMENT-011"]
    assert codes("нет такого") == []


def _user_bound_code(db, creator, target_user_id: int, code: str, *, days: int = 30) -> UnlockCode:
    return create_unlock_code(
        db,
        grant_days=days,
        protocols=["openvpn", "wireguard", "amneziawg2"],
        mode="single",
        max_redemptions=1,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=creator,
        code=code,
        target_user_id=target_user_id,
    )


def test_create_user_bound_code_rejects_allowlist_multi_and_missing_user(db):
    user = _make_user(db, username="bound-user", role=UserRole.user)

    with pytest.raises(ValueError, match="режиме single"):
        create_unlock_code(
            db,
            grant_days=30,
            protocols=["openvpn"],
            mode="multi",
            max_redemptions=3,
            code_expires_at=None,
            creator=user,
            target_user_id=user.id,
        )
    with pytest.raises(ValueError, match="список клиентов"):
        create_unlock_code(
            db,
            grant_days=30,
            protocols=["openvpn"],
            mode="single",
            max_redemptions=1,
            code_expires_at=None,
            creator=user,
            target_user_id=user.id,
            allowed_client_names=["alice"],
        )
    with pytest.raises(ValueError, match="Абонент не найден"):
        create_unlock_code(
            db,
            grant_days=30,
            protocols=["openvpn"],
            mode="single",
            max_redemptions=1,
            code_expires_at=None,
            creator=user,
            target_user_id=999_999,
        )


def test_create_user_bound_code_serializes_target_user(db):
    user = _make_user(db, username="bound-user", role=UserRole.user)
    _user_bound_code(db, user, user.id, "BOUND-CODE-01")

    items = list_unlock_codes(db)

    assert items[0]["target_user_id"] == user.id
    assert items[0]["target_user_name"] == "bound-user"
    assert items[0]["allowed_client_names"] == []


def _redeem_bound_now(db, **kwargs):
    with (
        patch("app.services.unlock_codes._now", return_value=_OWNER_NOW),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
        patch("app.services.user_blocks.get_adapter_for_node", return_value=_adapter()),
    ):
        return redeem_unlock_code(db, **kwargs)


def test_user_bound_code_owner_redeem_extends_subscription_and_all_profiles(db):
    node_a = _make_node(db, name="node-a")
    node_b = _make_node(db, name="node-b", is_local=False)
    owner = _make_user(db, username="bound-owner", role=UserRole.user)
    owner.access_until = _naive(_OWNER_NOW + timedelta(days=2))
    owner.traffic_limit_bytes = 1000
    owner.traffic_limit_blocked = True
    owner.traffic_counter_reset_at = _naive(_OWNER_NOW - timedelta(days=1))
    db.commit()
    _owned_client(db, node_a.id, owner.id, "Mira", _OWNER_NOW + timedelta(days=1))
    _owned_client(db, node_b.id, owner.id, "Mira", _OWNER_NOW + timedelta(days=5))
    stranger = _make_user(db, username="stranger", role=UserRole.user)
    _owned_client(db, node_a.id, stranger.id, "Solo", _OWNER_NOW + timedelta(days=1))
    _user_bound_code(db, owner, owner.id, "BOUND-OWN-01", days=30)

    result = _redeem_bound_now(
        db, code="BOUND-OWN-01", client_name="Mira", node_id=node_a.id, user_id=owner.id
    )

    expected = _naive(_OWNER_NOW + timedelta(days=32))
    db.refresh(owner)
    assert result["grant_days"] == 30
    assert owner.access_until == expected
    assert owner.traffic_limit_blocked is False
    assert owner.traffic_counter_reset_at is not None
    assert _ovpn_until(db, node_a.id, "Mira") == expected
    assert _ovpn_until(db, node_b.id, "Mira") == expected
    assert _ovpn_until(db, node_a.id, "Solo") == _naive(_OWNER_NOW + timedelta(days=1))


def test_user_bound_code_rejected_for_another_user(db):
    node = _make_node(db)
    owner = _make_user(db, username="bound-owner", role=UserRole.user)
    stranger = _make_user(db, username="stranger", role=UserRole.user)
    _owned_client(db, node.id, owner.id, "Mira", _OWNER_NOW + timedelta(days=1))
    _owned_client(db, node.id, stranger.id, "Solo", _OWNER_NOW + timedelta(days=1))
    _user_bound_code(db, owner, owner.id, "BOUND-FOR-01")

    with pytest.raises(ValueError, match="другому абоненту"):
        _redeem_bound_now(
            db, code="BOUND-FOR-01", client_name="Solo", node_id=node.id, user_id=stranger.id
        )

    code = db.query(UnlockCode).filter_by(code="BOUND-FOR-01").one()
    assert code.redemption_count == 0


def test_user_bound_code_client_portal_resolves_owner_and_rejects_foreign(db):
    node = _make_node(db)
    owner = _make_user(db, username="bound-owner", role=UserRole.user)
    owner.access_until = _naive(_OWNER_NOW + timedelta(days=2))
    stranger = _make_user(db, username="stranger", role=UserRole.user)
    db.commit()
    _owned_client(db, node.id, owner.id, "Mira", _OWNER_NOW + timedelta(days=1))
    _owned_client(db, node.id, stranger.id, "Solo", _OWNER_NOW + timedelta(days=1))
    _user_bound_code(db, owner, owner.id, "BOUND-PORT-01")

    # Портальная ссылка клиента не передаёт user_id: владельца находит сам redeem.
    _redeem_bound_now(db, code="BOUND-PORT-01", client_name="Mira", node_id=node.id)

    db.refresh(owner)
    assert owner.access_until == _naive(_OWNER_NOW + timedelta(days=32))

    _user_bound_code(db, owner, owner.id, "BOUND-PORT-02")
    with pytest.raises(ValueError, match="другому абоненту"):
        _redeem_bound_now(db, code="BOUND-PORT-02", client_name="Solo", node_id=node.id)


def test_user_bound_code_single_redemption_per_user(db):
    node = _make_node(db)
    owner = _make_user(db, username="bound-owner", role=UserRole.user)
    owner.access_until = _naive(_OWNER_NOW + timedelta(days=2))
    db.commit()
    _owned_client(db, node.id, owner.id, "Mira", _OWNER_NOW + timedelta(days=1))
    _user_bound_code(db, owner, owner.id, "BOUND-TWICE-01")

    _redeem_bound_now(
        db, code="BOUND-TWICE-01", client_name="Mira", node_id=node.id, user_id=owner.id
    )
    with pytest.raises(ValueError, match="уже активировали"):
        _redeem_bound_now(
            db, code="BOUND-TWICE-01", client_name="Mira", node_id=node.id, user_id=owner.id
        )


def test_revoke_user_bound_codes_keeps_redeemed(db):
    user = _make_user(db, username="leaving", role=UserRole.user)
    pending = _user_bound_code(db, user, user.id, "BOUND-DEL-01")
    redeemed = _user_bound_code(db, user, user.id, "BOUND-DEL-02")
    redeemed.redemption_count = 1
    db.commit()

    revoked = revoke_user_bound_unlock_codes(db, user.id, commit=True)

    db.refresh(pending)
    db.refresh(redeemed)
    assert revoked == 1
    assert pending.revoked_at is not None
    assert redeemed.revoked_at is None


def test_purge_user_before_delete_clears_unlock_target(db):
    from app.services.user_provisioning import purge_user_before_delete

    user = _make_user(db, username="leaving", role=UserRole.user)
    successor = _make_user(db, username="successor", role=UserRole.admin)
    key = _user_bound_code(db, user, user.id, "BOUND-DEL-03")

    purge_user_before_delete(db, user, successor)
    db.commit()

    db.refresh(key)
    assert key.target_user_id is None


def test_redeem_non_owner_reconcile_failure_returns_warning_instead_of_raising(db):
    node = _make_node(db)
    admin = _make_user(db)
    _make_orphan_client_policies(db, node.id, "alice", [VpnType.openvpn], blocked=False)
    create_unlock_code(
        db,
        grant_days=7,
        protocols=["openvpn"],
        mode="single",
        max_redemptions=1,
        code_expires_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
        creator=admin,
        code="RECON-FAIL-01",
    )
    fixed_now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)

    with (
        patch("app.services.unlock_codes._now", return_value=fixed_now),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
        patch(
            "app.services.unlock_codes._reconcile_access_until",
            side_effect=RuntimeError("node down"),
        ),
        patch(
            "app.services.node_sync.policy_sync.maybe_replicate_policy_op",
            return_value={},
        ),
    ):
        result = redeem_unlock_code(
            db, code="RECON-FAIL-01", client_name="alice", node_id=node.id
        )

    assert result["grant_days"] == 7
    assert result["warnings"]
    assert "node down" in " ".join(result["warnings"])
    row = db.query(OpenVpnAccessPolicy).filter_by(node_id=node.id, client_name="alice").one()
    assert row.access_until == fixed_now.replace(tzinfo=None) + timedelta(days=7)
    assert db.query(UnlockCodeRedemption).count() == 1


def test_redeem_owner_reports_reconcile_warning(db):
    node = _make_node(db)
    owner = _make_user(db, username="owner-warn", role=UserRole.user)
    _owned_client(db, node.id, owner.id, "Alice", _OWNER_NOW + timedelta(days=2))
    _owner_code(db, owner, "OWNER-WARN-01")

    with (
        patch("app.services.unlock_codes._now", return_value=_OWNER_NOW),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
        patch(
            "app.services.user_subscription._reconcile_access_until",
            side_effect=RuntimeError("owner node down"),
        ),
        patch(
            "app.services.node_sync.policy_sync.maybe_replicate_policy_op",
            return_value={},
        ),
    ):
        result = redeem_unlock_code(
            db,
            code="OWNER-WARN-01",
            client_name="Alice",
            node_id=node.id,
            user_id=owner.id,
        )

    assert result["warnings"]
    assert "owner node down" in " ".join(result["warnings"])


def test_redeem_owner_reconcile_exception_does_not_fail_after_commit(db):
    node = _make_node(db)
    owner = _make_user(db, username="owner-warn-crash", role=UserRole.user)
    _owned_client(db, node.id, owner.id, "Alice", _OWNER_NOW + timedelta(days=2))
    _owner_code(db, owner, "OWNER-WARN-02")

    with (
        patch("app.services.unlock_codes._now", return_value=_OWNER_NOW),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
        patch(
            "app.services.user_subscription.reconcile_owned_clients_access_until",
            side_effect=RuntimeError("reconcile crashed"),
        ),
        patch(
            "app.services.node_sync.policy_sync.maybe_replicate_policy_op",
            return_value={},
        ),
    ):
        result = redeem_unlock_code(
            db,
            code="OWNER-WARN-02",
            client_name="Alice",
            node_id=node.id,
            user_id=owner.id,
        )

    assert result["grant_days"] == 30
    assert result["warnings"]
    assert "reconcile crashed" in " ".join(result["warnings"])
    assert db.query(UnlockCodeRedemption).count() == 1


def test_redeem_unlock_code_for_user_sanitizes_warnings(db):
    node = _make_node(db)
    owner = _make_user(db, username="owner-safe", role=UserRole.user)
    _owned_client(db, node.id, owner.id, "Alice", _OWNER_NOW + timedelta(days=2))
    _owned_client(db, node.id, owner.id, "Bob", _OWNER_NOW + timedelta(days=3))
    _owner_code(db, owner, "OWNER-SAFE-01")

    with (
        patch("app.services.unlock_codes._now", return_value=_OWNER_NOW),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
        patch("app.services.unlock_codes._notify_unlock_redeemed"),
        patch(
            "app.services.user_subscription.reconcile_owned_clients_access_until",
            side_effect=RuntimeError("replica-9 node down"),
        ),
        patch(
            "app.services.node_sync.policy_sync.maybe_replicate_policy_op",
            return_value={},
        ),
    ):
        result = redeem_unlock_code_for_user(db, code="OWNER-SAFE-01", user=owner)

    assert result["grant_days"] == 30
    assert result["warnings"] == [
        "Код активирован, но часть изменений не применилась — проверьте статус подключения"
    ]
    joined = " ".join(result["warnings"])
    assert "Alice" not in joined and "Bob" not in joined
    assert "replica-9" not in joined and "node down" not in joined


def test_redeem_unlock_code_for_user_tries_other_owned_configs(db):
    node_a = _make_node(db, name="node-a")
    node_b = _make_node(db, name="node-b", is_local=False)
    owner = _make_user(db, username="owner-iterate", role=UserRole.user)
    _make_configs(db, node_a.id, owner.id, "a-wg", [VpnType.wireguard])
    _make_configs(db, node_b.id, owner.id, "b-ovpn", [VpnType.openvpn])
    db.add(
        WgAccessPolicy(
            node_id=node_a.id,
            client_name="a-wg",
            expires_at=_naive(_OWNER_NOW + timedelta(days=10)),
        )
    )
    db.add(
        OpenVpnAccessPolicy(
            node_id=node_b.id,
            client_name="b-ovpn",
            access_until=_naive(_OWNER_NOW + timedelta(days=10)),
        )
    )
    db.commit()
    _owner_code(db, owner, "USER-ITER-01", days=7)

    with (
        patch("app.services.unlock_codes._now", return_value=_OWNER_NOW),
        patch("app.services.access_until.get_adapter_for_node", return_value=_adapter()),
        patch("app.services.unlock_codes._notify_unlock_redeemed"),
        patch(
            "app.services.node_sync.policy_sync.maybe_replicate_policy_op",
            return_value={},
        ),
    ):
        result = redeem_unlock_code_for_user(db, code="USER-ITER-01", user=owner)

    assert result["grant_days"] == 7
    assert result["protocols_applied"] == ["openvpn"]
    assert _ovpn_until(db, node_b.id, "b-ovpn") == _naive(_OWNER_NOW + timedelta(days=17))
    wg = db.query(WgAccessPolicy).filter_by(node_id=node_a.id, client_name="a-wg").one()
    assert wg.expires_at == _naive(_OWNER_NOW + timedelta(days=10))
    redemption = db.query(UnlockCodeRedemption).one()
    assert redemption.client_name == "b-ovpn"


def test_unlock_codes_routes_log_create_and_revoke():
    engine, Session = _make_db()
    db = Session()
    _make_node(db)
    admin = _make_user(db)
    app = FastAPI()
    app.include_router(unlock_codes_router.router, prefix="/api")

    def _override_db():
        request_db = Session()
        try:
            yield request_db
        finally:
            request_db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[require_admin] = lambda: admin
    app.dependency_overrides[unlock_codes_router.get_feature_service] = lambda: SimpleNamespace(
        is_enabled=lambda key: True
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/unlock-codes",
            json={
                "grant_days": 10,
                "protocols": ["openvpn"],
                "mode": "single",
                "max_redemptions": 1,
                "code": "LOG-CODE-01",
            },
        )
        assert created.status_code == 200
        code_id = created.json()["id"]
        revoked = client.post(f"/api/unlock-codes/{code_id}/revoke")
        assert revoked.status_code == 200

    actions = [row.action for row in db.query(UserActionLog).order_by(UserActionLog.id).all()]
    assert actions == ["unlock_code_create", "unlock_code_revoke"]
    db.close()
    engine.dispose()


def test_create_unlock_code_rejects_expiry_in_the_past(db):
    admin = _make_user(db)

    with pytest.raises(ValueError, match="в будущем"):
        create_unlock_code(
            db,
            grant_days=3,
            protocols=["openvpn"],
            mode="single",
            max_redemptions=1,
            code_expires_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
            creator=admin,
        )

    assert db.query(UnlockCode).count() == 0
