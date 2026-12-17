"""Regression tests for Telegram audit B7: widget lifecycle (HW-01, HW-02, HW-04, HW-09)."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import TelegramWidget, User, UserAccessRequest, UserRole
from app.services import retention
from app.services import user_access_requests as uar
from app.services.telegram_api import WidgetEditResult
from app.services.telegram_widgets import access_request as ar
from app.services.telegram_widgets import hub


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


# --- HW-01: статус expired в JS карточки и совместимость уже отправленных карточек ---


def test_access_request_card_js_knows_every_server_status_key():
    match = re.search(r"var M = \{(.*?)\};", ar.ACCESS_REQUEST_HTML, re.S)
    assert match, "status table M not found in access request card JS"
    js_keys = set(re.findall(r"(\w+)\s*:\s*\[", match.group(1)))

    assert set(ar._STATUS_CAPTION) <= js_keys
    assert "expired" in js_keys


def test_expired_state_is_mapped_for_already_sent_cards(db, monkeypatch):
    request = _request_row(db, telegram_id="777", status="pending")
    old_state = '{"s":"pending","t":"01.12.2026 10:00 UTC"}'
    new_state = ar._state_text(request)
    old_row = TelegramWidget(
        chat_id="777",
        message_id=100,
        telegram_id="777",
        kind=ar.KIND_ACCESS_REQUEST,
        ref_id=request.id,
        last_state=old_state,
    )
    new_row = TelegramWidget(
        chat_id="777",
        message_id=101,
        telegram_id="777",
        kind=ar.KIND_ACCESS_REQUEST,
        ref_id=request.id,
        last_state=new_state,
    )
    db.add_all([old_row, new_row])
    db.commit()
    request.status = "expired"
    db.commit()

    session_factory = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr("app.database.SessionLocal", session_factory)
    monkeypatch.setattr(ar, "_bot_token", lambda _db: "bot-token")
    pushed: dict[int, dict] = {}

    async def fake_push(_token, _chat_id, message_id, *, new_state, caption=None):
        pushed[message_id] = {"state": json.loads(new_state), "caption": caption}
        return WidgetEditResult(ok=True)

    monkeypatch.setattr(ar, "push_state", fake_push)
    monkeypatch.setattr(ar, "_refresh_applicant_hub", AsyncMock())

    asyncio.run(ar.refresh_access_request_cards(request.id))

    assert pushed[100]["state"]["s"] == "rejected"
    assert "истекла" in pushed[100]["caption"]
    assert pushed[101]["state"]["s"] == "expired"
    assert "истекла" in pushed[101]["caption"]


# --- HW-02: истечение возвращает id изменённых заявок и обновляет карточки вне транзакции ---


def test_expire_stale_pending_requests_returns_changed_ids(db):
    now = datetime.utcnow()
    stale_a = _request_row(
        db,
        telegram_id="701",
        created_at=now - timedelta(days=uar.PENDING_REQUEST_TTL_DAYS + 1),
    )
    stale_b = _request_row(
        db,
        telegram_id="702",
        created_at=now - timedelta(days=uar.PENDING_REQUEST_TTL_DAYS + 2),
    )
    fresh = _request_row(db, telegram_id="703", created_at=now)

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
    from app.services import telegram_widgets

    calls: list[int] = []
    monkeypatch.setattr(telegram_widgets, "refresh_access_request_cards_sync", calls.append)

    uar.refresh_expired_request_cards([5, 6])

    assert calls == [5, 6]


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


def test_hub_build_state_does_not_expire_or_commit_on_read(db, monkeypatch):
    now = datetime.utcnow()
    stale = _request_row(
        db,
        telegram_id="720",
        created_at=now - timedelta(days=uar.PENDING_REQUEST_TTL_DAYS + 1),
    )
    fresh = _request_row(db, telegram_id="721", created_at=now)
    admin = _user(1, "root", "42", UserRole.admin)
    db.add(admin)
    db.commit()
    monkeypatch.setattr(hub, "resolve_user", lambda _db, _tid: admin)
    monkeypatch.setattr(hub, "_feature_on", lambda _key: True)

    menu_state = asyncio.run(hub.build_state(db, telegram_id="42", view="menu"))

    assert menu_state["m"][2][1] == "Заявки"
    assert menu_state["m"][2][3] == 1
    db.expire_all()
    assert db.get(UserAccessRequest, stale.id).status == "pending"

    queue_state = asyncio.run(hub.build_state(db, telegram_id="42", view="requests"))

    assert [item["i"] for item in queue_state["q"]] == [fresh.id]


# --- HW-04: ретеншн чистит telegram_widgets ---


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


# --- HW-09: решение из hub обновляет карточку заявителя ---


def test_hub_decide_approve_schedules_applicant_card_refresh(db, monkeypatch):
    admin = _user(1, "root", "1", UserRole.admin)
    request = _request_row(
        db, request_type="add_config", telegram_id="780", requested_count=1
    )
    db.add(admin)
    db.commit()
    monkeypatch.setattr(
        uar,
        "approve_request",
        lambda db, *, request_id, admin, preset_id=None, ad_hoc=None: db.get(
            UserAccessRequest, request_id
        ),
    )
    monkeypatch.setattr(uar, "_log_decision_audit", lambda *args, **kwargs: None)
    from app.services import background_tasks

    monkeypatch.setattr(
        background_tasks.background_task_service,
        "enqueue_background_task",
        lambda *args, **kwargs: None,
    )
    refreshed: list[int] = []
    monkeypatch.setattr(
        "app.services.telegram_widgets.refresh_access_request_cards_sync",
        refreshed.append,
    )

    assert hub._decide(db, request.id, approve=True, admin=admin) == "ok"
    assert refreshed == [request.id]
