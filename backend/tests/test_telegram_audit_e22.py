from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.services import telegram_api, telegram_module, telegram_recipients
from app.services.app_setting_store import _get_setting, _set_setting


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


def test_corrupt_recipient_list_fails_closed_and_null_chat_is_dropped():
    settings = {
        "telegram_notify_recipient_user_ids": "not-a-list",
        "telegram_chat_id": "[null, -100123, null]",
    }
    def get_setting(key, default=""):
        return settings.get(key, default)

    assert telegram_recipients.get_notify_recipient_user_ids(get_setting) == []
    assert telegram_recipients.parse_chat_ids(settings["telegram_chat_id"]) == ["-100123"]


def test_explicit_all_and_explicit_empty_recipient_modes():
    def getter(values):
        return lambda key, default="": values.get(key, default)

    assert (
        telegram_recipients.get_notify_recipient_user_ids(getter({}))
        is None
    )
    assert telegram_recipients.get_notify_recipient_user_ids(
        getter({telegram_recipients.ALL_RECIPIENTS_SETTING: "false"})
    ) == []
    assert (
        telegram_recipients.get_notify_recipient_user_ids(
            getter(
                {
                    "telegram_notify_recipient_user_ids": "[1]",
                    telegram_recipients.ALL_RECIPIENTS_SETTING: "true",
                }
            )
        )
        is None
    )


def test_filter_notify_recipients_blocks_corrupt_list():
    class _User:
        def __init__(self, user_id: int) -> None:
            self.id = user_id

    users = [_User(1), _User(2)]
    filtered = telegram_recipients.filter_notify_recipients(
        users, lambda key, default="": "garbage" if key == "telegram_notify_recipient_user_ids" else default
    )

    assert filtered == []


def test_disable_module_keeps_switches_and_reports_webhook_failure(db, monkeypatch):
    _set_setting(db, "telegram_bot_token", "123:token")
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    _set_setting(db, "telegram_notify_enabled", "true")
    _set_setting(db, "backup_telegram_enabled", "true")
    _set_setting(db, "telegram_webhook_set_at", "2026-01-01T00:00:00+00:00")
    db.commit()
    monkeypatch.setattr(telegram_module, "delete_webhook_sync", lambda _token: (False, "network down"))

    result = telegram_module.shutdown_telegram_integration(db)

    assert result["webhook_deleted"] is False
    assert _get_setting(db, "telegram_bot_interactive_enabled") == "true"
    assert _get_setting(db, "telegram_notify_enabled") == "true"
    assert _get_setting(db, "backup_telegram_enabled") == "true"
    assert _get_setting(db, "telegram_webhook_set_at") != ""


def test_disable_module_clears_webhook_marker_only_after_delete(db, monkeypatch):
    _set_setting(db, "telegram_bot_token", "123:token")
    _set_setting(db, "telegram_webhook_set_at", "2026-01-01T00:00:00+00:00")
    db.commit()
    monkeypatch.setattr(telegram_module, "delete_webhook_sync", lambda _token: (True, ""))

    result = telegram_module.shutdown_telegram_integration(db)

    assert result["webhook_deleted"] is True
    assert _get_setting(db, "telegram_webhook_set_at") == ""


def test_allowed_updates_match_dispatcher():
    assert "edited_message" in telegram_api.ALLOWED_UPDATES
    assert "shared_widget_query" not in telegram_api.ALLOWED_UPDATES


def test_disable_module_without_bot_token_is_not_a_webhook_failure(db, monkeypatch):
    _set_setting(db, "telegram_bot_token", "")
    db.commit()
    calls: list[str] = []
    monkeypatch.setattr(telegram_module, "delete_webhook_sync", lambda token: calls.append(token) or (False, "x"))

    result = telegram_module.shutdown_telegram_integration(db)

    assert result["webhook_deleted"] is True
    assert calls == []
