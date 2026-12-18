from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import User, UserMessage, UserRole
from app.routers import messages as messages_router
from app.services import user_messages as chat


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


@pytest.fixture()
def user_and_messages(db):
    user = User(username="ivan", password_hash="x", role=UserRole.user, is_active=True)
    admin = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add_all([user, admin])
    db.commit()
    rows = [
        UserMessage(user_id=user.id, direction=chat.DIRECTION_IN, text=f"m{index}")
        for index in range(1, 151)
    ]
    db.add_all(rows)
    db.commit()
    return user, admin, [row.id for row in rows]


@pytest.fixture()
def client(db, user_and_messages):
    app = FastAPI()
    app.include_router(messages_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: user_and_messages[1]
    return TestClient(app)


def test_mark_read_with_ids_keeps_older_messages_unread(db, user_and_messages):
    user, _admin, ids = user_and_messages

    marked = chat.mark_read(db, user_id=user.id, ids=ids[-100:])

    assert marked == 100
    assert chat.unread_for_user(db, user_id=user.id) == 50
    older = db.query(UserMessage).filter(UserMessage.id.in_(ids[:50])).all()
    assert all(row.read_by_admin_at is None for row in older)


def test_mark_read_without_ids_keeps_legacy_mark_all(db, user_and_messages):
    user, _admin, _ids = user_and_messages

    marked = chat.mark_read(db, user_id=user.id)

    assert marked == 150
    assert chat.unread_for_user(db, user_id=user.id) == 0


def test_mark_read_with_empty_ids_marks_nothing(db, user_and_messages):
    user, _admin, _ids = user_and_messages

    assert chat.mark_read(db, user_id=user.id, ids=[]) == 0
    assert chat.unread_for_user(db, user_id=user.id) == 150


def test_http_mark_read_with_ids_marks_only_loaded(client, db, user_and_messages):
    user, _admin, ids = user_and_messages

    response = client.post(f"/api/messages/{user.id}/read", json={"ids": ids[-100:]})

    assert response.status_code == 200, response.text
    assert response.json() == {"marked": 100}
    assert chat.unread_for_user(db, user_id=user.id) == 50


def test_http_mark_read_without_body_keeps_legacy_mark_all(client, db, user_and_messages):
    user, _admin, _ids = user_and_messages

    response = client.post(f"/api/messages/{user.id}/read")

    assert response.status_code == 200, response.text
    assert response.json() == {"marked": 150}
    assert chat.unread_for_user(db, user_id=user.id) == 0
