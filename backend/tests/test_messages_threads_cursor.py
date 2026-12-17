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
def client(db):
    admin = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()

    app = FastAPI()
    app.include_router(messages_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def _users_with_messages(db, count: int = 5) -> tuple[list[User], list[UserMessage]]:
    users = [
        User(username=f"user-{index}", password_hash="x", role=UserRole.user, is_active=True)
        for index in range(1, count + 1)
    ]
    db.add_all(users)
    db.flush()
    messages = []
    for user in users:
        message = UserMessage(user_id=user.id, direction=chat.DIRECTION_IN, text=f"m-{user.username}")
        db.add(message)
        messages.append(message)
    db.commit()
    return users, messages


def test_threads_cursor_does_not_skip_shifted_dialog(db):
    users, _messages = _users_with_messages(db)

    first_page = chat.list_threads(db, limit=2)
    assert [row["user_id"] for row in first_page] == [users[4].id, users[3].id]
    assert [row["last_message_id"] for row in first_page] == [5, 4]

    db.add(UserMessage(user_id=users[0].id, direction=chat.DIRECTION_IN, text="новое"))
    db.commit()

    next_page = chat.list_threads(
        db, limit=2, before_last_message_id=first_page[-1]["last_message_id"]
    )
    assert [row["user_id"] for row in next_page] == [users[2].id, users[1].id]


def test_http_threads_accepts_before_last_message_id_and_returns_cursor(client, db):
    users, _messages = _users_with_messages(db, count=3)

    response = client.get("/api/messages/threads", params={"limit": 2})

    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["user_id"] for row in body] == [users[2].id, users[1].id]
    assert [row["last_message_id"] for row in body] == [3, 2]

    older = client.get(
        "/api/messages/threads",
        params={"limit": 2, "before_last_message_id": body[-1]["last_message_id"]},
    )
    assert older.status_code == 200, older.text
    assert [row["user_id"] for row in older.json()] == [users[0].id]
