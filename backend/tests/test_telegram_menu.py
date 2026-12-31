from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserAccessRequest, UserRole
from app.services import user_access_requests as uar
from app.services.app_setting_store import _set_setting
from app.services.telegram_bot_handlers import menu
from app.services.telegram_bot_handlers.base import BotContext, TelegramBotSettingsSnapshot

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


def _user(user_id: int, username: str, telegram_id: str) -> User:
    return User(
        id=user_id,
        username=username,
        password_hash="x",
        role=UserRole.user,
        telegram_id=telegram_id,
    )


def _ctx(db, user: User | None, *, telegram_user_id: str) -> BotContext:
    return BotContext(
        db=db,
        bot_token="bot-token",
        chat_id=int(telegram_user_id),
        telegram_user_id=telegram_user_id,
        user=user,
        settings=_SNAP,
    )


def _callbacks(keyboard: dict) -> list[str]:
    return [
        button["callback_data"]
        for row in keyboard["inline_keyboard"]
        for button in row
        if "callback_data" in button
    ]


def test_fallback_menu_shows_pay_for_linked_user_without_accept_new_requests(db):
    _set_setting(db, uar.SETTING_ACCEPT_REQUESTS, "false")
    db.commit()
    user = _user(2, "ivan", telegram_id="796")

    keyboard = menu.build_more_inline_menu(_ctx(db, user, telegram_user_id="796"))
    assert "nav:pay_request" in _callbacks(keyboard)

    guest_keyboard = menu.build_more_inline_menu(_ctx(db, None, telegram_user_id="797"))
    assert "nav:pay_request" not in _callbacks(guest_keyboard)


def test_queue_rechecks_role_feature_and_expiry_on_click(db, monkeypatch):
    from app.services.telegram_bot_handlers import access_requests

    enabled = {"user_provisioning", "user_messaging"}
    monkeypatch.setattr(menu, "get_feature_service", lambda: SimpleNamespace(is_enabled=enabled.__contains__))
    monkeypatch.setattr(menu, "send_message", AsyncMock())
    render = AsyncMock()
    monkeypatch.setattr(access_requests, "send_or_edit", render)
    admin = _user(1, "operator", "42")
    admin.role = UserRole.admin
    db.add(admin)
    db.add_all(UserAccessRequest(telegram_id=str(i), request_type="new_user") for i in range(101, 107))
    db.commit()
    ctx = _ctx(db, admin, telegram_user_id="42")

    def click(data):
        asyncio.run(menu.handle_menu_callback(ctx, data, message_id=10))
        return _callbacks(render.call_args.kwargs["markup"])

    assert "nav:requests:1" in click("nav:requests:0")
    assert "nav:request_card:6" in click("nav:requests:1")
    assert "ar:a:6" in click("nav:request_card:6")
    guest = _ctx(db, None, telegram_user_id="106")
    assert uar.pending_guest_request(db, guest.telegram_user_id).id == 6
    db.get(UserAccessRequest, 6).created_at = datetime.utcnow() - timedelta(days=uar.PENDING_REQUEST_TTL_DAYS + 1)
    db.commit()
    assert uar.pending_guest_request(db, guest.telegram_user_id) is None
    assert "ar:a:6" not in click("nav:request_card:6")
    monkeypatch.setattr(access_requests, "_reply", AsyncMock())
    asyncio.run(access_requests.handle_admin_request_callback(ctx, "ar:r:6", message_id=None))
    assert db.get(UserAccessRequest, 6).status == "pending"
    enabled.clear()
    asyncio.run(access_requests.handle_admin_request_callback(ctx, "ar:r:1", message_id=None))
    assert db.get(UserAccessRequest, 1).status == "pending"
    click("nav:request_card:1")
    enabled.add("user_provisioning")
    admin.role = UserRole.user
    click("nav:request_card:1")
    click("nav:requests:0")
    assert render.await_count == 4
    assert menu.send_message.await_count == 3
