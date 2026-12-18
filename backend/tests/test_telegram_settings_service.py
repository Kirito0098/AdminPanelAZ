from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.schemas import TelegramSettingsUpdate
from app.services import telegram_settings_service as tss
from app.services.app_setting_store import _get_setting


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
def admin(db: User) -> User:
    user = User(
        username="audit-admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_saving_telegram_settings_updates_saved_mini_app_url(db, admin):
    result = tss.update_telegram_settings(
        TelegramSettingsUpdate(interactive_enabled=False),
        db=db,
        admin=admin,
        actor=SimpleNamespace(user_id=admin.id, username=admin.username, source="web", remote_addr=None, client_timezone=None),
        request_root="https://panel.example/panel",
        public_webhook_root=False,
        audit=False,
    )

    assert result.mini_app_url == "https://panel.example/panel/api/tg-mini"
    assert _get_setting(db, "telegram_mini_app_url") == "https://panel.example/panel/api/tg-mini"
