"""Parse and resolve Telegram chat / notify recipient lists."""

from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.models import User

ALL_RECIPIENTS_SETTING = "telegram_notify_recipient_user_ids_all"


def parse_chat_ids(raw: str) -> list[str]:
    value = (raw or "").strip()
    if not value:
        return []
    if value.startswith("["):
        try:
            data = json.loads(value)
            if isinstance(data, list):
                return _unique_str_list(
                    str(item).strip()
                    for item in data
                    if isinstance(item, (str, int)) and not isinstance(item, bool)
                )
        except json.JSONDecodeError:
            pass
    return _unique_str_list(part.strip() for part in value.split(",") if part.strip())


def join_chat_ids(chat_ids: list[str]) -> str:
    return ",".join(_unique_str_list(item.strip() for item in chat_ids if item.strip()))


def parse_user_ids(raw: str) -> list[int]:
    value = (raw or "").strip()
    if not value:
        return []
    if value.startswith("["):
        try:
            data = json.loads(value)
            if isinstance(data, list):
                return _unique_int_list(int(item) for item in data)
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
    return _unique_int_list(int(part.strip()) for part in value.split(",") if part.strip().isdigit())


def join_user_ids(user_ids: list[int]) -> str:
    return json.dumps(_unique_int_list(user_ids), separators=(",", ":"))


def _unique_str_list(values) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in values:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _unique_int_list(values) -> list[int]:
    seen: set[int] = set()
    result: list[int] = []
    for item in values:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def get_setting_chat_ids(get_setting) -> list[str]:
    return parse_chat_ids(get_setting("telegram_chat_id"))


def get_notify_recipient_user_ids(get_setting) -> list[int] | None:
    """None — «всем администраторам» (явно или legacy-пусто), [] — никому/повреждённый список."""
    raw = (get_setting("telegram_notify_recipient_user_ids", "") or "").strip()
    explicit_all = (get_setting(ALL_RECIPIENTS_SETTING, "") or "").strip().lower()
    if not raw:
        if explicit_all == "false":
            return []
        return None
    if explicit_all == "true":
        return None
    # Непустое значение, не разобравшееся в ID, — fail-closed: никому, а не «всем».
    return parse_user_ids(raw)


def filter_notify_recipients(users: list[User], get_setting) -> list[User]:
    allowed_ids = get_notify_recipient_user_ids(get_setting)
    if allowed_ids is None:
        return users
    allowed = set(allowed_ids)
    return [user for user in users if user.id in allowed]


def resolve_notify_recipient_users(db: Session, get_setting) -> list[User]:
    from app.models import User as UserModel
    from app.models import UserRole

    users = (
        db.query(UserModel)
        .filter(
            UserModel.is_active.is_(True),
            UserModel.telegram_id.isnot(None),
            UserModel.role == UserRole.admin,
        )
        .all()
    )
    users = [user for user in users if (user.telegram_id or "").strip()]
    return filter_notify_recipients(users, get_setting)
