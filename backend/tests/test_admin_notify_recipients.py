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


def test_owner_reminder_reaches_only_the_explicit_owner(db, monkeypatch):
    owner = _user(7, "ivan", UserRole.user, "3007")
    owner.tg_notify_events = json.dumps({"cert_expiry_reminder": True})
    other = _user(8, "petr", UserRole.user, "3008")
    other.tg_notify_events = json.dumps({"cert_expiry_reminder": True})
    db.add_all([owner, other])
    db.commit()
    _patch_telegram(monkeypatch)
    monkeypatch.setattr(admin_notify.AdminNotifyService, "_build_text", lambda *_a, **_k: "text")

    admin_notify.admin_notify_service.send(
        db,
        "cert_expiry_reminder",
        target_name="ivan-cert",
        details="days=5",
        recipient_user_id=owner.id,
    )

    recipients = admin_notify.dispatch_admin_notify.call_args.kwargs["recipients"]
    assert [user.username for user in recipients] == ["ivan"]


def test_owner_reminder_without_explicit_recipient_is_not_broadcast(db, monkeypatch):
    owner = _user(7, "ivan", UserRole.user, "3007")
    owner.tg_notify_events = json.dumps({"cert_expiry_reminder": True})
    db.add(owner)
    db.commit()
    _patch_telegram(monkeypatch)
    monkeypatch.setattr(admin_notify.AdminNotifyService, "_build_text", lambda *_a, **_k: "text")

    admin_notify.admin_notify_service.send(db, "cert_expiry_reminder", target_name="ivan-cert")

    assert admin_notify.dispatch_admin_notify.call_count == 0


def test_inactive_or_blank_telegram_admin_is_not_a_recipient(db, monkeypatch):
    _patch_telegram(monkeypatch)
    active_admin = _user(1, "root", UserRole.admin, "1001")
    inactive = _user(2, "oldadmin", UserRole.admin, "1002")
    inactive.is_active = False
    blank = _user(3, "blankadmin", UserRole.admin, "   ")
    db.add_all([active_admin, inactive, blank])
    db.commit()

    admin_notify.admin_notify_service.send(db, "login_success", actor_username="someone")

    recipients = admin_notify.dispatch_admin_notify.call_args.kwargs["recipients"]
    assert [user.username for user in recipients] == ["root"]
