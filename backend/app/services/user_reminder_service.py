"""Self-service user reminders: access expiry, cert expiry, traffic limit, temp block."""

from __future__ import annotations

import logging

from datetime import datetime, timedelta, timezone
from pathlib import Path
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    OpenVpnAccessPolicy,
    User,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.services.app_setting_store import _get_setting, _set_setting
from app.schemas import REMINDER_BOUNDS, ReminderSettings
from app.services.access_policy import AccessPolicyService
from app.services.admin_notify import admin_notify_service
from app.services.feature_guards import get_feature_service
from app.services.node_manager import is_vpn_node, get_adapter_for_node, node_metadata_dict
from app.services.openvpn_cert import days_remaining_until
from app.services.self_service import record_reminder_sent, reminder_recently_sent, self_service_reminder_enabled
from app.services.telegram import send_tg_message
from app.services.telegram_api import run_with_local_bot_api_client, send_message

logger = logging.getLogger(__name__)

REMINDER_ACCESS = "access_expiry"
REMINDER_CERT = "cert_expiry"
REMINDER_TRAFFIC = "traffic_limit"
REMINDER_TEMP_BLOCK = "temp_block"

POLICY_KEYS = {
    VpnType.openvpn: "openvpn",
    VpnType.wireguard: "wireguard",
    VpnType.amneziawg2: "amneziawg2",
}

OWNER_EVENT_MAP = {
    REMINDER_ACCESS: "access_expiry_reminder",
    REMINDER_CERT: "cert_expiry_reminder",
    REMINDER_TRAFFIC: "traffic_limit_reminder",
    REMINDER_TEMP_BLOCK: "temp_block_reminder",
}

ADMIN_EVENT_MAP = {
    REMINDER_ACCESS: "user_access_expiry_reminder",
    REMINDER_CERT: "user_cert_expiry_reminder",
    REMINDER_TRAFFIC: "user_traffic_limit_reminder",
    REMINDER_TEMP_BLOCK: "user_temp_block_reminder",
}


_SETTING_PREFIX = "user_reminder_"


def get_reminder_settings(db: Session) -> ReminderSettings:
    """Saved in the panel; a value never saved comes from ``.env``."""
    env = get_settings()
    values = {
        "access_days": env.self_service_reminder_access_days_threshold,
        "cert_days": env.self_service_reminder_cert_days_threshold,
        "repeat_days": 1,
        "traffic_percent": env.self_service_traffic_warning_percent,
    }
    for name, (low, high) in REMINDER_BOUNDS.items():
        saved = _get_setting(db, _SETTING_PREFIX + name) or ""
        value = int(saved) if saved.isdecimal() else int(values[name])
        values[name] = max(low, min(high, value))
    return ReminderSettings(**values)


def set_reminder_settings(db: Session, value: ReminderSettings) -> None:
    for name, number in value.model_dump().items():
        _set_setting(db, _SETTING_PREFIX + name, str(number))


def _already_expired(value: datetime) -> bool:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value <= datetime.now(timezone.utc)


def _traffic_warning(limit_bytes: int | None, consumed_bytes: int | None, percent: int) -> bool:
    if not limit_bytes or limit_bytes <= 0:
        return False
    consumed = int(consumed_bytes or 0)
    return consumed >= int(limit_bytes * percent / 100)


def _build_owner_message(
    reminder_type: str,
    details: str,
    *,
    config: VpnConfig | None = None,
    client_timezone: str | None = None,
) -> str:
    from app.services.admin_notify import (
        _format_notify_card,
        _fmt_when,
        _line_code,
        _line_html,
        _line_text,
    )
    from app.services.notify_time import format_notify_when

    when = _fmt_when(format_notify_when(client_timezone))
    titles = {
        REMINDER_ACCESS: "⚠️ <b>Доступ скоро истечёт</b>",
        REMINDER_CERT: "⚠️ <b>Сертификат скоро истечёт</b>",
        REMINDER_TRAFFIC: "📊 <b>Лимит трафика</b>",
        REMINDER_TEMP_BLOCK: "⛔ <b>Временная блокировка</b>",
    }
    detail_lines = []
    if config is not None:
        detail_lines.append(_line_code("📁", "Конфиг", config.client_name))
    detail_lines.append(_line_html("📋", "Детали", details))
    hints = {
        REMINDER_ACCESS: "Продлить: «Продлить по ключу» в боте или напишите администратору.",
        REMINDER_CERT: "Сертификат обновит администратор.",
        REMINDER_TRAFFIC: "Поднять лимит может администратор.",
        REMINDER_TEMP_BLOCK: "Если это ошибка — напишите администратору.",
    }
    hint = hints.get(reminder_type)
    if hint:
        detail_lines.append(_line_text("💡", "Что делать", hint))
    return _format_notify_card(
        titles[reminder_type],
        when,
        detail_lines=detail_lines,
    )


def _send_owner_reminder(
    db: Session,
    owner: User,
    reminder_type: str,
    details: str,
    dedup_key: str,
    *,
    config: VpnConfig | None = None,
) -> bool:
    repeat_days = get_reminder_settings(db).repeat_days
    if reminder_recently_sent(db, owner.id, reminder_type, dedup_key, repeat_days=repeat_days):
        return False

    from app.services.notify_time import effective_user_timezone

    owner_tz = effective_user_timezone(owner)
    owner_event = OWNER_EVENT_MAP[reminder_type]
    if owner.telegram_id and owner.has_tg_notify_event(owner_event):
        bot_token = _get_setting(db, "telegram_bot_token", "").strip()
        if bot_token and get_feature_service().is_enabled("telegram"):
            text = _build_owner_message(
                reminder_type,
                details,
                config=config,
                client_timezone=owner_tz,
            )
            if reminder_type == REMINDER_ACCESS:
                reply_markup = {
                    "inline_keyboard": [
                        [{"text": "Запросить продление у админа", "callback_data": "ar:ext"}],
                    ]
                }
                run_with_local_bot_api_client(
                    send_message(bot_token, str(owner.telegram_id), text, reply_markup=reply_markup)
                )
            else:
                send_tg_message(bot_token, owner.telegram_id, text)

    admin_event = ADMIN_EVENT_MAP[reminder_type]
    admin_notify_service.send(
        db,
        admin_event,
        actor_username=owner.username,
        target_name=config.client_name if config is not None else None,
        target_type=config.vpn_type.value if config is not None else None,
        details=details,
        subject_name=owner.username,
        node_id=config.node_id if config is not None else None,
        client_timezone=owner_tz,
    )

    record_reminder_sent(db, owner.id, reminder_type, dedup_key)
    return True


def _policy_reminder_names(db: Session, node_id: int) -> dict[VpnType, set[str]]:
    """Clients whose policy row can produce a temp-block or traffic reminder at all."""
    names: dict[VpnType, set[str]] = {
        VpnType.openvpn: set(),
        VpnType.wireguard: set(),
        VpnType.amneziawg2: set(),
    }
    for model, vpn_type in (
        (OpenVpnAccessPolicy, VpnType.openvpn),
        (WgAccessPolicy, VpnType.wireguard),
        (AmneziaWg2AccessPolicy, VpnType.amneziawg2),
    ):
        rows = db.query(model.client_name).filter(
            model.node_id == node_id,
            or_(model.is_temp_blocked.is_(True), model.traffic_limit_bytes.isnot(None)),
        )
        names[vpn_type] = {(name or "").strip().lower() for (name,) in rows.all() if name}
    return names


def _process_config_reminders(
    db: Session,
    config: VpnConfig,
    reminder_settings: ReminderSettings,
    policy: dict,
) -> int:
    owner = db.get(User, config.owner_id)
    if not owner or owner.role.value == "admin":
        return 0

    sent = 0

    if config.vpn_type == VpnType.openvpn:
        days_left = days_remaining_until(config.cert_expires_at)
        if (
            days_left is not None
            and days_left <= reminder_settings.cert_days
            and not _already_expired(config.cert_expires_at)
        ):
            dedup_key = f"config:{config.id}"
            details = f"Осталось <b>{days_left}</b> дн."
            if _send_owner_reminder(db, owner, REMINDER_CERT, details, dedup_key, config=config):
                sent += 1

    if policy.get("block_mode") == "temp":
        dedup_key = f"config:{config.id}:temp"
        until = policy.get("block_until") or "—"
        details = f"До: <code>{until}</code>"
        if _send_owner_reminder(db, owner, REMINDER_TEMP_BLOCK, details, dedup_key, config=config):
            sent += 1

    traffic_exceeded = bool(policy.get("traffic_limit_exceeded"))
    limit_human = policy.get("traffic_limit_human")
    consumed_human = policy.get("traffic_consumed_human")
    limit_bytes = policy.get("traffic_limit_bytes")
    consumed_bytes = policy.get("traffic_consumed_bytes")
    if traffic_exceeded or _traffic_warning(
        int(limit_bytes) if limit_bytes is not None else None,
        int(consumed_bytes) if consumed_bytes is not None else None,
        reminder_settings.traffic_percent,
    ):
        dedup_key = f"config:{config.id}:traffic"
        if traffic_exceeded:
            details = f"Превышен лимит: {consumed_human or '—'} / {limit_human or '—'}"
        else:
            details = f"Использовано {consumed_human or '—'} из {limit_human or '—'} ({reminder_settings.traffic_percent}%)"
        if _send_owner_reminder(db, owner, REMINDER_TRAFFIC, details, dedup_key, config=config):
            sent += 1

    return sent


def _config_may_remind(
    config: VpnConfig,
    policy_names: dict[VpnType, set[str]],
    cert_cutoff: datetime,
) -> bool:
    """False when neither the certificate nor the policy row can produce any of the three config reminders."""
    if (
        config.vpn_type == VpnType.openvpn
        and config.cert_expires_at is not None
        and config.cert_expires_at <= cert_cutoff
    ):
        return True
    key = (config.client_name or "").strip().lower()
    return key in policy_names.get(config.vpn_type, set())


def process_user_reminders(db: Session) -> int:
    if not self_service_reminder_enabled():
        return 0

    sent = 0
    reminder_settings = get_reminder_settings(db)
    users = db.query(User).filter(User.access_until.isnot(None)).all()
    for user in users:
        days_left = days_remaining_until(user.access_until)
        if days_left is None or days_left > reminder_settings.access_days:
            continue
        access_until = user.access_until
        if access_until is None or _already_expired(access_until):
            continue
        dedup_key = f"user:{user.id}:access:{access_until.date().isoformat()}"
        details = f"Доступ до <code>{access_until.date().isoformat()}</code>, осталось <b>{days_left}</b> дн."
        if _send_owner_reminder(db, user, REMINDER_ACCESS, details, dedup_key):
            sent += 1

    nodes = db.query(Node).all()
    settings = get_settings()
    for node in nodes:
        if not is_vpn_node(node):
            continue
        node_id = node.id
        try:
            adapter = get_adapter_for_node(node)
            meta = node_metadata_dict(node)
            az_path = Path(str(meta.get("antizapret_path") or settings.antizapret_path))
            svc = AccessPolicyService(
                db,
                antizapret_path=az_path,
                node_id=node.id,
                node_name=node.name,
                adapter=adapter,
            )
        except Exception:
            logger.exception("user_reminder: skip node %s", node_id)
            continue

        configs = (
            db.query(VpnConfig)
            .filter(
                VpnConfig.node_id == node_id,
                VpnConfig.ha_primary_config_id.is_(None),
            )
            .all()
        )
        cert_cutoff = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=reminder_settings.cert_days + 1)
        policy_names = _policy_reminder_names(db, node_id)
        # Labels are read before the loop: a rollback expires every loaded row.
        targets = [
            (config, f"{config.id}:{config.client_name}")
            for config in configs
            if _config_may_remind(config, policy_names, cert_cutoff)
        ]
        if not targets:
            continue
        policies = svc.get_all_policies(sorted({config.client_name for config, _label in targets}))
        for config, label in targets:
            try:
                entry = policies.get(config.client_name) or {}
                sent += _process_config_reminders(
                    db,
                    config,
                    reminder_settings,
                    entry.get(POLICY_KEYS[config.vpn_type], {}),
                )
            except Exception:
                db.rollback()
                logger.exception("user_reminder: skip config %s on node %s", label, node_id)

    return sent
