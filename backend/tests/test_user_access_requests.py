from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserAccessRequest, UserActionLog, UserRole
from app.services import telegram_bot_i18n as i18n
from app.services import telegram_widgets
from app.services import user_access_requests as uar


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


def _user(user_id: int, username: str, role: UserRole = UserRole.user, *, telegram_id: str | None = None) -> User:
    return User(
        id=user_id,
        username=username,
        password_hash="x",
        role=role,
        telegram_id=telegram_id,
    )


def _request(db, **kwargs) -> UserAccessRequest:
    defaults = {
        "request_type": "add_config",
        "telegram_id": "777",
        "requested_count": 1,
        "status": "pending",
    }
    row = UserAccessRequest(**{**defaults, **kwargs})
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _decision_spies(monkeypatch):
    calls: dict[str, list] = {"approve": [], "reject": [], "admin_text": [], "refresh": []}

    def fake_approve(db, *, request_id, admin, preset_id=None, ad_hoc=None):
        calls["approve"].append({"request_id": request_id, "preset_id": preset_id, "ad_hoc": ad_hoc})
        row = db.get(UserAccessRequest, request_id)
        if row is not None:
            row.status = "approved"
            db.commit()
        return row

    def fake_reject(db, *, request_id, admin, reason=None, ban=False):
        calls["reject"].append({"request_id": request_id, "reason": reason, "ban": ban})
        row = db.get(UserAccessRequest, request_id)
        if row is not None:
            row.status = "rejected"
            db.commit()
        return row

    async def fake_sync(_db, _req, *, text):
        calls["admin_text"].append(text)

    async def fake_refresh(request_id):
        calls["refresh"].append(request_id)

    monkeypatch.setattr(uar, "approve_request", fake_approve)
    monkeypatch.setattr(uar, "reject_request", fake_reject)
    monkeypatch.setattr(uar, "sync_admin_request_messages", fake_sync)
    monkeypatch.setattr(telegram_widgets, "refresh_access_request_cards", fake_refresh)
    return calls


def test_decide_async_logs_audit_and_syncs_both_card_kinds(db, monkeypatch):
    admin = _user(1, "root", UserRole.admin, telegram_id="1")
    owner = _user(2, "ivan", telegram_id="777")
    request = _request(db, request_type="extend_access", telegram_id="777", user_id=2)
    db.add_all([admin, owner])
    db.commit()
    calls = _decision_spies(monkeypatch)

    decided = asyncio.run(
        uar.decide_access_request_async(
            db, request_id=request.id, admin=admin, approve=True, days=60
        )
    )

    assert decided is not None and decided.status == "approved"
    assert calls["approve"] == [{"request_id": request.id, "preset_id": None, "ad_hoc": {"days": 60}}]
    assert calls["admin_text"] == [i18n.ADMIN_REQUEST_APPROVED.format(admin="root")]
    assert calls["refresh"] == [request.id]
    log = db.query(UserActionLog).filter(UserActionLog.action == "access_request_approve").one()
    assert log.username == "root"
    assert log.details == f"request_id={request.id}, type=extend_access"


def test_decide_reject_logs_audit_and_syncs_cards(db, monkeypatch):
    admin = _user(1, "root", UserRole.admin, telegram_id="1")
    request = _request(db, request_type="add_config", telegram_id="778")
    db.add(admin)
    db.commit()
    calls = _decision_spies(monkeypatch)

    asyncio.run(
        uar.decide_access_request_async(
            db, request_id=request.id, admin=admin, approve=False, reason="no", ban=True
        )
    )

    assert calls["reject"] == [{"request_id": request.id, "reason": "no", "ban": True}]
    assert calls["refresh"] == [request.id]
    log = db.query(UserActionLog).filter(UserActionLog.action == "access_request_reject").one()
    assert log.details == f"request_id={request.id}, ban=True"


def test_decide_new_user_without_default_preset_raises_preset_required(db):
    admin = _user(1, "root", UserRole.admin, telegram_id="1")
    request = _request(db, request_type="new_user", telegram_id="779")
    db.add(admin)
    db.commit()

    with pytest.raises(uar.PresetRequired):
        uar.decide_access_request(db, request_id=request.id, admin=admin, approve=True)


def test_attach_receipt_from_update_rejects_non_extend_request(db):
    request = _request(db, request_type="add_config", telegram_id="794")

    with pytest.raises(ValueError):
        uar.attach_receipt_from_update(
            db,
            request_id=request.id,
            message={"photo": [{"file_id": "receipt"}]},
            telegram_id="794",
        )

    db.refresh(request)
    assert request.receipt_file_id is None


def test_expire_stale_pending_requests_returns_changed_ids(db):
    now = datetime.utcnow()
    stale_a = _request(
        db,
        telegram_id="701",
        created_at=now - timedelta(days=uar.PENDING_REQUEST_TTL_DAYS + 1),
    )
    stale_b = _request(
        db,
        telegram_id="702",
        created_at=now - timedelta(days=uar.PENDING_REQUEST_TTL_DAYS + 2),
    )
    fresh = _request(db, telegram_id="703", created_at=now)

    changed = uar.expire_stale_pending_requests(db)

    assert sorted(changed) == sorted([stale_a.id, stale_b.id])
    db.refresh(stale_a)
    db.refresh(stale_b)
    db.refresh(fresh)
    assert stale_a.status == "expired"
    assert stale_b.status == "expired"
    assert fresh.status == "pending"
    assert uar.expire_stale_pending_requests(db) == []


def test_refresh_expired_request_cards_schedules_each_changed_id(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(telegram_widgets, "refresh_access_request_cards_sync", calls.append)

    uar.refresh_expired_request_cards([5, 6])

    assert calls == [5, 6]
