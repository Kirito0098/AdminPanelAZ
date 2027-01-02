"""Per-role Telegram command lists.

Default commands are public. Linked accounts get role-specific private chat
scopes on linking and role changes. Bulk sync only targets active admins.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.models import User, UserRole
from app.services import shared_state
from app.services import telegram_bot_i18n as i18n
from app.services.feature_guards import get_feature_service
from app.services.telegram_api import set_my_commands, set_my_commands_sync

logger = logging.getLogger(__name__)

# Команда → фича, без которой её не показываем в меню Telegram.
FEATURE_BY_COMMAND: dict[str, str] = {
    "unlock": "unlock_codes",
    "cidr": "routing",
    "nodes": "nodes",
    "warper": "warper",
    "awg2": "awg2",
    "portal": "client_portal",
    "admin": "user_messaging",
    "inbox": "user_messaging",
    "requests": "user_provisioning",
}


def _command_enabled(command: str) -> bool:
    feature = FEATURE_BY_COMMAND.get(command)
    if feature is None:
        return True
    try:
        return get_feature_service().is_enabled(feature)
    except Exception:  # noqa: BLE001 — меню не должно падать из-за чтения тоглов
        logger.warning("bot commands: feature check failed for %s", feature, exc_info=True)
        return False


def build_commands(entries: tuple[tuple[str, str], ...]) -> list[dict[str, str]]:
    return [
        {"command": command, "description": description}
        for command, description in entries
        if _command_enabled(command)
    ]


def sync_bot_commands(db: Session, bot_token: str) -> dict[str, Any]:
    """Refresh the default menu and private menus of active administrators."""
    admins = (
        db.query(User.username, User.telegram_id)
        .filter(
            User.role == UserRole.admin,
            User.telegram_id.isnot(None),
            User.is_active.is_(True),
            User.provision_state != "pending_deletion",
        )
        .all()
    )
    # Finish the read transaction before any Telegram call, including the default scope.
    db.commit()
    result: dict[str, Any] = {"default": False, "admins": {}, "errors": []}
    ok, error = set_my_commands_sync(bot_token, build_commands(i18n.BOT_COMMANDS_PUBLIC))
    result["default"] = ok
    if not ok and error:
        result["errors"].append(error)

    admin_commands = build_commands(i18n.BOT_COMMANDS_ADMIN)
    for username, chat_id in admins:
        scope = _chat_scope(chat_id)
        if scope is None:
            continue
        ok_admin, err_admin = set_my_commands_sync(
            bot_token,
            admin_commands,
            scope=scope,
        )
        result["admins"][username] = ok_admin
        if not ok_admin and err_admin:
            result["errors"].append(f"{username}: {err_admin}")
    return result


def _chat_scope(telegram_id: str) -> dict[str, Any] | None:
    chat_id = (telegram_id or "").strip()
    if not chat_id.isascii() or not chat_id.isdigit() or len(chat_id) > 19 or int(chat_id) <= 0:
        return None
    return {"type": "chat", "chat_id": int(chat_id)}


async def sync_chat_commands(bot_token: str, telegram_id: str, entries) -> bool:
    scope = _chat_scope(telegram_id)
    if scope is None:
        return False
    ok, error = await set_my_commands(bot_token, build_commands(entries), scope=scope)
    if not ok:
        logger.warning("bot commands: chat scope failed for %s: %s", telegram_id, error)
    return ok


def sync_chat_commands_sync(bot_token: str, telegram_id: str, entries) -> bool:
    scope = _chat_scope(telegram_id)
    if scope is None:
        return False
    ok, error = set_my_commands_sync(bot_token, build_commands(entries), scope=scope)
    if not ok:
        logger.warning("bot commands: chat scope failed for %s: %s", telegram_id, error)
    return ok


async def sync_admin_chat_commands(bot_token: str, telegram_id: str) -> bool:
    return await sync_chat_commands(bot_token, telegram_id, i18n.BOT_COMMANDS_ADMIN)


async def sync_user_chat_commands(bot_token: str, telegram_id: str) -> bool:
    return await sync_chat_commands(bot_token, telegram_id, i18n.BOT_COMMANDS_USER)


async def refresh_start_commands(bot_token: str, telegram_id: str, role: UserRole) -> None:
    """Refresh one /start menu at most once per minute across webhook workers."""
    bot_id, _, _ = bot_token.partition(":")
    if not bot_id.isascii() or not bot_id.isdigit() or _chat_scope(telegram_id) is None:
        return
    if role not in (UserRole.user, UserRole.admin):
        return
    admin = role == UserRole.admin
    entries = i18n.BOT_COMMANDS_ADMIN if admin else i18n.BOT_COMMANDS_USER
    names = [entry["command"] for entry in build_commands(entries)]
    # Only public bot ID, private chat ID and menu names, never the token.
    key = f"{bot_id}:{telegram_id}"
    now = time.time()
    claimed = False

    def claim(previous: dict | None) -> dict:
        nonlocal claimed
        if previous and previous.get("commands") == names and previous.get("until", 0) > now:
            return previous
        claimed = True
        return {"commands": names, "until": now + 60}

    try:
        # A module or role change must take effect even within the cooldown.
        shared_state.mutate_state("tg_start_commands", key, claim, ttl=timedelta(minutes=1))
        if claimed:
            sync = sync_admin_chat_commands if admin else sync_user_chat_commands
            await asyncio.wait_for(sync(bot_token, telegram_id), timeout=3)
    except Exception:  # noqa: BLE001 — optional menu refresh must not break /start
        logger.warning("bot commands: /start menu refresh failed")


def sync_admin_chat_commands_sync(bot_token: str, telegram_id: str) -> bool:
    return sync_chat_commands_sync(bot_token, telegram_id, i18n.BOT_COMMANDS_ADMIN)


def sync_user_chat_commands_sync(bot_token: str, telegram_id: str) -> bool:
    return sync_chat_commands_sync(bot_token, telegram_id, i18n.BOT_COMMANDS_USER)


def clear_chat_commands_sync(bot_token: str, telegram_id: str) -> bool:
    scope = _chat_scope(telegram_id)
    if scope is None:
        return False
    ok, error = set_my_commands_sync(bot_token, [], scope=scope)
    if not ok:
        logger.warning("bot commands: clear chat scope failed for %s: %s", telegram_id, error)
    return ok


def resync_user_chat_commands_sync(db: Session, user: User) -> None:
    from app.services.app_setting_store import _get_setting

    bot_token = (_get_setting(db, "telegram_bot_token", "") or "").strip()
    telegram_id = (user.telegram_id or "").strip()
    if not bot_token or not telegram_id:
        return
    try:
        if not user.is_active or user.provision_state == "pending_deletion":
            clear_chat_commands_sync(bot_token, telegram_id)
        elif user.role == UserRole.admin:
            sync_admin_chat_commands_sync(bot_token, telegram_id)
        else:
            sync_user_chat_commands_sync(bot_token, telegram_id)
    except Exception:  # noqa: BLE001 — меню команд не должно ломать сохранение пользователя
        logger.warning("bot commands: resync failed for %s", telegram_id, exc_info=True)
