from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.services import noc_report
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
def users(db):
    active_admin = User(
        username="active-admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="1001",
    )
    silent_admin = User(
        username="silent-admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="1002",
        tg_notify_events='{"noc_report": false}',
    )
    inactive_admin = User(
        username="inactive-admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=False,
        telegram_id="1003",
    )
    regular_user = User(
        username="regular-user",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        telegram_id="1004",
    )
    deleting_admin = User(
        username="deleting-admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="1005",
        provision_state="pending_deletion",
    )
    db.add_all([active_admin, silent_admin, inactive_admin, regular_user, deleting_admin])
    db.commit()
    for user in (active_admin, silent_admin, inactive_admin, regular_user, deleting_admin):
        db.refresh(user)
    return SimpleNamespace(
        active_admin=active_admin,
        silent_admin=silent_admin,
        inactive_admin=inactive_admin,
        regular_user=regular_user,
    )


def test_notify_recipients_only_active_admins_with_event_enabled(db, users):
    recipients = noc_report._notify_recipients(db)

    assert [user.username for user in recipients] == ["active-admin"]


def test_notify_recipients_respects_explicit_allow_list(db, users):
    _set_setting(
        db,
        "telegram_notify_recipient_user_ids",
        f"[{users.active_admin.id},{users.inactive_admin.id},{users.regular_user.id}]",
    )

    recipients = noc_report._notify_recipients(db)

    assert [user.username for user in recipients] == ["active-admin"]


def test_send_noc_report_delivers_only_to_active_admin(db, users, monkeypatch):
    _set_setting(db, "telegram_notify_enabled", "true")
    _set_setting(db, "telegram_bot_token", "token")
    db.commit()
    monkeypatch.setattr(
        noc_report,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: True),
    )
    monkeypatch.setattr(noc_report, "build_noc_report_data", lambda _db, period: {"period": period})
    monkeypatch.setattr(noc_report, "format_noc_report_message", lambda _data, **kwargs: "report")
    monkeypatch.setattr(noc_report, "resolve_notify_timezone", lambda **_kwargs: "UTC")
    sent_to: list[str] = []

    def fake_send(_token, telegram_id, _text):
        sent_to.append(telegram_id)
        return True, ""

    monkeypatch.setattr(noc_report, "send_tg_message_result", fake_send)

    result = noc_report.send_noc_report(db, period="daily")

    assert result["recipients"] == 1
    assert result["sent"] == 1
    assert sent_to == ["1001"]
