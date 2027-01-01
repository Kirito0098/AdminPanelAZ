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

    def fake_send(db_, *, user, admin, text, reply_text=None):
        row = UserMessage(user_id=user.id, direction=chat.DIRECTION_OUT, admin_id=admin.id, text=text, reply_text=reply_text)
        db_.add(row)
        db_.commit()
        return row, True, None

    monkeypatch.setattr(chat, "send_admin_reply", fake_send)
    app = FastAPI()
    app.include_router(messages_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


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


def test_private_notes_and_reply_boundaries(client, db, people):
    user, admin = people
    url = f"/api/messages/{user.id}"
    msg = chat.record_inbound(db, user=user, text="Question", telegram_message_id=42)
    assert client.post(f"{url}/notes", json={"text": "Private"}).json()["author"] == admin.username
    assert client.get(f"{url}/notes").json()[0]["text"] == "Private"
    assert [row.text for row in chat.list_messages(db, user_id=user.id)] == ["Question"]
    data = {"text": "Answer", "reply_to_id": msg.id}
    assert client.post(f"/api/messages/{admin.id}", json=data).status_code == 404
    assert client.post(url, json=data).json()["message"]["reply_text"] == "Question"
    assert client.patch(f"{url}/status", json={"status": 3}).status_code == 200
    assert not client.get("/api/messages/threads?status=0").json()
    assert chat.record_inbound(db, user=user, text="Duplicate", telegram_message_id=42) is None
    assert len(client.get("/api/messages/threads?status=3").json()) == 1
    chat.record_inbound(db, user=user, text="Again", telegram_message_id=43)
    assert client.get("/api/messages/threads?status=0").json()[0]["user_id"] == user.id
