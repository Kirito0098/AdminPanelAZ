"""A user portal link works only while its user is active and does not reveal the internal user id."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserPortalToken, UserRole
from app.services import client_portal as portal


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


def _user_link(db, *, active: bool) -> UserPortalToken:
    user = User(username="bob", password_hash="x", role=UserRole.user, is_active=active)
    db.add(user)
    db.commit()
    row = UserPortalToken(token="u_link", user_id=user.id)
    db.add(row)
    db.commit()
    return row


def test_link_of_active_user_resolves(db):
    row = _user_link(db, active=True)

    resolved = portal.get_valid_portal_token(db, "u_link")

    assert resolved.kind == "user" and resolved.user_row.id == row.id


def test_link_of_deactivated_user_is_indistinguishable_from_unknown(db):
    _user_link(db, active=False)

    with pytest.raises(HTTPException) as exc:
        portal.get_valid_portal_token(db, "u_link")
    with pytest.raises(HTTPException) as unknown:
        portal.get_valid_portal_token(db, "u_missing")

    assert exc.value.status_code == unknown.value.status_code == 404
    assert exc.value.detail == unknown.value.detail == "Ссылка недействительна"


def test_user_portal_payload_has_no_user_id(db):
    row = _user_link(db, active=True)

    with patch("app.services.client_portal.resolve_portal_base_url", return_value="https://sub.example.com"):
        payload = portal.build_user_portal_payload(db, row)

    assert payload["kind"] == "user"
    assert "user_id" not in payload


def test_user_link_outlives_the_link_term(db):
    from datetime import datetime, timedelta, timezone

    row = _user_link(db, active=True)
    row.created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=400)
    db.commit()

    assert portal.get_valid_portal_token(db, "u_link").kind == "user"
    assert portal.get_or_create_user_portal_token(db, user_id=row.user_id).token == "u_link"


def _subscriber_with_config(db, *, node_status) -> UserPortalToken:
    from app.models import Node, VpnConfig, VpnType

    row = _user_link(db, active=True)
    db.add(Node(id=1, name="n", host="h", is_local=True, status=node_status))
    db.add(VpnConfig(node_id=1, client_name="bob", vpn_type=VpnType.openvpn, owner_id=row.user_id))
    db.commit()
    return row


def test_expired_subscription_is_shown_without_servers(db):
    from datetime import datetime

    from app.models import NodeStatus

    row = _subscriber_with_config(db, node_status=NodeStatus.offline)
    db.get(User, row.user_id).access_until = datetime(2026, 1, 1)
    db.commit()

    with patch("app.services.client_portal.resolve_portal_base_url", return_value="https://sub.example.com"):
        payload = portal.build_user_portal_payload(db, row)

    assert payload["servers_unavailable"] is True
    assert (payload["access"]["status"], payload["access"]["expires_at"]) == ("expired", "2026-01-01T00:00:00Z")


def test_download_from_an_unavailable_server_is_503(db):
    from app.models import NodeStatus

    _subscriber_with_config(db, node_status=NodeStatus.offline)

    with pytest.raises(HTTPException) as exc:
        portal.read_portal_profile(db, portal.get_valid_portal_token(db, "u_link"), file_id="f_x")

    assert exc.value.status_code == 503


def test_client_link_needs_every_protocol_of_the_name(db):
    from app.models import ClientPortalToken, NodeStatus, VpnConfig, VpnType

    row = _subscriber_with_config(db, node_status=NodeStatus.online)
    db.add(ClientPortalToken(token="c_link", node_id=1, client_name="bob", created_by_user_id=row.user_id))
    db.commit()
    assert portal.get_valid_portal_token(db, "c_link").kind == "client"

    db.add(User(id=50, username="eve", password_hash="x", role=UserRole.user, is_active=True))
    db.flush()
    db.add(VpnConfig(node_id=1, client_name="bob", vpn_type=VpnType.wireguard, owner_id=50))
    db.commit()

    with pytest.raises(HTTPException) as exc:
        portal.get_valid_portal_token(db, "c_link")
    assert exc.value.status_code == 404
