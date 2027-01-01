from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import TelegramWidget, User, UserAccessRequest, UserRole
from app.services import retention
from app.services import user_access_requests as uar
from app.services.telegram_widgets import access_request as ar
from app.services.telegram_widgets import hub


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


def _retention_settings(monkeypatch):
    monkeypatch.setattr(
        retention,
        "get_settings",
        lambda: SimpleNamespace(
            retention_batch_size=100,
            traffic_sample_retention_days=90,
            action_log_retention_days=365,
            resource_metrics_retention_days=30,
            panel_resource_metrics_retention_days=30,
            traffic_session_retention_days=30,
            user_messages_retention_days=180,
        ),
    )


def _user(user_id: int, username: str, telegram_id: str, role: UserRole = UserRole.user) -> User:
    return User(
        id=user_id,
        username=username,
        password_hash="x",
        role=role,
        telegram_id=telegram_id,
    )


def _request_row(db, **kwargs) -> UserAccessRequest:
    defaults = {
        "request_type": "new_user",
        "telegram_id": "777",
        "status": "pending",
    }
    row = UserAccessRequest(**{**defaults, **kwargs})
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_retention_expires_requests_and_updates_applicant_cards_outside_tx(db, monkeypatch):
    _retention_settings(monkeypatch)
    stale = _request_row(
        db,
        telegram_id="710",
        created_at=datetime.utcnow() - timedelta(days=uar.PENDING_REQUEST_TTL_DAYS + 1),
    )
    captured: list[int] = []
    in_transaction: list[bool] = []

    def fake_refresh(ids):
        in_transaction.append(db.in_transaction())
        captured.extend(ids)

    monkeypatch.setattr(uar, "refresh_expired_request_cards", fake_refresh)

    counts = retention.run_retention_purge(db)

    assert captured == [stale.id]
    assert in_transaction == [False]
    db.refresh(stale)
    assert stale.status == "expired"
    assert counts["user_access_requests_expired"] == 1


def test_retention_purges_stale_and_orphan_telegram_widgets(db, monkeypatch):
    _retention_settings(monkeypatch)
    monkeypatch.setattr(uar, "refresh_expired_request_cards", lambda ids: None)
    now = datetime.utcnow()
    alive_user = _user(10, "alive", "900")
    db.add(alive_user)
    db.commit()
    old_resolved = _request_row(
        db,
        telegram_id="700",
        status="approved",
        created_at=now - timedelta(days=40),
        reviewed_at=now - timedelta(days=40),
    )
    recent_resolved = _request_row(
        db,
        telegram_id="701",
        status="rejected",
        created_at=now - timedelta(days=2),
        reviewed_at=now - timedelta(days=2),
    )
    pending = _request_row(db, telegram_id="702", status="pending", created_at=now)

    rows = [
        TelegramWidget(
            chat_id="700", message_id=1, telegram_id="700", kind=ar.KIND_ACCESS_REQUEST,
            ref_id=old_resolved.id, last_state='{"s":"approved"}',
        ),
        TelegramWidget(
            chat_id="701", message_id=2, telegram_id="701", kind=ar.KIND_ACCESS_REQUEST,
            ref_id=recent_resolved.id, last_state='{"s":"rejected"}',
        ),
        TelegramWidget(
            chat_id="702", message_id=3, telegram_id="702", kind=ar.KIND_ACCESS_REQUEST,
            ref_id=pending.id, last_state='{"s":"pending"}',
        ),
        TelegramWidget(
            chat_id="703", message_id=4, telegram_id="703", kind=ar.KIND_ACCESS_REQUEST,
            ref_id=99999, last_state='{"s":"pending"}',
        ),
        TelegramWidget(
            chat_id="900", message_id=5, telegram_id="900", kind="portal",
            ref_id=alive_user.id, last_state="{}",
        ),
        TelegramWidget(
            chat_id="901", message_id=6, telegram_id="901", kind="portal",
            ref_id=99998, last_state="{}",
        ),
        TelegramWidget(
            chat_id="777", message_id=7, telegram_id="777", kind=hub.KIND_HUB,
            ref_id=None, last_state='{"v":"menu","r":"guest"}',
        ),
        TelegramWidget(
            chat_id="999", message_id=8, telegram_id="999", kind=hub.KIND_HUB,
            ref_id=None, last_state='{"v":"menu","r":"user"}',
        ),
        TelegramWidget(
            chat_id="900", message_id=9, telegram_id="900", kind=hub.KIND_HUB,
            ref_id=None, last_state='{"v":"menu","r":"user"}',
        ),
        TelegramWidget(
            chat_id="910", message_id=10, telegram_id="910", kind=hub.KIND_HUB,
            ref_id=None, last_state='{"v":"menu","r":"guest"}',
        ),
    ]
    old_stamp = now - timedelta(days=61)
    rows[9].created_at = old_stamp
    rows[9].updated_at = old_stamp
    db.add_all(rows)
    db.commit()
    ids = {row.message_id: row.id for row in rows}

    counts = retention.run_retention_purge(db)

    remaining = {row.message_id for row in db.query(TelegramWidget).all()}
    assert remaining == {2, 3, 5, 7, 9}
    assert counts["telegram_widgets"] == 5
    assert db.get(TelegramWidget, ids[1]) is None
    assert db.get(TelegramWidget, ids[4]) is None
    assert db.get(TelegramWidget, ids[6]) is None
    assert db.get(TelegramWidget, ids[8]) is None
    assert db.get(TelegramWidget, ids[10]) is None


def test_storage_cleanup_rolls_back_changed_selection(db, monkeypatch):
    from fastapi import HTTPException
    from app.models import UserActionLog

    _retention_settings(monkeypatch)
    actor = _user(1, "operator", "7654", UserRole.admin)
    db.add_all([actor, UserActionLog(action="old", created_at=datetime.utcnow() - timedelta(days=400)),
                UserActionLog(action="new")])
    db.commit()
    report = retention.storage_report(db)
    logs = next(group for group in report["groups"] if group["key"] == "actions")
    assert logs["eligible"] == 1
    with pytest.raises(HTTPException) as conflict:
        retention.cleanup_storage(db, {"actions": 1, "nodes": 2}, report["at"], actor)
    assert conflict.value.status_code == 409
    assert db.query(UserActionLog).count() == 2
    assert retention.cleanup_storage(db, {"actions": 1}, report["at"], actor) == 1
    assert {row.action for row in db.query(UserActionLog)} == {"new", "storage_cleanup"}
