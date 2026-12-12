"""Админские broadcast-события не должны поднимать всех пользователей с Telegram."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.services import admin_notify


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


def _user(user_id: int, username: str, role: UserRole, telegram_id: str | None) -> User:
    return User(
        id=user_id,
        username=username,
        password_hash="x",
        role=role,
        telegram_id=telegram_id,
    )


def _patch_telegram(monkeypatch) -> None:
    settings = {"telegram_notify_enabled": "true", "telegram_bot_token": "token"}
    monkeypatch.setattr(
        admin_notify,
        "_get_setting",
        lambda _db, key, default="": settings.get(key, default),
    )
    monkeypatch.setattr(
        admin_notify, "get_feature_service", lambda: MagicMock(is_enabled=lambda _name: True)
    )
    monkeypatch.setattr(admin_notify, "write_admin_panel_notification", MagicMock())
    monkeypatch.setattr(admin_notify, "dispatch_admin_notify", MagicMock())
    monkeypatch.setattr(
        admin_notify, "filter_notify_recipients", lambda users, _getter: list(users)
    )


def _seeded_users(db) -> User:
    admin = _user(1, "root", UserRole.admin, "1001")
    db.add(admin)
    for index in range(50):
        db.add(_user(100 + index, f"user{index}", UserRole.user, str(2000 + index)))
    db.commit()
    return admin


def _spy_notify_prefs(monkeypatch, seen: list[str]) -> None:
    original = User.has_tg_notify_event

    def spy(self, event_type: str) -> bool:
        seen.append(self.username)
        return original(self, event_type)

    monkeypatch.setattr(User, "has_tg_notify_event", spy)


def test_broadcast_event_checks_notify_prefs_only_for_admins(db, monkeypatch):
    _seeded_users(db)
    _patch_telegram(monkeypatch)
    seen: list[str] = []
    _spy_notify_prefs(monkeypatch, seen)

    admin_notify.admin_notify_service.send(db, "login_success", actor_username="root")

    assert seen == ["root"]
    recipients = admin_notify.dispatch_admin_notify.call_args.kwargs["recipients"]
    assert [user.username for user in recipients] == ["root"]


def test_owner_reminder_still_reaches_a_non_admin_owner(db, monkeypatch):
    owner = _user(7, "ivan", UserRole.user, "3007")
    owner.tg_notify_events = json.dumps({"cert_expiry_reminder": True})
    db.add(owner)
    db.commit()
    _patch_telegram(monkeypatch)
    # Владельцу напоминание собирает user_reminder_service; здесь важен только круг получателей.
    monkeypatch.setattr(admin_notify.AdminNotifyService, "_build_text", lambda *_a, **_k: "text")

    admin_notify.admin_notify_service.send(
        db, "cert_expiry_reminder", target_name="ivan-cert", details="days=5"
    )

    recipients = admin_notify.dispatch_admin_notify.call_args.kwargs["recipients"]
    assert [user.username for user in recipients] == ["ivan"]
