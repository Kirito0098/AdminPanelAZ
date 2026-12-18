"""User stats: summary must expose period RX/TX separately from all-time totals."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_current_user, require_admin
from app.database import Base, get_db
from app.models import (
    Node,
    NodeStatus,
    User,
    UserRole,
    UserTrafficSample,
    UserTrafficStatProtocol,
    VpnConfig,
    VpnType,
)
from app.routers import users as users_router


@pytest.fixture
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


def test_user_stats_totals_split_period_and_all_time(db):
    admin = User(
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
    )
    node = Node(
        name="node-1",
        host="127.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        status=NodeStatus.online,
        is_local=True,
        node_metadata="{}",
    )
    db.add_all([admin, node])
    db.commit()
    db.refresh(admin)
    db.refresh(node)
    user = User(
        username="alice",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        panel_login_enabled=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    db.add(
        VpnConfig(
            node_id=node.id,
            client_name="alice",
            vpn_type=VpnType.openvpn,
            owner_id=user.id,
        )
    )
    gb = 1024**3
    db.add(
        UserTrafficStatProtocol(
            node_id=node.id,
            common_name="alice",
            protocol_type="openvpn",
            total_received=40 * gb,
            total_sent=10 * gb,
            total_sessions=7,
        )
    )
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add_all(
        [
            UserTrafficSample(
                node_id=node.id,
                common_name="alice",
                protocol_type="openvpn",
                delta_received=3 * gb,
                delta_sent=2 * gb,
                created_at=now - timedelta(days=1),
            ),
            UserTrafficSample(
                node_id=node.id,
                common_name="alice",
                protocol_type="openvpn",
                delta_received=100 * gb,
                delta_sent=100 * gb,
                created_at=now - timedelta(days=60),
            ),
        ]
    )
    db.commit()

    app = FastAPI()
    app.include_router(users_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    app.dependency_overrides[get_current_user] = lambda: admin
    response = TestClient(app).get(f"/api/users/{user.id}/stats?days=30")

    assert response.status_code == 200, response.text
    data = response.json()
    totals = data["totals"]
    assert totals["received"] == 40 * gb
    assert totals["sent"] == 10 * gb
    assert totals["bytes"] == 50 * gb
    assert totals["period_received"] == 3 * gb
    assert totals["period_sent"] == 2 * gb
    assert totals["period_bytes"] == 5 * gb
    row = data["rows"][0]
    assert row["period_received"] == 3 * gb
    assert row["period_sent"] == 2 * gb
    assert row["period_bytes"] == 5 * gb
