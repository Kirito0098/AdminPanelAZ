"""TOTP-based two-factor authentication for administrators."""

from __future__ import annotations

import base64
import hmac
import json
import secrets
from datetime import datetime
from io import BytesIO

import pyotp
import qrcode
from fastapi import HTTPException, status
from sqlalchemy import or_, update
from sqlalchemy.orm import object_session

from app.config import get_settings
from app.models import User
from app.services.auth_rate_limit import auth_rate_limit_service
from app.services.crypto import decrypt_secret, encrypt_secret as _encrypt_secret

BACKUP_CODE_COUNT = 8


def _settings():
    return get_settings()


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def encrypt_totp_secret(secret: str) -> str:
    return _encrypt_secret(secret, _settings().secret_key)


def decrypt_totp_secret(encrypted: str) -> str:
    return decrypt_secret(encrypted, _settings().secret_key)


def get_totp_uri(user: User, secret: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=user.username, issuer_name=_settings().app_name)


def generate_qr_data_url(uri: str) -> str:
    qr = qrcode.QRCode(version=1, box_size=8, border=2)
    qr.add_data(uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _now() -> datetime:
    return datetime.now()


def _match_totp_step(secret: str, normalized: str) -> int | None:
    if not normalized or not normalized.isdigit():
        return None
    totp = pyotp.TOTP(secret)
    current_step = totp.timecode(_now())
    for offset in (0, -1, 1):
        step = current_step + offset
        if hmac.compare_digest(str(normalized), str(totp.generate_otp(step))):
            return step
    return None


def verify_totp_code(user: User, code: str) -> bool:
    normalized = (code or "").strip().replace(" ", "")
    if user.totp_secret_encrypted:
        secret = decrypt_totp_secret(user.totp_secret_encrypted)
        step = _match_totp_step(secret, normalized)
        if step is not None:
            last_step = getattr(user, "totp_last_used_step", None)
            if last_step is not None and step <= int(last_step):
                return False
            session = object_session(user)
            if session is None:
                user.totp_last_used_step = step
                return True
            result = session.execute(
                update(User)
                .where(
                    User.id == user.id,
                    or_(User.totp_last_used_step.is_(None), User.totp_last_used_step < step),
                )
                .values(totp_last_used_step=step)
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                return False
            session.expire(user, ["totp_last_used_step"])
            return True
    return _verify_backup_code(user, normalized)


def _verify_backup_code(user: User, code: str) -> bool:
    if not user.totp_backup_codes_encrypted:
        return False
    old_encrypted = user.totp_backup_codes_encrypted
    try:
        codes = json.loads(decrypt_secret(old_encrypted, _settings().secret_key))
    except Exception:
        return False
    if not isinstance(codes, list):
        return False
    code_upper = code.upper()
    matched = None
    for candidate in codes:
        if hmac.compare_digest(str(candidate).upper(), code_upper):
            matched = candidate
            break
    if matched is None:
        return False
    new_codes = [item for item in codes if item != matched]
    new_encrypted = _encrypt_secret(json.dumps(new_codes), _settings().secret_key)
    session = object_session(user)
    if session is None:
        user.totp_backup_codes_encrypted = new_encrypted
        return True
    result = session.execute(
        update(User)
        .where(User.id == user.id, User.totp_backup_codes_encrypted == old_encrypted)
        .values(totp_backup_codes_encrypted=new_encrypted)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        return False
    session.expire(user, ["totp_backup_codes_encrypted"])
    return True


def generate_backup_codes() -> list[str]:
    return [secrets.token_hex(4).upper() for _ in range(BACKUP_CODE_COUNT)]


def encrypt_backup_codes(codes: list[str]) -> str:
    return _encrypt_secret(json.dumps(codes), _settings().secret_key)


def require_valid_totp(user: User, code: str) -> None:
    key = f"totp_code:{user.id}"
    auth_rate_limit_service.check(key, detail="Слишком много неверных кодов. Повторите позже.")
    if not verify_totp_code(user, code):
        auth_rate_limit_service.record_failure(key)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Неверный код 2FA")
    auth_rate_limit_service.record_success(key)
