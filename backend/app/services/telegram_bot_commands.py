"""Per-role Telegram command lists.

Telegram has no role scopes: the default list serves everyone (users and
unlinked), so it holds only public commands; each linked admin additionally gets
a ``chat`` scope with the admin commands. Re-synced whenever the bot settings
are saved.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.models import User, UserRole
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
}


def _command_enabled(command: str) -> bool:
    feature = FEATURE_BY_COMMAND.get(command)
    if feature is None:
        return True
    try:
        return get_feature_service().is_enabled(feature)
    except Exception:  # noqa: BLE001 — меню не должно падать из-за чтения тоглов
        logger.warning("bot commands: feature check failed for %s", feature, exc_info=True)
        return True


def build_commands(entries: tuple[tuple[str, str], ...]) -> list[dict[str, str]]:
    return [
        {"command": command, "description": description}
        for command, description in entries
        if _command_enabled(command)
    ]


def sync_bot_commands(db: Session, bot_token: str) -> dict[str, Any]:
    """Public list for everyone, then a per-chat admin list for linked admins.

    Дефолтный список видят и непривязанные гости, поэтому в нём только публичные
    команды: абонентские (``/myconfigs``, ``/traffic``) без привязки отвечают
    «привяжите аккаунт». Привязанные вводят команды вручную — они работают.
    """
    result: dict[str, Any] = {"default": False, "admins": {}, "errors": []}
    ok, error = set_my_commands_sync(bot_token, build_commands(i18n.BOT_COMMANDS_PUBLIC))
    result["default"] = ok
    if not ok and error:
        result["errors"].append(error)

    admins = (
        db.query(User)
        .filter(User.role == UserRole.admin, User.telegram_id.isnot(None))
        .all()
    )
    admin_targets: list[tuple[str, int]] = []
    for admin in admins:
        chat_id = (admin.telegram_id or "").strip()
        if chat_id.lstrip("-").isdigit():
            admin_targets.append((admin.username, int(chat_id)))
    # Список чатов собран заранее: сетевые setMyCommands не должны идти внутри транзакции SQLite.
    db.commit()
    for username, chat_id in admin_targets:
        ok_admin, err_admin = set_my_commands_sync(
            bot_token,
            build_commands(i18n.BOT_COMMANDS_ADMIN),
            scope={"type": "chat", "chat_id": chat_id},
        )
        result["admins"][username] = ok_admin
        if not ok_admin and err_admin:
            result["errors"].append(f"{username}: {err_admin}")
    return result


def _chat_scope(telegram_id: str) -> dict[str, Any] | None:
    chat_id = (telegram_id or "").strip()
    if not chat_id.lstrip("-").isdigit():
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
        if not user.is_active:
            clear_chat_commands_sync(bot_token, telegram_id)
        elif user.role == UserRole.admin:
            sync_admin_chat_commands_sync(bot_token, telegram_id)
        else:
            sync_user_chat_commands_sync(bot_token, telegram_id)
    except Exception:  # noqa: BLE001 — меню команд не должно ломать сохранение пользователя
        logger.warning("bot commands: resync failed for %s", telegram_id, exc_info=True)
