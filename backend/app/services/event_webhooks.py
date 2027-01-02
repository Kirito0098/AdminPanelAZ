"""Persistent outbound queue: event webhooks, the audit stream and late Telegram alerts."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import User, UserActionLog, UserRole, WebhookDelivery
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.audit_stream import AUDIT_STREAM_KEYS, audit_stream_service
from app.services.outbound_target_validation import validate_http_url

logger = logging.getLogger(__name__)

WEBHOOK_SETTING_KEYS = {
    "url": "event_webhook_url",
    "secret": "event_webhook_secret",
    "enabled": "event_webhook_enabled",
    "events": "event_webhook_events",
}

DEFAULT_WEBHOOK_EVENTS = [
    "login_success",
    "login_failed",
    "config_create",
    "config_download",
    "node_create",
    "node_update_apply",
    "node_offline",
    "backup_restore",
    "security_settings_update",
]

WEBHOOK_EVENT_LABELS: dict[str, str] = {
    "login_success": "Успешный вход",
    "login_failed": "Неудачный вход",
    "config_create": "Создание клиента",
    "config_download": "Скачивание конфига",
    "node_create": "Создание узла",
    "node_update_apply": "Обновление узла",
    "node_offline": "Узел недоступен",
    "node_online": "Узел online",
    "backup_restore": "Восстановление бэкапа",
    "security_settings_update": "Изменение безопасности",
    "user_create": "Создание пользователя",
    "user_delete": "Удаление пользователя",
    "telegram_link": "Привязка Telegram",
    "openvpn_temp_block": "Временная блокировка OVPN",
    "openvpn_perm_block": "Постоянная блокировка OVPN",
    "wg_temp_block": "Временная блокировка WG",
    "wg_perm_block": "Постоянная блокировка WG",
}


TELEGRAM_DESTINATION = "telegram"
TELEGRAM_RETRY_WINDOW = timedelta(hours=6)
_TELEGRAM_RETRY_MAX_SECONDS = 300
_RETRY_MAX_SECONDS = 3600
_PER_TARGET_BATCH = 20


def queue_telegram_retry(event_type: str, chat_id: str, text: str, *, error_code: int | None = None) -> None:
    """Keep an alert Telegram did not take; the delivery worker repeats it for TELEGRAM_RETRY_WINDOW."""
    if _is_permanent_refusal(error_code):
        return
    with SessionLocal() as db:
        db.add(
            WebhookDelivery(
                event_action=event_type,
                payload_json=json.dumps({"text": text}, ensure_ascii=False),
                url=str(chat_id),
                destination_type=TELEGRAM_DESTINATION,
                status="pending",
                attempts=0,
                next_retry_at=datetime.now(timezone.utc) + timedelta(seconds=60),
            )
        )
        db.commit()


def _is_permanent_refusal(status_code: int | None) -> bool:
    """A redirect or a 4xx will not change on retry, except timeouts and rate limits."""
    return status_code is not None and 300 <= status_code < 500 and status_code not in {408, 425, 429}


class EventWebhookService:
    def get_settings(self, db: Session) -> dict[str, Any]:
        events_raw = _get_setting(db, WEBHOOK_SETTING_KEYS["events"], "[]")
        try:
            enabled_events = json.loads(events_raw)
            if not isinstance(enabled_events, list):
                enabled_events = []
        except json.JSONDecodeError:
            enabled_events = []

        enabled_set = {str(item) for item in enabled_events}
        catalog = [
            {
                "key": key,
                "label": WEBHOOK_EVENT_LABELS.get(key, key),
                "enabled": key in enabled_set,
            }
            for key in sorted(set(DEFAULT_WEBHOOK_EVENTS) | set(WEBHOOK_EVENT_LABELS))
        ]

        return {
            "url": _get_setting(db, WEBHOOK_SETTING_KEYS["url"]),
            "secret_configured": bool(_get_setting(db, WEBHOOK_SETTING_KEYS["secret"])),
            "enabled": _get_setting(db, WEBHOOK_SETTING_KEYS["enabled"], "false").lower() in {"1", "true", "yes"},
            "events": catalog,
            **self._delivery_state(db),
        }

    def _delivery_state(self, db: Session) -> dict[str, Any]:
        """Undelivered events of the last week, the audit stream included."""
        base = db.query(WebhookDelivery).filter(
            WebhookDelivery.destination_type.notin_((TELEGRAM_DESTINATION, "tg_manual", "tg_deferred"))
        )
        last_failed = base.filter(WebhookDelivery.last_error.isnot(None), WebhookDelivery.status != "delivered")
        row = last_failed.order_by(WebhookDelivery.id.desc()).first()
        return {
            "pending_count": base.filter(WebhookDelivery.status == "pending").count(),
            "failed_count": base.filter(WebhookDelivery.status == "failed").count(),
            "last_error": row.last_error if row else None,
        }

    def update_settings(self, db: Session, payload: dict[str, Any]) -> dict[str, Any]:
        if "url" in payload and payload["url"] is not None:
            raw_url = str(payload["url"]).strip()
            if raw_url:
                validate_http_url(raw_url, label="Адрес webhook")
            _set_setting(db, WEBHOOK_SETTING_KEYS["url"], raw_url)
        if "secret" in payload and payload["secret"] is not None:
            _set_setting(db, WEBHOOK_SETTING_KEYS["secret"], str(payload["secret"]))
        if "enabled" in payload and payload["enabled"] is not None:
            _set_setting(db, WEBHOOK_SETTING_KEYS["enabled"], "true" if payload["enabled"] else "false")
        if payload.get("events") is not None:
            merged = self.get_settings(db)
            current = {item["key"]: item["enabled"] for item in merged["events"]}
            for item in payload["events"]:
                if isinstance(item, dict) and "key" in item:
                    current[str(item["key"])] = bool(item.get("enabled"))
            enabled_keys = [key for key, enabled in current.items() if enabled]
            _set_setting(db, WEBHOOK_SETTING_KEYS["events"], json.dumps(enabled_keys))
        db.commit()
        return self.get_settings(db)

    def _is_event_enabled(self, db: Session, action: str) -> bool:
        settings = self.get_settings(db)
        if not settings["enabled"] or not settings["url"]:
            return False
        enabled_keys = {item["key"] for item in settings["events"] if item["enabled"]}
        return action in enabled_keys

    def _sign_payload(self, secret: str, body: bytes) -> str:
        digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        return f"sha256={digest}"

    def _build_payload(self, log_row: UserActionLog) -> dict[str, Any]:
        return {
            "event": log_row.action,
            "timestamp": log_row.created_at.isoformat() if log_row.created_at else None,
            "user_id": log_row.user_id,
            "username": log_row.username,
            "details": log_row.details,
            "remote_addr": log_row.remote_addr,
            "log_id": log_row.id,
        }

    def _enqueue_delivery(self, db: Session, *, action: str, payload: dict[str, Any], url: str) -> None:
        db.add(
            WebhookDelivery(
                event_action=action,
                payload_json=json.dumps(payload, ensure_ascii=False),
                url=url,
                destination_type="http",
                status="pending",
                attempts=0,
                next_retry_at=datetime.now(timezone.utc),
            )
        )
        db.commit()

    def _delivery_body_and_secret(self, db: Session, row: WebhookDelivery) -> tuple[bytes, str]:
        raw = json.loads(row.payload_json or "{}")
        if isinstance(raw, dict) and "payload" in raw and "format" in raw:
            message = audit_stream_service.format_message(raw["payload"], str(raw["format"]))
            secret = _get_setting(db, AUDIT_STREAM_KEYS["secret"])
            return message.encode("utf-8"), secret
        body = (row.payload_json or "{}").encode("utf-8")
        secret = _get_setting(db, WEBHOOK_SETTING_KEYS["secret"])
        return body, secret

    def _deliver_row(self, db: Session, row: WebhookDelivery, secret: str) -> tuple[bool, int | None, str | None]:
        if row.destination_type == TELEGRAM_DESTINATION:
            return self._deliver_telegram(db, row)
        if (row.destination_type or "http") == "syslog":
            raw = json.loads(row.payload_json or "{}")
            if isinstance(raw, dict) and "payload" in raw:
                message = audit_stream_service.format_message(raw["payload"], str(raw.get("format", "json")))
            else:
                message = row.payload_json or "{}"
            ok, error = audit_stream_service.send_syslog(row.url, message)
            return ok, 200 if ok else None, error
        body, row_secret = self._delivery_body_and_secret(db, row)
        return self._post_once(row.url, body, row_secret or secret)

    def _deliver_telegram(self, db: Session, row: WebhookDelivery) -> tuple[bool, int | None, str | None]:
        from app.services.notification_delivery import eligible
        from app.services.telegram import send_tg_message_result

        user = db.query(User).filter(User.telegram_id == row.url).first()
        if not eligible(db, user, row.event_action):
            return False, 403, "Telegram-уведомления выключены или получатель больше не администратор"
        text = json.loads(row.payload_json or "{}").get("text") or ""
        token, chat = _get_setting(db, "telegram_bot_token").strip(), row.url
        db.commit()
        ok, code = send_tg_message_result(
            token,
            chat,
            f"⏱ <i>Доставлено с опозданием: Telegram был недоступен</i>\n\n{text}",
        )
        return ok, code, None if ok else f"Telegram: {code or 'нет связи'}"

    def dispatch_after_log(self, log_row: UserActionLog, db: Session | None = None) -> None:
        own_session = False
        if db is None:
            db = SessionLocal()
            own_session = True
        try:
            if not self._is_event_enabled(db, log_row.action):
                return
            url = _get_setting(db, WEBHOOK_SETTING_KEYS["url"]).strip()
            if not url:
                return
            payload = self._build_payload(log_row)
            self._enqueue_delivery(db, action=log_row.action, payload=payload, url=url)
        except Exception:
            logger.exception("Failed to enqueue webhook for action %s", log_row.action)
        finally:
            if own_session:
                db.close()

    def _post_once(self, url: str, body: bytes, secret: str) -> tuple[bool, int | None, str | None]:
        try:
            validate_http_url(url, label="URL назначения")
        except ValueError as exc:
            return False, None, str(exc)
        headers = {"Content-Type": "application/json", "User-Agent": "AdminPanelAZ-Webhook/1.0"}
        if secret:
            headers["X-Webhook-Signature"] = self._sign_payload(secret, body)
        settings = get_settings()
        try:
            with httpx.Client(timeout=settings.event_webhook_timeout_seconds, follow_redirects=False) as client:
                response = client.post(url, content=body, headers=headers)
            if 200 <= response.status_code < 300:
                return True, response.status_code, None
            return False, response.status_code, response.text[:500]
        except Exception as exc:
            return False, None, _safe_delivery_error(exc, url)

    def _finish_attempt(
        self, db: Session, row: WebhookDelivery, *, ok: bool, status_code: int | None, error: str | None
    ) -> None:
        now = datetime.now(timezone.utc)
        is_telegram = row.destination_type == TELEGRAM_DESTINATION
        row.attempts = int(row.attempts or 0) + 1
        row.last_status_code = status_code
        row.last_error = error
        if ok:
            row.status = "delivered"
            row.delivered_at = now
            return
        if is_telegram:
            expired = now.replace(tzinfo=None) - row.created_at > TELEGRAM_RETRY_WINDOW
            max_pause = _TELEGRAM_RETRY_MAX_SECONDS
        else:
            expired = row.attempts >= max(1, int(get_settings().event_webhook_max_attempts))
            max_pause = _RETRY_MAX_SECONDS
        if expired or _is_permanent_refusal(status_code):
            row.status = "failed"
            if not is_telegram:
                self._notify_first_failure(db, row)
            return
        base = max(5, int(get_settings().event_webhook_retry_interval_seconds))
        row.next_retry_at = now + timedelta(seconds=min(max_pause, base * 2 ** min(row.attempts - 1, 10)))

    def _notify_first_failure(self, db: Session, row: WebhookDelivery) -> None:
        """One bell message per series: the previous finished event of this address was delivered."""
        previous = (
            db.query(WebhookDelivery.status)
            .filter(
                WebhookDelivery.url == row.url,
                WebhookDelivery.id != row.id,
                WebhookDelivery.status.in_(("delivered", "failed")),
            )
            .order_by(WebhookDelivery.id.desc())
            .first()
        )
        if previous is not None and previous[0] == "failed":
            return
        from app.services.admin_panel_notifications import bell_title, write_admin_panel_notification

        event = "webhook_delivery_failed"
        write_admin_panel_notification(
            db,
            event_type=event,
            title=bell_title(event),
            message=f"Адрес: {_redact_urls(row.url)}\nОшибка: {row.last_error or row.last_status_code or 'нет ответа'}",
        )

    def process_pending_deliveries(self, *, limit: int = _PER_TARGET_BATCH) -> int:
        db = SessionLocal()
        processed = 0
        try:
            due = db.query(WebhookDelivery).filter(
                WebhookDelivery.status == "pending",
                WebhookDelivery.next_retry_at <= datetime.now(timezone.utc),
            )
            targets = [url for (url,) in due.with_entities(WebhookDelivery.url).distinct()]
            secret = _get_setting(db, WEBHOOK_SETTING_KEYS["secret"])
            for url in targets:
                rows = (
                    due.filter(WebhookDelivery.url == url).order_by(WebhookDelivery.created_at).limit(limit).all()
                )
                for row in rows:
                    if row.destination_type == "tg_deferred":
                        from app.services.notification_delivery import retry

                        job_id = row.id
                        try:
                            retry(db, None, row.url)
                        except HTTPException:
                            db.query(WebhookDelivery).filter_by(id=job_id, status="pending").update(
                                {"status": "failed", "payload_json": "{}"})
                            db.commit()
                        processed += 1
                        continue
                    ok, status_code, error = self._deliver_row(db, row, secret)
                    self._finish_attempt(db, row, ok=ok, status_code=status_code, error=error)
                    processed += 1
                    # Per row: an interrupted batch must not resend what was already delivered.
                    db.commit()
                    if not ok and not _is_permanent_refusal(status_code):
                        # The address does not answer: the rest waits and must not delay other addresses.
                        break
            self._purge_finished(db)
        except Exception:
            db.rollback()
            logger.exception("Webhook delivery worker failed")
        finally:
            db.close()
        return processed

    def _purge_finished(self, db: Session, *, days: int = 7) -> None:
        db.query(WebhookDelivery).filter(
            WebhookDelivery.destination_type.in_(("tg_manual", "tg_deferred")),
            WebhookDelivery.created_at < datetime.utcnow() - TELEGRAM_RETRY_WINDOW,
        ).delete(synchronize_session=False)
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        (
            db.query(WebhookDelivery)
            .filter(
                WebhookDelivery.status.in_(("delivered", "failed")),
                func.coalesce(WebhookDelivery.delivered_at, WebhookDelivery.created_at) < cutoff,
            )
            .delete(synchronize_session=False)
        )
        db.commit()


_URL_IN_TEXT_RE = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*)://[^\s'\"<>]+")


def _redact_urls(text: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        try:
            parsed = urlsplit(raw)
        except ValueError:
            return f"{match.group(1)}://<url>"
        if parsed.hostname:
            return f"{parsed.scheme}://{parsed.hostname}"
        return f"{parsed.scheme}://<url>"

    redacted = _URL_IN_TEXT_RE.sub(_replace, text)
    return re.sub(r"//[^/\s@]+@", "//", redacted)


def _safe_delivery_error(exc: Exception, url: str) -> str:
    raw = str(exc) or ""
    try:
        parsed = urlsplit(url)
        safe_target = f"{parsed.scheme}://{parsed.hostname}" if parsed.hostname else "<url>"
    except ValueError:
        safe_target = "<url>"
    if url and url in raw:
        raw = raw.replace(url, safe_target)
    returned = f"{type(exc).__name__}: {_redact_urls(raw)}".strip()
    return returned[:500]


event_webhook_service = EventWebhookService()
