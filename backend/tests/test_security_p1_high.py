"""2.27.2 security audit, package 1 (high): Telegram re-link bypass, name collisions, D3 via templates."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app import database
from app.database import Base
from app.models import (
    AdminPanelNotification,
    AppSetting,
    ClientPortalToken,
    Node,
    NodeStatus,
    TelegramWidget,
    User,
    UserPortalToken,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.routers import auth as auth_router
from app.routers import client_templates as templates_router
from app.schemas import ClientTemplateApplyRequest
from app.services import client_portal, client_templates, config_csv_ops
from app.services.client_names import validate_new_client_name
from app.services.telegram_widgets import portal as portal_widget


@pytest.fixture()
def engine(monkeypatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    monkeypatch.setattr(database, "engine", eng)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture()
def db(engine):
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _user(db, username, *, role=UserRole.user, telegram_id=None, **extra) -> User:
    row = User(username=username, password_hash="x", role=role, is_active=True, telegram_id=telegram_id, **extra)
    db.add(row)
    db.commit()
    return row


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/auth/telegram",
            "headers": [],
            "client": ("10.0.0.7", 50000),
            "query_string": b"",
        }
    )


# --- SEC-auth-F1 -----------------------------------------------------------------------------


def test_resolver_does_not_fall_back_to_tg_username(db):
    unlinked = _user(db, "tg_777")
    assert auth_router._resolve_user_by_telegram_id(db, "777") is None
    db.refresh(unlinked)
    assert unlinked.telegram_id is None


def test_resolver_ignores_tg_username_linked_to_another_telegram(db):
    _user(db, "tg_777", telegram_id="888")
    assert auth_router._resolve_user_by_telegram_id(db, "777") is None


def test_resolver_finds_user_by_telegram_id(db):
    row = _user(db, "alice", telegram_id="777")
    assert auth_router._resolve_user_by_telegram_id(db, "777").id == row.id


def _telegram_backfill_state(engine):
    with sessionmaker(bind=engine)() as session:
        ids = {u.username: u.telegram_id for u in session.query(User)}
        marker = session.query(AppSetting).filter(AppSetting.key == database._USER_TELEGRAM_BACKFILL_MARKER).first()
    return ids, marker


def test_telegram_backfill_is_one_shot_and_conflict_safe(engine, db):
    _user(db, "tg_555")
    _user(db, "tg_556")
    _user(db, "owner556", telegram_id="556")

    database._migrate_user_telegram_backfill()

    ids, marker = _telegram_backfill_state(engine)
    assert ids["tg_555"] == "555"
    assert ids["tg_556"] is None  # id already taken by another account: skipped, no crash
    assert marker is not None and marker.value == "1"

    # Admin unlinks Telegram; the next startup must not give it back.
    db.query(User).filter(User.username == "tg_555").update({"telegram_id": None})
    db.commit()
    database._migrate_user_telegram_backfill()
    ids, _ = _telegram_backfill_state(engine)
    assert ids["tg_555"] is None


# --- SEC-auth-F11 ----------------------------------------------------------------------------


def test_telegram_login_rejects_inactive_user(db, monkeypatch):
    row = _user(db, "off", telegram_id="321")
    row.is_active = False
    db.commit()
    sent = []
    monkeypatch.setattr(auth_router.admin_notify_service, "send_login_success", lambda *a, **k: sent.append(1))
    monkeypatch.setattr(auth_router.admin_notify_service, "send_tg_login_unlinked", lambda *a, **k: None)

    with pytest.raises(HTTPException) as exc:
        auth_router._complete_telegram_login(db, _request(), "321")

    assert exc.value.status_code == 401
    assert not sent


# --- SEC-telegram-F1 -------------------------------------------------------------------------


def _portal_query(db, row):
    return asyncio.run(portal_widget.handle_query(db, row, {"id": "q1", "data": "r"}, bot_token=""))


@pytest.fixture()
def portal_enabled(monkeypatch):
    monkeypatch.setattr(portal_widget, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _n: True))


def test_stale_portal_card_does_not_touch_previous_account(db, portal_enabled):
    old_owner = _user(db, "old")  # Telegram was unlinked from this account
    _user(db, "new", telegram_id="T1")
    row = TelegramWidget(chat_id="T1", message_id=1, telegram_id="T1", kind="portal", ref_id=old_owner.id)
    db.add(row)
    db.commit()

    _portal_query(db, row)

    assert db.query(UserPortalToken).count() == 0


def test_portal_card_still_serves_its_current_owner(db, portal_enabled):
    owner = _user(db, "owner", telegram_id="T2")
    row = TelegramWidget(chat_id="T2", message_id=1, telegram_id="T2", kind="portal", ref_id=owner.id)
    db.add(row)
    db.commit()

    _portal_query(db, row)

    assert db.query(UserPortalToken).filter(UserPortalToken.user_id == owner.id).count() == 1


# --- SEC-portal-F1 ---------------------------------------------------------------------------


def _node(db):
    db.add(Node(id=1, name="local", host="127.0.0.1", is_local=True, status=NodeStatus.online))
    db.commit()


def _cfg(db, name, owner_id, vpn_type=VpnType.wireguard, node_id=1):
    row = VpnConfig(node_id=node_id, client_name=name, vpn_type=vpn_type, owner_id=owner_id)
    db.add(row)
    db.commit()
    return row


def test_new_name_rejected_when_other_owner_holds_it(db):
    _node(db)
    a = _user(db, "a")
    b = _user(db, "b")
    _cfg(db, "alice", a.id, VpnType.openvpn)

    with pytest.raises(ValueError):
        validate_new_client_name(db, node_id=1, client_name="alice", owner_id=b.id)


def test_same_owner_may_reuse_name_for_another_protocol(db):
    _node(db)
    a = _user(db, "a")
    _cfg(db, "alice", a.id, VpnType.openvpn)

    validate_new_client_name(db, node_id=1, client_name="alice", owner_id=a.id)


def test_orphaned_link_revoked_when_only_foreign_same_name_remains(db):
    _node(db)
    a = _user(db, "a")
    b = _user(db, "b")
    mine = _cfg(db, "alice", a.id, VpnType.openvpn)
    _cfg(db, "alice", b.id, VpnType.wireguard)  # legacy collision
    db.add(ClientPortalToken(token="c_x", node_id=1, client_name="alice"))
    db.commit()

    client_portal._revoke_orphaned_client_portal_links(db, mine)
    db.commit()

    assert db.query(ClientPortalToken).one().revoked_at is not None


def test_template_and_csv_pass_owner_to_name_validation(db, monkeypatch):
    seen = []

    def spy(_db, *, node_id, client_name, owner_id=None):
        seen.append(owner_id)
        raise ValueError("stop")

    monkeypatch.setattr(client_templates, "validate_new_client_name", spy)
    monkeypatch.setattr(config_csv_ops, "validate_new_client_name", spy)
    monkeypatch.setattr(client_templates, "get_active_node", lambda _db: SimpleNamespace(id=1))
    monkeypatch.setattr(client_templates, "require_vpn_type", lambda *a, **k: None)
    template = SimpleNamespace(vpn_type=VpnType.wireguard, node_id=1)
    with pytest.raises(ValueError):
        client_templates.apply_template(
            db, template, client_name="x", owner_id=42, actor=SimpleNamespace(role=UserRole.admin, id=1),
            feature_service=None,
        )
    result = config_csv_ops._import_single_row(
        db,
        row={"client_name": "x", "vpn_type": "wireguard", "owner_username": "u7", "_line": "2"},
        node_id=1,
        default_owner_id=5,
        owner_by_username={"u7": 7},
        actor_username="admin",
    )
    assert not result["ok"]
    assert seen == [42, 7]


def test_ambiguous_portal_links_revoked_once_with_bell(engine, db):
    _node(db)
    a = _user(db, "a")
    b = _user(db, "b")
    _cfg(db, "alice", a.id, VpnType.openvpn)
    _cfg(db, "Alice", b.id, VpnType.wireguard)
    _cfg(db, "bob", a.id, VpnType.openvpn)
    _cfg(db, "bob", a.id, VpnType.wireguard)  # same owner: not ambiguous
    db.add_all(
        [
            ClientPortalToken(token="c_alice", node_id=1, client_name="alice"),
            ClientPortalToken(token="c_Alice", node_id=1, client_name="Alice"),
            ClientPortalToken(token="c_bob", node_id=1, client_name="bob"),
        ]
    )
    db.commit()

    database._migrate_revoke_ambiguous_client_portal_links()
    database._migrate_revoke_ambiguous_client_portal_links()

    db.expire_all()
    active = {t.token for t in db.query(ClientPortalToken).filter(ClientPortalToken.revoked_at.is_(None))}
    assert active == {"c_bob"}
    assert db.query(AdminPanelNotification).count() == 1
    assert db.query(AppSetting).filter(AppSetting.key == database._PORTAL_AMBIGUOUS_NAMES_MARKER).count() == 1


# --- SEC-authz-F6 ----------------------------------------------------------------------------


def test_plan_user_cannot_create_config_through_template(db, monkeypatch):
    planned = _user(db, "planned", client_base_name="planned", can_create_configs=True)
    template = SimpleNamespace(vpn_type=VpnType.wireguard, node_id=1)
    monkeypatch.setattr(templates_router, "get_template", lambda *_a: template)
    monkeypatch.setattr(templates_router, "_active_node_id", lambda _db: 1)
    monkeypatch.setattr(
        templates_router, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _n: True)
    )
    called = []
    monkeypatch.setattr(templates_router, "apply_template", lambda *a, **k: called.append(1))

    with pytest.raises(HTTPException) as exc:
        templates_router.apply_client_template(
            1, ClientTemplateApplyRequest(client_name="free"), _request(), db=db, current_user=planned
        )

    assert exc.value.status_code == 403
    assert not called
