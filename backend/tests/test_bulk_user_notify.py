from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.services import bulk_user_notify


class _TaskService:
    def __init__(self, active=None):
        self.active = active

    def find_active_task(self, task_type, subject_key=None):
        return self.active

    def create_queued_task(self, *args, **kwargs):
        return "task-1"

    def run_background_task(self, *args, **kwargs):
        return None


def test_second_bulk_notify_task_is_rejected_with_409(monkeypatch):
    monkeypatch.setattr(
        bulk_user_notify,
        "background_task_service",
        _TaskService(active=SimpleNamespace(id="busy-1")),
    )

    with pytest.raises(HTTPException) as exc:
        bulk_user_notify.start_bulk_user_notify(
            user_ids=[1], text="hello", bot_token="token", actor_username="root"
        )

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "bulk_notify_running"


def test_worker_closes_db_session_before_network_send(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    seed = factory()
    seed.add(
        User(
            username="alice",
            password_hash="x",
            role=UserRole.user,
            is_active=True,
            telegram_id="111",
        )
    )
    seed.commit()
    seed.close()

    sessions: list = []

    class _TrackedSession:
        def __init__(self):
            self._session = factory()
            self.closed = False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.closed = True
            self._session.close()

        def __getattr__(self, name):
            return getattr(self._session, name)

    def make_session():
        tracked = _TrackedSession()
        sessions.append(tracked)
        return tracked

    monkeypatch.setattr(bulk_user_notify, "SessionLocal", make_session)
    monkeypatch.setattr(
        bulk_user_notify, "background_task_service", _TaskService(active=None)
    )
    captured = {}
    monkeypatch.setattr(
        bulk_user_notify,
        "_submit_in_current_context",
        lambda fn, *args: captured.setdefault("call", (fn, args)),
    )
    seen_closed: list[bool] = []

    def fake_send(**kwargs):
        seen_closed.append(all(session.closed for session in sessions))
        return "sent"

    monkeypatch.setattr(bulk_user_notify, "send_bulk_user_notify", fake_send)

    task_id = bulk_user_notify.start_bulk_user_notify(
        user_ids=[1], text="hello", bot_token="token", actor_username="root"
    )
    assert task_id == "task-1"
    _fn, args = captured["call"]
    worker = args[1]
    result = worker(lambda *_a: None)

    assert result["delivered"] == 1
    assert seen_closed == [True]
    engine.dispose()
