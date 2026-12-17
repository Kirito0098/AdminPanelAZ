"""`GET /settings/admin-notify`: пустой список получателей означает «все привязанные».

Серверная семантика (`telegram_recipients.filter_notify_recipients`) не меняется: пустая
настройка = все администраторы с Telegram ID. Панель должна получать явный флаг, чтобы
не выдавать «нет получателей» там, где рассылка идёт всем.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import User, UserRole
from app.routers.settings_telegram import router as settings_telegram_router
from app.services.app_setting_store import _set_setting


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
def admin(db):
    user = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    linked = User(
        username="ops",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="1002",
    )
    db.add_all([user, linked])
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def client(db, admin):
    app = FastAPI()
    app.include_router(settings_telegram_router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def test_unset_recipient_list_is_reported_as_all_admins(db, client):
    response = client.get("/api/settings/admin-notify")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recipient_user_ids"] == []
    assert body["recipient_user_ids_all"] is True


def test_explicit_recipients_are_not_reported_as_all(db, client):
    _set_setting(db, "telegram_notify_recipient_user_ids", "[2]")

    response = client.get("/api/settings/admin-notify")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recipient_user_ids"] == [2]
    assert body["recipient_user_ids_all"] is False


def test_saving_empty_list_means_nobody_and_explicit_all_sets_all_flag(db, client):
    _set_setting(db, "telegram_notify_recipient_user_ids", "[2]")

    response = client.patch("/api/settings/admin-notify", json={"recipient_user_ids": []})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recipient_user_ids"] == []
    assert body["recipient_user_ids_all"] is False

    response = client.patch("/api/settings/admin-notify", json={"recipient_user_ids_all": True})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recipient_user_ids"] == []
    assert body["recipient_user_ids_all"] is True
