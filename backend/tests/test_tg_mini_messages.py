"""Mini App chat: доступ админа, фича-гард и изоляция диалога абонента."""

import asyncio
import threading

import pytest
from fastapi import FastAPI, status
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_tg_mini_user, require_tg_mini_admin
from app.database import Base, get_db
from app.models import User, UserMessage, UserRole
from app.routers.tg_mini import messages as tg_messages
from app.routers.tg_mini.messages import router as messages_router
from app.schemas import SendMessageRequest
from app.services.feature_guards import module_disabled_message


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


class _Features:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled

    def is_enabled(self, key: str) -> bool:
        return self.enabled


@pytest.fixture(autouse=True)
def messaging_enabled(monkeypatch):
    monkeypatch.setattr(tg_messages, "get_feature_service", lambda: _Features(True))


@pytest.fixture()
def client(db):
    app = FastAPI()
    app.include_router(messages_router, prefix="/api/tg-mini")

    def _get_db():
        yield db

    app.dependency_overrides[get_db] = _get_db
    return TestClient(app)


def _user(db, username: str, role: UserRole = UserRole.user, telegram_id: str = "111") -> User:
    user = User(
        username=username,
        password_hash="x",
        role=role,
        is_active=True,
        panel_login_enabled=True,
        telegram_id=telegram_id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_threads_require_admin(client, db):
    user = _user(db, "ivan")
    client.app.dependency_overrides[get_tg_mini_user] = lambda: user

    response = client.get("/api/tg-mini/messages/threads")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.text


def test_feature_disabled_blocks_chat(client, db, monkeypatch):
    monkeypatch.setattr(tg_messages, "get_feature_service", lambda: _Features(False))
    user = _user(db, "ivan")
    client.app.dependency_overrides[get_tg_mini_user] = lambda: user

    response = client.get("/api/tg-mini/me/messages")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.text
    assert response.json()["detail"] == module_disabled_message("user_messaging")


def test_me_messages_only_own_dialog(client, db):
    ivan = _user(db, "ivan", telegram_id="111")
    petr = _user(db, "petr", telegram_id="222")
    db.add_all(
        [
            UserMessage(user_id=ivan.id, direction="in", text="от ивана"),
            UserMessage(user_id=ivan.id, direction="out", text="ответ ивану"),
            UserMessage(user_id=petr.id, direction="in", text="от петра"),
        ]
    )
    db.commit()
    client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan

    response = client.get("/api/tg-mini/me/messages")

    assert response.status_code == status.HTTP_200_OK, response.text
    assert {row["text"] for row in response.json()} == {"от ивана", "ответ ивану"}


def test_send_my_message_runs_db_off_the_event_loop_and_closes_transaction(db, monkeypatch):
    ivan = _user(db, "ivan", telegram_id="111")
    worker_threads: dict[str, str] = {}
    notify_state: dict[str, bool] = {}

    real_record = tg_messages.chat.record_inbound
    real_unread = tg_messages.chat.unread_for_user

    def record_spy(*args, **kwargs):
        worker_threads["record_inbound"] = threading.current_thread().name
        return real_record(*args, **kwargs)

    def unread_spy(*args, **kwargs):
        worker_threads["unread_for_user"] = threading.current_thread().name
        return real_unread(*args, **kwargs)

    async def notify_spy(session, *, user, message, first_in_thread):
        notify_state["in_transaction"] = session.in_transaction()

    monkeypatch.setattr(tg_messages.chat, "record_inbound", record_spy)
    monkeypatch.setattr(tg_messages.chat, "unread_for_user", unread_spy)
    monkeypatch.setattr(tg_messages, "notify_admins_new_message", notify_spy)

    result = asyncio.run(
        tg_messages.send_my_message(SendMessageRequest(text="привет"), user=ivan, db=db)
    )

    assert result.text == "привет"
    assert result.direction == "in"
    assert set(worker_threads) == {"record_inbound", "unread_for_user"}
    assert notify_state["in_transaction"] is False
    assert all(name != threading.main_thread().name for name in worker_threads.values()), worker_threads
    assert db.query(UserMessage).filter(UserMessage.user_id == ivan.id).count() == 1


def test_admin_thread_poll_can_skip_mark_read(client, db, monkeypatch):
    ivan = _user(db, "ivan", telegram_id="111")
    admin = _user(db, "boss", role=UserRole.admin, telegram_id="999")
    db.add(UserMessage(user_id=ivan.id, direction="in", text="от ивана"))
    db.commit()
    client.app.dependency_overrides[require_tg_mini_admin] = lambda: admin
    marked: list[int] = []
    monkeypatch.setattr(
        tg_messages.chat, "mark_read", lambda session, user_id, ids: marked.extend(ids) or 0
    )

    quiet = client.get(f"/api/tg-mini/messages/{ivan.id}?mark_read=0")
    opening = client.get(f"/api/tg-mini/messages/{ivan.id}")

    assert quiet.status_code == status.HTTP_200_OK, quiet.text
    assert opening.status_code == status.HTTP_200_OK, opening.text
    assert marked == [opening.json()[0]["id"]]


def test_my_message_limits_expose_backend_constants(client, db):
    user = _user(db, "ivan")
    client.app.dependency_overrides[get_tg_mini_user] = lambda: user
    response = client.get("/api/tg-mini/me/messages/limits")
    assert response.status_code == 200
    assert response.json() == {
        "message_max_len": tg_messages.chat.MESSAGE_MAX_LEN,
        "admin_reply_prefix": tg_messages.chat.REPLY_PREFIX,
        "admin_reply_max_len": tg_messages.chat.MESSAGE_MAX_LEN - len(tg_messages.chat.REPLY_PREFIX) - 1,
    }

def test_visible_receipts_are_scoped_by_thread_direction_and_page(client, db):
    admin = _user(db, "boss", UserRole.admin, "999")
    one = _user(db, "one", telegram_id="111")
    two = _user(db, "two", telegram_id="222")
    client.app.dependency_overrides[require_tg_mini_admin] = lambda: admin
    client.app.dependency_overrides[get_tg_mini_user] = lambda: one
    rows = [UserMessage(user_id=u.id, direction=d, text="x") for u, d in
            [(one, "out"), (one, "out"), (two, "out"), (one, "in"), (one, "in"), (two, "in"), (two, "out")]]
    db.add_all(rows)
    db.commit()
    ids = [row.id for row in rows]
    root = "/api/tg-mini/messages"
    assert [r["user_id"] for r in client.get(root + "/threads?pending=true&limit=1").json()] == [one.id]
    assert client.post(f"{root}/{one.id}/read", json={"ids": [ids[4], ids[5], ids[0]]}).json() == {"marked": 1}
    assert client.post("/api/tg-mini/me/messages/read", json={"ids": ids[1:4]}).json() == {"marked": 1}
    assert client.get(root + "/unread-count").json()["count"] == 2
    assert client.get("/api/tg-mini/me/messages/unread").json()["count"] == 1
    assert client.post(f"{root}/{one.id}/read", json={"ids": []}).status_code == 422
