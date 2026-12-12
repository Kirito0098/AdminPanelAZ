"""UserResponse.visible_vpn_profiles uses the same parser as the users list (core-06-F4).

The list endpoint normalized the stored policy through the service
(`normalize_policy(strict=False)`: drop unknown keys/values), while the schema
validator returned whatever JSON parsed to a dict — the same user had two different
`visible_vpn_profiles` shapes depending on the endpoint.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.schemas import UserResponse
from app.services.vpn_profile_visibility import parse_user_visible_vpn_profiles

STORED_POLICY = json.dumps(
    {
        "routes": ["az", "bogus"],
        "protocols": ["openvpn", "OpenVPN", "nope"],
        "openvpn_groups": ["udp_tcp", "weird"],
        "awg2_tunnel_only": True,
        "extra_key": 1,
    }
)


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _user(db, policy: str | None, username: str = "ivan") -> User:
    user = User(
        username=username,
        password_hash="x",
        role=UserRole.user,
        visible_vpn_profiles=policy,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_response_policy_matches_service_parser(db):
    response = UserResponse.model_validate(_user(db, STORED_POLICY))

    assert response.visible_vpn_profiles == parse_user_visible_vpn_profiles(STORED_POLICY)
    assert response.visible_vpn_profiles == {
        "routes": ["az"],
        "protocols": ["openvpn"],
        "openvpn_groups": ["udp_tcp"],
        "awg2_tunnel_only": True,
    }


def test_response_policy_for_dict_input_matches_service_parser(db):
    payload = {"routes": ["vpn"], "protocols": ["wireguard"], "openvpn_groups": []}

    response = UserResponse.model_validate(_user(db, json.dumps(payload)))

    assert response.visible_vpn_profiles == parse_user_visible_vpn_profiles(json.dumps(payload))


def test_response_policy_empty_stays_none(db):
    assert UserResponse.model_validate(_user(db, None)).visible_vpn_profiles is None
    assert (
        UserResponse.model_validate(_user(db, "", username="ivan-empty")).visible_vpn_profiles
        is None
    )


def test_broken_policy_reads_as_default_like_the_service(db):
    broken = "{not json"

    response = UserResponse.model_validate(_user(db, broken))

    assert response.visible_vpn_profiles == parse_user_visible_vpn_profiles(broken)
    assert response.visible_vpn_profiles is not None
