from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.services.telegram_settings_service import build_telegram_settings_response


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


def test_oidc_trusted_origin_strips_access_path(db):
    response = build_telegram_settings_response(db, request_root="https://panel.example/panel")

    assert response.oidc_trusted_origin == "https://panel.example"
    assert response.oidc_callback_url == "https://panel.example/panel/api/auth/telegram/oidc/callback"
    assert response.mini_app_url == "https://panel.example/panel/api/tg-mini"


def test_oidc_trusted_origin_with_port_keeps_origin_only(db):
    response = build_telegram_settings_response(db, request_root="https://panel.example:8443/edge/panel")

    assert response.oidc_trusted_origin == "https://panel.example:8443"
    assert response.oidc_callback_url.startswith("https://panel.example:8443/edge/panel/api/")


def test_auth_method_none_survives_save(db):
    from app.models import User, UserRole
    from app.schemas import TelegramSettingsUpdate
    from app.services.admin_action_context import AdminActor
    from app.services.telegram_settings_service import update_telegram_settings

    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()
    db.refresh(admin)
    result = update_telegram_settings(
        TelegramSettingsUpdate(auth_method="none"),
        db=db,
        admin=admin,
        actor=AdminActor(user_id=admin.id, username=admin.username, source="web"),
        request_root="https://panel.example/panel",
        public_webhook_root=True,
        audit=False,
    )

    assert result.auth_method == "none"
    assert result.legacy_login_enabled is False
    assert result.oidc_enabled is False
    assert result.oidc_trusted_origin == "https://panel.example"
