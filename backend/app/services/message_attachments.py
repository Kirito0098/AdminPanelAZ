"""Вложения ответов администратора и фото от абонентов из Telegram."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from typing import NamedTuple

from fastapi import HTTPException, Response, UploadFile
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.models import MessageSendReceipt, User, UserMessage, UserMessageAttachment
from app.schemas import UserMessageOut
from app.services import telegram_transport, user_messages as chat
from app.services.app_setting_store import _get_setting
from app.services.feature_guards import get_feature_service
from app.services.file_download import content_disposition_attachment
from app.services.request_receipt_preview import ReceiptDecodeError, get_cached_or_build_preview_for_file

MAX_BYTES = 10 * 1024 * 1024
UNKNOWN = "Доставка в Telegram не подтверждена. Повторно не отправляем."


class ReplyResult(NamedTuple):
    message: UserMessage
    delivered: bool
    warning: str | None
    replay: bool = False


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
    token: str, chat_id: str, text: str, document: tuple[str, bytes, str] | None, single_attempt: bool,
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
        # A failed relay response can mean Telegram already accepted the POST.
        nodes = telegram_transport._attempt_order(telegram_transport.relay_node_ids())[:1] if single_attempt else None
        if document is None:
            result = telegram_transport.bot_api_post_sync(
                token, "sendMessage", node_ids=nodes, timeout=10,
                json={"chat_id": chat_id, "text": caption, "link_preview_options": {"is_disabled": True}},
            )
            if result.get("ok"):
                return True, None
            code = result.get("error_code")
            if code == 403:
                return False, "бот заблокирован абонентом"
            return False, f"Telegram вернул ошибку {code}" if code else UNKNOWN
        result = telegram_transport.bot_api_post_sync(
            token, "sendDocument", node_ids=nodes,
            data={"chat_id": chat_id, "caption": chat.REPLY_PREFIX if separate else caption},
            files={"document": document}, timeout=60,
        )
        if not result.get("ok"):
            if result.get("error_code") == 403:
                return False, "бот заблокирован абонентом"
            return False, "Telegram не принял файл" if result.get("error_code") else UNKNOWN
        if separate:
            result = telegram_transport.bot_api_post_sync(
                token, "sendMessage", node_ids=nodes, data={"chat_id": chat_id, "text": text},
            )
            if not result.get("ok"):
                return False, "Файл отправлен, доставка текста не подтверждена"
    except Exception:  # noqa: BLE001 — сбой сети или реле не должен отменять сохранённый ответ
        return False, UNKNOWN
    return True, None


def send_reply(
    db: Session, *, user: User, admin: User, text: str, reply_to_id: int | None,
    key: str | None, file: UploadFile | None = None,
) -> ReplyResult:
    attachment = _file(file) if file else None
    if key is not None:
        scope = (admin.id, user.id, key)
        metadata = [text, reply_to_id, attachment.name if attachment else None]
        digest = hashlib.sha256(json.dumps(metadata).encode())
        if attachment:
            digest.update(attachment.content)
        fingerprint = digest.hexdigest()
        receipt = db.get(MessageSendReceipt, scope, populate_existing=True)
        if receipt:
            return _replay(db, receipt, fingerprint)
    reply_text = chat.reply_excerpt(db, user.id, reply_to_id)
    if key is None and attachment is None:
        return ReplyResult(*chat.send_admin_reply(db, user=user, admin=admin, text=text, reply_text=reply_text))
    chat_id = str(user.telegram_id or "").strip()
    token = (_get_setting(db, chat.SETTING_BOT_TOKEN, "") or "").strip() if chat_id else ""
    document = (attachment.name, attachment.content, attachment.mime) if attachment else None
    row = UserMessage(
        user_id=user.id, admin_id=admin.id, direction=chat.DIRECTION_OUT,
        text=text or (attachment.name if attachment else ""), attachment=attachment, reply_text=reply_text,
    )
    db.add(row)
    if key is not None:
        db.flush()
        # The unique key arbitrates across workers. A loser rolls back its entire
        # draft (including the blob) without marking newer incoming messages read.
        claim = insert(MessageSendReceipt).values(
            admin_id=admin.id, user_id=user.id, key=key, fingerprint=fingerprint, message_id=row.id,
        ).on_conflict_do_nothing(index_elements=["admin_id", "user_id", "key"])
        if not db.execute(claim).rowcount:
            db.rollback()
            return _replay(db, db.get(MessageSendReceipt, scope), fingerprint)
        receipt = db.get(MessageSendReceipt, scope)
    # Commit the claim, message, attachment and read receipt BEFORE any network call.
    # A worker crash leaves delivery unknown; no retry may reclaim the operation.
    chat.mark_read(db, user_id=user.id)
    delivered, warning = _deliver(token, chat_id, text, document, key is not None)
    if key is not None:
        receipt.delivered = delivered
        receipt.warning = warning
        db.commit()
    return ReplyResult(row, delivered, warning)


def _replay(db: Session, receipt: MessageSendReceipt | None, fingerprint: str) -> ReplyResult:
    if not receipt or receipt.fingerprint != fingerprint:
        raise HTTPException(409, "Ключ отправки не соответствует сообщению")
    row = db.get(UserMessage, receipt.message_id)
    if not row or row.user_id != receipt.user_id or row.admin_id != receipt.admin_id:
        raise HTTPException(409, "Сохранённый ответ недоступен")
    warning = UNKNOWN if receipt.delivered is None else receipt.warning
    return ReplyResult(row, bool(receipt.delivered), warning, replay=True)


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
