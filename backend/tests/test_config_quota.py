"""config_quota cannot be set below the plan size, so restarts never rewrite it (core-01-F7).

`_migrate_config_quota_floor` raises an explicit quota to the number of plan names on
*every* startup. An admin could set quota 2 for a 3-name plan through PATCH /users/{id};
the next restart changed the admin's choice to 3 and the subscriber created a third
config. The write paths now reject the impossible value instead of letting a migration
silently "fix" it later.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app import database as database_module
from app.database import Base
from app.models import User, UserRole
from app.routers import users as users_router
from app.schemas import UserProvisionedCreate, UserUpdate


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


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "PATCH",
            "path": "/api/users/1",
            "headers": [],
            "scheme": "https",
            "server": ("panel.example", 443),
            "client": ("127.0.0.1", 0),
        }
    )


def _admin(db) -> User:
    user = User(
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _subscriber(db, *, indexes: list[int], quota: int | None) -> User:
    user = User(
        username="ivan",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        panel_login_enabled=False,
        client_base_name="ivan",
        plan_config_indexes=json.dumps(indexes),
        desired_protocols=json.dumps(["wireguard"]),
        config_quota=quota,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture(autouse=True)
def _stubs(db, monkeypatch):
    monkeypatch.setattr(users_router.settings, "audit_log_enabled", False)
    monkeypatch.setattr(users_router, "assert_client_base_name_valid", lambda base: base)
    monkeypatch.setattr(users_router, "assert_name_not_reserved_by_other_user", lambda *_a, **_k: None)
    monkeypatch.setattr(users_router, "validate_plan_nodes", lambda _db, ids: [SimpleNamespace(id=i) for i in ids])
    monkeypatch.setattr(users_router, "_validate_protocols", lambda protocols: protocols)


def test_update_rejects_quota_below_plan_size(db):
    admin = _admin(db)
    subscriber = _subscriber(db, indexes=[1, 2, 3], quota=3)

    with pytest.raises(HTTPException) as exc:
        users_router.update_user(
            subscriber.id,
            UserUpdate(config_quota=2),
            _request(),
            db=db,
            current_user=admin,
        )

    assert exc.value.status_code == 400
    assert "план" in exc.value.detail.lower()
    db.expire_all()
    assert db.get(User, subscriber.id).config_quota == 3


def test_update_accepts_quota_equal_to_plan_and_unlimited(db):
    admin = _admin(db)
    subscriber = _subscriber(db, indexes=[1, 2, 3], quota=3)

    response = users_router.update_user(
        subscriber.id,
        UserUpdate(config_quota=5),
        _request(),
        db=db,
        current_user=admin,
    )
    assert response.config_quota == 5

    response = users_router.update_user(
        subscriber.id,
        UserUpdate(config_quota=0),
        _request(),
        db=db,
        current_user=admin,
    )
    assert response.config_quota == 0


def test_provisioned_create_rejects_quota_below_config_count(db, monkeypatch):
    admin = _admin(db)
    monkeypatch.setattr(users_router, "enqueue_user_provision", lambda *_a, **_k: SimpleNamespace(id="t1"))
    monkeypatch.setattr(users_router, "recompute_provision_state", lambda _db, _user: "pending")
    payload = UserProvisionedCreate(
        username="petr",
        client_base_name="petr",
        node_ids=[1],
        protocols=["wireguard"],
        config_count=3,
        config_quota=1,
        panel_login_enabled=False,
    )

    with pytest.raises(HTTPException) as exc:
        users_router.create_provisioned_user(
            payload, SimpleNamespace(), db=db, admin=admin
        )

    assert exc.value.status_code == 400
    assert "план" in exc.value.detail.lower()
    assert db.query(User).filter(User.username == "petr").first() is None


def test_quota_floor_migration_keeps_admin_quota_equal_to_plan(db, monkeypatch):
    _subscriber(db, indexes=[1, 2, 3], quota=3)
    engine = db.get_bind()
    monkeypatch.setattr(database_module, "engine", engine)

    database_module._migrate_config_quota_floor()

    db.expire_all()
    stored = db.query(User).filter(User.username == "ivan").one()
    assert stored.config_quota == 3
    assert db.execute(text("SELECT COUNT(*) FROM users")).scalar() == 1
