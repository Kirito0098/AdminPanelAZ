from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_current_user
from app.database import Base, get_db
from app.models import User, UserRole
from app.routers import users
from app.schemas import ApproveRequest, UserFromExistingCreate, UserProvisionedCreate, UserUpdate
from app.services.user_subscription import resolve_access_until_input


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


def _user(db, username: str, *, role: UserRole = UserRole.user, timezone: str = "") -> User:
    user = User(
        username=username,
        password_hash="x",
        role=role,
        is_active=True,
        timezone=timezone,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _api(db, actor: User) -> TestClient:
    app = FastAPI()
    app.include_router(users.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    return TestClient(app)


@pytest.mark.parametrize(
    "build",
    [
        lambda: UserUpdate(access_until="2026-12-31").access_until,
        lambda: UserFromExistingCreate(username="ivan", access_until="2026-12-31").access_until,
        lambda: UserProvisionedCreate(
            username="ivan", node_ids=[1], protocols=["openvpn"], access_until="2026-12-31"
        ).access_until,
        lambda: ApproveRequest(access_until="2026-12-31").access_until,
    ],
    ids=["user_update", "from_existing", "provisioned", "approve_request"],
)
def test_date_only_input_keeps_the_calendar_date(build):
    value = build()
    assert isinstance(value, date)
    assert not isinstance(value, datetime)


def test_date_only_datetime_with_time_is_still_a_datetime():
    value = UserUpdate(access_until="2026-12-31T23:59:59+03:00").access_until
    assert isinstance(value, datetime)


def test_end_of_day_uses_panel_timezone():
    resolved = resolve_access_until_input(date(2026, 12, 31), "Europe/Moscow")
    assert resolved == datetime(2026, 12, 31, 20, 59, 59, 999999)


def test_end_of_day_falls_back_to_utc_without_a_panel_zone():
    resolved = resolve_access_until_input(date(2026, 12, 31), "")
    assert resolved == datetime(2026, 12, 31, 23, 59, 59, 999999)
    assert resolve_access_until_input(date(2026, 12, 31), "Not/AZone") == datetime(
        2026, 12, 31, 23, 59, 59, 999999
    )


def test_explicit_datetime_is_normalized_to_naive_utc():
    resolved = resolve_access_until_input(
        datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone(timedelta(hours=3))),
        "Europe/Moscow",
    )
    assert resolved == datetime(2026, 12, 31, 20, 59, 59)


def test_patch_date_only_is_end_of_day_in_the_actor_timezone(db):
    admin = _user(db, "admin", role=UserRole.admin, timezone="Europe/Moscow")
    target = _user(db, "ivan")

    response = _api(db, admin).patch(f"/api/users/{target.id}", json={"access_until": "2026-12-31"})

    assert response.status_code == 200, response.text
    db.refresh(target)
    assert target.access_until == datetime(2026, 12, 31, 20, 59, 59, 999999)
    assert response.json()["access_until"] == "2026-12-31T20:59:59.999999"
