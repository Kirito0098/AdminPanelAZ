"""Админский API чата с абонентами (модуль user_messaging)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_admin, tg_mini_token_allowed
from app.config import get_settings
from app.database import get_db
from app.models import User, UserRole
from app.schemas import (
    MarkMessagesReadRequest,
    ThreadNoteCreate,
    ThreadStatusUpdate,
    MessageThreadOut,
    SendMessageRequest,
    SendMessageResult,
    UserMessageOut,
)
from app.services import message_attachments, user_messages as chat
from app.services.action_log import log_action
from app.services.ip_restriction import ip_restriction_service
from app.services.panel_paths import api_prefix

router = APIRouter(prefix="/messages", tags=["messages"])
SendKey = Annotated[str | None, Header(alias="Idempotency-Key", pattern=r"^[a-zA-Z0-9._:-]{1,128}$")]


def _attachment_url(user_id: int, message_id: int) -> str:
    return f"{api_prefix(get_settings())}/messages/{user_id}/{message_id}/attachment"


@router.get("/threads", response_model=list[MessageThreadOut])
def list_threads(
    q: str | None = Query(default=None, max_length=64),
    unread: bool = Query(default=False),
    thread_status: int | None = Query(default=None, ge=0, le=3, alias="status"),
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
        status=thread_status,
        limit=limit,
        offset=offset,
        before_last_message_id=before_last_message_id,
    )
    return [MessageThreadOut(**row) for row in rows]


@router.patch("/{user_id}/status")
def update_thread_status(
    user_id: int, payload: ThreadStatusUpdate, db: Session = Depends(get_db), _: User = Depends(require_admin)
):
    chat.set_thread_status(db, user_id, payload.status)
    return {"status": payload.status}


@router.get("/{user_id}/notes")
def list_internal_notes(user_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return chat.list_notes(db, user_id)


@router.post("/{user_id}/notes")
def add_internal_note(
    user_id: int, payload: ThreadNoteCreate, db: Session = Depends(get_db), admin: User = Depends(require_admin)
):
    return chat.add_note(db, user_id, admin.username, payload.text)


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
    return [message_attachments.message_out(row, _attachment_url(user_id, row.id)) for row in rows]


@router.get("/{user_id}/{message_id}/attachment")
@tg_mini_token_allowed
def get_message_attachment(
    user_id: int,
    message_id: int,
    db: Session = Depends(get_db),
    viewer: User = Depends(get_current_user),
) -> Response:
    if viewer.role != UserRole.admin and viewer.id != user_id:
        raise HTTPException(404, "Вложение не найдено")
    return message_attachments.response(db, user_id, message_id)


@router.post("/{user_id}/file", response_model=SendMessageResult)
def send_file_to_user(
    request: Request,
    user_id: int,
    key: SendKey = None,
    file: UploadFile = File(...),
    text: str = Form("", max_length=chat.ADMIN_REPLY_MAX_LEN),
    reply_to_id: int | None = Form(None, ge=1),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Пользователь не найден")
    result = message_attachments.send_reply(
        db, user=user, admin=admin, file=file, text=text.strip(), reply_to_id=reply_to_id, key=key,
    )
    return _reply_result(request, db, admin, user_id, result)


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
    key: SendKey = None,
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
    result = message_attachments.send_reply(
        db, user=user, admin=admin, text=payload.text, reply_to_id=payload.reply_to_id, key=key,
    )
    return _reply_result(request, db, admin, user_id, result)


def _reply_result(
    request: Request, db: Session, admin: User, user_id: int, result: message_attachments.ReplyResult,
) -> SendMessageResult:
    message, delivered, warning, replay = result
    if not replay:
        attachment = " attachment=true" if message.attachment else ""
        log_action(
            db, action="message_reply", user_id=admin.id, username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request), target_user_id=user_id,
            details=f"message_id={message.id}{attachment} delivered={delivered}",
        )
    return SendMessageResult(
        message=message_attachments.message_out(message, _attachment_url(user_id, message.id)),
        delivered=delivered,
        warning=warning,
    )
