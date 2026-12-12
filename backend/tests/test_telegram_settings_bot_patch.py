"""Settings toggles from the Telegram bot and Mini App must not crash (telegram-02-F1).

`update_telegram_settings` gained a `background: BackgroundTasks` parameter in 2.27.0.
Direct callers kept passing four positionals, so `background` received the DB session
and `db` received the admin user, and every toggle from the bot or Mini App raised
AttributeError inside `_set_setting`.
"""

from __future__ import annotations

import pytest
from fastapi import BackgroundTasks, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.auth import require_admin, require_tg_mini_admin
from app.database import Base, get_db
from app.models import User, UserRole
from app.routers import settings_telegram as settings_telegram_module
from app.routers.settings_telegram import router as settings_telegram_router
from app.routers.settings_telegram import update_telegram_settings
from app.routers.tg_mini import settings as tg_mini_settings
from app.schemas import TelegramSettingsUpdate
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.telegram_bot_handlers.base import BotContext, TelegramBotSettingsSnapshot
from app.services.telegram_bot_handlers.settings import _apply_telegram_patch


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine)
    session = make()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def admin(db: Session) -> User:
    user = User(
        username="tg_settings_admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="424242",
    )
    db.add(user)
    db.commit()
    return user


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "PATCH",
            "path": "/api/settings/telegram",
            "headers": [],
            "scheme": "https",
            "server": ("panel.example", 443),
            "client": ("127.0.0.1", 0),
        }
    )


def _bot_context(db: Session, admin: User) -> BotContext:
    return BotContext(
        db=db,
        bot_token="123:token",
        chat_id=424242,
        telegram_user_id="424242",
        user=admin,
        settings=TelegramBotSettingsSnapshot(
            bot_token="123:token",
            interactive_enabled=True,
            bot_username="bot",
            webhook_set_at="",
            webhook_secret_set=True,
            token_set=True,
        ),
        mini_app_url="",
    )


@pytest.mark.parametrize("enabled", [True, False])
def test_bot_settings_toggle_is_applied(db: Session, admin: User, enabled: bool):
    response = _apply_telegram_patch(
        _bot_context(db, admin),
        TelegramSettingsUpdate(notify_enabled=enabled),
        log_details=f"field=notify_enabled; value={enabled}",
    )

    assert response.notify_enabled is enabled
    assert _get_setting(db, "telegram_notify_enabled", "<unset>") == ("true" if enabled else "false")


@pytest.mark.parametrize("enabled", [True, False])
def test_mini_app_settings_toggle_is_applied(db: Session, admin: User, enabled: bool):
    response = tg_mini_settings.mini_update_telegram_settings(
        TelegramSettingsUpdate(notify_enabled=enabled),
        _request(),
        background=BackgroundTasks(),
        db=db,
        admin=admin,
    )

    assert response.notify_enabled is enabled
    assert _get_setting(db, "telegram_notify_enabled", "<unset>") == ("true" if enabled else "false")


def test_patch_route_keeps_background_injection(db: Session, admin: User):
    app = FastAPI()
    app.include_router(settings_telegram_router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin

    response = TestClient(app).patch("/api/settings/telegram", json={"notify_enabled": True})

    assert response.status_code == 200
    assert response.json()["notify_enabled"] is True
    assert _get_setting(db, "telegram_notify_enabled", "<unset>") == "true"


def test_mini_app_route_keeps_background_injection(db: Session, admin: User):
    app = FastAPI()
    app.include_router(tg_mini_settings.router, prefix="/api/tg-mini")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_tg_mini_admin] = lambda: admin

    response = TestClient(app).patch("/api/tg-mini/telegram-settings", json={"notify_enabled": True})

    assert response.status_code == 200
    assert response.json()["notify_enabled"] is True
    assert _get_setting(db, "telegram_notify_enabled", "<unset>") == "true"


def test_saved_settings_schedule_bot_command_resync(db: Session, admin: User, monkeypatch):
    _set_setting(db, "telegram_bot_token", "123:token")
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    db.commit()
    synced: list[str] = []
    monkeypatch.setattr(settings_telegram_module, "_sync_bot_commands_best_effort", synced.append)

    app = FastAPI()
    app.include_router(settings_telegram_router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    response = TestClient(app).patch("/api/settings/telegram", json={"notify_enabled": True})

    assert response.status_code == 200
    assert synced == ["123:token"]


def test_positional_direct_call_is_rejected(db: Session, admin: User):
    """Direct callers must pass keywords: a positional call used to bind background=Session, db=User."""
    with pytest.raises(TypeError):
        update_telegram_settings(TelegramSettingsUpdate(notify_enabled=True), _request(), db, admin)
