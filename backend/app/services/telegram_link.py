"""One-time link codes for binding telegram_id to panel users."""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import User

_LINK_CODES_KEY = "telegram_link_codes"
_LINK_CODES_LOCAL_LOCK = threading.Lock()
logger = logging.getLogger(__name__)
_CODE_TTL_SECONDS = 600
# 12 hex-символов (48 бит) вместо прежних 8.
_CODE_LENGTH = 12
# Коды хранятся HMAC-хэшем: утечка ``app_settings`` не даёт привязать чужой Telegram.
_HASH_PREFIX = "sha256:"

LINK_CODE_HINT = (
    "Пришлите код привязки: <code>/link КОД</code>. "
    "Код — в панели: «Мой профиль» → Telegram."
)


def _load_codes(db: Session) -> dict[str, dict[str, str | int]]:
    from app.services.app_setting_store import _get_setting

    raw = _get_setting(db, _LINK_CODES_KEY, "{}")
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _code_hash(code: str) -> str:
    digest = hmac.new(
        get_settings().secret_key.encode(), code.encode(), hashlib.sha256
    ).hexdigest()
    return f"{_HASH_PREFIX}{digest}"


def _save_codes(db: Session, codes: dict[str, dict[str, str | int]]) -> None:
    from app.services.app_setting_store import _set_setting

    _set_setting(db, _LINK_CODES_KEY, json.dumps(codes))


def _link_codes_lock_path(db: Session) -> Path | None:
    try:
        database = getattr(db.get_bind().url, "database", None)
    except Exception:  # noqa: BLE001 — мок-сессия в тестах без URL делят локальный замок
        return None
    if not database or database == ":memory:" or str(database).startswith("file:"):
        return None
    return Path(f"{database}.telegram-link-codes.lock")


@contextmanager
def _link_codes_lock(db: Session) -> Iterator[None]:
    """Сериализует read-modify-write JSON-настройки кодов между воркерами."""
    path = _link_codes_lock_path(db)
    if path is None:
        with _LINK_CODES_LOCAL_LOCK:
            yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _purge_expired(codes: dict[str, dict[str, str | int]]) -> dict[str, dict[str, str | int]]:
    now = datetime.now(timezone.utc)
    kept: dict[str, dict[str, str | int]] = {}
    for code, meta in codes.items():
        expires_raw = str(meta.get("expires_at", ""))
        try:
            expires_at = datetime.fromisoformat(expires_raw)
        except ValueError:
            continue
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at > now:
            kept[code] = meta
    return kept


def create_link_code(db: Session, user: User) -> tuple[str, int]:
    with _link_codes_lock(db):
        db.commit()
        codes = _purge_expired(_load_codes(db))
        # One active code per user: drop older unexpired codes for this account.
        codes = {
            code: meta
            for code, meta in codes.items()
            if int(meta.get("user_id", -1)) != user.id
        }
        code = secrets.token_hex(_CODE_LENGTH // 2)
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=_CODE_TTL_SECONDS)
        codes[_code_hash(code)] = {
            "user_id": user.id,
            "expires_at": expires_at.isoformat(),
        }
        _save_codes(db, codes)
        db.commit()
        return code, _CODE_TTL_SECONDS


def release_telegram_of_pending_deletion(
    db: Session, telegram_id: str, *, keep_user_id: int | None = None
) -> None:
    """Освободить telegram_id у аккаунтов в ``pending_deletion``.

    Индекс ``users.telegram_id`` уникальный: пока строка «ещё удаляется» держит id,
    привязать его к другому аккаунту нельзя. История переписки уже в архиве.
    """
    from app.services.user_access_requests import delete_user_write_archive

    query = db.query(User).filter(
        User.telegram_id == telegram_id,
        User.provision_state == "pending_deletion",
    )
    if keep_user_id is not None:
        query = query.filter(User.id != keep_user_id)
    for stale in query.all():
        delete_user_write_archive(db, stale)
        stale.telegram_id = None


def redeem_link_code(db: Session, code: str, telegram_id: str) -> tuple[bool, str, User | None]:
    with _link_codes_lock(db):
        db.commit()
        return _redeem_link_code_locked(db, code, telegram_id)


def _redeem_link_code_locked(
    db: Session, code: str, telegram_id: str
) -> tuple[bool, str, User | None]:
    normalized = (code or "").strip().lower()
    if not normalized:
        return False, LINK_CODE_HINT, None

    codes = _purge_expired(_load_codes(db))
    key = _code_hash(normalized)
    if key not in codes:
        # Legacy: плейнтекст-код, выданный до перехода на хэши. Живёт 10 минут,
        # поэтому после деплоя такие записи истекают сами.
        key = normalized if normalized in codes else ""
    if not key or key not in codes:
        _save_codes(db, codes)
        db.commit()
        return False, (
            "Код не найден или истёк. Получите новый: панель → «Мой профиль» → Telegram."
        ), None

    user_id = int(codes[key]["user_id"])
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        codes.pop(key, None)
        _save_codes(db, codes)
        db.commit()
        return False, "Код верный, но аккаунт панели не найден. Напишите администратору.", None
    if not user.is_active:
        # Не расходуем код: после включения аккаунта его можно будет использовать.
        _save_codes(db, codes)
        db.commit()
        return False, "Аккаунт отключён. Обратитесь к администратору.", None

    codes.pop(key, None)
    _save_codes(db, codes)

    existing = db.query(User).filter(User.telegram_id == telegram_id, User.id != user.id).first()
    if existing and existing.provision_state != "pending_deletion":
        db.commit()
        return False, (
            "Этот Telegram уже привязан к другому аккаунту панели. "
            "Отвяжите его там или напишите администратору."
        ), None

    release_telegram_of_pending_deletion(db, telegram_id, keep_user_id=user.id)

    current = (user.telegram_id or "").strip()
    if current and current != telegram_id:
        db.commit()
        return False, (
            "К аккаунту уже привязан другой Telegram. "
            "Сначала отвяжите его: панель → «Мой профиль» → Telegram."
        ), None

    user.telegram_id = telegram_id
    db.commit()
    db.refresh(user)
    role_text = "администратор" if user.role.value == "admin" else "пользователь"
    return True, (
        f"✅ Telegram привязан к аккаунту <code>{escape(user.username)}</code> ({role_text})."
    ), user


def notify_telegram_unlinked(
    db: Session,
    *,
    old_telegram_id: str | None,
    new_telegram_id: str | None,
    username: str,
) -> None:
    old = (old_telegram_id or "").strip()
    if not old or old == (new_telegram_id or "").strip():
        return
    from app.services.app_setting_store import _get_setting
    from app.services.telegram import send_tg_message

    bot_token = _get_setting(db, "telegram_bot_token")
    if not bot_token:
        return
    send_tg_message(
        bot_token,
        old,
        f"Telegram отвязан от аккаунта панели <code>{escape(username)}</code>. "
        "Если это сделали не вы — сообщите администратору.",
    )
    from app.services.telegram_bot_commands import clear_chat_commands_sync

    try:
        clear_chat_commands_sync(bot_token, old)
    except Exception:  # noqa: BLE001 — очистка личного меню команд не должна ломать отвязку
        logger.warning("telegram unlink: chat commands clear failed for %s", old, exc_info=True)
