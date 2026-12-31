"""Authentication endpoints for Telegram Mini App."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import User
from app.services.action_log import log_action
from app.services.tg_mini_asset_marker import set_tg_mini_asset_marker_cookie
from app.services.tg_mini_auth_rate_limit import tg_mini_auth_rate_limit_service

from .helpers import TelegramAuthRequest, TelegramInitDataExpired

router = APIRouter()


@router.post("/auth")
def tg_auth(
    payload: TelegramAuthRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    from app.routers import tg_mini as root

    # Counted before HMAC verification and any DB lookup: every attempt with a
    # valid signature but unknown account notifies the admins, so an
    # unauthenticated caller must not be able to drive that at will.
    client_ip = root.ip_restriction_service.get_client_ip(request)
    tg_mini_auth_rate_limit_service.consume(client_ip)
    token = root._get_bot_token(db)
    if not token:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Telegram bot не настроен")
    try:
        max_age_raw = root._get_setting(db, "telegram_auth_max_age_seconds")
        max_age = int(max_age_raw) if max_age_raw.isdigit() else 300
        tg_user = root._verify_telegram_init_data(payload.init_data, token, max_age=max_age)
    except TelegramInitDataExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "tg_expired", "message": "Срок входа истёк. Откройте приложение заново."},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "tg_invalid", "message": "Не удалось проверить данные Telegram"},
        ) from exc
    tg_id = str(tg_user.get("id") or "").strip()
    if not tg_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="init_data не содержит пользователя Telegram")
    user = db.query(User).filter(User.telegram_id == tg_id).first()
    if user is not None and not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "tg_disabled", "message": "Пользователь отключён"},
        )
    if not user:
        root.admin_notify_service.send_tg_login_unlinked(
            db,
            telegram_id=tg_id,
            remote_addr=client_ip,
            mini=True,
            client_timezone=root.get_client_timezone_from_request(request),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "tg_unlinked", "message": "Этот аккаунт Telegram не привязан к панели"},
        )
    if get_settings().audit_log_enabled:
        log_action(
            db,
            action="login_success",
            user_id=user.id,
            username=user.username,
            remote_addr=client_ip,
            details="telegram_mini",
        )
    access_token = root.create_tg_mini_token(
        user.username,
        tg_id,
        token_version=user.token_version or 0,
        user_id=user.id,
    )
    # Admin screens are separate chunks; without the marker the backend hides them.
    set_tg_mini_asset_marker_cookie(response, get_settings(), tg_id, request)
    return {"access_token": access_token, "token_type": "bearer", "telegram_id": tg_id}
