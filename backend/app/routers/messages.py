"""Админский API чата с абонентами (модуль user_messaging)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.config import get_settings
from app.database import get_db
from app.models import User
from app.schemas import (
    MarkMessagesReadRequest,
    MessageThreadOut,
    SendMessageRequest,
    SendMessageResult,
    UserMessageOut,
)
from app.services import user_messages as chat
from app.services.action_log import log_action
from app.services.ip_restriction import ip_restriction_service
from app.services.panel_paths import api_prefix

router = APIRouter(prefix="/messages", tags=["messages"])


def _attachment_url(user_id: int, message_id: int) -> str:
    return f"{api_prefix(get_settings())}/messages/{user_id}/{message_id}/attachment"


@router.get("/threads", response_model=list[MessageThreadOut])
def list_threads(
    q: str | None = Query(default=None, max_length=64),
    unread: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    before_last_message_id: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Диалоги: последнее сообщение и число непрочитанных, новые сверху."""
    rows = chat.list_threads(
        db,
        query=q,
        unread_only=unread,
        limit=limit,
        offset=offset,
        before_last_message_id=before_last_message_id,
    )
    return [MessageThreadOut(**row) for row in rows]


@router.get("/unread-count")
def unread_count(
    db: Session = Depends(get_db), _: User = Depends(require_admin)
) -> dict[str, int]:
    return {"count": chat.unread_total(db)}


@router.get("/{user_id}/unread")
def unread_for_user(
    user_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)
) -> dict[str, int]:
    """Счётчик непрочитанных по одному абоненту (бейдж на вкладке «Чат»)."""
    return {"count": chat.unread_for_user(db, user_id=user_id)}


@router.get("/{user_id}", response_model=list[UserMessageOut])
def list_messages(
    user_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    before_id: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Лента диалога; `before_id` — подгрузка более ранних сообщений."""
    rows = chat.list_messages(db, user_id=user_id, limit=limit, before_id=before_id)
    return [
        UserMessageOut(
            id=row.id,
            direction=row.direction,
            admin_id=row.admin_id,
            text=row.text,
            created_at=row.created_at,
            read_by_admin_at=row.read_by_admin_at,
            attachment_url=(
                _attachment_url(user_id, row.id) if row.attachment_file_id else None
            ),
        )
        for row in rows
    ]


@router.get("/{user_id}/{message_id}/attachment")
def get_message_attachment(
    user_id: int,
    message_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Фото из переписки (чек): скачивание из Telegram и перекодировка в памяти."""
    from app.models import UserMessage
    from app.services.request_receipt_preview import (
        ReceiptDecodeError,
        get_cached_or_build_preview_for_file,
    )

    row = db.get(UserMessage, message_id)
    if row is None or row.user_id != user_id or not row.attachment_file_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Вложение не найдено")
    try:
        data = get_cached_or_build_preview_for_file(db, row.attachment_file_id)
    except ReceiptDecodeError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Не удалось открыть фото"
        )
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{user_id}/read")
def mark_read(
    user_id: int,
    payload: MarkMessagesReadRequest | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> dict[str, int]:
    ids = payload.ids if payload is not None else None
    return {"marked": chat.mark_read(db, user_id=user_id, ids=ids)}


@router.post("/{user_id}", response_model=SendMessageResult)
def send_message_to_user(
    request: Request,
    user_id: int,
    payload: SendMessageRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Ответ абоненту: сохраняем всегда, доставка в Telegram — best-effort."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")
    limit = chat.ADMIN_REPLY_MAX_LEN
    if len(payload.text) > limit:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Текст длиннее {limit} символов — не поместится в сообщение Telegram",
        )
    message, delivered, warning = chat.send_admin_reply(
        db, user=user, admin=admin, text=payload.text
    )
    log_action(
        db,
        action="message_reply",
        user_id=admin.id,
        username=admin.username,
        remote_addr=ip_restriction_service.get_client_ip(request),
        target_user_id=user.id,
        details=f"message_id={message.id} delivered={delivered}",
    )
    return SendMessageResult(
        message=UserMessageOut.model_validate(message),
        delivered=delivered,
        warning=warning,
    )
