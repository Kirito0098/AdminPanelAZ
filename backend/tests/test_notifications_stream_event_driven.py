from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.routers import notifications
from app.services import admin_panel_notifications as apn


class _Request:
    async def is_disconnected(self) -> bool:
        return False


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.expire_on_commit = False
    yield session
    session.close()
    engine.dispose()


@pytest.fixture(autouse=True)
def _clear_signal():
    apn.clear_stream_update()
    yield
    apn.clear_stream_update()


def test_write_admin_notification_signals_stream(db):
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()

    apn.write_admin_panel_notification(db, event_type="login_success", title="Вход")

    assert apn.wait_for_stream_update(1.0) is True


def test_stream_waits_for_signal_and_reacts_immediately(monkeypatch):
    state = {"max": 1}
    calls = {"count": 0}

    def snapshot(db, admin_id=None):
        calls["count"] += 1
        return {
            "max_notification_id": state["max"],
            "pending_request_ids": [],
            "tasks": [],
        }

    monkeypatch.setattr(notifications, "admin_from_stream_ticket", lambda db, ticket, name: None)
    monkeypatch.setattr(
        notifications, "_db_session_factory", lambda: SimpleNamespace(close=lambda: None)
    )
    monkeypatch.setattr(notifications, "notifications_stream_snapshot", snapshot)

    async def main():
        response = await notifications.notifications_stream(_Request(), ticket="t")
        generator = response.body_iterator
        first = await asyncio.wait_for(generator.__anext__(), 2)
        assert first.startswith("event: update")
        assert calls["count"] == 1

        pending = asyncio.create_task(generator.__anext__())
        await asyncio.sleep(0)
        state["max"] = 2
        apn.notify_stream_update()
        second = await asyncio.wait_for(pending, 2)
        assert second.startswith("event: update")
        assert calls["count"] == 2
        await generator.aclose()

    asyncio.run(main())


def test_stream_passes_viewer_id_and_does_not_wait_in_to_thread(monkeypatch):
    state = {"max": 1}
    seen_admin_ids: list[int | None] = []
    threaded: list[str] = []
    real_to_thread = asyncio.to_thread

    async def tracking_to_thread(func, *args, **kwargs):
        threaded.append(getattr(func, "__name__", repr(func)))
        return await real_to_thread(func, *args, **kwargs)

    def snapshot(db, admin_id=None):
        seen_admin_ids.append(admin_id)
        return {
            "max_notification_id": state["max"],
            "pending_request_ids": [],
            "tasks": [],
        }

    monkeypatch.setattr(
        notifications, "admin_from_stream_ticket", lambda db, ticket, name: SimpleNamespace()
    )
    monkeypatch.setattr(
        notifications, "stream_ticket_context", lambda user: {"user_id": 42}
    )
    monkeypatch.setattr(notifications, "stream_access_allowed", lambda *a, **k: True)
    monkeypatch.setattr(
        notifications, "_db_session_factory", lambda: SimpleNamespace(close=lambda: None)
    )
    monkeypatch.setattr(notifications, "notifications_stream_snapshot", snapshot)
    monkeypatch.setattr(asyncio, "to_thread", tracking_to_thread)

    async def main():
        response = await notifications.notifications_stream(_Request(), ticket="t")
        generator = response.body_iterator
        first = await asyncio.wait_for(generator.__anext__(), 2)
        assert first.startswith("event: update")
        assert seen_admin_ids == [42]

        pending = asyncio.create_task(generator.__anext__())
        await asyncio.sleep(0)
        state["max"] = 2
        apn.notify_stream_update()
        second = await asyncio.wait_for(pending, 2)
        assert second.startswith("event: update")
        assert "snapshot" in threaded
        assert set(threaded) <= {"_stream_access_ok", "snapshot"}
        await generator.aclose()

    asyncio.run(main())


def test_stream_emits_update_again_after_tick_error(monkeypatch):
    state = {"fail": False, "calls": 0}
    payload = {
        "max_notification_id": 1,
        "pending_request_ids": [],
        "tasks": [],
    }

    def snapshot(db, admin_id=None):
        state["calls"] += 1
        if state["fail"]:
            raise RuntimeError("database is locked")
        return payload

    monkeypatch.setattr(notifications, "admin_from_stream_ticket", lambda db, ticket, name: None)
    monkeypatch.setattr(
        notifications, "_db_session_factory", lambda: SimpleNamespace(close=lambda: None)
    )
    monkeypatch.setattr(notifications, "notifications_stream_snapshot", snapshot)

    async def main():
        response = await notifications.notifications_stream(_Request(), ticket="t")
        generator = response.body_iterator
        first = await asyncio.wait_for(generator.__anext__(), 2)
        assert first.startswith("event: update")

        state["fail"] = True
        pending = asyncio.create_task(generator.__anext__())
        await asyncio.sleep(0)
        apn.notify_stream_update()
        error_event = await asyncio.wait_for(pending, 2)
        assert error_event.startswith("event: error")

        state["fail"] = False
        pending = asyncio.create_task(generator.__anext__())
        await asyncio.sleep(0)
        apn.notify_stream_update()
        recovered = await asyncio.wait_for(pending, 2)
        assert recovered.startswith("event: update")
        await generator.aclose()

    asyncio.run(main())
