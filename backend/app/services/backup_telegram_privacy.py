"""D1: encrypt Telegram backup sends; skip groups/channels without a password."""

from __future__ import annotations

import base64
import logging
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy.orm import Session

from app.services.app_setting_store import _get_setting, _set_setting
from app.services.crypto import decrypt_secret, encrypt_secret

logger = logging.getLogger(__name__)

BACKUP_PASSWORD_SETTING = "backup_password_encrypted"
GROUP_PAUSE_WARNED_SETTING = "backup_group_pause_warned"
GROUP_PAUSE_SETTINGS_KEY = "settings_backup_group_paused"
GROUP_PAUSE_MESSAGE = (
    "Бэкапы в группу приостановлены: задайте пароль бэкапа или укажите личный чат"
)
ENCRYPTED_MAGIC = b"APAZBK2\n"
LEGACY_ENCRYPTED_MAGIC = b"APAZBK1\n"
ENCRYPTED_SUFFIX = ".enc"
_SALT_BYTES = 16
_MAX_KDF_ITERATIONS = 5_000_000
# Bot API sendDocument limit; the panel reaches api.telegram.org only (directly or via a relay node that caps bodies at 50 MB too).
TELEGRAM_UPLOAD_LIMIT_BYTES = 50 * 1024 * 1024
_ENCRYPTED_HEADER_MAX_BYTES = 64
_FERNET_OVERHEAD_BYTES = 1 + 8 + 16 + 32


class TelegramBackupRefused(Exception):
    """The archive cannot be sent as is; the message explains why to the admin."""


class TelegramBackupTooLarge(TelegramBackupRefused):
    """The payload would exceed the Telegram upload limit; the archive stays on the server only."""


def telegram_payload_size(archive_size: int, *, encrypted: bool) -> int:
    """Upper bound of the bytes sent to Telegram: Fernet pads to 16 and adds a 57-byte envelope, then base64."""
    if not encrypted:
        return archive_size
    token_size = (archive_size // 16 + 1) * 16 + _FERNET_OVERHEAD_BYTES
    return _ENCRYPTED_HEADER_MAX_BYTES + 4 * -(-token_size // 3)


def _mb(size: int) -> int:
    return -(-size // (1024 * 1024))


def get_settings_secret_key() -> str:
    from app.config import get_settings

    return get_settings().secret_key


def is_group_or_channel_chat_id(chat_id: str) -> bool:
    try:
        return int(str(chat_id).strip()) < 0
    except (TypeError, ValueError):
        return False


def filter_backup_telegram_recipients(
    chat_ids: list[str],
    *,
    password_set: bool,
) -> tuple[list[str], list[str]]:
    allowed: list[str] = []
    skipped: list[str] = []
    for chat_id in chat_ids:
        if is_group_or_channel_chat_id(chat_id) and not password_set:
            skipped.append(chat_id)
        else:
            allowed.append(chat_id)
    return allowed, skipped


def backup_password_is_set(db: Session) -> bool:
    return bool(_get_setting(db, BACKUP_PASSWORD_SETTING, "").strip())


def get_backup_password(db: Session) -> str | None:
    encrypted = _get_setting(db, BACKUP_PASSWORD_SETTING, "").strip()
    if not encrypted:
        return None
    return decrypt_secret(encrypted, get_settings_secret_key())


def set_backup_password(db: Session, password: str | None) -> None:
    """Store password encrypted at rest; empty/None clears it."""
    if password is None or not str(password).strip():
        _set_setting(db, BACKUP_PASSWORD_SETTING, "")
        _set_setting(db, GROUP_PAUSE_WARNED_SETTING, "")
        return
    _set_setting(db, BACKUP_PASSWORD_SETTING, encrypt_secret(str(password).strip(), get_settings_secret_key()))
    _set_setting(db, GROUP_PAUSE_WARNED_SETTING, "")


def is_encrypted_backup_bytes(data: bytes) -> bool:
    return data.startswith(ENCRYPTED_MAGIC) or data.startswith(LEGACY_ENCRYPTED_MAGIC)


def encrypt_backup_bytes(plain: bytes, password: str) -> bytes:
    from app.services.crypto import BACKUP_KDF_ITERATIONS, derive_password_fernet

    salt = os.urandom(_SALT_BYTES)
    header = (
        ENCRYPTED_MAGIC
        + f"{BACKUP_KDF_ITERATIONS}\n".encode("ascii")
        + base64.urlsafe_b64encode(salt)
        + b"\n"
    )
    return header + derive_password_fernet(password, salt).encrypt(plain)


def decrypt_backup_bytes(data: bytes, password: str) -> bytes:
    from app.services.crypto import decrypt_bytes, derive_password_fernet
    from cryptography.fernet import InvalidToken

    if data.startswith(LEGACY_ENCRYPTED_MAGIC):
        logger.warning("Legacy APAZBK1 backup archive decrypted without KDF; re-encrypt it with a backup password")
        try:
            return decrypt_bytes(data[len(LEGACY_ENCRYPTED_MAGIC) :], password)
        except InvalidToken as exc:
            raise ValueError("Неверный пароль бэкапа") from exc
    if not data.startswith(ENCRYPTED_MAGIC):
        raise ValueError("Архив не зашифрован паролем бэкапа")
    try:
        _, iterations_raw, salt_b64, token = data.split(b"\n", 3)
        iterations = int(iterations_raw)
        salt = base64.urlsafe_b64decode(salt_b64)
        if len(salt) != _SALT_BYTES or not 1 <= iterations <= _MAX_KDF_ITERATIONS:
            raise ValueError("повреждён заголовок")
        return derive_password_fernet(password, salt, iterations=iterations).decrypt(token)
    except InvalidToken as exc:
        raise ValueError("Неверный пароль бэкапа") from exc
    except (ValueError, TypeError) as exc:
        if str(exc) == "Неверный пароль бэкапа":
            raise
        raise ValueError("Повреждён заголовок архива бэкапа") from exc


PASSWORD_REQUIRED_MESSAGE = "Для этого архива нужен пароль бэкапа"


def archive_is_encrypted(path: Path) -> bool:
    """Encryption is detected by the archive header, not by the file name."""
    try:
        with path.open("rb") as fh:
            return is_encrypted_backup_bytes(fh.read(max(len(ENCRYPTED_MAGIC), len(LEGACY_ENCRYPTED_MAGIC))))
    except OSError:
        return False


@contextmanager
def _anonymous_path_for_bytes(data: bytes, *, suffix: str):
    tmp_dir = Path(tempfile.mkdtemp(prefix="adminpanelaz-tmp-"))
    os.chmod(tmp_dir, 0o700)
    handle = tempfile.TemporaryFile()
    try:
        handle.write(data)
        handle.flush()
        link = tmp_dir / f"archive{suffix}"
        os.symlink(f"/proc/{os.getpid()}/fd/{handle.fileno()}", link)
        yield link
    finally:
        handle.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


@contextmanager
def decrypted_backup_archive(path: Path, password: str | None):
    """Yield a readable .tar.gz path: the archive itself, or an anonymous decrypted copy.

    Plaintext never sits in a named file: it lives in an unlinked TemporaryFile behind a
    short-lived symlink, so a crash leaves no recoverable backup on disk. Raises ValueError
    with a Russian message otherwise.
    """
    if not archive_is_encrypted(path):
        yield path
        return
    secret = (password or "").strip()
    if not secret:
        raise ValueError(PASSWORD_REQUIRED_MESSAGE)
    plain = decrypt_backup_bytes(path.read_bytes(), secret)
    with _anonymous_path_for_bytes(plain, suffix=".tar.gz") as anonymous:
        yield anonymous


def encrypted_telegram_filename(original_name: str) -> str:
    name = (original_name or "backup.tar.gz").strip() or "backup.tar.gz"
    if name.endswith(ENCRYPTED_SUFFIX):
        return name
    return f"{name}{ENCRYPTED_SUFFIX}"


def notify_group_backups_paused(db: Session, *, force: bool = False) -> None:
    """Admin Telegram (+ future bell) warning; once per streak unless force=True."""
    if not force and _get_setting(db, GROUP_PAUSE_WARNED_SETTING, ""):
        return
    try:
        from app.services.admin_notify import admin_notify_service

        admin_notify_service.send_settings_change(
            db,
            actor_username="system",
            settings_key=GROUP_PAUSE_SETTINGS_KEY,
            subject_name=GROUP_PAUSE_MESSAGE,
            details=GROUP_PAUSE_MESSAGE,
        )
    except Exception as exc:
        logger.warning("Backup group-pause notify failed: %s", exc)
    _set_setting(db, GROUP_PAUSE_WARNED_SETTING, "1")
    try:
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("Could not persist backup_group_pause_warned")


@contextmanager
def telegram_backup_payload(
    db: Session,
    chat_ids: list[str],
    archive_path: Path,
    *,
    original_filename: str | None = None,
):
    """Yield (allowed_chat_ids, path, filename) for Telegram send; encrypts when password set.

    Skips group/channel recipients when no password; warns admins (idempotent).
    Caller must not send when allowed_chat_ids is empty.
    """
    try:
        password = get_backup_password(db)
    except Exception as exc:
        # Usually the settings came from a backup made with another SECRET_KEY.
        raise TelegramBackupRefused(
            "Сохранённый пароль бэкапа не расшифровывается — задайте его заново. "
            "В Telegram не отправлено, архив сохранён на сервере"
        ) from exc
    password_set = bool(password)
    allowed, skipped = filter_backup_telegram_recipients(chat_ids, password_set=password_set)
    if skipped:
        notify_group_backups_paused(db)

    display_name = (original_filename or archive_path.name).strip() or archive_path.name
    if not allowed:
        yield [], archive_path, display_name
        return

    payload_size = telegram_payload_size(archive_path.stat().st_size, encrypted=password_set)
    if payload_size > TELEGRAM_UPLOAD_LIMIT_BYTES:
        raise TelegramBackupTooLarge(
            f"Бэкап {_mb(payload_size)} МБ больше лимита Telegram {_mb(TELEGRAM_UPLOAD_LIMIT_BYTES)} МБ — "
            "в Telegram не отправлен, архив сохранён на сервере"
        )

    if not password:
        yield allowed, archive_path, display_name
        return

    enc_name = encrypted_telegram_filename(display_name)
    encrypted = encrypt_backup_bytes(archive_path.read_bytes(), password)
    with _anonymous_path_for_bytes(encrypted, suffix=ENCRYPTED_SUFFIX) as tmp_path:
        yield allowed, tmp_path, enc_name


def warn_if_group_recipients_without_password(db: Session, *, force: bool = False) -> bool:
    """Upgrade / startup hook: warn when telegram_chat_id has groups and no password.

    Returns True if a warning condition was detected (groups without password).
    """
    from app.services.telegram_recipients import get_setting_chat_ids

    if backup_password_is_set(db):
        return False
    chat_ids = get_setting_chat_ids(lambda key, default="": _get_setting(db, key, default))
    if not any(is_group_or_channel_chat_id(cid) for cid in chat_ids):
        return False
    notify_group_backups_paused(db, force=force)
    return True
