"""Решения админа по заявкам, приём чеков и admin-notify из бота (telegram-01-F6).

``handle_admin_request_callback`` выдаёт доступ и продлевает его одним кликом по
карточке (``ar:a|ar:r|ar:e30|ar:e60|ar:ec|ar:ext``), ``handle_request_photo``
прикрепляет чек. Регресс в этих путях молча ломает выдачу доступа или обновление
карточек у всех админов, поэтому тесты пинят выбор плана, гейт на админа и
повторный клик по уже решённой заявке.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import ProvisioningPreset, User, UserAccessRequest, UserMessage, UserRole
from app.services import telegram_bot_i18n as i18n
from app.services.admin_notify import TG_NOTIFY_EVENT_GROUPS
from app.services.telegram_bot_handlers import access_requests as ar
from app.services.telegram_bot_handlers import settings as settings_handler
from app.services.telegram_bot_handlers import settings_admin_notify as an
from app.services.telegram_bot_handlers import settings_fsm
from app.services.telegram_bot_handlers.base import BotContext, TelegramBotSettingsSnapshot
from app.services.app_setting_store import _set_setting
from app.services import user_access_requests as uar
from app.services.user_access_requests import TelegramAlreadyBound

_SNAP = TelegramBotSettingsSnapshot(
    bot_token="bot-token",
    interactive_enabled=True,
    bot_username="bot",
    webhook_set_at="",
    webhook_secret_set=True,
    token_set=True,
)

_GROUP_KEYS = {group: tuple(keys) for group, _title, _icon, keys in TG_NOTIFY_EVENT_GROUPS}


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


@pytest.fixture()
def bot(monkeypatch):
    monkeypatch.setattr("app.services.telegram_bot_handlers.menu._feature_on", lambda key: key == "user_provisioning")
    calls: dict[str, list] = {"sent": [], "edited": [], "synced": []}

    async def fake_send(_token, chat_id, text, **kwargs):
        calls["sent"].append((str(text), kwargs))
        calls.setdefault("chats", []).append((str(chat_id), str(text)))
        return True

    async def fake_edit(_token, _chat_id, message_id, **kwargs):
        calls["edited"].append((message_id, kwargs))
        return True

    async def fake_sync(_db, _request, *, text):
        calls["synced"].append(text)

    async def fake_cards(_request_id):
        calls["cards"] = calls.get("cards", 0) + 1

    monkeypatch.setattr(ar, "send_message", fake_send)
    monkeypatch.setattr(ar, "edit_message_reply_markup", fake_edit)
    monkeypatch.setattr(uar, "sync_admin_request_messages", fake_sync)
    monkeypatch.setattr("app.services.telegram_widgets.refresh_access_request_cards", fake_cards)
    return calls


def _user(user_id: int, username: str, role: UserRole = UserRole.user, telegram_id: str | None = None) -> User:
    return User(
        id=user_id,
        username=username,
        password_hash="x",
        role=role,
        telegram_id=telegram_id,
    )


def _ctx(db, user: User | None, *, telegram_user_id: str = "1", mini_app_url: str = "") -> BotContext:
    return BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=int(telegram_user_id),
        telegram_user_id=telegram_user_id,
        user=user,
        settings=_SNAP,
        mini_app_url=mini_app_url,
    )


def _seed_request(db, **kwargs) -> UserAccessRequest:
    defaults = {"request_type": "add_config", "telegram_id": "2", "requested_count": 1, "status": "pending"}
    request = UserAccessRequest(**{**defaults, **kwargs})
    db.add(request)
    db.commit()
    db.refresh(request)
    return request


def _approve_spy(monkeypatch, recorded: list[dict], *, raises: Exception | None = None):
    def fake_approve(db, *, request_id, admin, preset_id=None, ad_hoc=None):
        if raises is not None:
            raise raises
        recorded.append({"request_id": request_id, "admin": admin, "preset_id": preset_id, "ad_hoc": ad_hoc})
        request = db.get(UserAccessRequest, request_id)
        request.status = "approved"
        db.commit()
        return request

    monkeypatch.setattr(uar, "approve_request", fake_approve)


def _reject_spy(monkeypatch, recorded: list[dict]):
    def fake_reject(db, *, request_id, admin, reason=None, ban=False):
        recorded.append({"request_id": request_id, "admin": admin, "reason": reason, "ban": ban})
        request = db.get(UserAccessRequest, request_id)
        request.status = "rejected"
        db.commit()
        return request

    monkeypatch.setattr(uar, "reject_request", fake_reject)


def _run_callback(db, user, data: str, *, message_id: int | None = None):
    return asyncio.run(
        ar.handle_admin_request_callback(
            _ctx(db, user, telegram_user_id=str(user.telegram_id or "1")),
            data,
            message_id=message_id,
        )
    )


def test_new_user_approval_uses_the_default_preset(db, bot, monkeypatch):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add_all([admin, ProvisioningPreset(name="base", is_default=True)])
    db.commit()
    request = _seed_request(db, request_type="new_user", telegram_id="5001")
    approved: list[dict] = []
    _approve_spy(monkeypatch, approved)

    handled = _run_callback(db, admin, f"ar:a:{request.id}")

    assert handled is True
    assert len(approved) == 1
    assert approved[0]["request_id"] == request.id
    assert approved[0]["preset_id"] is not None
    assert approved[0]["ad_hoc"] is None
    assert bot["synced"] == [i18n.ADMIN_REQUEST_APPROVED.format(admin="root")]
    assert bot["cards"] == 1


def test_new_user_approval_without_preset_points_to_the_panel(db, bot, monkeypatch):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add(admin)
    db.commit()
    request = _seed_request(db, request_type="new_user", telegram_id="5002")
    approved: list[dict] = []
    _approve_spy(monkeypatch, approved)

    handled = asyncio.run(
        ar.handle_admin_request_callback(
            _ctx(db, admin, mini_app_url="https://panel.example/api/tg-mini"),
            f"ar:a:{request.id}",
            message_id=None,
        )
    )

    assert handled is True
    assert approved == []
    need_preset = next(kwargs for text, kwargs in bot["sent"] if text == i18n.REQUEST_NEED_PRESET)
    assert need_preset["reply_markup"]["inline_keyboard"][0][0]["url"] == (
        f"https://panel.example/users?request={request.id}"
    )


@pytest.mark.parametrize(("requested_count", "granted"), [(3, 3), (0, 1)])
def test_add_config_approval_grants_requested_count_at_least_one(
    db, bot, monkeypatch, requested_count, granted
):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add(admin)
    db.commit()
    owner = _user(2, "ivan", telegram_id="5003")
    db.add(owner)
    db.commit()
    request = _seed_request(
        db, request_type="add_config", telegram_id="5003", user_id=owner.id, requested_count=requested_count
    )
    approved: list[dict] = []
    _approve_spy(monkeypatch, approved)

    assert _run_callback(db, admin, f"ar:a:{request.id}") is True

    assert approved[0]["ad_hoc"] == {"count": granted}
    assert approved[0]["preset_id"] is None


@pytest.mark.parametrize(("action", "days"), [("e30", 30), ("e60", 60)])
def test_extend_approval_sets_the_clicked_term(db, bot, monkeypatch, action, days):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add(admin)
    db.commit()
    owner = _user(2, "ivan", telegram_id="5005")
    db.add(owner)
    db.commit()
    request = _seed_request(db, request_type="extend_access", telegram_id="5005", user_id=owner.id)
    approved: list[dict] = []
    _approve_spy(monkeypatch, approved)

    assert _run_callback(db, admin, f"ar:{action}:{request.id}") is True

    assert approved[0]["ad_hoc"] == {"days": days}
    assert bot["synced"] == [i18n.ADMIN_REQUEST_APPROVED.format(admin="root")]


def test_reject_callback_rejects_and_relabels_the_card(db, bot, monkeypatch):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add(admin)
    db.commit()
    request = _seed_request(db, request_type="add_config", telegram_id="5006")
    rejected: list[dict] = []
    _reject_spy(monkeypatch, rejected)

    assert _run_callback(db, admin, f"ar:r:{request.id}") is True

    assert not rejected
    assert _run_callback(db, admin, f"ar:details:{request.id}") is True
    assert rejected[0]["reason"] == i18n.REJECT_REASONS["details"]
    assert rejected[0]["request_id"] == request.id
    assert bot["synced"] == [i18n.ADMIN_REQUEST_REJECTED.format(admin="root")]


def test_approve_callback_refuses_a_request_of_another_type(db, bot):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add(admin)
    db.commit()
    extend = _seed_request(db, request_type="extend_access", telegram_id="5007")
    new_user = _seed_request(db, request_type="new_user", telegram_id="5008")

    assert _run_callback(db, admin, f"ar:a:{extend.id}") is True
    assert _run_callback(db, admin, f"ar:e30:{new_user.id}") is True

    # Ответ приходит сообщением: нажатие уже подтверждено, второй ответ Telegram не показывает.
    assert len(bot["sent"]) == 2
    assert all(text for text, _kwargs in bot["sent"])
    assert bot["synced"] == []
    db.refresh(extend)
    db.refresh(new_user)
    assert extend.status == "pending"
    assert new_user.status == "pending"


def test_second_click_on_a_decided_request_clears_the_keyboard(db, bot, monkeypatch):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add(admin)
    db.commit()
    request = _seed_request(db, request_type="add_config", telegram_id="5009", status="approved")
    approved: list[dict] = []
    _approve_spy(monkeypatch, approved)

    assert _run_callback(db, admin, f"ar:a:{request.id}", message_id=77) is True

    assert approved == []
    assert bot["edited"] == [(77, {"reply_markup": {"inline_keyboard": []}})]
    assert [text for text, _kwargs in bot["sent"]] == [i18n.REQUEST_ALREADY_DECIDED]


def test_non_admin_click_is_refused_without_touching_the_request(db, bot, monkeypatch):
    user = _user(2, "ivan", UserRole.user, "2")
    db.add(user)
    db.commit()
    request = _seed_request(db, request_type="add_config", telegram_id="5010")
    approved: list[dict] = []
    _approve_spy(monkeypatch, approved)

    assert _run_callback(db, user, f"ar:a:{request.id}") is True

    assert approved == []
    assert [text for text, _kwargs in bot["sent"]] == [i18n.ADMIN_NO_RIGHTS]
    db.refresh(request)
    assert request.status == "pending"


def test_custom_extend_opens_the_panel_without_deciding(db, bot, monkeypatch):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add(admin)
    db.commit()
    request = _seed_request(db, request_type="extend_access", telegram_id="5011")
    approved: list[dict] = []
    _approve_spy(monkeypatch, approved)

    assert _run_callback(db, admin, f"ar:ec:{request.id}") is True

    assert approved == []
    texts = [text for text, _kwargs in bot["sent"]]
    assert i18n.REQUEST_EXTEND_CUSTOM_TEXT in texts
    assert any("users?request=" in text for text in texts)


def test_telegram_already_bound_shows_the_admin_detail_only(db, bot, monkeypatch):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add_all([admin, ProvisioningPreset(name="base", is_default=True)])
    db.commit()
    request = _seed_request(db, request_type="new_user", telegram_id="5012")
    _approve_spy(
        monkeypatch,
        [],
        raises=TelegramAlreadyBound(
            admin_detail="already-bound-detail", user_id=9, username="bob"
        ),
    )

    assert _run_callback(db, admin, f"ar:a:{request.id}") is True

    assert [(chat, text) for chat, text in bot["chats"]] == [
        ("1", "already-bound-detail"),
        ("5012", i18n.REQUEST_E1),
    ]
    assert bot["synced"] == []


def test_malformed_callback_data_is_ignored(db, bot):
    admin = _user(1, "root", UserRole.admin, "1")
    db.add(admin)
    db.commit()

    assert _run_callback(db, admin, "ar:a:not-a-number") is True
    assert _run_callback(db, admin, "ar:a:") is True

    assert bot["sent"] == []
    assert bot["edited"] == []


def test_extend_button_creates_a_request_for_a_bound_user(db, bot, monkeypatch):
    user = _user(2, "ivan", UserRole.user, "5013")
    db.add(user)
    db.commit()
    submitted: list[dict] = []

    def fake_submit(_db, **kwargs):
        submitted.append(kwargs)
        return UserAccessRequest(id=5, **kwargs)

    monkeypatch.setattr(ar, "submit_access_request", fake_submit)

    assert _run_callback(db, user, "ar:ext") is True

    assert submitted == [
        {
            "request_type": "extend_access",
            "telegram_id": "5013",
            "telegram_username": None,
            "telegram_name": None,
            "user_id": user.id,
            "requested_count": 1,
        }
    ]
    assert [text for text, _kwargs in bot["sent"]] == [i18n.PAY_REQUEST_CREATED]


def test_extend_button_for_unlinked_user_asks_to_link(db, bot):
    assert asyncio.run(ar.handle_admin_request_callback(_ctx(db, None), "ar:ext", message_id=None))

    assert [text for text, _kwargs in bot["sent"]] == [i18n.UNLINKED]


def _photo_message(message_id: int, file_ids: tuple[str, ...]) -> dict:
    return {
        "message_id": message_id,
        "photo": [{"file_id": file_id} for file_id in file_ids],
    }


def test_photo_attaches_the_receipt_and_sends_the_card_to_admins(db, bot, monkeypatch):
    user = _user(2, "ivan", telegram_id="77001")
    db.add(user)
    db.commit()
    request = _seed_request(db, request_type="extend_access", telegram_id="77001", user_id=user.id)
    card = AsyncMock()
    monkeypatch.setattr(ar, "send_receipt_card_to_admins", card)

    from app.services.telegram_bot import _dispatch_callback
    from app.services.telegram_bot_handlers.fsm_reset import reset_user_flows

    ctx = _ctx(db, user, telegram_user_id="77001")

    def upload(number):
        asyncio.run(ar.handle_request_photo(ctx, _photo_message(number, ("small", "large"))))
        return bot["sent"][-1][1].get("reply_markup", {}).get("inline_keyboard", [])

    def click(button):
        asyncio.run(_dispatch_callback(ctx, button["callback_data"], message_id=910))

    assert not upload(898)
    card.assert_not_awaited()
    asyncio.run(ar.handle_pay_request(ctx))
    first = upload(899)
    click(first[1][0])
    asyncio.run(ar.handle_pay_request(ctx))
    second = upload(900)
    reset_user_flows(ctx.telegram_user_id)
    click(second[0][0])
    asyncio.run(ar.handle_pay_request(ctx))
    last = upload(901)
    assert bot["sent"][-1][1]["reply_to_message_id"] == 901
    click(first[0][0])
    assert request.receipt_file_id is None
    card.assert_not_awaited()
    click(last[0][0])
    click(last[0][0])
    db.refresh(request)
    assert request.receipt_file_id == "large"
    assert card.await_count == 1
    assert card.await_args.args[1].id == request.id
    receipt_in_chat = db.query(UserMessage).filter(UserMessage.attachment_file_id == "large").one()
    assert receipt_in_chat.user_id == user.id


def test_photo_without_a_pending_request_falls_through(db, bot):
    user = _user(2, "ivan", telegram_id="77002")
    db.add(user)
    db.commit()

    handled = asyncio.run(
        ar.handle_request_photo(_ctx(db, user, telegram_user_id="77002"), _photo_message(902, ("only",)))
    )

    assert handled is False
    assert bot["sent"] == []


def test_document_instead_of_a_photo_gets_a_neutral_answer(db, bot):
    user = _user(2, "ivan", telegram_id="77003")
    db.add(user)
    db.commit()
    request = _seed_request(db, request_type="extend_access", telegram_id="77003", user_id=user.id)

    handled = asyncio.run(
        ar.handle_request_photo(
            _ctx(db, user, telegram_user_id="77003"),
            {"message_id": 903, "document": {"file_id": "doc"}},
        )
    )

    assert handled is True
    assert [text for text, _kwargs in bot["sent"]] == [i18n.RECEIPT_NOT_PHOTO]
    db.refresh(request)
    assert request.receipt_file_id is None


def test_document_handler_answers_only_when_a_request_is_pending(db, bot):
    user = _user(2, "ivan", telegram_id="77004")
    db.add(user)
    db.commit()

    ctx = _ctx(db, user, telegram_user_id="77004")
    assert asyncio.run(ar.handle_request_document(ctx)) is False
    assert bot["sent"] == []

    _seed_request(db, request_type="extend_access", telegram_id="77004", user_id=user.id)
    assert asyncio.run(ar.handle_request_document(ctx)) is True
    assert [text for text, _kwargs in bot["sent"]] == [i18n.RECEIPT_NOT_PHOTO]


@pytest.fixture()
def notify_bot(monkeypatch):
    calls: dict[str, list] = {"sent": [], "menu": []}

    async def fake_send(_token, _chat_id, text, **kwargs):
        calls["sent"].append((str(text), kwargs))
        return True

    async def fake_send_or_edit(_ctx, text, *, markup=None, message_id=None):
        calls["menu"].append((text, message_id))

    monkeypatch.setattr(an, "send_message", fake_send)
    monkeypatch.setattr(an, "_send_or_edit", fake_send_or_edit)
    monkeypatch.setattr(settings_handler, "send_message", fake_send)
    settings_fsm.clear_all()
    try:
        yield calls
    finally:
        settings_fsm.clear_all()


def test_group_toggle_enables_only_that_groups_events(db, notify_bot):
    admin = _user(1, "root", UserRole.admin, "1001")
    db.add(admin)
    db.commit()
    ctx = _ctx(db, admin, telegram_user_id="1001")

    asyncio.run(an.handle_admin_notify_callback(ctx, "st:an:all:0", message_id=None))
    db.refresh(admin)
    assert set(admin.get_tg_notify_events().values()) == {False}

    asyncio.run(an.handle_admin_notify_callback(ctx, "st:an:ge:requests:1", message_id=None))

    db.refresh(admin)
    events = admin.get_tg_notify_events()
    group_keys = _GROUP_KEYS["requests"]
    assert {key for key in group_keys if events[key]} == set(group_keys)
    assert events["login_success"] is False
    assert events["client_ban"] is False
    assert notify_bot["menu"]


def test_telegram_id_fsm_saves_and_clears_the_recipient(db, notify_bot):
    admin = _user(1, "root", UserRole.admin, "1001")
    db.add(admin)
    db.commit()
    ctx = _ctx(db, admin, telegram_user_id="1001")

    asyncio.run(an.handle_admin_notify_callback(ctx, "st:an:ask:tgid", message_id=None))
    assert settings_fsm.get_pending("1001").field == "an_tgid"

    assert asyncio.run(an.handle_admin_notify_text(ctx, "12-abc")) is True
    assert settings_fsm.get_pending("1001") is not None
    db.refresh(admin)
    assert admin.telegram_id == "1001"

    assert asyncio.run(an.handle_admin_notify_text(ctx, "123456789")) is True
    assert settings_fsm.get_pending("1001") is None
    db.refresh(admin)
    assert admin.telegram_id == "123456789"

    settings_fsm.set_pending("1001", "an_tgid")
    assert asyncio.run(an.handle_admin_notify_text(ctx, "-")) is True
    db.refresh(admin)
    assert admin.telegram_id is None


def test_non_admin_cannot_open_or_change_admin_notify(db, notify_bot):
    user = _user(2, "ivan", UserRole.user, "2002")
    db.add(user)
    db.commit()
    ctx = _ctx(db, user, telegram_user_id="2002")

    asyncio.run(an.handle_settings_admin_notify(ctx))
    asyncio.run(an.handle_admin_notify_callback(ctx, "st:an:all:0", message_id=None))

    assert [text for text, _kwargs in notify_bot["sent"]] == [i18n.ADMIN_ONLY, i18n.ADMIN_ONLY]
    assert notify_bot["menu"] == []
    db.refresh(user)
    assert user.get_tg_notify_events() == {}


def test_admin_notify_menu_escapes_telegram_id_html():
    settings = SimpleNamespace(
        telegram_id="123<&",
        notify_enabled=False,
        bot_token_set=False,
        events=[],
    )

    menu = an._format_admin_notify_menu(settings)

    assert "<code>123&lt;&amp;</code>" in menu
    assert "123<&" not in menu


@pytest.mark.parametrize("data", ["st:an:all:abc", "st:an:unknown-action"])
def test_invalid_admin_notify_callback_keeps_events_and_replies(db, notify_bot, data):
    admin = _user(1, "root", UserRole.admin, "1001")
    db.add(admin)
    db.commit()
    ctx = _ctx(db, admin, telegram_user_id="1001")

    asyncio.run(an.handle_admin_notify_callback(ctx, data, message_id=None))

    db.refresh(admin)
    assert admin.get_tg_notify_events() == {}
    assert notify_bot["sent"] and notify_bot["sent"][0][0]


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (uar.RequestsClosed("closed-sentinel"), "closed-sentinel"),
        (uar.AlreadyPending("pending-sentinel"), "pending-sentinel"),
        (uar.CooldownActive("cooldown-sentinel"), "cooldown-sentinel"),
        (uar.NotBound("ignored"), i18n.CHAT_NEED_LINK),
    ],
)
def test_submit_helper_handles_all_domain_errors(db, bot, monkeypatch, exc, expected):
    user = _user(2, "ivan", telegram_id="790")
    db.add(user)
    db.commit()

    def fail(*_args, _exc=exc, **_kwargs):
        raise _exc

    monkeypatch.setattr(ar, "submit_access_request", fail)

    asyncio.run(ar.handle_pay_request(_ctx(db, user, telegram_user_id="790")))

    assert [text for text, _kwargs in bot["sent"]] == [expected]


def test_photo_for_add_config_request_gets_hint_and_is_not_attached(db, bot, monkeypatch):
    user = _user(2, "ivan", telegram_id="793")
    request = _seed_request(db, request_type="add_config", telegram_id="793", user_id=2)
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
    assert bot["sent"] == [(i18n.RECEIPT_ONLY_FOR_EXTEND, {})]


def test_extend_and_add_config_real_submit_ignore_accept_new_requests(db, bot):
    user = _user(2, "ivan", telegram_id="7920")
    db.add(user)
    db.commit()
    _set_setting(db, uar.SETTING_ACCEPT_REQUESTS, "false")
    db.commit()
    ctx = _ctx(db, user, telegram_user_id="7920")

    asyncio.run(ar.handle_pay_request(ctx))
    assert bot["sent"][-1][0] == i18n.PAY_REQUEST_CREATED
    asyncio.run(ar.handle_request_more_config(ctx))
    assert bot["sent"][-1][0] == i18n.REQUEST_MORE_SUBMITTED
    types = {
        row.request_type
        for row in db.query(UserAccessRequest)
        .filter(UserAccessRequest.telegram_id == "7920")
        .all()
    }
    assert types == {"extend_access", "add_config"}


def test_admin_request_keyboard_links_requests_mini_app_page(db):
    from app.services.app_setting_store import _set_setting

    _set_setting(db, "telegram_bot_username", "@AzPanelBot")
    db.commit()
    request = _seed_request(db)
    keyboard = uar._admin_request_keyboard(db, request)
    urls = [
        button["url"]
        for row in keyboard["inline_keyboard"]
        for button in row
        if "url" in button
    ]
    assert urls == ["https://t.me/AzPanelBot?startapp=requests"]
