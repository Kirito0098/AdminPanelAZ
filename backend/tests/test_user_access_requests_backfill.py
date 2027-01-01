"""GET /users/requests не ходит в Telegram: дозаполнение профилей — фоновая задача.

Регрессия: список заявок синхронно вызывал ``getChat`` (до 5 на запрос) и правил
карточки, держа сессию запроса. Теперь список только ставит фоновую задачу, а
сам backfill делает сетевые вызовы вне транзакции и пишет в отдельной сессии.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.models import User, UserAccessRequest, UserRole
from app.routers import users as users_router
from app.routers.users import require_admin
from app.services import background_tasks
from app.services import telegram_api
from app.services import user_access_requests as uar


class _FeatureService:
    def is_enabled(self, key: str) -> bool:
        return key in {"telegram", "user_provisioning"}


class _SessionTracker:
    """Считает открытые сессии: во время getChat в панели не должно быть транзакции."""

    def __init__(self, factory: sessionmaker):
        self._factory = factory
        self.open_sessions = 0
        self.events: list[str] = []

    def __call__(self):
        session = self._factory()
        self.open_sessions += 1
        close = session.close

        def tracked_close() -> None:
            self.open_sessions -= 1
            close()

        session.close = tracked_close
        return session


@pytest.fixture()
def session_factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


@pytest.fixture()
def db(session_factory):
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def admin(db):
    user = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def client(db, admin):
    app = FastAPI()
    app.include_router(users_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def _request(db, telegram_id: str, *, status: str = "expired") -> UserAccessRequest:
    row = UserAccessRequest(
        request_type="new_user",
        telegram_id=telegram_id,
        status=status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@pytest.fixture()
def telegram(db, monkeypatch):
    """Telegram замокан: считаем getChat и отдаём профиль для каждого id."""
    chats: list[str] = []

    async def fake_call_bot_api(token, method, payload=None, **_kwargs):
        if method == "getChat":
            chats.append(str((payload or {}).get("chat_id")))
            return {"username": f"user{payload['chat_id']}", "first_name": "Иван"}
        return {}

    monkeypatch.setattr(telegram_api, "call_bot_api", fake_call_bot_api)
    monkeypatch.setattr(uar, "get_feature_service", lambda: _FeatureService())
    monkeypatch.setattr(users_router, "get_feature_service", lambda: _FeatureService())
    monkeypatch.setattr(uar, "_bot_token", lambda _db: "bot-token")
    return chats


@pytest.fixture()
def scheduled(monkeypatch):
    """Перехватывает постановку фоновой задачи вместо запуска в пуле."""
    calls: list[tuple] = []

    def fake_submit(fn, *args):
        calls.append((fn, args))

    monkeypatch.setattr(background_tasks, "_submit_in_current_context", fake_submit)
    return calls


def test_list_requests_makes_no_telegram_calls(client, db, telegram, scheduled):
    rows = [_request(db, f"90000000{i}") for i in range(3)]

    response = client.get("/api/users/requests")

    assert response.status_code == 200, response.text
    assert [row["telegram_id"] for row in response.json()] == [
        str(row.telegram_id) for row in reversed(rows)
    ]
    # Список не ждёт Telegram: ни одного getChat, только одна фоновая задача.
    assert telegram == []
    assert len(scheduled) == 1
    assert scheduled[0][0] is uar.backfill_missing_request_profiles
    assert scheduled[0][1] == ([row.id for row in reversed(rows)],)


def test_background_backfill_fills_missing_profiles(
    db, session_factory, telegram, scheduled, monkeypatch
):
    rows = [_request(db, f"91000000{i}") for i in range(3)]
    monkeypatch.setattr(uar, "SessionLocal", session_factory)

    client = TestClient(_app(db))
    client.get("/api/users/requests")
    assert len(scheduled) == 1

    fn, args = scheduled[0]
    updated = fn(*args)

    assert updated == 3
    assert sorted(telegram) == sorted(str(row.telegram_id) for row in rows)
    for row in rows:
        db.expire_all()
        db.refresh(row)
        assert row.telegram_name == "Иван"
        assert row.telegram_username == f"user{row.telegram_id}"


def test_backfill_runs_get_chat_without_an_open_transaction(
    db, session_factory, telegram, monkeypatch
):
    row = _request(db, "92000000")
    tracker = _SessionTracker(session_factory)
    monkeypatch.setattr(uar, "SessionLocal", tracker)
    monkeypatch.setattr(uar, "get_feature_service", lambda: _FeatureService())

    # Проверяем момент сетевого вызова: транзакция панели не должна быть открыта.
    original = telegram_api.call_bot_api
    open_at_call: list[int] = []

    async def tracking_call_bot_api(*args, **kwargs):
        open_at_call.append(tracker.open_sessions)
        return await original(*args, **kwargs)

    monkeypatch.setattr(telegram_api, "call_bot_api", tracking_call_bot_api)
    monkeypatch.setattr(uar, "_bot_token", lambda _db: "bot-token")

    updated = uar.backfill_missing_request_profiles([row.id])

    assert updated == 1
    assert open_at_call == [0]


def test_background_backfill_respects_the_update_cap(db, session_factory, telegram, monkeypatch):
    rows = [_request(db, f"9300000{i}") for i in range(8)]
    monkeypatch.setattr(uar, "SessionLocal", session_factory)

    updated = uar.backfill_missing_request_profiles([row.id for row in rows], limit=5)

    assert updated == 5
    assert len(telegram) == 5


def _app(db) -> FastAPI:
    """Мини-приложение для теста без фикстуры client (нужен свой SessionLocal)."""
    app = FastAPI()
    app.include_router(users_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: db.query(User).first()
    return app


@pytest.mark.parametrize("query", ["Иван", "иван", "ПЕТРОВ"])
def test_request_search_ignores_case_of_russian_names(client, db, telegram, scheduled, query):
    row = _request(db, "900000001", status="rejected")
    row.telegram_name = "Иван Петров"
    row.reviewed_at = datetime.utcnow()
    db.commit()
    uar.set_cooldown_hours(db, 24)

    response = client.get("/api/users/requests", params={"q": query})

    assert [item["telegram_id"] for item in response.json()] == ["900000001"]
    assert uar.list_cooldown_blocked(db, q=query)[1] == 1


def test_history_preserves_unreviewed_outcomes_and_excludes_pending(client, db, admin, telegram, scheduled):
    _request(db, "100", status="pending")
    rejected = _request(db, "101", status="rejected")
    rejected.reviewed_by_id = admin.id
    rejected.reject_reason = "QA"
    _request(db, "102", status="cancelled")
    _request(db, "103", status="expired")
    _request(db, "104", status="approved")
    url = "/api/users/requests"
    response = client.get(url, params={"status": "history"})
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["status"] for row in rows] == ["approved", "expired", "cancelled", "rejected"]
    assert rows[2]["reviewed_by_username"] is None
    assert rows[3]["reviewed_by_username"] == admin.username
    assert rows[3]["reject_reason"] == "QA"
    assert client.get(url + "/count?status=history").json() == {"count": 4}
    assert client.get(url + "?status=history&offset=2&limit=1").json() == rows[2:3]
