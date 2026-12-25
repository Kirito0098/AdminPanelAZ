from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import TelegramWidget, User, UserAccessRequest, UserRole
from app.services import telegram_widgets
from app.services import user_access_requests as uar
from app.services.telegram_api import WidgetEditResult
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
    assert pushed[100]["caption"]
    assert pushed[101]["state"]["s"] == "expired"
    assert pushed[101]["caption"]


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

    requests_item = next(item for item in menu_state["m"] if item[2] == "v:requests")
    assert requests_item[3] == 1
    db.expire_all()
    assert db.get(UserAccessRequest, stale.id).status == "pending"

    queue_state = asyncio.run(hub.build_state(db, telegram_id="42", view="requests"))

    assert [item["i"] for item in queue_state["q"]] == [fresh.id]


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
        telegram_widgets,
        "refresh_access_request_cards_sync",
        refreshed.append,
    )

    assert hub._decide(db, request.id, approve=True, admin=admin) == "ok"
    assert refreshed == [request.id]


def test_hub_decide_uses_unified_service_and_passes_30_days(db, monkeypatch):
    admin = _user(1, "root", "1", UserRole.admin)
    request = _request_row(db, request_type="extend_access", telegram_id="780")
    db.add(admin)
    db.commit()
    captured: list[dict] = []

    def fake_decide(_db, **kwargs):
        captured.append(kwargs)
        return request

    monkeypatch.setattr(uar, "decide_access_request", fake_decide)

    assert hub._decide(db, request.id, approve=True, admin=admin) == "ok"
    assert captured == [
        {
            "request_id": request.id,
            "admin": admin,
            "approve": True,
            "days": 30,
        }
    ]


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (uar.AlreadyDecided("x"), "decided"),
        (uar.PresetRequired("x"), "preset"),
        (uar.TelegramAlreadyBound("detail", 1, "u"), "already_bound"),
        (ValueError("bad"), "invalid"),
    ],
)
def test_hub_decide_maps_service_errors_to_codes(db, monkeypatch, exc, code):
    admin = _user(1, "root", "1", UserRole.admin)
    request = _request_row(db, request_type="new_user", telegram_id="781")
    db.add(admin)
    db.commit()

    def fake_decide(_db, **_kwargs):
        raise exc

    monkeypatch.setattr(uar, "decide_access_request", fake_decide)

    assert hub._decide(db, request.id, approve=True, admin=admin) == code


def test_hub_user_menu_and_actions_show_pay_without_accept_new_requests():
    user = _user(2, "ivan", "798")
    targets = [item[2] for item in hub._menu_items(SimpleNamespace(), "user", 0)]
    assert "a:pay_request" in targets
    assert "pay_request" in hub._allowed_actions(SimpleNamespace(), user, "user")


def test_refresh_request_cards_also_refreshes_applicant_hub(db, monkeypatch):
    request = _request_row(db, request_type="new_user", telegram_id="799", status="approved")
    row = TelegramWidget(
        chat_id="799",
        message_id=50,
        telegram_id="799",
        kind=hub.KIND_HUB,
        ref_id=None,
        last_state='{"v":"menu","r":"guest"}',
    )
    db.add(row)
    db.commit()
    session_factory = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr("app.database.SessionLocal", session_factory)
    monkeypatch.setattr(ar, "_bot_token", lambda _db: "bot-token")
    set_view = AsyncMock()
    monkeypatch.setattr(hub, "_set_view", set_view)

    asyncio.run(ar.refresh_access_request_cards(request.id))

    set_view.assert_awaited_once()
    called_row = set_view.await_args.args[1]
    assert called_row.id == row.id
    assert set_view.await_args.kwargs["view"] == "menu"


def test_portal_card_offers_a_new_link_when_the_old_one_expired(db, monkeypatch):
    from app.models import UserPortalToken
    from app.services.telegram_widgets import portal

    user = _user(7, "ivan", "111")
    db.add(user)
    db.add(
        UserPortalToken(
            user_id=7,
            token="u_old",
            created_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=40),
        )
    )
    db.commit()
    monkeypatch.setattr(portal, "resolve_portal_base_url", lambda _db: "https://portal.example")
    monkeypatch.setattr(portal, "get_portal_link_ttl_days", lambda _db: 30)

    state = portal._state(db, user)

    assert (state["e"], state["q"]) == (0, 1)
    assert "u" not in state
