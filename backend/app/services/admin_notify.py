"""Admin Telegram notifications (ported from AdminAntizapret admin_notify.py)."""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import hashlib
import html
import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psutil
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AdminPanelNotification, AdminPanelNotificationState, User, UserRole
from app.services.admin_panel_notifications import (
    bell_title,
    category_for_event,
    humanize_bell_message,
    notify_stream_update,
    write_admin_panel_notification,
)
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.background_gate import run_background_step
from app.services.admin_notify_settings_text import (
    parse_mini_details_kv,
    user_action_tg_action_line,
)
from app.services.feature_guards import get_feature_service
from app.services.notify_time import (
    effective_user_timezone,
    format_notify_when,
    resolve_notify_timezone,
)
from app.services.protocols import CANONICAL_PROTOCOLS, normalize_protocol, protocol_label
from app.services.notify_backends import dispatch_admin_notify, register_notify_backend
from app.services.telegram import send_tg_message
from app.services.telegram_recipients import filter_notify_recipients
from app.services.resource_alert_sustained import SustainedMetricSource
from app.services.user_agent_format import format_user_agent_label, is_mobile_user_agent
from app.services.traffic_limit import (
    format_traffic_limit_period_label,
    format_traffic_limit_unblock_at,
    human_bytes,
)

logger = logging.getLogger(__name__)

# Действия админа в панели: автору они не приходят как новые — ни в колокол, ни в Telegram.
# Ошибки, входы, напоминания и результаты фоновых задач сюда не входят: их автору видно.
SELF_ACTION_EVENTS = frozenset(
    {
        "config_create",
        "config_delete",
        "user_create",
        "user_delete",
        "client_ban",
        "settings_change",
    }
)

TG_NOTIFY_EVENT_LABELS: list[tuple[str, str]] = [
    ("login_success", "Успешный вход"),
    ("login_failed", "Неверный пароль"),
    ("tg_unlinked", "Вход с непривязанным TG ID"),
    ("config_create", "Создание / пересоздание конфига"),
    ("config_delete", "Удаление конфига"),
    ("user_create", "Добавление пользователя"),
    ("user_delete", "Удаление пользователя"),
    ("client_ban", "Блокировка / разблокировка клиента"),
    ("traffic_limit", "Лимит трафика (блок / авторазблокировка)"),
    ("cert_expiry_reminder", "Напоминание: срок сертификата"),
    ("access_expiry_reminder", "Напоминание: срок доступа"),
    ("traffic_limit_reminder", "Напоминание: лимит трафика"),
    ("temp_block_reminder", "Напоминание: временная блокировка"),
    ("user_cert_expiry_reminder", "Пользователь: срок сертификата"),
    ("user_access_expiry_reminder", "Пользователь: срок доступа"),
    ("user_traffic_limit_reminder", "Пользователь: лимит трафика"),
    ("user_temp_block_reminder", "Пользователь: временная блокировка"),
    ("settings_change", "Изменение настроек"),
    ("high_cpu", "Высокая нагрузка CPU"),
    ("high_ram", "Высокая нагрузка RAM"),
    ("node_offline", "Узел недоступен / снова на связи"),
    ("node_sync_drift", "HA: расхождение основного узла и реплики"),
    ("cidr_deploy_failed", "Ошибка развёртывания CIDR"),
    ("cidr_ingest_partial", "Частичное обновление CIDR БД"),
    ("cidr_rollback_failed", "Ошибка отката CIDR"),
    ("noc_report", "Наблюдение: ежедневная/еженедельная сводка"),
    ("alert_rule", "Правило оповещения: порог превышен"),
    ("openvpn_buffer_guard_triggered", "Защита OpenVPN от переполнения буфера"),
    ("bulk_user_nodes", "Массовая операция с серверами"),
    ("access_request", "Заявки на доступ"),
    ("user_message", "Сообщения в чат"),
    ("unlock_redeem", "Активация ключа продления"),
    ("user_grace_cleanup", "Истёк доступ: удалить конфиги?"),
]

TG_NOTIFY_EVENT_GROUPS: list[tuple[str, str, str, tuple[str, ...]]] = [
    ("login", "Входы", "🔐", ("login_success", "login_failed", "tg_unlinked")),
    ("requests", "Заявки и сообщения", "📨", ("access_request", "user_message", "unlock_redeem")),
    (
        "clients",
        "Клиенты и пользователи",
        "👥",
        (
            "config_create",
            "config_delete",
            "user_create",
            "user_delete",
            "client_ban",
            "traffic_limit",
            "bulk_user_nodes",
            "user_grace_cleanup",
        ),
    ),
    (
        "reminders",
        "Напоминания",
        "⏰",
        ("cert_expiry_reminder", "access_expiry_reminder", "traffic_limit_reminder", "temp_block_reminder"),
    ),
    (
        "owner_reminders",
        "Мои напоминания",
        "🔔",
        (
            "user_cert_expiry_reminder",
            "user_access_expiry_reminder",
            "user_traffic_limit_reminder",
            "user_temp_block_reminder",
        ),
    ),
    ("settings", "Настройки", "⚙️", ("settings_change",)),
    ("load", "Нагрузка", "📊", ("high_cpu", "high_ram")),
    ("nodes_ha", "Узлы и HA", "🖥️", ("node_offline", "node_sync_drift")),
    ("cidr", "CIDR", "🌐", ("cidr_deploy_failed", "cidr_ingest_partial", "cidr_rollback_failed")),
    (
        "reports",
        "Отчёты и алерты",
        "📋",
        ("noc_report", "alert_rule", "openvpn_buffer_guard_triggered"),
    ),
]

TG_NOTIFY_EVENT_GROUP_BY_KEY: dict[str, str] = {
    key: group_id for group_id, _title, _icon, keys in TG_NOTIFY_EVENT_GROUPS for key in keys
}

# Owner self-service reminders (Mini App / personal prefs). Not admin broadcast events.
PERSONAL_OWNER_NOTIFY_KEYS = frozenset({
    "cert_expiry_reminder",
    "access_expiry_reminder",
    "traffic_limit_reminder",
    "temp_block_reminder",
})
PERSONAL_OWNER_NOTIFY_KEY_ORDER = (
    "cert_expiry_reminder",
    "access_expiry_reminder",
    "traffic_limit_reminder",
    "temp_block_reminder",
)

SETTINGS_TG_TITLES = {
    "settings_port_update": "Порт панели",
    "settings_telegram_auth_update": "Авторизация Telegram",
    "settings_self_service_limits_update": "Лимиты самообслуживания",
    "settings_nightly_update": "Ночной рестарт",
    "settings_backup_update": "Бэкапы",
    "settings_backup_create": "Бэкапы",
    "settings_backup_restore": "Бэкапы",
    "settings_backup_upload": "Бэкапы",
    "settings_backup_delete": "Бэкапы",
    "settings_backup_auto_failed": "Ошибка авто-бэкапа",
    "settings_backup_telegram_failed": "Бэкап не отправлен в Telegram",
    "settings_backup_incomplete": "Неполный бэкап",
    "settings_backup_test_telegram": "Тест бэкапа в Telegram",
    "settings_monitor_update": "Монитор ресурсов",
    "settings_retention_update": "Хранение данных",
    "user_visible_vpn_profiles_default": "Видимость профилей VPN",
    "inactive_user_grace_period_months": "Срок хранения конфигов",
    "settings_restart_service": "Перезапуск сервиса",
    "settings_user_password_update": "Пароль пользователя",
    "settings_user_role_update": "Роль пользователя",
    "settings_cidr_update_queued": "Обновление CIDR",
    "settings_cidr_rollback_queued": "Откат CIDR",
    "settings_cidr_db_refresh_queued": "База CIDR",
    "settings_cidr_db_schedule_update": "Расписание CIDR",
    "settings_cidr_db_clear": "База CIDR",
    "settings_cidr_generate_from_db": "Генерация CIDR",
    "settings_antifilter_refresh": "AntiFilter",
    "settings_run_doall": "Применение изменений",
    "settings_vpn_network_publish": "Публикация панели",
    "settings_reboot_schedule": "Перезагрузка ОС (план)",
    "settings_reboot_cancel": "Перезагрузка ОС (отмена)",
    "settings_reboot_execute": "Перезагрузка ОС",
}

SETTINGS_ACTION_EVENTS = frozenset({
    "settings_restart_service",
    "settings_reboot_schedule",
    "settings_reboot_cancel",
    "settings_reboot_execute",
    "settings_backup_create",
    "settings_backup_restore",
    "settings_backup_upload",
    "settings_backup_delete",
    "settings_run_doall",
    "settings_vpn_network_publish",
    "settings_cidr_update_queued",
    "settings_cidr_rollback_queued",
    "settings_cidr_db_refresh_queued",
    "settings_cidr_db_clear",
    "settings_cidr_generate_from_db",
    "settings_antifilter_refresh",
})

_PREF_KEY_MAP = {
    "tg_login_unlinked": "tg_unlinked",
    "tg_mini_login_unlinked": "tg_unlinked",
    "config_recreate": "config_create",
    "traffic_limit_block": "traffic_limit",
    "traffic_limit_unblock": "traffic_limit",
    "traffic_limit": "traffic_limit",
    "node_online": "node_offline",
    "openvpn_buffer_guard": "openvpn_buffer_guard_triggered",
    "alert_rule_resolved": "alert_rule",
    "high_cpu_resolved": "high_cpu",
    "high_ram_resolved": "high_ram",
}

# Failures an admin must learn about even when Telegram was unreachable at that moment.
_DURABLE_TG_EVENTS = frozenset({
    "alert_rule",
    "alert_rule_resolved",
    "cidr_deploy_failed",
    "cidr_ingest_partial",
    "cidr_rollback_failed",
    "high_cpu",
    "high_cpu_resolved",
    "high_ram",
    "high_ram_resolved",
    "node_offline",
    "node_online",
    "node_sync_drift",
    "openvpn_buffer_guard",
    "settings_change",  # carries failed auto-backups
})

TELEGRAM_MESSAGE_MAX = 4096
_NOTIFY_VALUE_MAX = 256
_NOTIFY_DETAILS_MAX = 1500
_RESOURCE_ALERT_STATE_KEY = "resource_alert_cooldowns"
_RESOURCE_ALERT_ACTIVE_KEY = "resource_alert_active"
_UNLINKED_LOCK_NAME = "notify-state"
_ALLOWED_DETAIL_TAGS = frozenset({"b", "code", "i", "u", "s"})
_ALLOWED_DETAIL_TAG_RE = re.compile(r"</?(b|code|i|u|s)>")


def _clip_text(value: object, limit: int = _NOTIFY_VALUE_MAX) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _escape_notify_details(raw: str | None) -> str:
    """Escape details while keeping balanced, server-allowed markup tags."""
    text = str(raw or "")
    out: list[str] = []
    stack: list[str] = []
    pos = 0
    for match in _ALLOWED_DETAIL_TAG_RE.finditer(text):
        out.append(html.escape(text[pos : match.start()], quote=False))
        tag = match.group(1)
        closing = match.group(0).startswith("</")
        if closing:
            if stack and stack[-1] == tag:
                stack.pop()
                out.append(match.group(0))
            else:
                out.append(html.escape(match.group(0), quote=False))
        else:
            if tag in _ALLOWED_DETAIL_TAGS:
                stack.append(tag)
                out.append(f"<{tag}>")
            else:
                out.append(html.escape(match.group(0), quote=False))
        pos = match.end()
    out.append(html.escape(text[pos:], quote=False))
    while stack:
        out.append(f"</{stack.pop()}>")
    return "".join(out)


def _short_session_for(db: Session) -> Session:
    """Independent short session on the same bind; never commits/rolls back the caller's session."""
    try:
        bind = db.get_bind()
    except Exception:  # noqa: BLE001 - a mocked/detached session has no bind; fall back to it
        return db
    if bind is None:
        return db
    return Session(bind=bind)


def _caller_has_uncommitted_writes(db: Session) -> bool:
    try:
        if db.new or db.dirty or db.deleted:
            return True
        if not db.in_transaction():
            return False
        connection = db.connection()
        dbapi = getattr(connection.connection, "dbapi_connection", None)
        return bool(getattr(dbapi, "in_transaction", False))
    except Exception:  # noqa: BLE001 - mock/closed session is treated as clean
        return False


def _write_bell_in_caller_savepoint(
    db: Session,
    *,
    event_type: str,
    title: str,
    message: str,
    level: str,
    action_payload: dict | None,
    read_for_username: str | None,
) -> AdminPanelNotification:
    with db.begin_nested():
        row = AdminPanelNotification(
            category=category_for_event(event_type),
            level=level,
            event_type=event_type,
            title=(title or event_type)[:200],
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
                db.add(
                    AdminPanelNotificationState(
                        user_id=author.id,
                        notification_id=row.id,
                        read_at=datetime.utcnow(),
                    )
                )
                db.flush()
    notify_stream_update()
    return row


def _mini_protocol_label(raw_value: str | None) -> str:
    return protocol_label(raw_value)


def _fmt_code(value: str | None) -> str:
    text = _clip_text(value)
    return f"<code>{html.escape(text) if text else '—'}</code>"


def _fmt_protocol(target_type: str | None) -> str:
    kind = normalize_protocol(target_type)
    if kind not in CANONICAL_PROTOCOLS:
        return ""
    return _mini_protocol_label(kind)


def _protocol_emoji(target_type: str | None) -> str:
    kind = normalize_protocol(target_type)
    if kind == "openvpn":
        return "🔐"
    if kind == "wireguard":
        return "🛡️"
    if kind in {"amneziawg", "amneziawg2"}:
        return "🌀"
    return "📄"


def _format_notify_card(
    title: str,
    when: str,
    *,
    actor_line: str | None = None,
    detail_lines: list[str] | None = None,
) -> str:
    lines = [title]
    if actor_line:
        lines.append(actor_line)
    if detail_lines:
        lines.extend(line for line in detail_lines if line)
    lines.append(when)
    text = "\n".join(lines)
    while len(text) > TELEGRAM_MESSAGE_MAX and len(lines) > 2:
        lines.pop(-2)
        text = "\n".join(lines)
    if len(text) > TELEGRAM_MESSAGE_MAX:
        text = text[: TELEGRAM_MESSAGE_MAX - 1] + "…"
    return text


def _line_code(icon: str, label: str, value: str | None) -> str:
    return f"{icon} {label} : {_fmt_code(value)}"


def _line_text(icon: str, label: str, text: str) -> str:
    return _line_html(icon, label, html.escape(_clip_text(text, _NOTIFY_DETAILS_MAX)))


def _line_html(icon: str, label: str, markup: str) -> str:
    """``markup`` must be trusted server-generated Telegram HTML."""
    return f"{icon} {label} : {markup}"


def _client_detail_lines(target_type: str | None, target_name: str | None) -> list[str]:
    lines: list[str] = []
    protocol = _fmt_protocol(target_type)
    if protocol and protocol != "неизвестно":
        lines.append(_line_text(_protocol_emoji(target_type), "Протокол", protocol))
    lines.append(_line_code("📁", "Клиент", target_name))
    return lines


def _node_detail_line(node_id: int | None, node_name: str | None) -> str | None:
    if not node_id and not node_name:
        return None
    label = _clip_text(node_name or "-") or "-"
    suffix = f" (#{node_id})" if node_id is not None else ""
    return f"📡 Узел : {_fmt_code(label)}{suffix}"


def _append_node_detail(
    lines: list[str],
    *,
    node_id: int | None = None,
    node_name: str | None = None,
) -> None:
    node_line = _node_detail_line(node_id, node_name)
    if node_line:
        lines.append(node_line)


def _fmt_login_ip(remote_addr: str | None) -> str:
    return _line_code("🌐", "IP входа", remote_addr)


def _fmt_ip_line(remote_addr: str | None) -> str:
    return _line_code("🌐", "IP", remote_addr)


def _fmt_actor(actor_username: str | None, *, as_admin: bool = False) -> str:
    if str(actor_username or "").strip().lower() in {"system", "user_traffic_limit"}:
        return "🤖 Система"
    icon = "👨‍💼" if as_admin else "👤"
    role = "Администратор" if as_admin else "Пользователь"
    return f"{icon} {role} {_fmt_code(_clip_text(actor_username, 128))}"


def _fmt_device(user_agent: str | None, *, login_via: str | None = None) -> str | None:
    label = format_user_agent_label(user_agent, login_via=login_via)
    if not label:
        return None
    icon = "📱" if is_mobile_user_agent(user_agent) and not login_via else "💻"
    return f"{icon} Устройство {html.escape(_clip_text(label, 200))}"


def _login_context_lines(
    *,
    remote_addr: str | None,
    user_agent: str | None,
    login_via: str | None = None,
) -> list[str]:
    lines: list[str] = []
    if remote_addr:
        lines.append(_fmt_login_ip(remote_addr))
    device = _fmt_device(user_agent, login_via=login_via)
    if device:
        lines.append(device)
    return lines


def _fmt_when(now: str) -> str:
    return f"🕐 {now}"


def _resolve_client_block_action(details: str | None) -> str:
    detail_map = parse_mini_details_kv(details)
    action = str(detail_map.get("action") or "").strip().lower()
    if action in {"temp_block", "permanent_block", "unblock"}:
        return action
    if detail_map.get("manual_unblock") == "1":
        return "unblock"
    if detail_map.get("manual_permanent") == "1":
        return "permanent_block"
    if detail_map.get("days") and detail_map.get("blocked") not in {"0", "1"}:
        return "temp_block"
    blocked = detail_map.get("blocked")
    if blocked == "0":
        return "unblock"
    if blocked == "1":
        return "permanent_block"
    return ""


def _human_bytes_from_details(raw_value: str | None) -> str:
    try:
        size = float(raw_value or 0)
    except (TypeError, ValueError):
        return "0 Б"
    return human_bytes(size, small_digits=2) or "0 Б"


def _build_traffic_limit_message(
    *,
    title: str,
    target_type: str | None,
    target_name: str | None,
    details: str | None,
    when: str,
    show_unblock_hint: bool = True,
    node_id: int | None = None,
    node_name: str | None = None,
) -> str:
    detail_map = parse_mini_details_kv(details)
    detail_lines = _client_detail_lines(target_type, target_name)

    limit_bytes = detail_map.get("limit_bytes")
    consumed_bytes = detail_map.get("consumed_bytes")
    if limit_bytes or consumed_bytes:
        limit_human = _human_bytes_from_details(limit_bytes)
        consumed_human = _human_bytes_from_details(consumed_bytes)
        period_days_raw = detail_map.get("period_days")
        period_label = None
        if period_days_raw:
            try:
                period_label = format_traffic_limit_period_label(int(period_days_raw))
            except (TypeError, ValueError):
                period_label = None
        if period_label:
            detail_lines.append(_line_text("📏", "Лимит", f"{limit_human} ({period_label})"))
        else:
            detail_lines.append(_line_text("📏", "Лимит", limit_human))
        detail_lines.append(_line_text("📈", "Использовано", consumed_human))

    if show_unblock_hint:
        period_days_raw = detail_map.get("period_days")
        unblock_label = None
        if period_days_raw:
            try:
                _unblock_at, unblock_label = format_traffic_limit_unblock_at(int(period_days_raw))
            except (TypeError, ValueError):
                unblock_label = None
        if unblock_label:
            detail_lines.append(_line_text("🕓", "Разблокировка", unblock_label))

    _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
    return _format_notify_card(title, when, detail_lines=detail_lines)


def _build_client_ban_message(
    actor_admin: str,
    target_type: str | None,
    target_name: str | None,
    details: str | None,
    when: str,
    *,
    node_id: int | None = None,
    node_name: str | None = None,
) -> str | None:
    action = _resolve_client_block_action(details)
    detail_map = parse_mini_details_kv(details)
    days = detail_map.get("days")
    block_until = detail_map.get("block_until")
    detail_lines = _client_detail_lines(target_type, target_name)

    if action == "unblock":
        title = "🟢 <b>Разблокировка клиента</b>"
    elif action == "permanent_block":
        title = "🔴 <b>Постоянная блокировка</b>"
        detail_lines.append(_line_text("⛔", "Срок", "бессрочно (до ручной разблокировки)"))
    elif action == "temp_block":
        title = "⏱️ <b>Временная блокировка</b>"
        duration = f"{days} дн." if days else "временно"
        if block_until:
            duration = f"{duration}, до {block_until}"
        detail_lines.append(_line_text("⏳", "Срок", duration))
    else:
        return None

    _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
    return _format_notify_card(title, when, actor_line=actor_admin, detail_lines=detail_lines)


def _build_node_sync_drift_message(details: str | None, when: str) -> str:
    try:
        item = json.loads(details) if details else {}
    except ValueError:
        item = {}
    if not isinstance(item, dict):
        item = {}
    detail_lines: list[str] = []
    name = str(item.get("name") or item.get("group_id") or "").strip()
    if name:
        detail_lines.append(_line_text("🧩", "Группа", name))
    domain = str(item.get("shared_domain") or "").strip()
    if domain:
        detail_lines.append(_line_code("🌐", "Домен", domain))
    summary = str(item.get("summary") or "").strip()
    detail_lines.append(_line_text("📋", "Расхождения", summary or "основной узел и реплика различаются"))
    hint = str(item.get("hint") or "").strip()
    if hint:
        detail_lines.append(_line_text("💡", "Что сделать", hint))
    return _format_notify_card("🟠 <b>HA: расхождение</b>", when, detail_lines=detail_lines)


_UNLINKED_STATE_KEY = "tg_unlinked_login_notify_state"


def _open_notify_state_session() -> Session:
    """Own short-lived session: the caller's request transaction is never committed here."""
    from app.database import SessionLocal

    return SessionLocal()


def _state_lock_path(state_db: Session) -> Path:
    try:
        url = str(state_db.get_bind().url)
    except Exception:  # noqa: BLE001 - a mocked state session has no URL; share one local lock
        url = "default"
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"adminpanelaz-{_UNLINKED_LOCK_NAME}-{digest}.lock"


@contextlib.contextmanager
def _notify_state_lock(state_db: Session) -> Iterator[None]:
    path = _state_lock_path(state_db)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _parse_state_ts(raw: object) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _trim_cooldowns(cooldowns: dict[str, datetime], max_ids: int) -> dict[str, datetime]:
    """Bound the app_settings key: keep only the newest MAX_IDS telegram ids."""
    if len(cooldowns) <= max_ids:
        return cooldowns
    newest = sorted(cooldowns.items(), key=lambda item: item[1])[-max_ids:]
    return dict(newest)


def _load_unlinked_state(
    db: Session,
    *,
    now: datetime,
    cooldown_ttl: timedelta,
    max_ids: int,
    mini_window: timedelta,
) -> tuple[dict[str, datetime], list[datetime]]:
    try:
        data = json.loads(_get_setting(db, _UNLINKED_STATE_KEY, "{}"))
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}

    cooldowns: dict[str, datetime] = {}
    raw_cooldowns = data.get("cooldowns")
    if isinstance(raw_cooldowns, dict):
        for key, value in raw_cooldowns.items():
            ts = _parse_state_ts(value)
            if ts is not None and (now - ts) < cooldown_ttl:
                cooldowns[str(key)] = ts
    cooldowns = _trim_cooldowns(cooldowns, max_ids)
    recent: list[datetime] = []
    raw_recent = data.get("mini")
    if isinstance(raw_recent, list):
        for value in raw_recent:
            ts = _parse_state_ts(value)
            if ts is not None and (now - ts) < mini_window:
                recent.append(ts)
    return cooldowns, recent


def _save_unlinked_state(
    db: Session,
    cooldowns: dict[str, datetime],
    recent: list[datetime],
) -> None:
    _set_setting(
        db,
        _UNLINKED_STATE_KEY,
        json.dumps(
            {
                "cooldowns": {tg_id: ts.isoformat() for tg_id, ts in cooldowns.items()},
                "mini": [ts.isoformat() for ts in recent],
            }
        ),
        commit=True,
    )


def _load_resource_alert_state(
    db: Session,
    *,
    now: datetime,
    cooldown: timedelta,
) -> dict[str, datetime]:
    try:
        data = json.loads(_get_setting(db, _RESOURCE_ALERT_STATE_KEY, "{}"))
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    keep_for = max(cooldown, timedelta(days=1))
    result: dict[str, datetime] = {}
    for key, value in data.items():
        ts = _parse_state_ts(value)
        if ts is not None and (now - ts) < keep_for:
            result[str(key)] = ts
    return result


def resource_cooldown_active(db: Session, event: str, node_id: int | None, source: str) -> bool:
    now = datetime.now(timezone.utc)
    cooldown = timedelta(minutes=get_settings().monitor_cooldown_minutes)
    state = _load_resource_alert_state(db, now=now, cooldown=cooldown)
    last = state.get(f"{event}:{node_id}:{source}")
    return last is not None and now - last < cooldown


def _save_resource_alert_state(db: Session, state: dict[str, datetime]) -> None:
    _set_setting(
        db,
        _RESOURCE_ALERT_STATE_KEY,
        json.dumps({key: ts.isoformat() for key, ts in state.items()}),
        commit=True,
    )


def _load_active_resource_alerts(db: Session) -> dict[str, str]:
    """Announced high CPU/RAM alerts: key → when the value dropped below the threshold ("" — still high)."""
    try:
        data = json.loads(_get_setting(db, _RESOURCE_ALERT_ACTIVE_KEY, "{}"))
    except (TypeError, ValueError):
        return {}
    return {str(key): str(value) for key, value in data.items()} if isinstance(data, dict) else {}


def can_send_admin_telegram(db: Session) -> bool:
    """Global gate for administrative Telegram notifications: feature + switch + token."""
    if not get_feature_service().is_enabled("telegram"):
        return False
    if (_get_setting(db, "telegram_notify_enabled", "false") or "").strip().lower() != "true":
        return False
    return bool((_get_setting(db, "telegram_bot_token", "") or "").strip())


class AdminNotifyService:
    # Suppress duplicate unlinked-login alerts from double Mini App /auth calls.
    _UNLINKED_NOTIFY_COOLDOWN = timedelta(seconds=60)
    # Cooldowns live in app_settings, so a restart must not reset them. The key is
    # bounded: entries older than the TTL are dropped, and at most MAX_IDS survive.
    _UNLINKED_COOLDOWN_TTL = timedelta(days=1)
    _UNLINKED_COOLDOWN_MAX_IDS = 200
    # Global breaker: a stream of distinct accounts must not flood admins and the bell.
    _UNLINKED_MINI_WINDOW = timedelta(minutes=10)
    _UNLINKED_MINI_LIMIT = 5

    def __init__(self, *, logger_instance: logging.Logger | None = None):
        self.logger = logger_instance or logger
        self._monitor_lock = threading.Lock()

    def send_tg_login_unlinked(
        self,
        db: Session,
        *,
        telegram_id: str,
        remote_addr: str | None = None,
        mini: bool = False,
        client_timezone: str | None = None,
    ) -> None:
        tg_id = (telegram_id or "").strip()
        if not tg_id:
            return
        if not self._reserve_unlinked_notify(tg_id, mini=mini):
            return
        event_type = "tg_mini_login_unlinked" if mini else "tg_login_unlinked"
        self.send(
            db,
            event_type,
            target_name=tg_id,
            remote_addr=remote_addr,
            client_timezone=client_timezone,
        )

    def _reserve_unlinked_notify(self, tg_id: str, *, mini: bool) -> bool:
        """Persistently claim a notify slot; False when the alert must be suppressed."""
        now = datetime.now(timezone.utc)
        state_db: Session | None = None
        try:
            state_db = _open_notify_state_session()
            with _notify_state_lock(state_db):
                cooldowns, recent = _load_unlinked_state(
                    state_db,
                    now=now,
                    cooldown_ttl=self._UNLINKED_COOLDOWN_TTL,
                    max_ids=self._UNLINKED_COOLDOWN_MAX_IDS,
                    mini_window=self._UNLINKED_MINI_WINDOW,
                )

                last = cooldowns.get(tg_id)
                if last is not None and (now - last) < self._UNLINKED_NOTIFY_COOLDOWN:
                    allowed = False
                elif mini and len(recent) >= self._UNLINKED_MINI_LIMIT:
                    allowed = False
                else:
                    allowed = True
                    cooldowns[tg_id] = now
                    cooldowns = _trim_cooldowns(cooldowns, self._UNLINKED_COOLDOWN_MAX_IDS)
                    if mini:
                        recent.append(now)

                _save_unlinked_state(state_db, cooldowns, recent)
            return allowed
        except Exception as exc:
            # Без персистентного состояния лучше промолчать, чем залить админов
            # дублями: сам вход в панель уведомление не блокирует.
            self.logger.warning("unlinked login notify gate error: %s", exc)
            return False
        finally:
            if state_db is not None:
                state_db.close()

    def send(
        self,
        db: Session,
        event_type: str,
        *,
        actor_username: str | None = None,
        target_name: str | None = None,
        target_type: str | None = None,
        remote_addr: str | None = None,
        details: str | None = None,
        subject_name: str | None = None,
        client_timezone: str | None = None,
        node_id: int | None = None,
        node_name: str | None = None,
        user_agent: str | None = None,
        login_via: str | None = None,
        read_for_author: bool | None = None,
        recipient_user_id: int | None = None,
        escalation: str | None = None,
    ) -> None:
        # Своё действие автору не показываем новым. По умолчанию — по списку событий,
        # результат фоновой задачи передаёт флаг сам: успех — да, с ошибками — нет.
        author_action = (
            event_type in SELF_ACTION_EVENTS if read_for_author is None else read_for_author
        )
        notify_db = _short_session_for(db)
        try:
            from uuid import uuid4

            from app.services import notification_delivery as delivery
            from app.services.notification_policy import EVENTS, admit

            group = uuid4().hex
            caller_pending = _caller_has_uncommitted_writes(db)

            def journal(action, reason=None):
                delivery.channel(db if caller_pending else notify_db, event_type, action,
                                 own=not caller_pending and notify_db is not db, node_id=node_id,
                                 group=group, reason=reason)

            if event_type in EVENTS and not escalation:
                try:
                    if not admit(db if caller_pending else notify_db, event_type, node_id,
                                 target_name, own=not caller_pending and notify_db is not db):
                        return
                except Exception:  # noqa: BLE001 - rule failures must not hide an infrastructure incident
                    if notify_db is not db:
                        notify_db.rollback()
                    self.logger.exception("Operational notification rules unavailable")
            # Bell first — must run even when Telegram is off; never blocks Telegram delivery.
            # Own session: ни коммит, ни rollback колокольчика не трогают транзакцию вызывающего.
            bell = None
            try:
                actor_label = actor_username
                if str(actor_username or "").strip().lower() in {"system", "user_traffic_limit"}:
                    actor_label = "Система"
                context = " · ".join(
                    part
                    for part in (
                        f"Кто: {actor_label}" if actor_label else "",
                        f"Объект: {target_name}" if target_name else "",
                        f"Узел: {node_name}" if node_name else "",
                    )
                    if part
                )
                bell_kwargs = dict(
                    event_type=event_type,
                    title=bell_title(event_type)[:200],
                    message="\n".join(
                        part for part in (context, humanize_bell_message(details)) if part
                    )[:2000],
                    level="error" if "fail" in event_type or event_type.endswith("_failed") else "info",
                    action_payload={"node_id": node_id} if node_id is not None else None,
                    read_for_username=actor_username if author_action else None,
                )
                if _caller_has_uncommitted_writes(db):
                    bell = _write_bell_in_caller_savepoint(db, **bell_kwargs)
                else:
                    bell = write_admin_panel_notification(notify_db, **bell_kwargs)
            except Exception as exc:  # noqa: BLE001 - сбой колокольчика не должен блокировать Telegram
                self.logger.warning("bell notify error: %s", exc)
            journal("bell_stored" if bell is not None else "bell_failed")

            try:
                if not can_send_admin_telegram(notify_db):
                    journal("tg_suppressed", "disabled")
                    return
                bot_token = (_get_setting(notify_db, "telegram_bot_token", "") or "").strip()

                pref_key = _PREF_KEY_MAP.get(event_type, event_type)
                if pref_key in PERSONAL_OWNER_NOTIFY_KEYS:
                    # Персональное напоминание никогда не становится broadcast: только явный владелец.
                    if recipient_user_id is None:
                        return
                    recipients_query = notify_db.query(User).filter(
                        User.id == recipient_user_id,
                        User.is_active.is_(True),
                    )
                else:
                    # Admin broadcast events must not go to role=user or deactivated admins.
                    recipients_query = notify_db.query(User).filter(
                        User.role == UserRole.admin,
                        User.is_active.is_(True),
                        User.telegram_id.isnot(None),
                    )
                notify_users = [
                    u
                    for u in recipients_query.all()
                    if u.is_active
                    and (u.telegram_id or "").strip()
                    and u.has_tg_notify_event(pref_key)
                ]
                notify_users = filter_notify_recipients(
                    notify_users,
                    lambda key, default="": _get_setting(notify_db, key, default),
                )
                if author_action and actor_username:
                    # Своё действие не дублируем автору в личку; остальным админам — по-прежнему.
                    notify_users = [u for u in notify_users if u.username != actor_username]
                if not notify_users:
                    journal("tg_suppressed", "recipients")
                    return

                if escalation == "first":
                    notify_users = [min(notify_users, key=lambda user: (user.id != recipient_user_id, user.id))]
                explicit_tz = resolve_notify_timezone(client_timezone)
                timezone_recipients: dict[str | None, list[User]] = {}
                for user in notify_users:
                    tz = effective_user_timezone(user)
                    if not tz and actor_username and user.username == actor_username:
                        tz = explicit_tz
                    timezone_recipients.setdefault(tz, []).append(user)

                for tz, recipients in timezone_recipients.items():
                    text = self._build_text(
                        event_type,
                        actor_username,
                        target_name,
                        target_type,
                        remote_addr,
                        details,
                        subject_name,
                        client_timezone=tz,
                        user_agent=user_agent,
                        login_via=login_via,
                        node_id=node_id,
                        node_name=node_name,
                    )
                    if text is None:
                        journal("tg_suppressed", "template")
                        continue
                    if (event_type in {"node_online", "node_offline"} and node_id and node_id > 0
                            and get_feature_service().is_enabled("nodes")
                            and _get_setting(notify_db, "telegram_bot_interactive_enabled", "false") == "true"):
                        from app.services.telegram_bot_i18n_admin import BTN_NODE

                        bot = _get_setting(notify_db, "telegram_bot_username", "").strip().lstrip("@")
                        if re.fullmatch(r"[a-zA-Z0-9_]{5,32}", bot):
                            link = f'\n<a href="https://t.me/{bot}?start=node_{node_id}">{BTN_NODE}</a>'
                            if len(text) + len(link) <= TELEGRAM_MESSAGE_MAX:
                                text += link
                    dispatch_admin_notify(
                        notify_db,
                        event_type=event_type,
                        text=text,
                        recipients=recipients,
                        bot_token=bot_token,
                        delivery_context={"node_id": node_id, "target": target_name, "group": group},
                    )
            except Exception as exc:  # noqa: BLE001 - сбой Telegram-уведомления не ломает вызывающего
                self.logger.warning("TG admin notify error: %s", exc)
        finally:
            if notify_db is not db:
                notify_db.close()

    def send_login_success(
        self,
        db: Session,
        *,
        actor_username: str,
        remote_addr: str | None = None,
        client_timezone: str | None = None,
        user_agent: str | None = None,
        login_via: str | None = None,
    ) -> None:
        self.send(
            db,
            "login_success",
            actor_username=actor_username,
            remote_addr=remote_addr,
            client_timezone=client_timezone,
            user_agent=user_agent,
            login_via=login_via,
        )

    def send_login_failed(
        self,
        db: Session,
        *,
        actor_username: str | None = None,
        remote_addr: str | None = None,
        client_timezone: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        self.send(
            db,
            "login_failed",
            actor_username=actor_username,
            remote_addr=remote_addr,
            client_timezone=client_timezone,
            user_agent=user_agent,
        )

    def send_config_create(
        self,
        db: Session,
        *,
        actor_username: str,
        target_name: str,
        target_type: str,
        node_id: int | None = None,
        node_name: str | None = None,
        client_timezone: str | None = None,
    ) -> None:
        self.send(
            db,
            "config_create",
            actor_username=actor_username,
            target_name=target_name,
            target_type=target_type,
            node_id=node_id,
            node_name=node_name,
            client_timezone=client_timezone,
        )


    def send_config_delete(
        self,
        db: Session,
        *,
        actor_username: str,
        target_name: str,
        target_type: str,
        node_id: int | None = None,
        node_name: str | None = None,
        client_timezone: str | None = None,
    ) -> None:
        self.send(
            db,
            "config_delete",
            actor_username=actor_username,
            target_name=target_name,
            target_type=target_type,
            node_id=node_id,
            node_name=node_name,
            client_timezone=client_timezone,
        )

    def send_user_create(
        self,
        db: Session,
        *,
        actor_username: str,
        target_name: str,
        details: str | None = None,
        client_timezone: str | None = None,
    ) -> None:
        self.send(
            db,
            "user_create",
            actor_username=actor_username,
            target_name=target_name,
            details=details,
            client_timezone=client_timezone,
        )

    def send_user_delete(
        self,
        db: Session,
        *,
        actor_username: str,
        target_name: str,
        client_timezone: str | None = None,
    ) -> None:
        self.send(
            db,
            "user_delete",
            actor_username=actor_username,
            target_name=target_name,
            client_timezone=client_timezone,
        )

    def send_client_ban(
        self,
        db: Session,
        *,
        actor_username: str,
        target_name: str,
        target_type: str,
        details: str | None = None,
        node_id: int | None = None,
        node_name: str | None = None,
        client_timezone: str | None = None,
    ) -> None:
        self.send(
            db,
            "client_ban",
            actor_username=actor_username,
            target_name=target_name,
            target_type=target_type,
            details=details,
            node_id=node_id,
            node_name=node_name,
            client_timezone=client_timezone,
        )

    def send_settings_change(
        self,
        db: Session,
        *,
        actor_username: str,
        settings_key: str,
        details: str | None = None,
        subject_name: str | None = None,
        target_type: str | None = None,
        node_id: int | None = None,
        node_name: str | None = None,
        client_timezone: str | None = None,
        read_for_author: bool | None = None,
    ) -> None:
        self.send(
            db,
            "settings_change",
            actor_username=actor_username,
            target_name=settings_key,
            details=details,
            subject_name=subject_name,
            target_type=target_type,
            node_id=node_id,
            node_name=node_name,
            client_timezone=client_timezone,
            read_for_author=read_for_author,
        )

    def send_traffic_limit_block(
        self,
        db: Session,
        *,
        target_name: str,
        target_type: str,
        details: str | None = None,
        node_id: int | None = None,
        node_name: str | None = None,
    ) -> None:
        self.send(
            db,
            "traffic_limit_block",
            target_name=target_name,
            target_type=target_type,
            details=details,
            node_id=node_id,
            node_name=node_name,
        )

    def send_traffic_limit_unblock(
        self,
        db: Session,
        *,
        target_name: str,
        target_type: str,
        details: str | None = None,
        node_id: int | None = None,
        node_name: str | None = None,
    ) -> None:
        self.send(
            db,
            "traffic_limit_unblock",
            target_name=target_name,
            target_type=target_type,
            details=details,
            node_id=node_id,
            node_name=node_name,
        )

    def send_high_cpu(
        self,
        db: Session,
        *,
        details: str,
        node_id: int | None = None,
        node_name: str | None = None,
    ) -> None:
        self.send(
            db,
            "high_cpu",
            details=details,
            node_id=node_id,
            node_name=node_name,
        )

    def send_high_ram(
        self,
        db: Session,
        *,
        details: str,
        node_id: int | None = None,
        node_name: str | None = None,
    ) -> None:
        self.send(
            db,
            "high_ram",
            details=details,
            node_id=node_id,
            node_name=node_name,
        )

    def send_node_offline(
        self,
        db: Session,
        *,
        details: str | None = None,
        node_id: int | None = None,
        node_name: str | None = None,
    ) -> None:
        self.send(
            db,
            "node_offline",
            details=details,
            node_id=node_id,
            node_name=node_name,
        )

    def send_node_online(
        self,
        db: Session,
        *,
        details: str | None = None,
        node_id: int | None = None,
        node_name: str | None = None,
    ) -> None:
        self.send(
            db,
            "node_online",
            details=details,
            node_id=node_id,
            node_name=node_name,
        )

    def send_cidr_deploy_failed(
        self,
        db: Session,
        *,
        details: str | None = None,
        actor_username: str | None = None,
    ) -> None:
        self.send(
            db,
            "cidr_deploy_failed",
            actor_username=actor_username,
            details=details,
        )

    def send_cidr_ingest_partial(
        self,
        db: Session,
        *,
        details: str | None = None,
        actor_username: str | None = None,
    ) -> None:
        self.send(
            db,
            "cidr_ingest_partial",
            actor_username=actor_username,
            details=details,
        )

    def send_cidr_rollback_failed(
        self,
        db: Session,
        *,
        details: str | None = None,
        actor_username: str | None = None,
    ) -> None:
        self.send(
            db,
            "cidr_rollback_failed",
            actor_username=actor_username,
            details=details,
        )

    def maybe_send_resource_alert(
        self,
        db: Session,
        *,
        cpu_percent: float | None = None,
        ram_percent: float | None = None,
        node_id: int | None = None,
        node_name: str | None = None,
        cpu_source: SustainedMetricSource | None = None,
        ram_source: SustainedMetricSource | None = None,
    ) -> None:
        from app.services.resource_alert_sustained import format_alert_details, is_sustained_high

        if not get_feature_service().is_enabled("resource_monitor"):
            return
        cfg = get_settings()
        now = datetime.now(timezone.utc)
        cooldown = timedelta(minutes=cfg.monitor_cooldown_minutes)
        is_node = node_id is not None
        metrics = (
            (
                "high_cpu",
                cpu_percent,
                cfg.monitor_cpu_threshold,
                cpu_source
                or (SustainedMetricSource.node_cpu if is_node else SustainedMetricSource.panel_host_cpu),
                self.send_high_cpu,
            ),
            (
                "high_ram",
                ram_percent,
                cfg.monitor_ram_threshold,
                ram_source
                or (SustainedMetricSource.node_ram if is_node else SustainedMetricSource.panel_host_ram),
                self.send_high_ram,
            ),
        )
        with self._monitor_lock:
            state_db: Session | None = None
            try:
                state_db = _open_notify_state_session()
                with _notify_state_lock(state_db):
                    try:
                        state = _load_resource_alert_state(state_db, now=now, cooldown=cooldown)
                    except Exception as exc:  # noqa: BLE001 - state failure must not silence alerts
                        self.logger.warning("resource alert state load error: %s", exc)
                        state = {}
                    active = _load_active_resource_alerts(state_db)
                    known_active = dict(active)
                    changed = False
                    for alert, value, threshold, source, send in metrics:
                        if value is None:
                            continue
                        source_value = source.value if isinstance(source, SustainedMetricSource) else str(source)
                        key = f"{alert}:{node_id}:{source_value}"
                        effective_node_name = node_name
                        if node_id is None:
                            if source == SustainedMetricSource.panel_backend_cpu:
                                effective_node_name = "Процесс панели"
                            elif source in (
                                SustainedMetricSource.panel_host_cpu,
                                SustainedMetricSource.panel_host_ram,
                            ):
                                effective_node_name = "Хост панели"
                        if value < threshold:
                            if key not in active:
                                continue
                            below_since = _parse_state_ts(active[key])
                            if below_since is None:
                                active[key] = now.isoformat()
                            elif (now - below_since).total_seconds() >= cfg.monitor_sustained_seconds:
                                del active[key]
                                self.send(
                                    db,
                                    f"{alert}_resolved",
                                    details=f"{float(value):.1f}% (порог {float(threshold):g}%)",
                                    node_id=node_id,
                                    node_name=effective_node_name,
                                )
                            continue
                        if key in active:
                            active[key] = ""
                        sustained_ok, sustained_detail = is_sustained_high(
                            db,
                            source=source,
                            node_id=node_id,
                            threshold=float(threshold),
                            current_value=float(value),
                            sustained_seconds=cfg.monitor_sustained_seconds,
                            sample_interval_seconds=self._sustained_sample_interval(source),
                        )
                        if not sustained_ok:
                            continue
                        last = _parse_state_ts(state.get(key))
                        if last is not None and (now - last) < cooldown:
                            continue
                        try:
                            send(
                                db,
                                details=format_alert_details(float(value), float(threshold), sustained_detail),
                                node_id=node_id,
                                node_name=effective_node_name,
                            )
                        except Exception as exc:  # noqa: BLE001 - retry next tick if one source failed
                            self.logger.warning("resource alert send error: %s", exc)
                            continue
                        state[key] = now
                        active[key] = ""
                        changed = True
                    if active != known_active:
                        _set_setting(state_db, _RESOURCE_ALERT_ACTIVE_KEY, json.dumps(active), commit=True)
                    if changed:
                        try:
                            _save_resource_alert_state(state_db, state)
                        except Exception as exc:  # noqa: BLE001 - next tick re-checks the sample
                            self.logger.warning("resource alert state save error: %s", exc)
            except Exception as exc:  # noqa: BLE001 - monitor must keep running
                self.logger.warning("resource alert gate error: %s", exc)
            finally:
                if state_db is not None:
                    state_db.close()

    @staticmethod
    def _sustained_sample_interval(source: SustainedMetricSource) -> int:
        cfg = get_settings()
        if source in (SustainedMetricSource.node_cpu, SustainedMetricSource.node_ram):
            return cfg.resource_metrics_interval_seconds
        if source == SustainedMetricSource.panel_backend_cpu:
            return cfg.panel_resource_metrics_interval_seconds
        return cfg.monitor_check_interval_seconds

    def _monitor_enabled(self) -> bool:
        return get_feature_service().is_enabled("resource_monitor")

    def _build_text(
        self,
        event_type: str,
        actor_username: str | None,
        target_name: str | None,
        target_type: str | None,
        remote_addr: str | None,
        details: str | None,
        subject_name: str | None = None,
        *,
        client_timezone: str | None = None,
        user_agent: str | None = None,
        login_via: str | None = None,
        node_id: int | None = None,
        node_name: str | None = None,
    ) -> str | None:
        when = _fmt_when(format_notify_when(client_timezone))
        actor_admin = _fmt_actor(actor_username, as_admin=True)
        actor_user = _fmt_actor(actor_username, as_admin=False)

        if event_type == "login_success":
            detail_lines = _login_context_lines(
                remote_addr=remote_addr,
                user_agent=user_agent,
                login_via=login_via,
            )
            return _format_notify_card(
                "✅ <b>Вход в панель</b>",
                when,
                actor_line=actor_user,
                detail_lines=detail_lines,
            )

        if event_type == "login_failed":
            detail_lines = _login_context_lines(
                remote_addr=remote_addr,
                user_agent=user_agent,
                login_via=login_via,
            )
            return _format_notify_card(
                "⚠️ <b>Неудачный вход</b>",
                when,
                detail_lines=[_line_code("🔑", "Логин", actor_username), *detail_lines],
            )

        if event_type in ("tg_login_unlinked", "tg_mini_login_unlinked"):
            via = "мини-приложение Telegram" if "mini" in event_type else "Telegram"
            detail_lines = [
                _line_text("📱", "Способ", via),
                _line_code("🆔", "Telegram ID", target_name),
            ]
            if remote_addr:
                detail_lines.append(_fmt_ip_line(remote_addr))
            return _format_notify_card(
                "🚫 <b>TG ID не привязан</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type == "unlock_redeem":
            detail_lines = [
                _line_code("🎟", "Ключ", target_name),
                _line_text("📅", "Продление", target_type or "—"),
            ]
            return _format_notify_card(
                "🎟 <b>Абонент активировал ключ</b>",
                when,
                actor_line=actor_user,
                detail_lines=detail_lines,
            )

        if event_type == "config_create":
            detail_lines = _client_detail_lines(target_type, target_name)
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                "✨ <b>Создание конфига</b>",
                when,
                actor_line=actor_admin,
                detail_lines=detail_lines,
            )

        if event_type == "config_recreate":
            detail_lines = _client_detail_lines(target_type, target_name)
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                "🔄 <b>Пересоздание конфига</b>",
                when,
                actor_line=actor_admin,
                detail_lines=detail_lines,
            )

        if event_type == "config_delete":
            detail_lines = _client_detail_lines(target_type, target_name)
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                "🗑️ <b>Удаление конфига</b>",
                when,
                actor_line=actor_admin,
                detail_lines=detail_lines,
            )

        if event_type == "user_create":
            detail_lines = [_line_code("🆔", "Пользователь", target_name)]
            if details:
                detail_lines.append(_line_text("📝", "Детали", details))
            return _format_notify_card(
                "➕ <b>Новый пользователь</b>",
                when,
                actor_line=actor_admin,
                detail_lines=detail_lines,
            )

        if event_type == "user_delete":
            detail_lines = [_line_code("🆔", "Пользователь", target_name)]
            return _format_notify_card(
                "➖ <b>Удаление пользователя</b>",
                when,
                actor_line=actor_admin,
                detail_lines=detail_lines,
            )

        if event_type == "client_ban":
            block_text = _build_client_ban_message(
                actor_admin,
                target_type,
                target_name,
                details,
                when,
                node_id=node_id,
                node_name=node_name,
            )
            if block_text:
                return block_text
            detail_lines = _client_detail_lines(target_type, target_name)
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                "🔒 <b>Статус клиента</b>",
                when,
                actor_line=actor_admin,
                detail_lines=detail_lines,
            )

        if event_type == "settings_change":
            settings_key = str(target_name or "").strip()
            tg_title = SETTINGS_TG_TITLES.get(settings_key, "Изменение настроек")
            action_line = user_action_tg_action_line(
                settings_key,
                details=details,
                target_name=subject_name,
                target_type=target_type,
            )
            icon = "🔧" if settings_key in SETTINGS_ACTION_EVENTS else "⚙️"
            detail_lines = [_line_text("📋", "Изменение", action_line)]
            if subject_name:
                detail_lines.insert(0, _line_code("🎯", "Объект", subject_name))
            return _format_notify_card(
                f"{icon} <b>{tg_title}</b>",
                when,
                actor_line=actor_admin,
                detail_lines=detail_lines,
            )

        if event_type == "traffic_limit":
            detail_lines = [_line_code("👤", "Пользователь", target_name)]
            if details:
                detail_lines.append(_line_text("📋", "Детали", details))
            return _format_notify_card(
                "🚫 <b>Лимит трафика пользователя исчерпан</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type == "access_request":
            detail_lines = []
            if target_name:
                detail_lines.append(_line_text("📨", "Заявка", target_name))
            if details:
                detail_lines.append(_line_text("📋", "Детали", details))
            return _format_notify_card(
                "📨 <b>Заявка на доступ</b>",
                when,
                actor_line=_fmt_actor(actor_username, as_admin=False) if actor_username else None,
                detail_lines=detail_lines,
            )

        if event_type == "user_message":
            detail_lines = [_line_text("👤", "Пользователь", actor_username or "—")]
            if details:
                detail_lines.append(_line_text("💬", "Сообщение", details))
            return _format_notify_card(
                "✉️ <b>Новое сообщение в чат</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type == "noc_report":
            detail_lines = [_line_text("📋", "Детали", details or "Ежедневная/еженедельная сводка NOC")]
            return _format_notify_card(
                "📊 <b>NOC: сводка</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type == "traffic_limit_block":
            return _build_traffic_limit_message(
                title="🚫 <b>Блокировка по лимиту трафика</b>",
                target_type=target_type,
                target_name=target_name,
                details=details,
                when=when,
                node_id=node_id,
                node_name=node_name,
            )

        if event_type == "traffic_limit_unblock":
            return _build_traffic_limit_message(
                title="🟢 <b>Авторазблокировка по лимиту трафика</b>",
                target_type=target_type,
                target_name=target_name,
                details=details,
                when=when,
                show_unblock_hint=False,
                node_id=node_id,
                node_name=node_name,
            )

        if event_type == "high_cpu":
            detail_lines = [_line_code("📊", "Показатель", details or "-")]
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                "🔥 <b>Высокая нагрузка процессора</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type == "high_ram":
            detail_lines = [_line_code("📊", "Показатель", details or "-")]
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                "💾 <b>Высокая нагрузка памяти</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type in ("high_cpu_resolved", "high_ram_resolved"):
            detail_lines = [_line_code("📊", "Показатель", details or "-")]
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            subject = "процессора" if event_type == "high_cpu_resolved" else "памяти"
            return _format_notify_card(
                f"🟢 <b>Нагрузка {subject} снова в норме</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type == "user_grace_cleanup":
            return _format_notify_card(
                "🗑️ <b>Истёк доступ: удалить конфиги?</b>",
                when,
                detail_lines=[
                    _line_code("👤", "Пользователь", target_name),
                    _line_text("📋", "Детали", details or "-"),
                ],
            )

        if event_type == "node_offline":
            detail_lines = [_line_text("📋", "Детали", details or "Узел не отвечает на health-check")]
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                "🔴 <b>Узел недоступен</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type == "node_sync_drift":
            return _build_node_sync_drift_message(details, when)

        if event_type == "node_online":
            detail_lines = [_line_text("📋", "Детали", details or "Узел снова online")]
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                "🟢 <b>Узел восстановлен</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type in ("alert_rule", "alert_rule_resolved"):
            detail_lines = [
                _line_code("📋", "Правило", target_name),
                _line_text("📊", "Условие", details or "-"),
            ]
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                "🚨 <b>Сработало правило</b>" if event_type == "alert_rule" else "🟢 <b>Правило: снова в норме</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type == "openvpn_buffer_guard":
            detail_lines = _client_detail_lines(target_type, target_name)
            if details:
                detail_lines.append(_line_text("📋", "Детали", details))
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                "🧱 <b>OpenVPN Buffer Guard</b>",
                when,
                detail_lines=detail_lines,
            )

        if event_type == "bulk_user_nodes":
            detail_lines = []
            if target_name:
                detail_lines.append(_line_text("🗄️", "Операция", target_name))
            if details:
                detail_lines.append(_line_text("📋", "Детали", details))
            return _format_notify_card(
                "📦 <b>Массовая операция с серверами</b>",
                when,
                actor_line=_fmt_actor(actor_username, as_admin=True) if actor_username else None,
                detail_lines=detail_lines,
            )

        if event_type == "cidr_deploy_failed":
            detail_lines = [_line_text("📋", "Детали", details or "Развёртывание CIDR завершилось с ошибкой")]
            return _format_notify_card(
                "❌ <b>Ошибка развёртывания CIDR</b>",
                when,
                actor_line=_fmt_actor(actor_username, as_admin=True) if actor_username else None,
                detail_lines=detail_lines,
            )

        if event_type == "cidr_ingest_partial":
            detail_lines = [_line_text("📋", "Детали", details or "Обновление CIDR БД завершилось частично")]
            return _format_notify_card(
                "⚠️ <b>Частичное обновление CIDR БД</b>",
                when,
                actor_line=_fmt_actor(actor_username, as_admin=True) if actor_username else None,
                detail_lines=detail_lines,
            )

        if event_type == "cidr_rollback_failed":
            detail_lines = [_line_text("📋", "Детали", details or "Откат CIDR завершился с ошибкой")]
            return _format_notify_card(
                "❌ <b>Ошибка отката CIDR</b>",
                when,
                actor_line=_fmt_actor(actor_username, as_admin=True) if actor_username else None,
                detail_lines=detail_lines,
            )

        if event_type in (
            "user_cert_expiry_reminder",
            "user_access_expiry_reminder",
            "user_traffic_limit_reminder",
            "user_temp_block_reminder",
        ):
            titles = {
                "user_cert_expiry_reminder": "⚠️ <b>Сертификат пользователя</b>",
                "user_access_expiry_reminder": "⏳ <b>Доступ пользователя</b>",
                "user_traffic_limit_reminder": "📊 <b>Лимит трафика пользователя</b>",
                "user_temp_block_reminder": "⛔ <b>Временная блокировка</b>",
            }
            detail_lines = [_line_code("👤", "Пользователь", subject_name or actor_username)]
            if event_type != "user_access_expiry_reminder":
                detail_lines.extend(_client_detail_lines(target_type, target_name))
            detail_lines.append(
                _line_html(
                    "📋",
                    "Детали",
                    _escape_notify_details(_clip_text(details, _NOTIFY_DETAILS_MAX)) or "-",
                )
            )
            _append_node_detail(detail_lines, node_id=node_id, node_name=node_name)
            return _format_notify_card(
                titles[event_type],
                when,
                detail_lines=detail_lines,
            )

        return None

def _collect_host_monitor_sample() -> None:
    """Persist one host CPU/RAM snapshot and run sustained resource alerts."""
    from app.database import SessionLocal
    from app.services.panel_resource_metrics import persist_host_snapshot

    cpu = psutil.cpu_percent(interval=1)
    ram = psutil.virtual_memory().percent
    db = SessionLocal()
    try:
        persist_host_snapshot(db, cpu_percent=cpu, memory_percent=ram)
        admin_notify_service.maybe_send_resource_alert(
            db,
            cpu_percent=cpu,
            ram_percent=ram,
            node_name="Panel",
        )
    finally:
        db.close()


async def run_resource_monitor_loop() -> None:
    """Leader-managed host monitor: toggles apply per tick and steps hold the restore gate."""
    while True:
        try:
            if not admin_notify_service._monitor_enabled():
                logger.debug("Resource monitor skipped — resource_monitor disabled")
            else:
                await run_background_step(_collect_host_monitor_sample)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - monitor loop must keep running
            logger.warning("Resource monitor error: %s", exc)
        interval = max(9, int(get_settings().monitor_check_interval_seconds or 60))
        await asyncio.sleep(interval)


def _preview_owner_reminder_text(event_key: str, *, client_timezone: str | None = None) -> str | None:
    """Sample text for self-service owner reminders (not routed through _build_text)."""
    when = _fmt_when(format_notify_when(client_timezone))
    samples = {
        "access_expiry_reminder": _format_notify_card(
            "⚠️ <b>Доступ скоро истечёт</b>",
            when,
            detail_lines=[
                _line_html("📋", "Детали", "Доступ до <code>2026-07-10</code>, осталось <b>5</b> дн."),
            ],
        ),
        "cert_expiry_reminder": _format_notify_card(
            "⚠️ <b>Сертификат скоро истечёт</b>",
            when,
            detail_lines=[
                _line_code("📁", "Клиент", "demo-ovpn"),
                _line_text("📋", "Детали", "Истекает через 5 дн. (2026-07-10)"),
            ],
        ),
        "traffic_limit_reminder": _format_notify_card(
            "📊 <b>Лимит трафика</b>",
            when,
            detail_lines=[
                _line_code("📁", "Клиент", "demo-wg"),
                _line_text("📋", "Детали", "Использовано 8.5 ГБ из 10 ГБ (85%)"),
            ],
        ),
        "temp_block_reminder": _format_notify_card(
            "⛔ <b>Временная блокировка</b>",
            when,
            detail_lines=[
                _line_code("📁", "Клиент", "demo-ovpn"),
                _line_text("📋", "Детали", "Блокировка до 2026-07-12 18:00 UTC"),
            ],
        ),
    }
    return samples.get(event_key)


def _preview_event_build_kwargs(event_key: str, *, actor_username: str) -> dict | None:
    """Map notify preference key to _build_text kwargs with realistic sample data."""
    node_ctx = {"node_id": 1, "node_name": "RU-1"}
    samples: dict[str, dict] = {
        "login_success": {
            "event_type": "login_success",
            "actor_username": actor_username,
            "remote_addr": "203.0.113.42",
            "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
        },
        "login_failed": {
            "event_type": "login_failed",
            "actor_username": "unknown",
            "remote_addr": "198.51.100.7",
            "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1",
        },
        "tg_unlinked": {
            "event_type": "tg_login_unlinked",
            "target_name": "987654321",
            "remote_addr": "203.0.113.42",
        },
        "config_create": {
            "event_type": "config_create",
            "actor_username": actor_username,
            "target_name": "demo-ovpn",
            "target_type": "openvpn",
            **node_ctx,
        },
        "config_delete": {
            "event_type": "config_delete",
            "actor_username": actor_username,
            "target_name": "demo-wg",
            "target_type": "wireguard",
            **node_ctx,
        },
        "user_create": {
            "event_type": "user_create",
            "actor_username": actor_username,
            "target_name": "newuser",
            "details": "роль: user",
        },
        "user_delete": {
            "event_type": "user_delete",
            "actor_username": actor_username,
            "target_name": "olduser",
        },
        "client_ban": {
            "event_type": "client_ban",
            "actor_username": actor_username,
            "target_name": "demo-wg",
            "target_type": "wireguard",
            "details": "action=temp_block\ndays=7\nblock_until=2026-07-12",
            **node_ctx,
        },
        "traffic_limit": {
            "event_type": "traffic_limit_block",
            "target_name": "demo-wg",
            "target_type": "wireguard",
            "details": "limit_bytes=10737418240\nconsumed_bytes=12884901888\nperiod_days=30",
            **node_ctx,
        },
        "user_cert_expiry_reminder": {
            "event_type": "user_cert_expiry_reminder",
            "actor_username": "vpnuser",
            "target_name": "demo-ovpn",
            "target_type": "openvpn",
            "details": "Истекает через 5 дн.",
            "subject_name": "vpnuser",
            **node_ctx,
        },
        "user_access_expiry_reminder": {
            "event_type": "user_access_expiry_reminder",
            "actor_username": "vpnuser",
            "details": "Доступ до <code>2026-07-10</code>, осталось <b>5</b> дн.",
            "subject_name": "vpnuser",
        },
        "user_traffic_limit_reminder": {
            "event_type": "user_traffic_limit_reminder",
            "actor_username": "vpnuser",
            "target_name": "demo-wg",
            "target_type": "wireguard",
            "details": "Использовано 8.5 ГБ из 10 ГБ (85%)",
            "subject_name": "vpnuser",
            **node_ctx,
        },
        "user_temp_block_reminder": {
            "event_type": "user_temp_block_reminder",
            "actor_username": "vpnuser",
            "target_name": "demo-ovpn",
            "target_type": "openvpn",
            "details": "Блокировка до 2026-07-12",
            "subject_name": "vpnuser",
            **node_ctx,
        },
        "settings_change": {
            "event_type": "settings_change",
            "actor_username": actor_username,
            "target_name": "settings_port_update",
            "details": "8080 → 8443",
        },
        "high_cpu": {
            "event_type": "high_cpu",
            "details": "92.4% (порог 85%, sustained 180s)",
            **node_ctx,
        },
        "high_ram": {
            "event_type": "high_ram",
            "details": "88.1% (порог 85%, sustained 180s)",
            **node_ctx,
        },
        "node_offline": {
            "event_type": "node_offline",
            "details": "Connection refused",
            **node_ctx,
        },
        "node_sync_drift": {
            "event_type": "node_sync_drift",
            "details": json.dumps(
                {
                    "group_id": 1,
                    "name": "Основа",
                    "shared_domain": "vpn.example.com",
                    "summary": "Расхождения между основным узлом и репликой",
                },
                ensure_ascii=False,
            ),
        },
        "cidr_deploy_failed": {
            "event_type": "cidr_deploy_failed",
            "actor_username": actor_username,
            "details": "Ошибки на 1 узле: RU-1: timeout",
        },
        "cidr_ingest_partial": {
            "event_type": "cidr_ingest_partial",
            "actor_username": actor_username,
            "details": "Обновлено: 3, ошибок: 1 · Проблемные: antifilter",
        },
        "cidr_rollback_failed": {
            "event_type": "cidr_rollback_failed",
            "actor_username": actor_username,
            "details": "Резервная копия 20260101T000000Z не найдена",
        },
        "alert_rule": {
            "event_type": "alert_rule",
            "target_name": "CPU > 90% on RU-1",
            "details": "текущее: 94.2%, порог: 90%",
            **node_ctx,
        },
        "openvpn_buffer_guard_triggered": {
            "event_type": "openvpn_buffer_guard",
            "target_name": "demo-ovpn",
            "target_type": "openvpn",
            "details": "750 ENOBUFS in vpn-udp",
            **node_ctx,
        },
        "bulk_user_nodes": {
            "event_type": "bulk_user_nodes",
            "actor_username": actor_username,
            "target_name": "Добавлен RU-2: 12 пользователей, ошибок 0",
            "details": "успешно 12, ошибок 0, пропущено 1",
        },
        "access_request": {
            "event_type": "access_request",
            "actor_username": "vpnuser",
            "target_name": "Заявка на новый конфиг",
            "details": "Telegram ID: 987654321 · Пользователь: vpnuser",
        },
        "user_message": {
            "event_type": "user_message",
            "actor_username": "vpnuser",
            "details": "Здравствуйте, не подключается конфиг после обновления",
        },
        "user_grace_cleanup": {
            "event_type": "user_grace_cleanup",
            "target_name": "vpnuser",
            "details": "доступ истёк 3 мес. назад — удалить конфиги?",
        },
        "unlock_redeem": {
            "event_type": "unlock_redeem",
            "actor_username": "vpnuser",
            "target_name": "ABCD-EFGH-IJKL",
            "target_type": "30 дн.",
        },
    }
    return samples.get(event_key)


def _telegram_notify_backend(
    *,
    db: Session,
    event_type: str,
    text: str,
    recipients: list,
    bot_token: str,
    **kwargs,
) -> None:
    from app.services import notification_delivery as delivery
    from app.services.event_webhooks import queue_telegram_retry

    durable = event_type in _DURABLE_TG_EVENTS
    context = kwargs.get("delivery_context") or {}
    for user in recipients:
        chat_id = user.telegram_id
        bind = db.get_bind() if db is not None else None
        username = getattr(user, "username", None)
        user_id = getattr(user, "id", None)
        payload = None
        if durable and getattr(user, "role", None) == UserRole.admin:
            payload = dict(text=text, chat=chat_id, target=context.get("target"), created=user.created_at.isoformat())

        def on_result(ok, code, _message_id, username=username, user_id=user_id, payload=payload):
            if bind and username:
                delivery.record(bind, username, event_type, ok, code, user_id=user_id, payload=payload,
                                node_id=context.get("node_id"), group=context.get("group"))

        try:
            result = send_tg_message(bot_token, chat_id, text, on_result=on_result, single_attempt=True)
        except Exception:  # noqa: BLE001 - one recipient failure must not block the rest
            logger.warning(
                "Telegram admin notify failed event=%s user_id=%s",
                event_type,
                getattr(user, "id", None),
            )
            on_result(False, None, None)
            continue
        if result is False:
            logger.warning(
                "Telegram admin notify not queued event=%s user_id=%s",
                event_type,
                getattr(user, "id", None),
            )
            if bind and username:
                delivery.record(bind, username, event_type, False, None, user_id=user_id, payload=payload,
                                node_id=context.get("node_id"), group=context.get("group"), rejected=True)
            elif durable:
                queue_telegram_retry(event_type, chat_id, text)


register_notify_backend("telegram", _telegram_notify_backend)

admin_notify_service = AdminNotifyService()


def build_notify_event_preview_text(
    event_key: str,
    *,
    actor_username: str = "admin",
    client_timezone: str | None = None,
) -> str | None:
    """Build a sample Telegram message for manual preview of one notify event."""
    owner_text = _preview_owner_reminder_text(event_key, client_timezone=client_timezone)
    if owner_text:
        return owner_text

    if event_key == "noc_report":
        return _format_notify_card(
            "📊 <b>NOC: сводка</b>",
            _fmt_when(format_notify_when(client_timezone)),
            detail_lines=[
                _line_text("📋", "Детали", "Ежедневная/еженедельная сводка NOC"),
            ],
        )

    kwargs = _preview_event_build_kwargs(event_key, actor_username=actor_username)
    if not kwargs:
        return None

    event_type = kwargs.pop("event_type")
    node_id = kwargs.pop("node_id", None)
    node_name = kwargs.pop("node_name", None)
    text = admin_notify_service._build_text(
        event_type,
        kwargs.get("actor_username"),
        kwargs.get("target_name"),
        kwargs.get("target_type"),
        kwargs.get("remote_addr"),
        kwargs.get("details"),
        kwargs.get("subject_name"),
        client_timezone=client_timezone,
        user_agent=kwargs.get("user_agent"),
        login_via=kwargs.get("login_via"),
        node_id=node_id,
        node_name=node_name,
    )
    if text is None:
        return None
    return text


def send_notify_event_preview(
    *,
    event_key: str,
    telegram_id: str,
    bot_token: str,
    actor_username: str,
    client_timezone: str | None = None,
) -> bool:
    """Send one sample notify message to a single Telegram ID."""
    text = build_notify_event_preview_text(
        event_key,
        actor_username=actor_username,
        client_timezone=client_timezone,
    )
    if not text:
        return False
    preview_note = "🧪 <i>Пример уведомления (тест)</i>\n\n"
    return send_tg_message(bot_token, telegram_id, preview_note + text, run_async=False)
