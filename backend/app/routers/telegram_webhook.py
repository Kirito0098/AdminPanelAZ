"""Telegram bot webhook endpoint."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.auth import get_current_user, verify_current_password
from app.config import get_settings
from app.database import SessionLocal, get_db
from app.models import User
from app.services.app_setting_store import _get_setting
from app.schemas import TelegramBotInfoResponse, TelegramLinkCodeRequest, TelegramLinkCodeResponse
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.panel_publish_info import resolve_request_url_root
from app.services.rate_limit.sliding_window import RateLimitExceeded
from app.services.telegram_bot import telegram_bot_service
from app.services.telegram_bot_loop import run_on_bot_loop
from app.services.telegram_link import create_link_code
from app.services.telegram_update_dedup import claim_telegram_update
from app.services.telegram_webhook_security import (
    TELEGRAM_SECRET_TOKEN_HEADER,
    consume_webhook_rate_limit,
    get_telegram_webhook_client_ip,
    is_telegram_ip,
    secrets_match,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telegram", tags=["telegram-bot"])


def _ensure_telegram_module() -> None:
    if not get_feature_service().is_enabled("telegram"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=module_disabled_message("telegram"),
        )


def _mini_app_url(request: Request) -> str:
    """Build Mini App URL without loading the full Telegram settings DTO."""
    root = resolve_request_url_root(
        request,
        behind_nginx=get_settings().behind_nginx,
    ).rstrip("/")
    return f"{root}/api/tg-mini"


def _bot_info(db: Session) -> TelegramBotInfoResponse:
    username = (_get_setting(db, "telegram_bot_username") or "").strip().lstrip("@")
    return TelegramBotInfoResponse(
        bot_username=username,
        bot_url=f"https://t.me/{username}" if username else "",
    )


def _webhook_auth_gate(db: Session, secret: str, header_secret: str) -> bool:
    """Sync settings checks (run off the event loop); False — interactive bot is off."""
    _ensure_telegram_module()
    if _get_setting(db, "telegram_bot_interactive_enabled", "false") != "true":
        return False
    expected = _get_setting(db, "telegram_webhook_secret")
    if not expected or not secrets_match(secret, expected):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    require_header = _get_setting(db, "telegram_webhook_secret_required", "false") == "true"
    if require_header:
        if not header_secret or not secrets_match(header_secret, expected):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    elif header_secret and not secrets_match(header_secret, expected):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    return True


@router.post("/webhook/{secret}")
async def telegram_webhook(
    secret: str,
    request: Request,
    db: Session = Depends(get_db),
):
    header_secret = (request.headers.get(TELEGRAM_SECRET_TOKEN_HEADER) or "").strip()
    # SQLite-чтения и claim обновления не должны блокировать event loop.
    if not await run_in_threadpool(_webhook_auth_gate, db, secret, header_secret):
        return {"ok": True}

    client_ip = get_telegram_webhook_client_ip(request)
    if not is_telegram_ip(client_ip):
        logger.warning("Telegram webhook rejected IP=%s", client_ip)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    try:
        consume_webhook_rate_limit(client_ip)
    except RateLimitExceeded as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail, headers=exc.headers) from exc

    try:
        update = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON") from exc
    if not isinstance(update, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid update")

    update_id = update.get("update_id")
    if not await run_in_threadpool(claim_telegram_update, db, update_id):
        return {"ok": True}

    # A non-2xx reply makes Telegram redeliver the update, re-running restore/reboot actions.
    try:
        await run_on_bot_loop(_handle_update(update, mini_app_url=_mini_app_url(request)))
    except Exception:
        logger.exception("Telegram update %s handling failed", update_id)
    return {"ok": True}


async def _handle_update(update: dict, *, mini_app_url: str) -> None:
    # Runs on the bot thread and may outlive the webhook request, so it cannot share the request session.
    db = SessionLocal()
    try:
        await telegram_bot_service.handle_update(db, update, mini_app_url=mini_app_url)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@router.get("/bot-info", response_model=TelegramBotInfoResponse)
def telegram_bot_info(
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
):
    """Bot username/URL for any logged-in user (e.g. self-link UI)."""
    _ensure_telegram_module()
    return _bot_info(db)


@router.post("/link-code", response_model=TelegramLinkCodeResponse)
def telegram_link_code(
    payload: TelegramLinkCodeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _ensure_telegram_module()
    if not _get_setting(db, "telegram_bot_token"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Токен бота не настроен")
    if (current_user.telegram_id or "").strip():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Telegram уже привязан — сначала отвяжите его",
        )
    verify_current_password(current_user, payload.current_password)
    code, ttl = create_link_code(db, current_user)
    return TelegramLinkCodeResponse(code=code, expires_in_seconds=ttl)
