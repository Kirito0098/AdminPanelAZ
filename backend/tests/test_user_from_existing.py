from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole, VpnConfig, VpnType
from app.schemas import UserFromExistingCreate
from app.services import config_ownership


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _admin(db) -> User:
    u = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def test_assign_rejects_ha_shadow(db):
    admin = _admin(db)
    primary = VpnConfig(
        node_id=1, client_name="alice", vpn_type=VpnType.wireguard, owner_id=admin.id
    )
    db.add(primary)
    db.commit()
    db.refresh(primary)
    shadow = VpnConfig(
        node_id=2,
        client_name="alice",
        vpn_type=VpnType.wireguard,
        owner_id=admin.id,
        ha_primary_config_id=primary.id,
    )
    db.add(shadow)
    db.commit()
    db.refresh(shadow)
    new_owner = User(username="bob", password_hash="x", role=UserRole.user, is_active=True)
    db.add(new_owner)
    db.commit()
    db.refresh(new_owner)
    with pytest.raises(ValueError, match="primary"):
        config_ownership.assign_client_owner(db, config=shadow, new_owner=new_owner)


def test_create_from_existing_assigns_primaries(db, monkeypatch):
    """Exercise the router helper path if extracted; else call service used by endpoint."""
    admin = _admin(db)
    c1 = VpnConfig(node_id=1, client_name="a", vpn_type=VpnType.openvpn, owner_id=admin.id)
    # owner_id is NOT NULL on VpnConfig; use admin as prior owner (same as c1).
    c2 = VpnConfig(node_id=1, client_name="b", vpn_type=VpnType.wireguard, owner_id=admin.id)
    db.add_all([c1, c2])
    db.commit()
    db.refresh(c1)
    db.refresh(c2)

    monkeypatch.setattr(config_ownership, "revoke_client_portal_links", lambda *a, **k: 0)
    monkeypatch.setattr(config_ownership, "maybe_replicate_config_metadata", lambda *a, **k: None)

    user = config_ownership.create_user_from_existing(
        db,
        payload=UserFromExistingCreate(
            username="subscriber",
            panel_login_enabled=False,
            password=None,
            access_until=datetime(2030, 1, 1, tzinfo=timezone.utc),
            config_ids=[c1.id, c2.id],
            config_quota=5,
        ),
        actor=admin,
    )
    db.refresh(c1)
    db.refresh(c2)
    assert user.username == "subscriber"
    assert user.role == UserRole.user
    assert user.client_base_name is None
    assert user.access_until is not None
    assert c1.owner_id == user.id
    assert c2.owner_id == user.id


def test_create_from_existing_config_quota_zero_unlimited(db, monkeypatch):
    admin = _admin(db)
    cfg = VpnConfig(node_id=1, client_name="a", vpn_type=VpnType.openvpn, owner_id=admin.id)
    db.add(cfg)
    db.commit()
    db.refresh(cfg)

    monkeypatch.setattr(config_ownership, "revoke_client_portal_links", lambda *a, **k: 0)
    monkeypatch.setattr(config_ownership, "maybe_replicate_config_metadata", lambda *a, **k: None)

    user = config_ownership.create_user_from_existing(
        db,
        payload=UserFromExistingCreate(
            username="unlimited",
            panel_login_enabled=False,
            config_ids=[cfg.id],
            config_quota=0,
        ),
        actor=admin,
    )
    db.refresh(cfg)
    assert cfg.owner_id == user.id


def test_create_from_existing_pending_deletion_returns_409(db, monkeypatch):
    from app.services import user_identity_conflict

    admin = _admin(db)
    ghost = User(
        username="subscriber",
        password_hash="x",
        role=UserRole.user,
        provision_state="pending_deletion",
    )
    db.add(ghost)
    db.commit()
    ghost_id = ghost.id

    enqueued: list[tuple[int, str]] = []
    monkeypatch.setattr(
        user_identity_conflict,
        "enqueue_user_delete_cleanup",
        lambda *, user_id, actor_username: enqueued.append((user_id, actor_username)),
    )

    with pytest.raises(HTTPException) as excinfo:
        config_ownership.create_user_from_existing(
            db,
            payload=UserFromExistingCreate(
                username="subscriber",
                panel_login_enabled=False,
                config_ids=[],
            ),
            actor=admin,
        )

    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["code"] == "user_deletion_pending"
    assert enqueued == [(ghost_id, "admin")]


def _config(db, name: str, owner: User) -> VpnConfig:
    cfg = VpnConfig(node_id=1, client_name=name, vpn_type=VpnType.openvpn, owner_id=owner.id)
    db.add(cfg)
    db.commit()
    db.refresh(cfg)
    return cfg


def test_create_from_existing_rejects_taken_telegram_id(db, monkeypatch):
    admin = _admin(db)
    holder = User(
        username="holder",
        password_hash="x",
        role=UserRole.user,
        telegram_id="555000111",
    )
    db.add(holder)
    db.commit()
    cfg = _config(db, "a", admin)
    monkeypatch.setattr(config_ownership, "revoke_client_portal_links", lambda *a, **k: 0)
    monkeypatch.setattr(config_ownership, "maybe_replicate_config_metadata", lambda *a, **k: None)

    with pytest.raises(HTTPException) as excinfo:
        config_ownership.create_user_from_existing(
            db,
            payload=UserFromExistingCreate(
                username="subscriber",
                panel_login_enabled=False,
                config_ids=[cfg.id],
                telegram_id="555000111",
            ),
            actor=admin,
        )

    assert excinfo.value.status_code == 400
    assert db.query(User).filter(User.username == "subscriber").first() is None
    assert db.get(User, holder.id).telegram_id == "555000111"


def test_create_from_existing_moves_telegram_id_off_pending_deletion(db, monkeypatch):
    admin = _admin(db)
    ghost = User(
        username="old-subscriber",
        password_hash="x",
        role=UserRole.user,
        telegram_id="555000222",
        provision_state="pending_deletion",
    )
    db.add(ghost)
    db.commit()
    ghost_id = ghost.id
    cfg = _config(db, "a", admin)
    monkeypatch.setattr(config_ownership, "revoke_client_portal_links", lambda *a, **k: 0)
    monkeypatch.setattr(config_ownership, "maybe_replicate_config_metadata", lambda *a, **k: None)
    # A random password without digits (about 1 in 250) must not fail the creation.
    monkeypatch.setattr(config_ownership.secrets, "token_urlsafe", lambda _n: "onlyLettersNoDigitsHere")

    user = config_ownership.create_user_from_existing(
        db,
        payload=UserFromExistingCreate(
            username="subscriber",
            panel_login_enabled=False,
            config_ids=[cfg.id],
            telegram_id="555000222",
        ),
        actor=admin,
    )

    assert user.telegram_id == "555000222"
    db.expire_all()
    assert db.get(User, ghost_id).telegram_id is None


def test_provisioned_create_rejects_taken_telegram_id(db, monkeypatch):
    from app.routers import users as users_router
    from app.schemas import UserProvisionedCreate

    admin = _admin(db)
    db.add(
        User(username="holder", password_hash="x", role=UserRole.user, telegram_id="555000333")
    )
    db.commit()
    monkeypatch.setattr(users_router.settings, "audit_log_enabled", False)
    monkeypatch.setattr(users_router, "assert_client_base_name_valid", lambda base: base)
    monkeypatch.setattr(users_router, "assert_name_not_reserved_by_other_user", lambda *_a, **_k: None)
    monkeypatch.setattr(
        users_router, "validate_plan_nodes", lambda _db, ids: [SimpleNamespace(id=i) for i in ids]
    )
    monkeypatch.setattr(users_router, "_validate_protocols", lambda protocols: protocols)
    monkeypatch.setattr(users_router, "recompute_provision_state", lambda _db, _user: "pending")
    monkeypatch.setattr(
        users_router, "enqueue_user_provision", lambda *_a, **_k: SimpleNamespace(id="task-1")
    )
    payload = UserProvisionedCreate(
        username="petr",
        client_base_name="petr",
        node_ids=[1],
        protocols=["wireguard"],
        telegram_id="555000333",
    )

    with pytest.raises(HTTPException) as excinfo:
        users_router.create_provisioned_user(payload, SimpleNamespace(), db=db, admin=admin)

    assert excinfo.value.status_code == 400
    assert db.query(User).filter(User.username == "petr").first() is None


@pytest.mark.parametrize(
    ("previous_until", "client_until", "new_owner_until", "expected"),
    [
        (None, "technical", datetime(2030, 1, 1), datetime(2030, 1, 1)),
        (datetime(2020, 1, 1), datetime(2020, 1, 1), None, None),
        (None, datetime(2029, 5, 5), datetime(2030, 1, 1), datetime(2029, 5, 5)),
        (None, datetime(2031, 5, 5), datetime(2030, 1, 1), datetime(2030, 1, 1)),
        (None, datetime(2029, 5, 5), None, datetime(2029, 5, 5)),
    ],
)
def test_client_gets_term_and_block_of_new_owner_with_all_its_protocols(
    db, monkeypatch, previous_until, client_until, new_owner_until, expected
):
    from unittest.mock import MagicMock

    from app.models import Node, NodeStatus, OpenVpnAccessPolicy, WgAccessPolicy
    from app.services import access_until, user_blocks

    adapter = MagicMock()
    adapter.read_config_file.return_value = ""
    adapter.block_wireguard_client_runtime.return_value = {"success": True}
    adapter.unblock_wireguard_client_runtime.return_value = {"success": True}
    monkeypatch.setattr(access_until, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(user_blocks, "get_adapter_for_node", lambda _node: adapter)
    node = Node(name="n", host="h", port=9100, api_key_hash="", api_key_encrypted="", status=NodeStatus.online)
    old, new = (
        User(username=name, password_hash="x", role=UserRole.user, access_until=until)
        for name, until in (("old", previous_until), ("new", new_owner_until))
    )
    new.suspended_at = datetime(2026, 1, 1)
    db.add_all([node, old, new])
    db.flush()
    configs = [
        VpnConfig(node_id=node.id, client_name="ivan", vpn_type=vpn_type, owner_id=old.id)
        for vpn_type in (VpnType.openvpn, VpnType.wireguard)
    ]
    db.add_all(configs)
    db.flush()
    until = configs[0].created_at + timedelta(days=3650) if client_until == "technical" else client_until
    db.add_all(
        [
            OpenVpnAccessPolicy(node_id=node.id, client_name="ivan", access_until=until),
            WgAccessPolicy(node_id=node.id, client_name="ivan", expires_at=until),
        ]
    )
    db.commit()

    config_ownership.hand_over_client(db, config=configs[0], new_owner=new, actor="admin")

    ovpn = db.query(OpenVpnAccessPolicy).one()
    wg = db.query(WgAccessPolicy).one()
    assert {config.owner_id for config in configs} == {new.id}
    assert (ovpn.access_until, wg.expires_at) == (expected, expected)
    assert (ovpn.block_reason, wg.block_reason) == ("user_suspended", "user_suspended")
