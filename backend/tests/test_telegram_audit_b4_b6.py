"""Regression tests for Telegram audit findings B4–B6 (access requests, receipts, pay visibility)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    TelegramWidget,
    User,
    UserAccessRequest,
    UserActionLog,
    UserRole,
)
from app.services import telegram_bot_i18n as i18n
from app.services import telegram_link
from app.services import user_access_requests as uar
from app.services.telegram_bot_handlers import access_requests as ar
from app.services.telegram_bot_handlers import menu
from app.services.telegram_bot_handlers.base import (
    BotContext,
    TelegramBotSettingsSnapshot,
    resolve_user,
)
from app.services.telegram_widgets import access_request as widget_access_request
from app.services.telegram_widgets import hub

_SNAP = TelegramBotSettingsSnapshot(
    bot_token="bot-token",
    interactive_enabled=True,
    bot_username="bot",
    webhook_set_at="",
    webhook_secret_set=True,
    token_set=True,
)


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


def _user(user_id: int, username: str, role: UserRole = UserRole.user, *, telegram_id: str | None = None, is_active: bool = True) -> User:
    return User(
        id=user_id,
        username=username,
        password_hash="x",
        role=role,
        telegram_id=telegram_id,
        is_active=is_active,
    )


def _ctx(db, user: User | None, *, telegram_user_id: str = "1", chat_id: int = 1) -> BotContext:
    return BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=chat_id,
        telegram_user_id=telegram_user_id,
        user=user,
        settings=_SNAP,
        telegram_username="tguser",
        telegram_name="TG User",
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


@pytest.fixture()
def bot_io(monkeypatch):
    sent: list[tuple[str, dict]] = []
    answered: list[tuple[str, dict]] = []
    edited: list[tuple[int, dict]] = []

    async def fake_send(_token, _chat_id, text, **kwargs):
        sent.append((str(text), kwargs))
        return True

    async def fake_answer(_token, callback_id, **kwargs):
        answered.append((callback_id, kwargs))
        return True

    async def fake_edit(_token, _chat_id, message_id, **kwargs):
        edited.append((message_id, kwargs))
        return True

    monkeypatch.setattr(ar, "send_message", fake_send)
    monkeypatch.setattr(ar, "answer_callback_query", fake_answer)
    monkeypatch.setattr(ar, "edit_message_reply_markup", fake_edit)
    return {"sent": sent, "answered": answered, "edited": edited}


def _decision_spies(monkeypatch, *, approve_result=None, reject_result=None):
    calls: dict[str, list] = {"approve": [], "reject": [], "admin_text": []}

    def fake_approve(db, *, request_id, admin, preset_id=None, ad_hoc=None):
        calls["approve"].append({"request_id": request_id, "preset_id": preset_id, "ad_hoc": ad_hoc})
        row = db.get(UserAccessRequest, request_id)
        if row is not None:
            row.status = "approved"
            db.commit()
        return approve_result if approve_result is not None else row

    def fake_reject(db, *, request_id, admin, reason=None, ban=False):
        calls["reject"].append({"request_id": request_id, "reason": reason, "ban": ban})
        row = db.get(UserAccessRequest, request_id)
        if row is not None:
            row.status = "rejected"
            db.commit()
        return reject_result if reject_result is not None else row

    async def fake_sync(_db, _req, *, text):
        calls["admin_text"].append(text)

    async def fake_refresh(request_id):
        calls.setdefault("refresh", []).append(request_id)

    monkeypatch.setattr(uar, "approve_request", fake_approve)
    monkeypatch.setattr(uar, "reject_request", fake_reject)
    monkeypatch.setattr(uar, "sync_admin_request_messages", fake_sync)
    monkeypatch.setattr("app.services.telegram_widgets.refresh_access_request_cards", fake_refresh)
    return calls


# --- B4 / ADM-05 / HW-03: единое решение заявки ---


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


def test_decide_new_user_without_default_preset_raises_preset_required(db, monkeypatch):
    admin = _user(1, "root", UserRole.admin, telegram_id="1")
    request = _request(db, request_type="new_user", telegram_id="779")
    db.add(admin)
    db.commit()

    with pytest.raises(uar.PresetRequired):
        uar.decide_access_request(db, request_id=request.id, admin=admin, approve=True)


def test_hub_decide_uses_unified_service_and_passes_30_days(db, monkeypatch):
    admin = _user(1, "root", UserRole.admin, telegram_id="1")
    request = _request(db, request_type="extend_access", telegram_id="780")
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
    admin = _user(1, "root", UserRole.admin, telegram_id="1")
    request = _request(db, request_type="new_user", telegram_id="781")
    db.add(admin)
    db.commit()

    def fake_decide(_db, **_kwargs):
        raise exc

    monkeypatch.setattr(uar, "decide_access_request", fake_decide)

    assert hub._decide(db, request.id, approve=True, admin=admin) == code


def test_hub_decide_schedules_sync_through_unified_service(db, monkeypatch):
    admin = _user(1, "root", UserRole.admin, telegram_id="1")
    request = _request(db, request_type="add_config", telegram_id="782")
    db.add(admin)
    db.commit()
    synced: list[int] = []
    monkeypatch.setattr(uar, "approve_request", lambda db, *, request_id, admin, preset_id=None, ad_hoc=None: db.get(UserAccessRequest, request_id))
    monkeypatch.setattr(uar, "_schedule_decision_cards_sync", lambda req, *, admin_username, approved: synced.append(req.id))

    assert hub._decide(db, request.id, approve=True, admin=admin) == "ok"
    assert synced == [request.id]


def test_bot_approve_e60_audits_and_syncs(db, bot_io, monkeypatch):
    admin = _user(1, "root", UserRole.admin, telegram_id="1")
    owner = _user(2, "ivan", telegram_id="783")
    request = _request(db, request_type="extend_access", telegram_id="783", user_id=2)
    db.add_all([admin, owner])
    db.commit()
    calls = _decision_spies(monkeypatch)

    handled = asyncio.run(
        ar.handle_admin_request_callback(
            _ctx(db, admin, telegram_user_id="1", chat_id=1),
            f"ar:e60:{request.id}",
            message_id=None,
            callback_id="cb",
        )
    )

    assert handled is True
    assert calls["approve"][0]["ad_hoc"] == {"days": 60}
    assert calls["refresh"] == [request.id]
    log = db.query(UserActionLog).filter(UserActionLog.action == "access_request_approve").one()
    assert log.username == "root"
    assert bot_io["answered"] == [("cb", {})]


# --- B5: единый помощник создания заявки, ar:ext, чек, неактивная привязка ---


def test_submit_helper_handles_all_domain_errors(db, bot_io, monkeypatch):
    user = _user(2, "ivan", telegram_id="790")
    db.add(user)
    db.commit()
    cases = [
        (uar.RequestsClosed("Приём заявок временно закрыт"), i18n.REQUESTS_CLOSED),
        (uar.AlreadyPending("У вас уже есть заявка в ожидании рассмотрения"), "У вас уже есть заявка в ожидании рассмотрения"),
        (uar.CooldownActive("Подать заявку повторно можно не ранее чем через 24 ч после отказа"), "не ранее"),
        (uar.NotBound("x"), i18n.CHAT_NEED_LINK),
    ]
    for exc, expected in cases:
        bot_io["sent"].clear()
        monkeypatch.setattr(ar, "submit_access_request", lambda *_a, _e=exc, **_k: (_ for _ in ()).throw(_e))
        asyncio.run(ar.handle_pay_request(_ctx(db, user, telegram_user_id="790")))
        assert len(bot_io["sent"]) == 1
        assert expected in bot_io["sent"][0][0]


def test_ar_ext_sends_payment_created_text_and_catches_cooldown(db, bot_io, monkeypatch):
    user = _user(2, "ivan", telegram_id="791")
    db.add(user)
    db.commit()
    monkeypatch.setattr(ar, "submit_access_request", lambda *_a, **_k: object())

    assert asyncio.run(
        ar.handle_admin_request_callback(
            _ctx(db, user, telegram_user_id="791"),
            "ar:ext",
            message_id=None,
            callback_id="cb",
        )
    )
    assert bot_io["sent"][-1][0] == i18n.PAY_REQUEST_CREATED

    bot_io["sent"].clear()
    def cooldown(*_a, **_k):
        raise uar.CooldownActive("Подать заявку повторно можно не ранее чем через 24 ч после отказа")

    monkeypatch.setattr(ar, "submit_access_request", cooldown)
    asyncio.run(
        ar.handle_admin_request_callback(
            _ctx(db, user, telegram_user_id="791"),
            "ar:ext",
            message_id=None,
            callback_id="cb",
        )
    )
    assert bot_io["sent"] == [("Подать заявку повторно можно не ранее чем через 24 ч после отказа", {})]


def test_pay_request_works_with_accept_new_requests_disabled(db, bot_io, monkeypatch):
    user = _user(2, "ivan", telegram_id="792")
    db.add(user)
    db.commit()
    submitted: list[dict] = []
    monkeypatch.setattr(ar, "submit_access_request", lambda _db, **kwargs: submitted.append(kwargs) or object())

    asyncio.run(ar.handle_pay_request(_ctx(db, user, telegram_user_id="792")))

    assert submitted and submitted[0]["request_type"] == "extend_access"
    assert bot_io["sent"][-1][0] == i18n.PAY_REQUEST_CREATED


def test_extend_and_add_config_real_submit_ignore_accept_new_requests(db, bot_io):
    user = _user(2, "ivan", telegram_id="7920")
    db.add(user)
    db.commit()
    ctx = _ctx(db, user, telegram_user_id="7920")

    asyncio.run(ar.handle_pay_request(ctx))
    assert bot_io["sent"][-1][0] == i18n.PAY_REQUEST_CREATED
    asyncio.run(ar.handle_request_more_config(ctx))
    assert bot_io["sent"][-1][0] == i18n.REQUEST_MORE_SUBMITTED
    types = {
        row.request_type
        for row in db.query(UserAccessRequest)
        .filter(UserAccessRequest.telegram_id == "7920")
        .all()
    }
    assert types == {"extend_access", "add_config"}


def test_photo_for_add_config_request_gets_hint_and_is_not_attached(db, bot_io, monkeypatch):
    user = _user(2, "ivan", telegram_id="793")
    request = _request(db, request_type="add_config", telegram_id="793", user_id=2)
    db.add(user)
    db.commit()
    card = AsyncMock()
    monkeypatch.setattr(ar, "send_receipt_card_to_admins", card)

    handled = asyncio.run(
        ar.handle_request_photo(
            _ctx(db, user, telegram_user_id="793"),
            {"message_id": 1, "photo": [{"file_id": "receipt"}]},
        )
    )

    assert handled is True
    db.refresh(request)
    assert request.receipt_file_id is None
    card.assert_not_awaited()
    assert bot_io["sent"] == [(i18n.RECEIPT_ONLY_FOR_EXTEND, {})]


def test_attach_receipt_from_update_rejects_non_extend_request(db):
    request = _request(db, request_type="add_config", telegram_id="794")
    with pytest.raises(ValueError) as excinfo:
        uar.attach_receipt_from_update(
            db,
            request_id=request.id,
            message={"photo": [{"file_id": "receipt"}]},
            telegram_id="794",
        )
    assert "продлен" in str(excinfo.value)
    db.refresh(request)
    assert request.receipt_file_id is None


def test_inactive_account_is_not_bound_and_code_is_not_consumed(db):
    user = _user(2, "disabled", telegram_id=None, is_active=False)
    db.add(user)
    db.commit()
    code, _ttl = telegram_link.create_link_code(db, user)

    ok, message, bound = telegram_link.redeem_link_code(db, code, "795")

    assert (ok, bound) == (False, None)
    assert "отключ" in message.lower()
    db.refresh(user)
    assert user.telegram_id is None
    assert resolve_user(db, "795") is None
    stored = telegram_link._load_codes(db)
    assert len(stored) == 1

    user.is_active = True
    db.commit()
    ok2, message2, bound2 = telegram_link.redeem_link_code(db, code, "795")
    assert ok2 is True, message2
    assert bound2 is not None and bound2.id == user.id


# --- B6: видимость «Оплатить (чек)» и мёртвые ветки ---


def test_fallback_menu_shows_pay_for_linked_user_without_accept_new_requests(db):
    user = _user(2, "ivan", telegram_id="796")
    keyboard = menu.build_more_inline_menu(_ctx(db, user, telegram_user_id="796"))
    callbacks = [
        button["callback_data"]
        for row in keyboard["inline_keyboard"]
        for button in row
        if "callback_data" in button
    ]
    assert "nav:pay_request" in callbacks

    guest_keyboard = menu.build_more_inline_menu(_ctx(db, None, telegram_user_id="797"))
    guest_callbacks = [
        button["callback_data"]
        for row in guest_keyboard["inline_keyboard"]
        for button in row
        if "callback_data" in button
    ]
    assert "nav:pay_request" not in guest_callbacks


def test_hub_user_menu_and_actions_show_pay_without_accept_new_requests():
    user = _user(2, "ivan", telegram_id="798")
    labels = [item[1] for item in hub._menu_items(SimpleNamespace(), "user", 0)]
    assert "Оплатить (чек)" in labels
    assert "pay_request" in hub._allowed_actions(SimpleNamespace(), user, "user")


# --- HW-09: обновление хаба заявителя ---


def test_refresh_request_cards_also_refreshes_applicant_hub(db, monkeypatch):
    request = _request(db, request_type="new_user", telegram_id="799", status="approved")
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
    monkeypatch.setattr(widget_access_request, "_bot_token", lambda _db: "bot-token")
    set_view = AsyncMock()
    monkeypatch.setattr(hub, "_set_view", set_view)

    asyncio.run(widget_access_request.refresh_access_request_cards(request.id))

    set_view.assert_awaited_once()
    called_row = set_view.await_args.args[1]
    assert called_row.id == row.id
    assert set_view.await_args.kwargs["view"] == "menu"
