"""Portal links: only owner/admin manage them; links die when the creator loses access."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import ClientPortalToken, Node, NodeStatus, User, UserRole, VpnConfig, VpnType
from app.routers import client_portal as portal_router
from app.routers import configs as configs_router
from app.routers import users as users_router
from app.schemas import UserUpdate, VpnConfigUpdate
from app.services import bulk_config_ops
from app.services.client_portal import revoke_creator_portal_links

ADMIN, OWNER, OTHER, ADMIN2 = 1, 2, 3, 4


@pytest.fixture()
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine)
    with make() as db:
        db.add_all(
            [
                User(id=ADMIN, username="admin", password_hash="x", role=UserRole.admin, is_active=True),
                User(id=OWNER, username="owner", password_hash="x", role=UserRole.user, is_active=True),
                User(id=OTHER, username="other", password_hash="x", role=UserRole.user, is_active=True),
                User(id=ADMIN2, username="admin2", password_hash="x", role=UserRole.admin, is_active=True),
                Node(id=1, name="local", host="127.0.0.1", is_local=True, status=NodeStatus.online),
            ]
        )
        db.commit()
    try:
        yield make
    finally:
        engine.dispose()


def _config(db, name: str, *, owner_id: int) -> VpnConfig:
    config = VpnConfig(node_id=1, client_name=name, vpn_type=VpnType.wireguard, owner_id=owner_id)
    db.add(config)
    db.commit()
    return config


def _link(db, name: str, token: str, *, creator_id: int) -> None:
    db.add(ClientPortalToken(token=token, node_id=1, client_name=name, created_by_user_id=creator_id))
    db.commit()


def _active_tokens(db) -> set[str]:
    db.expire_all()
    return {row.token for row in db.query(ClientPortalToken).filter(ClientPortalToken.revoked_at.is_(None))}


def test_view_grant_cannot_manage_portal_link(monkeypatch):
    configs = [SimpleNamespace(owner_id=OWNER, client_name="alice")]
    monkeypatch.setattr(portal_router, "_configs_for_client", lambda _db, _name: configs)
    monkeypatch.setattr("app.services.config_access.matches_user_config_grant", lambda *_a: True)

    with pytest.raises(HTTPException) as exc:
        portal_router._assert_can_manage_client(SimpleNamespace(id=OTHER, role=UserRole.user), MagicMock(), "alice")

    assert exc.value.status_code == 404
    assert exc.value.detail == "Клиент не найден"


def test_owner_and_admin_can_manage_portal_link(monkeypatch):
    configs = [SimpleNamespace(owner_id=OWNER, client_name="alice")]
    monkeypatch.setattr(portal_router, "_configs_for_client", lambda _db, _name: configs)

    portal_router._assert_can_manage_client(SimpleNamespace(id=OWNER, role=UserRole.user), MagicMock(), "alice")
    portal_router._assert_can_manage_client(SimpleNamespace(id=ADMIN, role=UserRole.admin), MagicMock(), "alice")


def test_revoke_creator_links_keeps_clients_they_still_own(factory):
    with factory() as db:
        _config(db, "alice", owner_id=OWNER)
        _config(db, "bob", owner_id=OTHER)
        _link(db, "alice", "c_alice", creator_id=OWNER)
        _link(db, "bob", "c_bob", creator_id=OWNER)

        assert revoke_creator_portal_links(db, OWNER) == 1
        db.commit()

        assert _active_tokens(db) == {"c_alice"}


def _stub_update_config(monkeypatch, config) -> None:
    for name in (
        "require_ha_primary_for_client_ops",
        "maybe_replicate_config_metadata",
        "_to_response",
        "_viewer_visibility_policy",
        "resolve_openvpn_group_for_user",
        "_local_ip_for_config",
    ):
        monkeypatch.setattr(configs_router, name, lambda *_a, **_k: None)
    monkeypatch.setattr(configs_router, "get_active_node", lambda _db: SimpleNamespace(id=1, name="local"))
    monkeypatch.setattr(configs_router, "_get_config_for_active_node", lambda _db, _id: config)


def test_update_config_owner_change_revokes_all_client_links(factory, monkeypatch):
    with factory() as db:
        alice = _config(db, "alice", owner_id=OWNER)
        _config(db, "bob", owner_id=OWNER)
        _link(db, "alice", "c_alice", creator_id=ADMIN)
        _link(db, "bob", "c_bob", creator_id=OWNER)
        _stub_update_config(monkeypatch, alice)

        configs_router.update_config(alice.id, VpnConfigUpdate(owner_id=OTHER), db, db.get(User, ADMIN))

        assert _active_tokens(db) == {"c_bob"}


def test_update_config_same_owner_keeps_links(factory, monkeypatch):
    with factory() as db:
        alice = _config(db, "alice", owner_id=OWNER)
        _link(db, "alice", "c_alice", creator_id=ADMIN)
        _stub_update_config(monkeypatch, alice)

        configs_router.update_config(alice.id, VpnConfigUpdate(owner_id=OWNER), db, db.get(User, ADMIN))

        assert _active_tokens(db) == {"c_alice"}


def test_bulk_change_owner_revokes_all_client_links(factory, monkeypatch):
    with factory() as db:
        config_id = _config(db, "alice", owner_id=OWNER).id
        _link(db, "alice", "c_alice", creator_id=ADMIN)
    monkeypatch.setattr(bulk_config_ops, "SessionLocal", factory)
    monkeypatch.setattr(bulk_config_ops, "maybe_replicate_config_metadata", lambda *_a, **_k: None)

    result = bulk_config_ops._run_single_op(
        operation="change_owner",
        config_id=config_id,
        node_id=1,
        block_days=0,
        renew_cert_days=0,
        owner_id=OTHER,
        actor_username="admin",
    )

    assert result["ok"] is True
    with factory() as db:
        assert _active_tokens(db) == set()


def test_demoted_admin_loses_links_to_foreign_clients(factory, monkeypatch):
    monkeypatch.setattr(users_router.settings, "audit_log_enabled", False)
    with factory() as db:
        _config(db, "alice", owner_id=OWNER)
        _config(db, "dave", owner_id=ADMIN2)
        _link(db, "alice", "c_alice", creator_id=ADMIN2)
        _link(db, "dave", "c_dave", creator_id=ADMIN2)

        users_router.update_user(
            ADMIN2, UserUpdate(role=UserRole.user), MagicMock(), db=db, current_user=db.get(User, ADMIN)
        )

        assert _active_tokens(db) == {"c_dave"}


def _stub_delete_user(monkeypatch) -> None:
    monkeypatch.setattr(users_router.settings, "audit_log_enabled", False)
    monkeypatch.setattr(users_router.admin_notify_service, "send_user_delete", lambda *_a, **_k: None)


def test_deleted_user_links_are_revoked(factory, monkeypatch):
    _stub_delete_user(monkeypatch)
    with factory() as db:
        _config(db, "alice", owner_id=OWNER)
        _link(db, "alice", "c_alice", creator_id=OWNER)

        users_router.delete_user(
            OWNER, MagicMock(), delete_configs=False, db=db, current_user=db.get(User, ADMIN)
        )

        assert _active_tokens(db) == set()


def test_deleted_admin_links_survive(factory, monkeypatch):
    _stub_delete_user(monkeypatch)
    with factory() as db:
        _config(db, "alice", owner_id=OWNER)
        _config(db, "dave", owner_id=ADMIN2)
        _link(db, "alice", "c_alice", creator_id=ADMIN2)
        _link(db, "dave", "c_dave", creator_id=ADMIN2)

        users_router.delete_user(
            ADMIN2, MagicMock(), delete_configs=False, db=db, current_user=db.get(User, ADMIN)
        )

        assert _active_tokens(db) == {"c_alice", "c_dave"}


def test_owner_without_manage_flag_keeps_portal_access(factory, monkeypatch):
    configs = [SimpleNamespace(owner_id=OWNER, client_name="alice")]
    monkeypatch.setattr(portal_router, "_configs_for_client", lambda _db, _name: configs)
    owner = SimpleNamespace(id=OWNER, role=UserRole.user, can_manage_configs=False)

    portal_router._assert_can_manage_client(owner, MagicMock(), "alice")

    with factory() as db:
        _config(db, "alice", owner_id=OWNER)
        _link(db, "alice", "c_alice", creator_id=OWNER)
        db.get(User, OWNER).can_manage_configs = False
        db.commit()

        assert revoke_creator_portal_links(db, OWNER, keep_accessible=True) == 0
        db.commit()

        assert _active_tokens(db) == {"c_alice"}


def _aged_link(db, token: str, *, days_old: int) -> ClientPortalToken:
    from datetime import datetime, timedelta, timezone

    row = ClientPortalToken(
        token=token,
        node_id=1,
        client_name="alice",
        created_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days_old),
    )
    db.add(row)
    db.commit()
    return row


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def test_fresh_client_link_resolves(factory):
    from app.services.client_portal import get_valid_portal_token

    with factory() as db:
        _aged_link(db, "c_fresh", days_old=1)

        resolved = get_valid_portal_token(db, "c_fresh")

    assert resolved.kind == "client"


def test_expired_client_link_is_indistinguishable_from_unknown(factory):
    from app.services.client_portal import get_valid_portal_token

    with factory() as db:
        _aged_link(db, "c_old", days_old=31)

        with pytest.raises(HTTPException) as exc:
            get_valid_portal_token(db, "c_old")
        with pytest.raises(HTTPException) as unknown:
            get_valid_portal_token(db, "c_missing")

    assert exc.value.status_code == 404
    assert unknown.value.status_code == 404
    assert exc.value.detail == unknown.value.detail == "Ссылка недействительна"


def test_revoked_client_link_is_indistinguishable_from_unknown(factory):
    from app.services.client_portal import get_valid_portal_token

    with factory() as db:
        _aged_link(db, "c_revoked", days_old=1).revoked_at = _utc_now()
        db.commit()

        with pytest.raises(HTTPException) as revoked:
            get_valid_portal_token(db, "c_revoked")
        with pytest.raises(HTTPException) as unknown:
            get_valid_portal_token(db, "c_missing")

    assert revoked.value.status_code == unknown.value.status_code == 404
    assert revoked.value.detail == unknown.value.detail == "Ссылка недействительна"


def test_zero_ttl_makes_client_link_permanent(factory):
    from app.models import AppSetting
    from app.services.client_portal import get_valid_portal_token

    with factory() as db:
        db.add(AppSetting(key="portal_link_ttl_days", value="0"))
        db.commit()
        _aged_link(db, "c_old", days_old=400)

        resolved = get_valid_portal_token(db, "c_old")

    assert resolved.kind == "client"


def test_portal_link_ttl_normalization():
    from app.services.portal_link_settings import normalize_portal_link_ttl_days

    assert normalize_portal_link_ttl_days("45") == 45
    assert normalize_portal_link_ttl_days(0) == 0
    assert normalize_portal_link_ttl_days("-5") == 30
    assert normalize_portal_link_ttl_days("garbage") == 30
    assert normalize_portal_link_ttl_days("99999") == 3650


def test_create_client_link_rotates_expired_link(factory):
    from app.models import AppSetting
    from app.services.client_portal import get_or_create_portal_token

    with factory() as db:
        db.add(AppSetting(key="portal_link_ttl_days", value="30"))
        db.commit()
        _config(db, "alice", owner_id=OWNER)
        _aged_link(db, "c_old", days_old=31)

        rotated = get_or_create_portal_token(db, client_name="alice")
        again = get_or_create_portal_token(db, client_name="alice")

        assert rotated.token != "c_old"
        assert again.token == rotated.token
        db.expire_all()
        old_row = db.query(ClientPortalToken).filter_by(token="c_old").one()
        assert old_row.revoked_at is not None


def test_create_user_link_rotates_expired_link(factory):
    from datetime import datetime, timedelta, timezone

    from app.models import AppSetting, UserPortalToken
    from app.services.client_portal import get_or_create_user_portal_token

    with factory() as db:
        db.add(AppSetting(key="portal_link_ttl_days", value="30"))
        old_created = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=31)
        db.add(UserPortalToken(token="u_old", user_id=OWNER, created_at=old_created))
        db.commit()

        rotated = get_or_create_user_portal_token(db, user_id=OWNER)
        again = get_or_create_user_portal_token(db, user_id=OWNER)

        assert rotated.token != "u_old"
        assert again.token == rotated.token
        db.expire_all()
        old_row = db.query(UserPortalToken).filter_by(token="u_old").one()
        assert old_row.revoked_at is not None
