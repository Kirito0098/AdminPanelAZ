"""Metadata in the retained action log. Only the private outbox holds a replayable payload."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from uuid import uuid4

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy import func, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import User, UserActionLog, UserRole, WebhookDelivery
from app.services import notification_policy as policy
from app.services.app_setting_store import _get_setting
from app.services.crypto import decrypt_secret, encrypt_secret
from app.services.telegram_recipients import filter_notify_recipients

logger = logging.getLogger(__name__)
WINDOW = timedelta(hours=6)
REFUSED = {400, 401, 403, 404, 429}
TELEGRAM = ("tg_notify_ok", "tg_notify_error", "tg_test_ok", "tg_test_error", "tg_unknown", "tg_test_unknown",
            "tg_suppressed", "tg_attempt")
PANEL = ("bell_stored", "bell_failed", "bell_suppressed")
FILTERS = {
    "error": ("tg_notify_error", "tg_test_error", "bell_failed"),
    "unknown": ("tg_unknown", "tg_test_unknown", "tg_attempt"),
    "test": ("tg_test_ok", "tg_test_error", "tg_test_unknown"),
    "accepted": ("tg_notify_ok", "tg_test_ok", "bell_stored"),
    "suppressed": ("tg_suppressed", "bell_suppressed"),
}


def entry(event, action, *, node_id=None, reason=None, username=None, user_id=None, code=None, parent=None, group=None):
    return UserActionLog(
        username=username, target_user_id=user_id, action=action,
        details=json.dumps(dict(event=event, node_id=node_id, reason=reason, code=code, parent=parent,
                                group=group or uuid4().hex)),
    )


def suppressed(db, event, node_id, reason):
    group = uuid4().hex
    for action in ("bell_suppressed", "tg_suppressed"):
        db.add(entry(event, action, node_id=node_id, reason=reason, group=group))


def channel(db, event, action, *, own, **metadata):
    try:
        with db.begin_nested():
            db.add(entry(event, action, **metadata))
        if own:
            db.commit()
    except SQLAlchemyError:
        if own:
            db.rollback()
        logger.warning("Cannot record notification channel result")


def outcome(ok, code, test=False):
    if not ok and code not in REFUSED:
        return "tg_test_unknown" if test else "tg_unknown"
    return ("tg_test_" if test else "tg_notify_") + ("ok" if ok else "error")


def record(bind, username, event, ok, code, *, user_id=None, test=False, node_id=None, group=None, payload=None,
           rejected=False):
    """Callback uses immutable values only. A timeout is not proof of rejection."""
    try:
        with Session(bind) as db:
            if test and user_id is None:
                user_id = db.query(User.id).filter_by(username=username).scalar()
            row = entry(event, "tg_suppressed" if rejected else outcome(ok, code, test),
                        reason="queue" if rejected else None, username=username, user_id=user_id, node_id=node_id,
                        code=code, group=group)
            db.add(row)
            if not ok and (rejected or code in REFUSED) and payload and not test:
                db.flush()
                ticket = uuid4().hex
                row.details = json.dumps({**json.loads(row.details), "ticket": ticket})
                secret = encrypt_secret(json.dumps(dict(**payload, source=row.id, group=group, node_id=node_id,
                                                       user_id=user_id, event=event)), get_settings().secret_key)
                automatic = rejected or code == 429
                db.add(WebhookDelivery(destination_type="tg_deferred" if automatic else "tg_manual",
                                       event_action=event, url=ticket, status="pending" if automatic else "failed",
                                       next_retry_at=datetime.utcnow() + timedelta(minutes=1),
                                       payload_json=json.dumps({"sealed": secret})))
            db.commit()
    except SQLAlchemyError:
        logger.warning("Cannot record Telegram outcome")


def metadata(row):
    if (row.details or "").startswith("{"):
        return json.loads(row.details)
    event, _, code = (row.details or "").partition(":")
    return {"event": event, "code": int(code) if code.isdigit() else None}


def page(db, *, channel="", result="", before_id=None, limit=25):
    from app.services.admin_notify import TG_NOTIFY_EVENT_LABELS, bell_title
    from app.services.telegram_preview import LABELS

    actions = TELEGRAM if channel == "telegram" else PANEL if channel == "panel" else TELEGRAM + PANEL
    query = db.query(UserActionLog).filter(UserActionLog.action.in_(actions))
    now = datetime.utcnow()
    counts = dict(query.with_entities(UserActionLog.action, func.count()).filter(
        UserActionLog.created_at >= now - timedelta(days=1)).group_by(UserActionLog.action).all())
    if result:
        query = query.filter(UserActionLog.action.in_(FILTERS[result]))
    if before_id:
        query = query.filter(UserActionLog.id < before_id)
    rows = query.order_by(UserActionLog.id.desc()).limit(limit + 1).all()
    tickets = [metadata(row).get("ticket") for row in rows]
    available = {key for key, in db.query(WebhookDelivery.url).filter(
        WebhookDelivery.destination_type == "tg_manual", WebhookDelivery.status == "failed",
        WebhookDelivery.created_at >= now - WINDOW, WebhookDelivery.url.in_(tickets))}
    items = []
    for row in rows[:limit]:
        data = metadata(row)
        event = data["event"]
        state = next(key for key, choices in FILTERS.items() if key != "test" and row.action in choices)
        items.append(dict(
            id=row.id, title=LABELS.get(event) or dict(TG_NOTIFY_EVENT_LABELS).get(event) or bell_title(event),
            who=row.username, user_id=row.target_user_id, at=row.created_at.isoformat() + "Z",
            channel="telegram" if row.action in TELEGRAM else "panel", test=row.action in FILTERS["test"],
            ok=state == "accepted", state=state, code=data.get("code"), reason=data.get("reason"),
            parent=data.get("parent"), node_id=data.get("node_id"), group=data.get("group"),
            retry=data.get("ticket") if data.get("ticket") in available else None,
        ))
    return dict(items=items, more=len(rows) > limit,
                counts={key: sum(counts.get(a, 0) for a in values) for key, values in FILTERS.items()})


def eligible(db, user, event):
    from app.services.admin_notify import _PREF_KEY_MAP, can_send_admin_telegram

    return bool(user and user.role == UserRole.admin and user.is_active and (user.telegram_id or "").strip()
                and user.has_tg_notify_event(_PREF_KEY_MAP.get(event, event))
                and can_send_admin_telegram(db)
                and filter_notify_recipients([user], lambda key, default="": _get_setting(db, key, default)))


def retry(db, source_id, ticket, *, actor=None):
    """Consume before network I/O. A crash or lost response must never reopen the ticket."""
    from app.services.action_log import log_action
    from app.services.telegram import send_tg_message_result

    automatic = actor is None
    kind, status = ("tg_deferred", "pending") if automatic else ("tg_manual", "failed")
    now = datetime.utcnow()
    claim = update(WebhookDelivery).where(
        WebhookDelivery.destination_type == kind, WebhookDelivery.status == status, WebhookDelivery.url == ticket,
        WebhookDelivery.created_at >= now - WINDOW,
    )
    if automatic:
        claim = claim.where(WebhookDelivery.next_retry_at <= now)
    if db.execute(claim.values(status="claimed")).rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Попытка уже обработана или срок повтора истёк")
    try:
        job = db.query(WebhookDelivery).filter_by(destination_type=kind, url=ticket, status="claimed").one()
        data = json.loads(decrypt_secret(json.loads(job.payload_json)["sealed"], get_settings().secret_key))
        event = data["event"]
        source = db.get(UserActionLog, data["source"])
        if not source or (not automatic and source.id != source_id) or metadata(source).get("ticket") != ticket:
            raise HTTPException(409, "Исходная попытка недоступна")
        if not automatic and (source.action != "tg_notify_error" or metadata(source).get("code") not in REFUSED):
            raise HTTPException(409, "Нет подтверждённого отказа")
        if automatic and not (
            (source.action == "tg_notify_error" and metadata(source).get("code") == 429)
            or (source.action == "tg_suppressed" and metadata(source).get("reason") == "queue")
        ):
            raise HTTPException(409, "Повтор не разрешён")
        user = db.get(User, data["user_id"], populate_existing=True)
        if (not eligible(db, user, event) or user.telegram_id != data["chat"]
                or user.created_at.isoformat() != data["created"] or user.id != source.target_user_id):
            raise HTTPException(409, "Канал, привязка или подписка получателя изменились")
        if not policy.retry_allowed(db, event, data["node_id"], data["target"]):
            raise HTTPException(409, "Текущая политика запрещает отправку")
        token = _get_setting(db, "telegram_bot_token").strip()
        attempt = entry(event, "tg_attempt", node_id=data["node_id"], username=user.username,
                        user_id=user.id, group=data["group"], parent=source.id)
        db.add(attempt)
        db.flush()
        attempt_id = attempt.id
        queued_at = job.created_at
        db.delete(job)
        if actor is not None:
            log_action(db, action="notification_retry", user_id=actor.id, username=actor.username,
                       details=f"source={source.id} attempt={attempt_id}")
        db.commit()
    except (InvalidToken, KeyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(409, "Данные повтора недоступны") from exc
    except HTTPException:
        db.rollback()
        raise
    try:
        ok, code = send_tg_message_result(token, data["chat"], data["text"], single_attempt=True)
    except Exception:  # noqa: BLE001 - lost response: never attempt a second send
        ok, code = False, None
    action = outcome(ok, code)
    attempt = db.get(UserActionLog, attempt_id, populate_existing=True)
    if attempt and attempt.action == "tg_attempt":
        attempt.action = action
        details = {**metadata(attempt), "code": code}
        if automatic and not ok and code == 429 and datetime.utcnow() - queued_at < WINDOW:
            data["source"] = attempt.id
            details["ticket"] = uuid4().hex
            encrypted = encrypt_secret(json.dumps(data), get_settings().secret_key)
            db.add(WebhookDelivery(destination_type=kind, event_action=event, url=details["ticket"],
                                   status="pending", created_at=queued_at,
                                   next_retry_at=datetime.utcnow() + timedelta(minutes=5),
                                   payload_json=json.dumps({"sealed": encrypted})))
        attempt.details = json.dumps(details)
    db.commit()
    return {"id": attempt_id, "state": "accepted" if ok else "error" if code in REFUSED else "unknown"}
