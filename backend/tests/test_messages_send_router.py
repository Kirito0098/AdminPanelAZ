from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import User, UserActionLog, UserMessage, UserRole
from app.routers import messages as messages_router
from app.services import user_messages as chat


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def people(db):
    user = User(username="ivan", password_hash="x", role=UserRole.user, is_active=True)
    admin = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add_all([user, admin])
    db.commit()
    return user, admin


@pytest.fixture()
def client(db, people, monkeypatch):
    user, admin = people

    def fake_send(db_, *, user, admin, text):
        row = UserMessage(user_id=user.id, direction=chat.DIRECTION_OUT, admin_id=admin.id, text=text)
        db_.add(row)
        db_.commit()
        return row, True, None

    monkeypatch.setattr(chat, "send_admin_reply", fake_send)
    app = FastAPI()
    app.include_router(messages_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def test_admin_reply_limit_accounts_for_telegram_prefix():
    assert chat.ADMIN_REPLY_MAX_LEN == chat.MESSAGE_MAX_LEN - len(chat.REPLY_PREFIX) - 1


def test_reply_over_limit_is_rejected(client, people):
    user, _admin = people

    ok = client.post(f"/api/messages/{user.id}", json={"text": "a" * chat.ADMIN_REPLY_MAX_LEN})
    too_long = client.post(f"/api/messages/{user.id}", json={"text": "a" * (chat.ADMIN_REPLY_MAX_LEN + 1)})

    assert ok.status_code == 200, ok.text
    assert too_long.status_code == 422


def test_reply_is_written_to_action_log(client, db, people):
    user, admin = people

    response = client.post(f"/api/messages/{user.id}", json={"text": "привет"})

    assert response.status_code == 200, response.text
    row = db.query(UserActionLog).filter(UserActionLog.action == "message_reply").one()
    assert row.user_id == admin.id
    assert row.username == admin.username
    assert row.target_user_id == user.id
