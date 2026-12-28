"""Header notification center: bell writer and event_type -> category mapping.

One row is written per :meth:`AdminNotifyService.send` call, before the Telegram
gates, so the bell stays always-on even when the Telegram module is off. A writer
failure is logged and never blocks Telegram delivery.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime
from typing import Any

from sqlalchemy import and_, case, desc, func, or_
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, aliased

from app.models import (
    AdminPanelNotification,
    AdminPanelNotificationState,
    BackgroundTask,
    User,
    UserAccessRequest,
    UserRole,
)

logger = logging.getLogger(__name__)

# Сигнал SSE-потоку: новое уведомление появилось в этом же процессе. Между
# воркерами uvicorn он не переносится, поэтому поток всё равно имеет fallback-опрос.
_stream_update_event = threading.Event()


def notify_stream_update() -> None:
    _stream_update_event.set()


def clear_stream_update() -> None:
    _stream_update_event.clear()


def stream_update_pending() -> bool:
    return _stream_update_event.is_set()


# Человеческий заголовок в колокольчике: event_type видит только разработчик.
BELL_TITLES: dict[str, str] = {
    "login_success": "Вход в панель",
    "login_failed": "Неудачный вход",
    "tg_unlinked": "Вход с непривязанным Telegram",
    "tg_login_unlinked": "Вход с непривязанным Telegram",
    "tg_mini_login_unlinked": "Mini App: вход с непривязанным Telegram",
    "node_offline": "Узел недоступен",
    "node_online": "Узел снова в сети",
    "node_sync_drift": "HA: расхождение узлов",
    "cidr_deploy_failed": "CIDR: ошибка развёртывания",
    "cidr_ingest_partial": "CIDR: частичная загрузка",
    "cidr_rollback_failed": "CIDR: ошибка отката",
    "high_cpu": "Высокая нагрузка CPU",
    "high_ram": "Высокое потребление RAM",
    "traffic_limit": "Лимит трафика",
    "traffic_limit_block": "Лимит трафика: блокировка",
    "traffic_limit_unblock": "Лимит трафика: разблокировка",
    "settings_change": "Изменены настройки",
    "config_access_grants_reverted": "Гранты доступа к конфигам сужены",
    "alert_rule": "Сработало правило алерта",
    "alert_rule_resolved": "Правило алерта: снова в норме",
    "high_cpu_resolved": "Нагрузка CPU снова в норме",
    "high_ram_resolved": "Потребление RAM снова в норме",
    "webhook_delivery_failed": "Вебхук: событие не доставлено",
    "background_worker_failed": "Сбой фоновой задачи панели",
    "openvpn_buffer_guard_triggered": "OpenVPN: перегрузка буфера",
    "noc_report": "NOC-отчёт",
    "config_create": "Создан конфиг",
    "config_recreate": "Пересоздан конфиг",
    "config_delete": "Удалён конфиг",
    "user_create": "Создан пользователь",
    "user_delete": "Удалён пользователь",
    "client_ban": "Блокировка / разблокировка клиента",
    "bulk_user_nodes": "Массовая операция с серверами",
    "user_message": "Новое сообщение абонента",
    "user_grace_cleanup": "Истёк доступ: удалить конфиги?",
    "user_provision_summary": "Итог выдачи конфигов",
    "user_provision_applied": "Выдача конфигов",
    "user_cert_expiry_reminder": "Напоминание: сертификат пользователя",
    "user_access_expiry_reminder": "Напоминание: доступ пользователя",
    "user_traffic_limit_reminder": "Напоминание: лимит трафика пользователя",
    "user_temp_block_reminder": "Напоминание: временная блокировка пользователя",
    "openvpn_buffer_guard": "OpenVPN: перегрузка буфера",
    "panel_update_available": "Вышло обновление панели",
    "portal_ambiguous_client_names": "Одноимённые клиенты у разных владельцев",
    "access_request_new_user": "Заявка: новый пользователь",
    "access_request_add_config": "Заявка: новый конфиг",
    "access_request_extend_access": "Заявка: продление доступа",
    "access_request_delivery_failed": "Заявка: не удалось доставить",
    "access_request_cap": "Заявки: очередь заполнена",
    "unlock_redeem": "Абонент активировал ключ",
}

# Подписи для технических ключей из details, чтобы не показывать сырой JSON.
DETAIL_LABELS: dict[str, str] = {
    "group_id": "Группа",
    "name": "Группа",
    "shared_domain": "Домен",
    "summary": "Расхождения",
    "hint": "Что сделать",
    "username": "Пользователь",
    "role": "Роль",
    "preset": "Пресет",
    "template": "Шаблон",
    "target": "Объект",
    "created": "Создано",
    "deleted": "Удалено",
    "node": "Узел",
    "node_name": "Узел",
    "profile": "Профиль",
    "client": "Клиент",
    "client_name": "Клиент",
    "error": "Ошибка",
    "reason": "Причина",
    "days": "Дней",
    "count": "Количество",
    "value": "Значение",
    "key": "Параметр",
}

_KEY_VALUE_RE = re.compile(r"(\w+)=([^,\s]+)")
_PART_SPLIT_RE = re.compile(r"\s*·\s*|\n+")
_TELEGRAM_HTML_TAG_RE = re.compile(
    r"</?(?:b|strong|i|em|u|ins|s|strike|del|code|pre|a|span|blockquote|tg-spoiler)(?:\s[^>]*)?>",
    re.IGNORECASE,
)
_SETTINGS_KEY_RE = re.compile(r"(?:^|\n| · )Объект: (settings_[a-z0-9_]+)")


def _strip_bell_html(text: str) -> str:
    return _TELEGRAM_HTML_TAG_RE.sub("", text)


def parse_bell_details(message: str | None) -> list[dict[str, str]]:
    """«Кто: admin · Объект: user-example · Узел: node-b» → пары подпись/значение.

    Формат пишут два места: ``humanize_bell_message`` и ``AdminNotifyService``
    («Кто: …»). Части без «подпись: значение» (например, свободный хвост
    «· Последний ответ 4 мин назад») отбрасываются, чтобы клиент не гадал.
    """
    details: list[dict[str, str]] = []
    for part in _PART_SPLIT_RE.split(message or ""):
        label, separator, value = part.strip().partition(": ")
        if not separator:
            continue
        label = _strip_bell_html(label.strip())
        value = _strip_bell_html(value.strip())
        if label and value:
            details.append({"label": label, "value": value})
    return details


def bell_title(event_type: str) -> str:
    """Human title for the bell; unknown events become a readable phrase."""
    known = BELL_TITLES.get(event_type)
    if known:
        return known
    return event_type.replace("_", " ").strip().capitalize() or event_type


def _detail_label(key: str) -> str:
    return DETAIL_LABELS.get(key) or key.replace("_", " ").capitalize()


def _detail_value(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def humanize_bell_message(details: str | None, *, max_len: int = 2000) -> str:
    """``details`` (JSON or ``key=value``) → короткие читаемые «Подпись: значение»."""
    text = (details or "").strip()
    if not text:
        return ""
    parsed: Any = None
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        parts = [
            f"{_detail_label(str(key))}: {_detail_value(value)}"
            for key, value in parsed.items()
            if value not in (None, "", [], {})
        ]
        text = " · ".join(parts)
    elif isinstance(parsed, list):
        text = ", ".join(_detail_value(item) for item in parsed[:5])
    else:
        text = _KEY_VALUE_RE.sub(
            lambda match: f"{_detail_label(match.group(1))}: {match.group(2)}", text
        )
    return _strip_bell_html(text)[:max_len]


EVENT_CATEGORY: dict[str, str] = {
    "login_success": "security",
    "login_failed": "security",
    "tg_unlinked": "security",
    "tg_login_unlinked": "security",
    "tg_mini_login_unlinked": "security",
    "node_offline": "nodes",
    "node_online": "nodes",
    "node_sync_drift": "nodes",
    "cidr_deploy_failed": "services",
    "cidr_ingest_partial": "services",
    "cidr_rollback_failed": "services",
    "high_cpu": "services",
    "high_ram": "services",
    "traffic_limit": "services",
    "traffic_limit_block": "services",
    "traffic_limit_unblock": "services",
    "settings_change": "services",
    "config_access_grants_reverted": "security",
    "alert_rule": "services",
    "alert_rule_resolved": "services",
    "high_cpu_resolved": "services",
    "high_ram_resolved": "services",
    "webhook_delivery_failed": "services",
    "background_worker_failed": "services",
    "openvpn_buffer_guard_triggered": "services",
    "noc_report": "services",
    "panel_update_available": "services",
    "portal_ambiguous_client_names": "security",
    "config_create": "tasks",
    "config_recreate": "tasks",
    "config_delete": "tasks",
    "user_create": "tasks",
    "user_delete": "tasks",
    "client_ban": "tasks",
    "bulk_user_nodes": "tasks",
    "user_grace_cleanup": "tasks",
    "user_provision_summary": "tasks",
    "user_provision_applied": "tasks",
    "user_cert_expiry_reminder": "services",
    "user_access_expiry_reminder": "services",
    "user_traffic_limit_reminder": "services",
    "user_temp_block_reminder": "services",
    "openvpn_buffer_guard": "services",
    "access_request_new_user": "requests",
    "access_request_add_config": "requests",
    "access_request_extend_access": "requests",
    "access_request_cap": "requests",
    "user_message": "requests",
    "access_request_delivery_failed": "requests",
    "unlock_redeem": "requests",
}

ATTENTION_LEVELS: tuple[str, ...] = ("warning", "error")
_LEVEL_RANK = {"info": 0, "warning": 1, "error": 2}
_EVENT_MIN_LEVEL: dict[str, str] = {
    "login_failed": "error",
    "cidr_deploy_failed": "error",
    "cidr_rollback_failed": "error",
    "node_offline": "warning",
    "node_sync_drift": "warning",
    "high_cpu": "warning",
    "high_ram": "warning",
    "alert_rule": "warning",
    "webhook_delivery_failed": "warning",
    "background_worker_failed": "warning",
    "openvpn_buffer_guard": "warning",
    "openvpn_buffer_guard_triggered": "warning",
    "cidr_ingest_partial": "warning",
    "access_request_cap": "warning",
    "access_request_delivery_failed": "warning",
    "config_access_grants_reverted": "warning",
    "portal_ambiguous_client_names": "warning",
}


def notification_level(event_type: str, level: str) -> str:
    """At least the importance an event deserves, while honouring a stricter caller."""
    normalized = level if level in _LEVEL_RANK else "info"
    minimum = _EVENT_MIN_LEVEL.get(event_type)
    if minimum and _LEVEL_RANK[minimum] > _LEVEL_RANK[normalized]:
        return minimum
    return normalized


def category_for_event(event_type: str) -> str:
    """Map an ``event_type`` to a bell tab category (default ``tasks``)."""
    if event_type.startswith("access_request_"):
        return "requests"
    return EVENT_CATEGORY.get(event_type, "tasks")


def _title_for_message(event_type: str, title: str, message: str) -> str:
    if event_type != "settings_change":
        return title
    match = _SETTINGS_KEY_RE.search(message or "")
    if not match:
        return title
    from app.services.admin_notify import SETTINGS_TG_TITLES

    specific = SETTINGS_TG_TITLES.get(match.group(1))
    return f"Настройки: {specific}" if specific else title


def _has_uncommitted_writes(db: Session) -> bool:
    if db.new or db.dirty or db.deleted:
        return True
    try:
        raw = db.connection().connection.dbapi_connection
        return bool(getattr(raw, "in_transaction", False))
    except Exception:  # noqa: BLE001 - unknown backend/session: keep caller's transaction untouched
        return True


def write_admin_panel_notification(
    db: Session,
    *,
    event_type: str,
    title: str,
    message: str = "",
    level: str = "info",
    action_payload: dict[str, Any] | None = None,
    read_for_username: str | None = None,
) -> AdminPanelNotification | None:
    """Store one notification row. Never raises; returns None on DB failure.

    ``read_for_username`` — автор действия: строка пишется для всех админов, но у него
    сразу помечена прочитанной, и в той же транзакции, чтобы SSE-поток не успел отдать
    её как новую. Вставка идёт в savepoint и коммитится только если у вызывающего нет
    собственных незакоммиченных изменений; чужие pending-строки не коммитятся и не
    откатываются.
    """
    effective_level = notification_level(event_type, level)
    effective_title = _title_for_message(event_type, title, message)
    had_uncommitted = _has_uncommitted_writes(db)
    try:
        with db.begin_nested():
            row = AdminPanelNotification(
                category=category_for_event(event_type),
                level=effective_level,
                event_type=event_type,
                title=(effective_title or event_type)[:200],
                message=message or "",
                action_payload=json.dumps(action_payload, ensure_ascii=False)
                if action_payload
                else None,
            )
            db.add(row)
            db.flush()
            if read_for_username:
                author = db.query(User).filter(User.username == read_for_username).first()
                if author is not None and author.role == UserRole.admin:
                    now = datetime.utcnow()
                    db.add(
                        AdminPanelNotificationState(
                            user_id=author.id,
                            notification_id=row.id,
                            read_at=now,
                            updated_at=now,
                        )
                    )
                    db.flush()
        if not had_uncommitted:
            db.commit()
            db.refresh(row)
        notify_stream_update()
        return row
    except Exception as exc:  # noqa: BLE001 - bell failure must not break business/Telegram flow
        logger.warning("admin panel notification write failed: %s", exc, exc_info=True)
        if not had_uncommitted:
            try:
                db.rollback()
            except Exception as rollback_exc:  # noqa: BLE001 - best-effort cleanup of our failed write
                logger.warning("admin panel notification rollback failed: %s", rollback_exc)
        return None


_UNSET: Any = object()
SEARCH_WINDOW = 500
_ID_CHUNK_SIZE = 500


def _iso_utc(value: datetime | None) -> str | None:
    """Наивный UTC из БД → ISO с явной зоной, чтобы клиент не считал его локальным."""
    return value.isoformat() + "Z" if value else None


def is_unread(
    notification_id: int,
    last_read: int,
    state: AdminPanelNotificationState | None,
    now: datetime,
) -> bool:
    """Единственное место, где решается «непрочитано» — им пользуются лента и счётчики."""
    if notification_id <= last_read:
        return False
    if state is None:
        return True
    if state.read_at is not None or state.hidden_at is not None:
        return False
    return state.snoozed_until is None or state.snoozed_until <= now


def _states_by_notification(
    db: Session, admin_id: int, notification_ids: list[int] | None = None
) -> dict[int, AdminPanelNotificationState]:
    base = db.query(AdminPanelNotificationState).filter(
        AdminPanelNotificationState.user_id == admin_id
    )
    if notification_ids is None:
        return {row.notification_id: row for row in base.all()}
    if not notification_ids:
        return {}
    result: dict[int, AdminPanelNotificationState] = {}
    for start in range(0, len(notification_ids), _ID_CHUNK_SIZE):
        chunk = notification_ids[start : start + _ID_CHUNK_SIZE]
        for row in base.filter(AdminPanelNotificationState.notification_id.in_(chunk)).all():
            result[row.notification_id] = row
    return result


def _state_payload(state: AdminPanelNotificationState | None) -> dict[str, object]:
    return {
        "read": bool(state and state.read_at),
        "hidden": bool(state and state.hidden_at),
        "snoozed_until": _iso_utc(state.snoozed_until) if state else None,
    }


def _payload(raw: str | None) -> dict[str, object] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def set_notification_state(
    db: Session,
    admin: User,
    notification_id: int,
    *,
    read: bool | None = None,
    hidden: bool | None = None,
    snoozed_until: Any = _UNSET,
) -> dict[str, object] | None:
    """Проставить личное состояние уведомления. ``None`` — уведомления с таким id нет."""
    row = (
        db.query(AdminPanelNotification.id)
        .filter(AdminPanelNotification.id == notification_id)
        .one_or_none()
    )
    if row is None:
        return None
    now = datetime.utcnow()
    db.execute(
        sqlite_insert(AdminPanelNotificationState)
        .values(user_id=admin.id, notification_id=notification_id, updated_at=now)
        .on_conflict_do_nothing(index_elements=["user_id", "notification_id"])
    )
    state = (
        db.query(AdminPanelNotificationState)
        .filter(
            AdminPanelNotificationState.user_id == admin.id,
            AdminPanelNotificationState.notification_id == notification_id,
        )
        .one()
    )
    if read is not None:
        state.read_at = now if read else None
    if hidden is not None:
        state.hidden_at = now if hidden else None
    if snoozed_until is not _UNSET:
        state.snoozed_until = snoozed_until
    state.updated_at = now
    db.commit()
    db.refresh(state)
    return _state_payload(state)


def enabled_bell_categories(user: User) -> set[str]:
    """Категории, которые админ разрешил показывать в колокольчике и ленте."""
    return {key for key, enabled in user.bell_categories().items() if enabled}


def _notification_counts(
    db: Session, admin: User, last_read: int, now: datetime
) -> dict[str, object]:
    """Счётчики по всем уведомлениям админа: чипы категорий, бейдж, «требует внимания».

    Агрегаты считаются в SQL — иначе на каждое открытие колокольчика в Python
    грузятся все строки включённых категорий за 30 дней.
    """
    enabled = sorted(enabled_bell_categories(admin))
    by_category: dict[str, dict[str, int]] = {}
    if not enabled:
        return {"unread": 0, "attention": 0, "snoozed": 0, "hidden": 0, "by_category": by_category}

    for category, total in (
        db.query(AdminPanelNotification.category, func.count())
        .filter(AdminPanelNotification.category.in_(enabled))
        .group_by(AdminPanelNotification.category)
        .all()
    ):
        by_category[category] = {"total": int(total), "unread": 0}

    state_row = aliased(AdminPanelNotificationState)
    unread_rows = (
        db.query(
            AdminPanelNotification.category,
            func.count().label("unread"),
            func.sum(
                case((AdminPanelNotification.level.in_(ATTENTION_LEVELS), 1), else_=0)
            ).label("attention"),
        )
        .outerjoin(
            state_row,
            and_(
                state_row.notification_id == AdminPanelNotification.id,
                state_row.user_id == admin.id,
            ),
        )
        .filter(AdminPanelNotification.category.in_(enabled))
        .filter(AdminPanelNotification.id > last_read)
        .filter(state_row.read_at.is_(None))
        .filter(state_row.hidden_at.is_(None))
        .filter(or_(state_row.snoozed_until.is_(None), state_row.snoozed_until <= now))
        .group_by(AdminPanelNotification.category)
        .all()
    )
    unread = attention = 0
    for category, category_unread, category_attention in unread_rows:
        bucket = by_category.setdefault(category, {"total": 0, "unread": 0})
        bucket["unread"] = int(category_unread or 0)
        unread += int(category_unread or 0)
        attention += int(category_attention or 0)

    state_counts = (
        db.query(
            func.sum(case((state_row.snoozed_until > now, 1), else_=0)).label("snoozed"),
            func.sum(case((state_row.hidden_at.isnot(None), 1), else_=0)).label("hidden"),
        )
        .select_from(AdminPanelNotification)
        .outerjoin(
            state_row,
            and_(
                state_row.notification_id == AdminPanelNotification.id,
                state_row.user_id == admin.id,
            ),
        )
        .filter(AdminPanelNotification.category.in_(enabled))
        .one()
    )
    return {
        "unread": unread,
        "attention": attention,
        "snoozed": int(state_counts.snoozed or 0),
        "hidden": int(state_counts.hidden or 0),
        "by_category": by_category,
    }


def _feed_row_payload(
    row: AdminPanelNotification,
    state: AdminPanelNotificationState | None,
    *,
    last_read: int,
    hidden_only: bool,
    unread_only: bool,
    needle: str,
    now: datetime,
) -> dict[str, object] | None:
    if bool(state is not None and state.hidden_at is not None) != hidden_only:
        return None
    if unread_only and not is_unread(row.id, last_read, state, now):
        return None
    if needle and needle not in f"{row.title or ''} {row.message or ''}".casefold():
        return None
    state_payload = _state_payload(state)
    if row.id <= last_read:
        state_payload["read"] = True
    return {
        "id": row.id,
        "category": row.category,
        "level": row.level,
        "event_type": row.event_type,
        "title": row.title,
        "message": row.message,
        "created_at": _iso_utc(row.created_at) or "",
        "action_payload": _payload(row.action_payload),
        "details": parse_bell_details(row.message),
        "state": state_payload,
    }


def list_notifications_for_admin(
    db: Session,
    admin: User,
    *,
    category: str | None = None,
    level: str | None = None,
    unread_only: bool = False,
    q: str | None = None,
    hidden_only: bool = False,
    before_id: int | None = None,
    limit: int = 50,
) -> tuple[list[dict[str, object]], int, dict[str, object]]:
    """Лента админа: items (id DESC), число непрочитанных и счётчики по категориям.

    Скрытые уведомления в ленту не попадают, если не запрошены явно (``hidden_only``).
    Поиск идёт в Python: ``LIKE`` в SQLite не сворачивает регистр кириллицы, поэтому
    подходящие строки ищутся страницами до заполнения лимита или конца истории.
    """
    limit = max(1, min(int(limit), 100))
    now = datetime.utcnow()
    last_read = admin.last_read_notification_id or 0
    enabled = sorted(enabled_bell_categories(admin))

    state_row = aliased(AdminPanelNotificationState)
    query = (
        db.query(AdminPanelNotification)
        .outerjoin(
            state_row,
            and_(
                state_row.notification_id == AdminPanelNotification.id,
                state_row.user_id == admin.id,
            ),
        )
        .filter(AdminPanelNotification.category.in_(enabled))
        .order_by(desc(AdminPanelNotification.id))
    )
    if category:
        query = query.filter(AdminPanelNotification.category == category)
    if level:
        query = query.filter(AdminPanelNotification.level == level)
    if hidden_only:
        query = query.filter(state_row.hidden_at.isnot(None))
    else:
        query = query.filter(or_(state_row.hidden_at.is_(None), state_row.id.is_(None)))
    if unread_only:
        query = (
            query.filter(AdminPanelNotification.id > last_read)
            .filter(state_row.read_at.is_(None))
            .filter(state_row.hidden_at.is_(None))
            .filter(or_(state_row.snoozed_until.is_(None), state_row.snoozed_until <= now))
        )

    needle = (q or "").strip().casefold()
    items: list[dict[str, object]] = []

    def consume(rows: list[AdminPanelNotification]) -> bool:
        states = _states_by_notification(db, admin.id, [row.id for row in rows])
        for row in rows:
            payload = _feed_row_payload(
                row,
                states.get(row.id),
                last_read=last_read,
                hidden_only=hidden_only,
                unread_only=unread_only,
                needle=needle,
                now=now,
            )
            if payload is None:
                continue
            items.append(payload)
            if len(items) >= limit:
                return True
        return False

    if needle:
        cursor = before_id
        while True:
            chunk_query = query
            if cursor is not None:
                chunk_query = chunk_query.filter(AdminPanelNotification.id < cursor)
            rows = chunk_query.limit(SEARCH_WINDOW).all()
            if not rows:
                break
            done = consume(rows)
            if done or len(rows) < SEARCH_WINDOW:
                break
            cursor = rows[-1].id
    else:
        if before_id is not None:
            query = query.filter(AdminPanelNotification.id < before_id)
        consume(query.limit(limit).all())

    counts = _notification_counts(db, admin, last_read, now)
    return items, int(counts["unread"]), counts


def mark_filtered_notifications_read(
    db: Session,
    admin: User,
    *,
    category: str | None = None,
    level: str | None = None,
    unread_only: bool = False,
    q: str | None = None,
    hidden_only: bool = False,
    all_enabled: bool = False,
) -> int:
    """Отметить прочитанными уведомления текущего фильтра в включённых категориях."""
    now = datetime.utcnow()
    last_read = admin.last_read_notification_id or 0
    enabled = sorted(enabled_bell_categories(admin))
    if not enabled:
        return 0

    state_row = aliased(AdminPanelNotificationState)
    query = (
        db.query(
            AdminPanelNotification.id,
            AdminPanelNotification.title,
            AdminPanelNotification.message,
        )
        .outerjoin(
            state_row,
            and_(
                state_row.notification_id == AdminPanelNotification.id,
                state_row.user_id == admin.id,
            ),
        )
        .filter(AdminPanelNotification.category.in_(enabled))
        .filter(AdminPanelNotification.id > last_read)
        .filter(state_row.read_at.is_(None))
        .order_by(desc(AdminPanelNotification.id))
    )
    if all_enabled:
        query = (
            query.filter(state_row.hidden_at.is_(None))
            .filter(or_(state_row.snoozed_until.is_(None), state_row.snoozed_until <= now))
        )
    else:
        if category:
            query = query.filter(AdminPanelNotification.category == category)
        if level:
            query = query.filter(AdminPanelNotification.level == level)
        if hidden_only:
            query = query.filter(state_row.hidden_at.isnot(None))
        else:
            query = query.filter(or_(state_row.hidden_at.is_(None), state_row.id.is_(None)))
        if unread_only:
            query = (
                query.filter(state_row.hidden_at.is_(None))
                .filter(or_(state_row.snoozed_until.is_(None), state_row.snoozed_until <= now))
            )

    needle = (q or "").strip().casefold()
    ids: list[int] = []
    if needle:
        cursor: int | None = None
        while True:
            chunk_query = query
            if cursor is not None:
                chunk_query = chunk_query.filter(AdminPanelNotification.id < cursor)
            rows = chunk_query.limit(SEARCH_WINDOW).all()
            if not rows:
                break
            for row_id, title, message in rows:
                if needle in f"{title or ''} {message or ''}".casefold():
                    ids.append(int(row_id))
            cursor = int(rows[-1][0])
            if len(rows) < SEARCH_WINDOW:
                break
    else:
        ids = [int(row[0]) for row in query.all()]
    if not ids:
        return 0

    for start in range(0, len(ids), _ID_CHUNK_SIZE):
        chunk_ids = ids[start : start + _ID_CHUNK_SIZE]
        statement = sqlite_insert(AdminPanelNotificationState).values(
            [
                {
                    "user_id": admin.id,
                    "notification_id": notification_id,
                    "read_at": now,
                    "updated_at": now,
                }
                for notification_id in chunk_ids
            ]
        )
        statement = statement.on_conflict_do_update(
            index_elements=["user_id", "notification_id"],
            set_={"read_at": now, "updated_at": now},
        )
        db.execute(statement)
    db.commit()
    notify_stream_update()
    return len(ids)


def mark_notifications_read(db: Session, admin: User, up_to_id: int) -> None:
    """last_read = max(existing or 0, up_to_id), с зажимом по MAX(id). Только растёт."""
    if up_to_id < 1:
        return
    max_id = int(db.query(func.max(AdminPanelNotification.id)).scalar() or 0)
    if max_id < 1:
        return
    target = min(int(up_to_id), max_id)
    current = admin.last_read_notification_id or 0
    if current > max_id:
        current = 0
    admin.last_read_notification_id = max(current, target)
    db.add(admin)
    db.commit()


def notifications_stream_snapshot(db: Session, admin_id: int | None = None) -> dict:
    """Снимок состояния для SSE-потока: id уведомлений, заявки, задачи, личное состояние."""
    # Тик потока — только чтение: просроченные заявки отсекаем по cutoff,
    # статус им ставит рабочий путь (список/count/cap).
    from datetime import timedelta

    from app.services.user_access_requests import PENDING_REQUEST_TTL_DAYS

    now = datetime.utcnow()
    pending_cutoff = now - timedelta(days=PENDING_REQUEST_TTL_DAYS)
    max_n = db.query(func.max(AdminPanelNotification.id)).scalar() or 0
    pending = [
        int(r[0])
        for r in (
            db.query(UserAccessRequest.id)
            .filter(
                UserAccessRequest.status == "pending",
                UserAccessRequest.created_at >= pending_cutoff,
            )
            .order_by(desc(UserAccessRequest.id))
            .limit(20)
            .all()
        )
    ]
    tasks = (
        db.query(BackgroundTask)
        .filter(BackgroundTask.task_type == "user_provision")
        .filter(BackgroundTask.status.in_(("pending", "running")))
        .all()
    )
    snapshot: dict[str, Any] = {
        "max_notification_id": int(max_n),
        "pending_request_ids": pending,
        "tasks": [
            {
                "id": t.id,
                "subject_key": t.subject_key,
                "progress": t.progress_percent,
                "status": t.status,
            }
            for t in tasks
        ],
    }
    if admin_id is not None:
        admin = db.get(User, admin_id)
        count, updated_at, snoozed_active = (
            db.query(
                func.count(AdminPanelNotificationState.id),
                func.max(AdminPanelNotificationState.updated_at),
                func.sum(
                    case(
                        (AdminPanelNotificationState.snoozed_until > now, 1),
                        else_=0,
                    )
                ),
            )
            .filter(AdminPanelNotificationState.user_id == admin_id)
            .one()
        )
        snapshot["viewer_state"] = {
            "last_read": int(admin.last_read_notification_id or 0) if admin else 0,
            "bell_categories": json.dumps(admin.bell_categories(), sort_keys=True)
            if admin
            else "",
            "state_count": int(count or 0),
            "state_updated_at": _iso_utc(updated_at),
            "snoozed_active": int(snoozed_active or 0),
        }
    return snapshot
