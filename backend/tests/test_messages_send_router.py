from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin, require_tg_mini_admin
from app.database import Base, get_db
from app.models import AppSetting, User, UserActionLog, UserMessage, UserMessageAttachment, UserRole
from app.routers import messages as messages_router
from app.routers.tg_mini import messages as mini_messages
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


@pytest.mark.parametrize("with_file", [False, True])
def test_concurrent_reply_and_lost_response(tmp_path, monkeypatch, with_file):
    files = messages_router.message_attachments
    engine = create_engine(f"sqlite:///{tmp_path}/messages.db")
    Base.metadata.create_all(engine)
    session = sessionmaker(engine)
    with session() as db:
        db.add_all([
            User(id=i, username=f"user{i}", password_hash="x", telegram_id=str(i),
                 role=UserRole.admin if i <= 2 else UserRole.user)
            for i in range(1, 5)
        ])
        db.add(AppSetting(key="telegram_bot_token", value="fake"))
        db.commit()
        question = chat.record_inbound(db, user=db.get(User, 3), text="Question", telegram_message_id=1)
        quote = question.id
        chat.set_thread_status(db, 3, 2)
        chat.add_note(db, 3, "user1", "Private")

    def get_session():
        with session() as db:
            yield db

    app = FastAPI()
    app.include_router(messages_router.router)
    app.include_router(mini_messages.router, prefix="/mini")
    app.dependency_overrides[get_db] = get_session
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="user1")
    app.dependency_overrides[require_tg_mini_admin] = app.dependency_overrides[require_admin]
    monkeypatch.setattr(mini_messages, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _: True))
    monkeypatch.setattr(files, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _: True))
    monkeypatch.setattr(files.telegram_transport, "relay_node_ids", lambda: [11, 12])
    start, sending, release = Barrier(2), Event(), Event()
    calls = []

    def post(token, method, **kwargs):
        calls.append((method, kwargs["node_ids"]))
        sending.set()
        release.wait(5)
        if with_file:
            raise TimeoutError
        return {"ok": True}

    monkeypatch.setattr(files.telegram_transport, "bot_api_post_sync", post)
    headers = {"Idempotency-Key": "abc"}
    with TestClient(app) as client:
        def send(text="Answer", content=b"bytes", target=quote):
            data = {"text": text, "reply_to_id": target}
            if with_file:
                upload = {"file": ("sample.txt", content)}
                return client.post("/messages/3/file", data=data, files=upload, headers=headers)
            return client.post("/messages/3", json=data, headers=headers)

        def concurrent():
            start.wait(5)
            return send()

        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(concurrent) for _ in range(2)]
            try:
                assert sending.wait(5)
                pending = send().json()
                assert not pending["delivered"] and pending["warning"]
            finally:
                release.set()
            responses = [future.result().json() for future in futures]
        saved = send().json()
        assert all(r["message"] == saved["message"] for r in [pending, *responses])
        assert saved["message"]["reply_text"] == "Question"
        assert saved["delivered"] is not with_file
        assert bool(saved["warning"]) is with_file
        assert send("Changed").status_code == 409
        assert send(target=saved["message"]["id"]).status_code == 409
        if with_file:
            assert send(content=b"other").status_code == 409
        else:
            data = {"text": "Answer", "reply_to_id": quote}
            assert client.post("/mini/messages/3", json=data, headers=headers).json() == saved
        assert calls == [("sendDocument" if with_file else "sendMessage", [11])]
        app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=2, username="user2")
        assert client.get("/messages/threads?status=2").json()[0]["user_id"] == 3
        assert client.get("/messages/3/notes").json()[0]["text"] == "Private"
        with session() as db:
            assert db.query(UserActionLog).filter_by(action="message_reply").count() == 1
            assert db.query(UserMessageAttachment).count() == int(with_file)
            assert [r.text for r in chat.list_messages(db, user_id=3)] == ["Question", "Answer"]
        assert send().json()["message"]["admin_id"] == 2
        other = client.post("/messages/4", json={"text": "Answer"}, headers=headers)
        assert other.json()["message"]["id"] != saved["message"]["id"]
        assert len(calls) == 3
    engine.dispose()
