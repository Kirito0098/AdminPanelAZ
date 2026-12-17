from __future__ import annotations

from types import SimpleNamespace

from app.services import telegram_bot_i18n as i18n
from app.services.telegram_bot_handlers import settings


def _settings(**overrides):
    values = dict(
        bot_username="bot",
        chat_id="1",
        bot_token_set=True,
        auth_max_age_seconds=300,
        notify_enabled=True,
        notify_on_backup=False,
        interactive_enabled=True,
        mini_app_url="https://panel.test/api/tg-mini",
        webhook_registered=False,
        relay_node_ids=[5],
        relay_last_ok_at="2026-01-01T00:00:00Z",
        relay_last_error="",
        relay_last_node="RU",
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def test_relay_settings_menu_shows_polling_not_webhook():
    text = settings._format_telegram_menu(_settings())
    assert "Опрос Telegram" in text
    assert i18n.TG_RELAY_STATE_OK in text
    assert "Webhook:" not in text


def test_relay_mode_hides_registration_and_deletion_buttons():
    relay_keyboard = settings._webhook_health_keyboard(relay_enabled=True)
    relay_callbacks = [
        button.get("callback_data")
        for row in relay_keyboard["inline_keyboard"]
        for button in row
    ]
    assert "st:tg:wh:reg" not in relay_callbacks
    assert "st:tg:cfrm:wh:del" not in relay_callbacks

    normal_keyboard = settings._webhook_health_keyboard(relay_enabled=False)
    normal_callbacks = [
        button.get("callback_data")
        for row in normal_keyboard["inline_keyboard"]
        for button in row
    ]
    assert "st:tg:wh:reg" in normal_callbacks
    assert "st:tg:cfrm:wh:del" in normal_callbacks


def test_relay_settings_keyboard_offers_relay_status():
    keyboard = settings._telegram_keyboard(_settings())
    callbacks = [
        button.get("callback_data")
        for row in keyboard["inline_keyboard"]
        for button in row
    ]
    assert "st:tg:wh:status" in callbacks
    text = settings._relay_status_text(_settings(relay_last_error="timeout"))
    assert "timeout" in text
    assert "RU" in text
