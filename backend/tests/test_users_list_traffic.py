"""The user list reads traffic in a fixed number of queries, however many users it shows."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserTrafficSample, UserTrafficStatProtocol, VpnConfig, VpnType
from app.routers import users as users_router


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


@pytest.fixture(autouse=True)
def _traffic_enabled(monkeypatch):
    monkeypatch.setattr(
        users_router,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: key == "traffic_sync"),
    )


def _user(db, name: str, *, days_ago: int = 1, limit: int = 10_000) -> User:
    user = User(
        username=name,
        password_hash="x",
        role="user",
        is_active=True,
        traffic_limit_bytes=limit,
        traffic_counter_reset_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _client(db, owner: User, client_name: str, node_id: int = 1) -> VpnConfig:
    config = VpnConfig(node_id=node_id, client_name=client_name, vpn_type=VpnType.openvpn, owner_id=owner.id)
    db.add(config)
    db.commit()
    return config


def _stat(db, common_name: str, node_id: int = 1) -> None:
    db.add(
        UserTrafficStatProtocol(
            node_id=node_id,
            common_name=common_name,
            protocol_type="openvpn",
            total_received=0,
            total_sent=0,
        )
    )
    db.commit()


def _count_statements(engine, call):
    statements: list[str] = []

    def record(_conn, _cursor, statement, _params, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        result = call()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return result, statements


def _seed(db, users_count: int, *, start: int = 0) -> list[User]:
    users = [_user(db, f"user{index}", days_ago=index + 1) for index in range(start, start + users_count)]
    for user in users:
        user.traffic_used_bytes = 200
        for suffix in ("a", "b"):
            name = f"{user.username}-{suffix}"
            _client(db, user, name)
            _stat(db, name)
    return users


def test_user_list_traffic_query_count_does_not_grow_with_users(db):
    _seed(db, 2)
    engine = db.get_bind()
    users = db.query(User).order_by(User.id).all()

    (small_consumed, _), small_statements = _count_statements(
        engine, lambda: users_router._user_list_traffic(db, users)
    )
    _seed(db, 4, start=2)
    all_users = db.query(User).order_by(User.id).all()
    (large_consumed, _), large_statements = _count_statements(
        engine, lambda: users_router._user_list_traffic(db, all_users)
    )

    assert small_consumed == {u.id: 200 for u in users}
    assert len(large_consumed) == 6
    assert set(large_consumed.values()) == {200}
    assert len(small_statements) <= 5, small_statements
    assert len(large_statements) == len(small_statements), (small_statements, large_statements)
