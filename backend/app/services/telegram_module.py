"""Lifecycle helpers for the Telegram application module."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.services.app_setting_store import _get_setting, _set_setting
from app.services.telegram_api import delete_webhook_sync

logger = logging.getLogger(__name__)


def shutdown_telegram_integration(db: Session) -> dict[str, bool]:
    """Stop runtime Telegram activity while keeping stored bot credentials and switches."""
    token = _get_setting(db, "telegram_bot_token").strip()
    webhook_deleted = False
    if token:
        try:
            ok, error = delete_webhook_sync(token)
            webhook_deleted = bool(ok)
            if not ok:
                logger.warning("Failed to delete Telegram webhook on module shutdown: %s", error)
        except Exception as exc:  # noqa: BLE001 - shutdown keeps stored credentials even if the Bot API is unreachable
            logger.warning("Failed to delete Telegram webhook on module shutdown: %s", exc)

    if webhook_deleted or not token:
        _set_setting(db, "telegram_webhook_set_at", "")

    return {"webhook_deleted": webhook_deleted}
