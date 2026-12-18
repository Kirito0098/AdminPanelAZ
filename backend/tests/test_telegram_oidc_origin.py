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


@pytest.mark.parametrize(
    ("request_root", "expected_origin", "expected_prefix"),
    [
        (
            "https://panel.example/panel",
            "https://panel.example",
            "https://panel.example/panel/api/",
        ),
        (
            "https://panel.example:8443/edge/panel",
            "https://panel.example:8443",
            "https://panel.example:8443/edge/panel/api/",
        ),
    ],
)
def test_oidc_trusted_origin_strips_access_path(db, request_root, expected_origin, expected_prefix):
    response = build_telegram_settings_response(db, request_root=request_root)

    assert response.oidc_trusted_origin == expected_origin
    assert response.oidc_callback_url.startswith(expected_prefix)
    assert response.mini_app_url == f"{request_root}/api/tg-mini"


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
