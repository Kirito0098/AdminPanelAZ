"""Telegram previews, private test delivery and metadata-only delivery log."""

import base64
import html
import logging
import re

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import DEFAULT_TG_NOTIFY_EVENTS, User, UserActionLog
from app.services import noc_report, telegram_api
from app.services.admin_notify import TG_NOTIFY_EVENT_LABELS, bell_title, build_notify_event_preview_text
from app.services.app_setting_store import _get_setting
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.notify_time import resolve_notify_timezone
from app.services.telegram import send_tg_message_result

log = logging.getLogger(__name__)
LABELS = {
    "daily": "Ежедневная сводка",
    "weekly": "Еженедельная сводка",
    "image": "Недельный отчёт в картинке",
    "test": "Тестовое сообщение",
}
ACTIONS = ("tg_notify_ok", "tg_notify_error", "tg_test_ok", "tg_test_error")


def record_delivery(bind, username: str, event: str, ok: bool, code: int | None, *, test: bool = False):
    # Background callback. Never capture the request session, ID of the chat or message body.
    try:
        with Session(bind=bind) as db:
            db.add(
                UserActionLog(
                    username=username,
                    action=("tg_test_" if test else "tg_notify_") + ("ok" if ok else "error"),
                    details=f"{event}:{code or 0}",
                )
            )
            db.commit()
    except SQLAlchemyError:
        log.warning("Could not save Telegram delivery outcome", exc_info=True)


def _require_enabled():
    if not get_feature_service().is_enabled("telegram"):
        raise HTTPException(403, module_disabled_message("telegram"))


def history(db: Session) -> list:
    _require_enabled()
    rows = (
        db.query(UserActionLog).filter(UserActionLog.action.in_(ACTIONS)).order_by(UserActionLog.id.desc()).limit(100)
    )
    results = []
    for row in rows:
        event, _, code = (row.details or "").partition(":")
        results.append(
            {
                "title": LABELS.get(event) or dict(TG_NOTIFY_EVENT_LABELS).get(event) or bell_title(event),
                "who": row.username,
                "at": row.created_at.isoformat() + "Z",
                "test": row.action.startswith("tg_test_"),
                "ok": row.action.endswith("_ok"),
                "code": int(code) if code.isdigit() else None,
            }
        )
    return results


def preview(db: Session, admin: User, event: str, *, send: bool = False) -> dict:
    _require_enabled()
    if event not in LABELS and event not in DEFAULT_TG_NOTIFY_EVENTS:
        raise HTTPException(400, "Неизвестный тип события")
    token = _get_setting(db, "telegram_bot_token")
    chat = str(admin.telegram_id or "").strip()
    username = admin.username
    if send and (not token or not chat):
        raise HTTPException(400, "Настройте бота и привяжите Telegram в профиле")
    image = None
    if event == "image":
        text = LABELS[event]
        if not send:
            image = base64.b64encode(noc_report.generate_weekly_image_bytes(db)).decode("ascii")
    elif event in ("daily", "weekly", "noc_report"):
        report = noc_report.build_noc_report_data(db, period="weekly" if event == "weekly" else "daily")
        text = noc_report.format_noc_report_message(report, client_timezone=resolve_notify_timezone(user=admin))
    elif event == "test":
        text = "Проверка уведомлений AdminPanelAZ"
    else:
        text = build_notify_event_preview_text(
            event, actor_username=username, client_timezone=resolve_notify_timezone(user=admin)
        )
        if not text:
            raise HTTPException(400, "Нет примера для события")
    if not send:
        return {
            "text": html.unescape(re.sub(r"<[^>]*>", "", text)),
            "image": image,
            "linked": bool(chat),
            "username": username,
            "configured": bool(token),
        }
    db.commit()
    if event == "image":
        ok = noc_report.send_weekly_image_preview(db, telegram_id=chat, bot_token=token)
        code = None
        db.commit()
    else:
        ok, code = send_tg_message_result(token, chat, "🧪 <i>Пример уведомления (тест)</i>\n\n" + text)
    record_delivery(db.get_bind(), username, event, bool(ok), code, test=True)
    if not ok:
        raise HTTPException(502, "Telegram не принял сообщение. Проверьте историю доставки.")
    return {"ok": True}


def diagnostics(db: Session, settings, check_node) -> dict:
    _require_enabled()
    token = _get_setting(db, "telegram_bot_token")
    db.commit()
    if not token:
        return {"configured": False, "checks": []}
    checks = []
    nodes = {node.id: node for node in settings.relay_nodes}
    for node_id in settings.relay_node_ids:
        node = nodes.get(node_id)
        ok = bool(node and not node.unavailable_reason and check_node(token, node.id, node.name).ok)
        checks.append({"name": node.name if node else str(node_id), "ok": ok})
    available = any(item["ok"] for item in checks) if checks else telegram_api.get_me_sync(token)[0]
    webhook = None
    if available and settings.interactive_enabled and not checks:
        success, value = telegram_api.get_webhook_info_sync(token)
        webhook = bool(success and isinstance(value, dict) and value.get("url") and settings.webhook_registered)
    return {
        "configured": True,
        "available": available,
        "webhook": webhook,
        "checks": checks,
        "interactive": settings.interactive_enabled,
    }
