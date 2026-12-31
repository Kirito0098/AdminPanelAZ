import hashlib
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any, TypeVar

import bcrypt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
import jwt
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import ActiveWebSession, AppSetting, User, UserRole
from app.services.auth_rate_limit import auth_rate_limit_service
from app.services.expected_node import allow_work_node

# bcrypt accepts at most 72 bytes; passlib historically truncated — keep that behaviour
# so existing hashes and long passwords remain verifiable under bcrypt 5.x.
_BCRYPT_MAX_BYTES = 72

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")
# Signing reads get_settings().secret_key on every call: this object keeps the key from before a rotation.
settings = get_settings()


def _password_bytes(password: str) -> bytes:
    return password.encode("utf-8")[:_BCRYPT_MAX_BYTES]


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(_password_bytes(plain_password), hashed_password.encode("utf-8"))
    except (ValueError, TypeError):
        return False


_CURRENT_PASSWORD_LOCKED = "Слишком много попыток ввода пароля. Повторите позже."

# panel_login_enabled rejection must look identical to wrong credentials:
# same status and detail, no "login is disabled" leakage.
PANEL_LOGIN_DISABLED_DETAIL = "Неверный логин или пароль"
SENSITIVE_REAUTH_DETAIL = "Подтвердите личность: введите текущий пароль или войдите в панель заново"

# Cost-12 bcrypt hash of a throwaway password: equalizes timing for unknown usernames.
_DUMMY_PASSWORD_HASH = "$2b$12$nsfd0QPMQ56WzCbTsSJrl.3p7VWkEG8La/PYvlO3k6grB5r7O9VMS"
_DUMMY_TIMING_PASSWORD = "az-dummy-timing-password"


def verify_current_password(user: User, password: str) -> None:
    key = f"current_password:{user.id}"
    auth_rate_limit_service.check(key, detail=_CURRENT_PASSWORD_LOCKED)
    if not verify_password(password, user.password_hash):
        auth_rate_limit_service.record_failure(key)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Неверный текущий пароль")
    auth_rate_limit_service.record_success(key)


def get_password_hash(password: str) -> str:
    return bcrypt.hashpw(_password_bytes(password), bcrypt.gensalt()).decode("utf-8")


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=settings.access_token_expire_minutes))
    to_encode.update({"exp": expire, "type": "access"})
    return jwt.encode(to_encode, get_settings().secret_key, algorithm=settings.algorithm)


def create_user_access_token(
    user: User,
    *,
    session_id: str | None = None,
    auth_time: int | None = None,
) -> str:
    data: dict[str, Any] = {
        "sub": user.username,
        "uid": user.id,
        "role": user.role.value,
        "tv": user.token_version or 0,
    }
    if session_id:
        data["sid"] = session_id
    if auth_time is not None:
        data["auth_time"] = int(auth_time)
    return create_access_token(
        data=data,
        expires_delta=timedelta(minutes=settings.access_token_expire_minutes),
    )


def _legacy_username_tombstone_key(username: str) -> str:
    digest = hashlib.sha256((username or "").strip().lower().encode("utf-8")).hexdigest()[:32]
    return f"legacy_jwt_revoked:{digest}"


def record_purged_username_tombstone(db: Session, username: str) -> None:
    key = _legacy_username_tombstone_key(username)
    if db.query(AppSetting.id).filter(AppSetting.key == key).first() is None:
        db.add(AppSetting(key=key, value="1"))


def _legacy_token_identity_ok(db: Session, payload: dict, user: User) -> bool:
    key = _legacy_username_tombstone_key(user.username)
    if db.query(AppSetting.id).filter(AppSetting.key == key).first() is not None:
        return False
    exp = payload.get("exp")
    created_at = getattr(user, "created_at", None)
    if isinstance(exp, (int, float)) and created_at is not None:
        issued_at = int(float(exp)) - int(get_settings().access_token_expire_minutes * 60)
        created = created_at
        if created.tzinfo is None:
            created_ts = int(created.replace(tzinfo=timezone.utc).timestamp())
        else:
            created_ts = int(created.timestamp())
        if issued_at < created_ts:
            return False
    return True


def _payload_uid_matches_user(db: Session, payload: dict, user: User) -> bool:
    if "uid" in payload:
        try:
            return int(payload.get("uid")) == int(user.id)
        except (TypeError, ValueError):
            return False
    return _legacy_token_identity_ok(db, payload, user)


def access_token_auth_time(token: str) -> int | None:
    payload = _decode_access_payload(token)
    value = payload.get("auth_time") if payload else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def is_recent_auth_token(token: str | None, *, window_seconds: int | None = None) -> bool:
    if not token:
        return False
    auth_time = access_token_auth_time(token)
    if auth_time is None:
        return False
    window = int(window_seconds if window_seconds is not None else settings.sensitive_reauth_window_seconds)
    age = int(time.time()) - auth_time
    return 0 <= age <= max(0, window)


def require_sensitive_reauth(
    user: User,
    *,
    token: str | None,
    current_password: str | None = None,
    allow_current_totp: bool = False,
    current_totp_present: bool = False,
) -> None:
    if current_password:
        verify_current_password(user, current_password)
        return
    if allow_current_totp and current_totp_present and getattr(user, "totp_enabled", False):
        return
    if is_recent_auth_token(token):
        return
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=SENSITIVE_REAUTH_DETAIL)


def _decode_access_payload(token: str) -> dict | None:
    try:
        payload = jwt.decode(token, get_settings().secret_key, algorithms=[settings.algorithm])
    except jwt.PyJWTError:
        return None
    if payload.get("type") not in (None, "access"):
        return None
    return payload


def access_token_session_id(token: str) -> str | None:
    payload = _decode_access_payload(token)
    sid = payload.get("sid") if payload else None
    return sid if isinstance(sid, str) and sid else None


def bearer_session_id(request: Request) -> str | None:
    scheme, _, token = (request.headers.get("Authorization") or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return access_token_session_id(token.strip())


def web_session_revoked(db: Session, session_id: object) -> bool:
    if not isinstance(session_id, str) or not session_id:
        return False
    return (
        db.query(ActiveWebSession.id)
        .filter(ActiveWebSession.session_id == session_id, ActiveWebSession.revoked_at.isnot(None))
        .first()
        is not None
    )


def _token_version_current(payload: dict, user: User) -> bool:
    """Tokens issued before the user's last password change carry an older ``tv`` (absent = 0)."""
    try:
        return int(payload.get("tv") or 0) == (user.token_version or 0)
    except (TypeError, ValueError):
        return False


TG_MINI_TOKEN_TYPE = "tg_mini"
_TG_MINI_ENDPOINT_ATTR = "_tg_mini_token_allowed"
_TG_MINI_ROUTER_PACKAGE = "app.routers.tg_mini"

_EndpointT = TypeVar("_EndpointT", bound=Callable[..., Any])


def tg_mini_token_allowed(endpoint: _EndpointT) -> _EndpointT:
    """Let a panel endpoint accept Mini App tokens (it is called from frontend/src/tg-mini/api.ts)."""
    setattr(endpoint, _TG_MINI_ENDPOINT_ATTR, True)
    return endpoint


_PASSWORD_CHANGE_ENDPOINT_ATTR = "_allowed_before_password_change"
PASSWORD_CHANGE_REQUIRED_DETAIL = "password_change_required: Смените пароль, выданный администратором"


def allowed_before_password_change(endpoint: _EndpointT) -> _EndpointT:
    """Let a user with must_change_password call this endpoint; every other one answers 403."""
    setattr(endpoint, _PASSWORD_CHANGE_ENDPOINT_ATTR, True)
    return endpoint


def create_tg_mini_token(
    username: str,
    telegram_id: str,
    *,
    token_version: int = 0,
    user_id: int | None = None,
) -> str:
    expire = datetime.utcnow() + timedelta(minutes=settings.access_token_expire_minutes)
    payload = {
        "sub": username,
        "tg": telegram_id,
        "tv": token_version,
        "exp": expire,
        "type": TG_MINI_TOKEN_TYPE,
    }
    if user_id is not None:
        payload["uid"] = int(user_id)
    return jwt.encode(payload, get_settings().secret_key, algorithm=settings.algorithm)


def _endpoint_in_tg_mini_router(request: Request) -> bool:
    endpoint = request.scope.get("endpoint")
    if endpoint is None:
        return False
    module = getattr(endpoint, "__module__", "") or ""
    return module == _TG_MINI_ROUTER_PACKAGE or module.startswith(f"{_TG_MINI_ROUTER_PACKAGE}.")


def _tg_mini_token_allowed(request: Request) -> bool:
    endpoint = request.scope.get("endpoint")
    if endpoint is None:
        return False
    return bool(getattr(endpoint, _TG_MINI_ENDPOINT_ATTR, False)) or _endpoint_in_tg_mini_router(request)


def create_2fa_pending_token(
    username: str,
    *,
    user_id: int | None = None,
    token_version: int = 0,
) -> str:
    expire = datetime.utcnow() + timedelta(minutes=5)
    payload: dict[str, Any] = {
        "sub": username,
        "tv": int(token_version or 0),
        "exp": expire,
        "type": "2fa_pending",
    }
    if user_id is not None:
        payload["uid"] = int(user_id)
    return jwt.encode(payload, get_settings().secret_key, algorithm=settings.algorithm)


def decode_2fa_pending_token(token: str) -> dict[str, Any]:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Сессия 2FA истекла, войдите снова",
    )
    try:
        payload = jwt.decode(token, get_settings().secret_key, algorithms=[settings.algorithm])
    except jwt.PyJWTError as exc:
        raise credentials_exception from exc
    if payload.get("type") != "2fa_pending" or not payload.get("sub") or "tv" not in payload:
        raise credentials_exception
    return payload


def pending_2fa_token_matches_user(payload: dict[str, Any], user: User) -> bool:
    tv = payload.get("tv")
    if tv is None or isinstance(tv, bool) or not _token_version_current(payload, user):
        return False
    if "uid" in payload:
        try:
            return int(payload.get("uid")) == int(user.id)
        except (TypeError, ValueError):
            return False
    return True


def assert_panel_login_allowed(user: User, *, mini: bool = False) -> None:
    """Reject panel login when the user's ``panel_login_enabled`` is off.

    Mini App sign-in goes through Telegram, not the panel password, so
    ``mini=True`` is intentionally exempt — the Mini App keeps working.
    Raises the same 401 as wrong credentials so nothing leaks about the flag.
    """
    if mini:
        return
    if not getattr(user, "panel_login_enabled", True):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=PANEL_LOGIN_DISABLED_DETAIL,
        )


def authenticate_user(db: Session, username: str, password: str) -> User | None:
    user = db.query(User).filter(User.username == username).first()
    if not user:
        verify_password(_DUMMY_TIMING_PASSWORD, _DUMMY_PASSWORD_HASH)
        return None
    if not verify_password(password, user.password_hash):
        return None
    if not user.is_active:
        return None
    try:
        assert_panel_login_allowed(user)
    except HTTPException:
        # Same observable result as wrong credentials: no hint that panel login is disabled.
        return None
    return user


def get_active_user_from_access_token(
    db: Session, token: str, *, allow_revoked_session: bool = False
) -> User | None:
    payload = _decode_access_payload(token)
    if payload is None:
        return None
    username = payload.get("sub")
    if not username:
        return None
    user = db.query(User).filter(User.username == username).first()
    if user is None or not user.is_active or not _token_version_current(payload, user):
        return None
    if not _payload_uid_matches_user(db, payload, user):
        return None
    if not allow_revoked_session and web_session_revoked(db, payload.get("sid")):
        return None
    return user


def _get_active_user_from_tg_mini_token(db: Session, token: str) -> User | None:
    try:
        payload = jwt.decode(token, get_settings().secret_key, algorithms=[settings.algorithm])
    except jwt.PyJWTError:
        return None
    if payload.get("type") != TG_MINI_TOKEN_TYPE:
        return None
    username = payload.get("sub")
    telegram_id = str(payload.get("tg") or "").strip()
    if not username or not telegram_id:
        return None
    user = db.query(User).filter(User.username == username).first()
    if user is None or not user.is_active or (user.telegram_id or "").strip() != telegram_id:
        return None
    if not _token_version_current(payload, user):
        return None
    if not _payload_uid_matches_user(db, payload, user):
        return None
    return user


def get_current_user(
    request: Request,
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    via_tg_mini = _endpoint_in_tg_mini_router(request)
    if via_tg_mini:
        user = _get_active_user_from_tg_mini_token(db, token)
    else:
        user = get_active_user_from_access_token(db, token)
        if user is None and _tg_mini_token_allowed(request):
            user = _get_active_user_from_tg_mini_token(db, token)
            via_tg_mini = True
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный токен авторизации",
            headers={"WWW-Authenticate": "Bearer"},
        )
    # Mini App signs in through Telegram, not with the password an admin handed out.
    if (
        user.must_change_password
        and not via_tg_mini
        and not getattr(request.scope.get("endpoint"), _PASSWORD_CHANGE_ENDPOINT_ATTR, False)
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PASSWORD_CHANGE_REQUIRED_DETAIL)
    if user.role == UserRole.admin and not via_tg_mini:
        allow_work_node()
    return user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Требуются права администратора")
    return current_user


def get_tg_mini_user(current_user: User = Depends(get_current_user)) -> User:
    """Mini App access requires a live Telegram binding (unlink must revoke access immediately)."""
    if not (current_user.telegram_id or "").strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram не привязан к аккаунту",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return current_user


def require_tg_mini_admin(current_user: User = Depends(get_tg_mini_user)) -> User:
    if current_user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Требуются права администратора")
    return current_user
