from __future__ import annotations

from app.services import telegram_api


def test_allowed_updates_match_dispatcher():
    allowed = set(telegram_api.ALLOWED_UPDATES)
    assert {"message", "edited_message", "callback_query", "inline_query", "widget_query"} <= allowed
