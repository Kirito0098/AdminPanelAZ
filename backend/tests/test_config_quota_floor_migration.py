"""`_migrate_config_quota_floor` — строго один прогон за маркером (core-01-F7).

Миграция поднимала явную `users.config_quota` до числа имён плана на каждом
старте, то есть возвращала сознательно выставленную админом квоту после любого
рестарта/обновления. Теперь это одноразовый backfill: маркер в `app_settings`
пишется в той же транзакции, повторный старт квоту не трогает.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database as database_module
from app.database import Base
from app.models import User, UserRole

MARKER = "migration_config_quota_floor_done"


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


def _subscriber(db, username: str, *, indexes: list[int], quota: int) -> User:
    user = User(
        username=username,
        password_hash="x",
        role=UserRole.user,
        client_base_name=username,
        plan_config_indexes=json.dumps(indexes),
        config_quota=quota,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _quota(db, username: str) -> int:
    db.expire_all()
    return db.query(User).filter(User.username == username).one().config_quota


def test_first_run_raises_quota_and_writes_marker(db, monkeypatch):
    _subscriber(db, "ivan", indexes=[1, 2, 3], quota=2)
    monkeypatch.setattr(database_module, "engine", db.get_bind())

    database_module._migrate_config_quota_floor()

    assert _quota(db, "ivan") == 3
    assert db.execute(text("SELECT value FROM app_settings WHERE key = :key"), {"key": MARKER}).scalar() == "1"


def test_second_run_does_not_touch_admin_quota(db, monkeypatch):
    _subscriber(db, "ivan", indexes=[1, 2, 3], quota=2)
    monkeypatch.setattr(database_module, "engine", db.get_bind())
    database_module._migrate_config_quota_floor()

    db.execute(text("UPDATE users SET config_quota = 2 WHERE username = 'ivan'"))
    db.commit()
    database_module._migrate_config_quota_floor()

    assert _quota(db, "ivan") == 2


def test_new_user_after_marker_is_not_rewritten(db, monkeypatch):
    _subscriber(db, "ivan", indexes=[1, 2, 3], quota=3)
    monkeypatch.setattr(database_module, "engine", db.get_bind())
    database_module._migrate_config_quota_floor()

    _subscriber(db, "petr", indexes=[1, 2, 3], quota=2)
    database_module._migrate_config_quota_floor()

    assert _quota(db, "petr") == 2


def test_marker_is_not_written_when_users_table_is_missing(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE app_settings (id INTEGER PRIMARY KEY, key VARCHAR(64), value TEXT)"))
    monkeypatch.setattr(database_module, "engine", engine)

    database_module._migrate_config_quota_floor()

    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM app_settings")).scalar() == 0
    engine.dispose()
