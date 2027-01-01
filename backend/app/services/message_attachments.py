"""Вложения ответов администратора и фото от абонентов из Telegram."""

from __future__ import annotations

import unicodedata

from fastapi import HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from app.models import User, UserMessage, UserMessageAttachment
from app.schemas import UserMessageOut
from app.services import telegram_transport, user_messages as chat
from app.services.app_setting_store import _get_setting
from app.services.feature_guards import get_feature_service
from app.services.file_download import content_disposition_attachment
from app.services.request_receipt_preview import ReceiptDecodeError, get_cached_or_build_preview_for_file

MAX_BYTES = 10 * 1024 * 1024


def message_out(row: UserMessage, url: str) -> UserMessageOut:
    # Newly received messages may already have been detached before notifying Telegram.
    file = getattr(row, "attachment", None) if row.direction == chat.DIRECTION_OUT else None
    return UserMessageOut.model_validate(row).model_copy(update={
        "attachment_url": url if file or row.attachment_file_id else None,
        "attachment_name": file.name if file else None,
        "attachment_mime": file.mime if file else "image/jpeg" if row.attachment_file_id else None,
    })


def _mime(data: bytes) -> str:
    # Never serve uploaded HTML/SVG inline or trust the multipart Content-Type.
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return "application/octet-stream"


def _file(upload: UploadFile) -> UserMessageAttachment:
    if upload.size is not None and upload.size > MAX_BYTES:
        raise HTTPException(413, "Файл больше 10 МБ")
    data = upload.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Файл больше 10 МБ")
    if not data:
        raise HTTPException(422, "Файл пуст")
    name = (upload.filename or "").replace("\\", "/").split("/")[-1]
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C")).strip(" .")
    return UserMessageAttachment(name=name[:200] or "file", mime=_mime(data), content=data)


def _deliver(
    token: str, chat_id: str, name: str, mime: str, content: bytes, text: str,
) -> tuple[bool, str | None]:
    if not chat_id:
        return False, "у абонента не привязан Telegram"
    if not token:
        return False, "не задан токен бота"
    if not get_feature_service().is_enabled("telegram"):
        return False, "модуль Telegram выключен"
    caption = f"{chat.REPLY_PREFIX}\n{text}".strip()
    separate = len(caption) > 1024
    try:
        result = telegram_transport.bot_api_post_sync(
            token, "sendDocument",
            data={"chat_id": chat_id, "caption": chat.REPLY_PREFIX if separate else caption},
            files={"document": (name, content, mime)}, timeout=60,
        )
        if not result.get("ok"):
            if result.get("error_code") == 403:
                return False, "бот заблокирован абонентом"
            return False, "Telegram не принял файл"
        if separate:
            result = telegram_transport.bot_api_post_sync(token, "sendMessage", data={"chat_id": chat_id, "text": text})
            if not result.get("ok"):
                return False, "Файл отправлен, но Telegram не принял текст"
    except Exception:  # noqa: BLE001 — сбой сети или реле не должен отменять сохранённый ответ
        return False, "Не удалось подтвердить доставку в Telegram"
    return True, None


def send_file(
    db: Session, *, user: User, admin: User, file: UploadFile, text: str, reply_to_id: int | None,
) -> tuple[UserMessage, bool, str | None]:
    reply_text = chat.reply_excerpt(db, user.id, reply_to_id)
    attachment = _file(file)
    chat_id = str(user.telegram_id or "").strip()
    token = (_get_setting(db, chat.SETTING_BOT_TOKEN, "") or "").strip() if chat_id else ""
    payload = (token, chat_id, attachment.name, attachment.mime, attachment.content, text)
    row = UserMessage(
        user_id=user.id, admin_id=admin.id, direction=chat.DIRECTION_OUT,
        text=text or attachment.name, attachment=attachment, reply_text=reply_text,
    )
    db.add(row)
    # One commit persists both rows and the read receipt before any network call.
    chat.mark_read(db, user_id=user.id)
    delivered, warning = _deliver(*payload)
    return row, delivered, warning


def response(db: Session, user_id: int, message_id: int) -> Response:
    row = db.query(UserMessage).filter_by(id=message_id, user_id=user_id).first()
    if row is None or not (row.attachment_file_id or row.attachment):
        raise HTTPException(404, "Вложение не найдено")
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
    if row.attachment:
        file = row.attachment
        headers["Content-Disposition"] = (
            "inline" if file.mime.startswith("image/") else content_disposition_attachment(file.name)
        )
        return Response(content=file.content, media_type=file.mime, headers=headers)
    try:
        data = get_cached_or_build_preview_for_file(db, row.attachment_file_id)
    except ReceiptDecodeError as exc:
        raise HTTPException(422, "Не удалось открыть фото") from exc
    headers["Content-Disposition"] = "inline"
    return Response(content=data, media_type="image/jpeg", headers=headers)
