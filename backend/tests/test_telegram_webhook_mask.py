"""Webhook URL masking must never echo an unparseable URL (telegram-02-F10).

The path segment of the webhook URL is the webhook secret; when ``urlsplit`` failed the
old fallback returned ``escape(raw)`` — the secret — into the admin chat.
"""

from __future__ import annotations

from app.services.telegram_bot_handlers.settings import _mask_webhook_url


def test_unparseable_webhook_url_is_not_echoed():
    masked = _mask_webhook_url("http://[::1/api/telegram/webhook/secret-token")

    assert "secret-token" not in masked
    assert "::1" not in masked
    assert masked
