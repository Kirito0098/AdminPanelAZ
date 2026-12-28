"""Unlock code lifecycle and redemption helpers."""

from __future__ import annotations

import json
import logging
import re
import secrets
import string
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    OpenVpnAccessPolicy,
    UnlockCode,
    UnlockCodeRedemption,
    User,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.services.shared_helpers import as_utc as _as_utc
from app.services.shared_helpers import normalize_client_name as _normalize_client_name
from app.services.access_policy import USER_LEVEL_BLOCK_REASONS
from app.services.access_until import _policy_service_for_node, _reconcile_access_until, get_access_until, set_access_until
from app.services.feature_guards import get_feature_service, module_disabled_message

logger = logging.getLogger(__name__)

_ALLOWED_PROTOCOLS = ("openvpn", "wireguard", "amneziawg2")
_PROTOCOL_VPN_TYPE = {
    "openvpn": VpnType.openvpn,
    "wireguard": VpnType.wireguard,
    "amneziawg2": VpnType.amneziawg2,
}
_CODE_CHARS = string.ascii_uppercase + string.digits
_CUSTOM_CODE_RE = re.compile(r"^[A-Z0-9-]+$")
_REDEEM_INVALID_MESSAGE = (
    "Неверный ключ. Проверьте, что скопировали его целиком: обычно он вида XXXX-XXXX-XXXX."
)
_REDEEM_REVOKED_MESSAGE = "Ключ отозван администратором — попросите новый."
_REDEEM_EXPIRED_MESSAGE = "Срок действия ключа истёк — попросите новый у администратора."
_REDEEM_LIMIT_MESSAGE = "Ключ уже активировали максимальное число раз — попросите новый."
_REDEEM_ALREADY_USED_MESSAGE = "Этот ключ вы уже активировали."
_REDEEM_CLIENT_NOT_ALLOWED_MESSAGE = (
    "Ключ выдан для другого конфига. Проверьте, тот ли конфиг продлеваете."
)
_REDEEM_PROTOCOL_MISMATCH_MESSAGE = (
    "Ключ не подходит к протоколам вашего конфига. Напишите администратору."
)
_REDEEM_TRAFFIC_LIMIT_MESSAGE = (
    "Исчерпан лимит трафика: ключ продлевает срок, но доступ не откроет. "
    "Ключ не использован, обратитесь к администратору."
)
_REDEEM_MANUAL_BLOCK_MESSAGE = (
    "Аккаунт заблокирован администратором — продление ключом недоступно. "
    "Напишите администратору."
)
_REDEEM_SUSPENDED_MESSAGE = (
    "Доступ приостановлен администратором. Сначала снимите приостановку — напишите администратору."
)
_REDEEM_GENERIC_ERROR_MESSAGE = (
    "Не удалось активировать ключ. Попробуйте ещё раз или напишите администратору."
)
_REDEEM_NOTHING_TO_EXTEND_MESSAGE = "Продлевать нечего: срок ваших конфигов не ограничен."
_REDEEM_WRONG_USER_MESSAGE = "Этот ключ выдан другому абоненту."
PUBLIC_REDEEM_PARTIAL_WARNING = (
    "Код активирован, но часть изменений не применилась — проверьте статус подключения"
)


def public_redeem_warnings(raw_warnings: object) -> list[str]:
    """User-facing redeem warnings without client names, node ids or raw errors."""
    if not raw_warnings:
        return []
    if isinstance(raw_warnings, (list, tuple, set)) and not any(raw_warnings):
        return []
    return [PUBLIC_REDEEM_PARTIAL_WARNING]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_db_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _normalize_code(code: str) -> str:
    return (code or "").strip().upper()


def _normalize_protocols(protocols: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in protocols:
        protocol = (raw or "").strip().lower()
        if not protocol:
            continue
        if protocol not in _ALLOWED_PROTOCOLS:
            raise ValueError(f"Unsupported protocol: {raw}")
        if protocol in seen:
            continue
        seen.add(protocol)
        normalized.append(protocol)
    if not normalized:
        raise ValueError("Specify at least one supported protocol")
    return normalized


def _validate_custom_code(code: str) -> str:
    normalized = _normalize_code(code)
    if not normalized:
        raise ValueError("Code cannot be empty")
    if not 8 <= len(normalized) <= 32:
        raise ValueError("Code must be between 8 and 32 characters")
    if not _CUSTOM_CODE_RE.fullmatch(normalized):
        raise ValueError("Code may contain only A-Z, 0-9, and hyphen")
    return normalized


def _parse_code_protocols(raw: str | None) -> list[str]:
    try:
        parsed = json.loads(raw or "[]")
    except ValueError as exc:
        raise ValueError("Invalid unlock code protocol payload") from exc
    if not isinstance(parsed, list):
        raise ValueError("Invalid unlock code protocol payload")
    return _normalize_protocols([str(item) for item in parsed])


def _normalize_allowed_client_names(names: list[str] | None) -> list[str]:
    if not names:
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in names:
        key = _normalize_client_name(str(raw))
        if not key or key in seen:
            continue
        if len(key) > 64:
            raise ValueError("Client name in allowlist is too long")
        seen.add(key)
        normalized.append(key)
    return normalized


def _parse_allowed_client_names(raw: str | None) -> list[str]:
    try:
        parsed = json.loads(raw or "[]")
    except ValueError as exc:
        raise ValueError("Invalid unlock code client allowlist payload") from exc
    if not isinstance(parsed, list):
        raise ValueError("Invalid unlock code client allowlist payload")
    return _normalize_allowed_client_names([str(item) for item in parsed])


def _serialize_redemption(row: UnlockCodeRedemption) -> dict:
    node = row.node if row.node_id is not None else None
    return {
        "id": row.id,
        "client_name": row.client_name,
        "node_id": row.node_id,
        "node_name": node.name if node is not None else None,
        "redeemed_at": _as_utc(row.redeemed_at).isoformat() if row.redeemed_at else None,
    }


def _serialize_code(code: UnlockCode, *, target_user_name: str | None = None) -> dict:
    redemptions = sorted(code.redemptions, key=lambda item: item.id, reverse=True)
    redemption_count = code.redemption_count
    max_redemptions = code.max_redemptions
    exhausted = redemption_count >= max_redemptions
    return {
        "id": code.id,
        "code": code.code,
        "grant_days": code.grant_days,
        "protocols": _parse_code_protocols(code.protocols),
        "mode": code.mode,
        "max_redemptions": max_redemptions,
        "redemption_count": redemption_count,
        "exhausted": exhausted,
        "allowed_client_names": _parse_allowed_client_names(code.allowed_client_names),
        "target_user_id": code.target_user_id,
        "target_user_name": target_user_name,
        "comment": code.comment,
        "redemptions": [_serialize_redemption(item) for item in redemptions],
        "code_expires_at": _as_utc(code.code_expires_at).isoformat() if code.code_expires_at else None,
        "created_by_user_id": code.created_by_user_id,
        "created_at": _as_utc(code.created_at).isoformat() if code.created_at else None,
        "revoked_at": _as_utc(code.revoked_at).isoformat() if code.revoked_at else None,
    }


def serialize_unlock_code(code: UnlockCode, *, target_user_name: str | None = None) -> dict:
    return _serialize_code(code, target_user_name=target_user_name)


def generate_code_value() -> str:
    parts = [
        "".join(secrets.choice(_CODE_CHARS) for _ in range(4)),
        "".join(secrets.choice(_CODE_CHARS) for _ in range(4)),
        "".join(secrets.choice(_CODE_CHARS) for _ in range(4)),
    ]
    return "-".join(parts)


def create_unlock_code(
    db: Session,
    *,
    grant_days: int,
    protocols: list[str],
    mode: str,
    max_redemptions: int,
    code_expires_at: datetime | None,
    creator: User | None,
    code: str | None = None,
    allowed_client_names: list[str] | None = None,
    target_user_id: int | None = None,
    comment: str | None = None,
) -> UnlockCode:
    if int(grant_days) < 1:
        raise ValueError("grant_days must be at least 1")

    normalized_mode = (mode or "").strip().lower()
    if normalized_mode not in {"single", "multi"}:
        raise ValueError("mode must be 'single' or 'multi'")

    if normalized_mode == "single" and int(max_redemptions) != 1:
        raise ValueError("single mode requires max_redemptions=1")
    if int(max_redemptions) < 1:
        raise ValueError("max_redemptions must be at least 1")

    expires_at = _to_db_datetime(code_expires_at)
    if expires_at is not None and expires_at <= _to_db_datetime(_now()):
        raise ValueError("Срок жизни кода должен быть в будущем")

    normalized_protocols = _normalize_protocols(protocols)
    normalized_clients = _normalize_allowed_client_names(allowed_client_names)
    if target_user_id is not None:
        if db.get(User, int(target_user_id)) is None:
            raise ValueError("Абонент не найден")
        if normalized_clients:
            raise ValueError("Нельзя совмещать привязку к абоненту и список клиентов")
        if normalized_mode != "single" or int(max_redemptions) != 1:
            raise ValueError("Ключ для абонента создаётся в режиме single")
    code_value = _validate_custom_code(code) if code is not None and _normalize_code(code) else ""
    if not code_value:
        for _ in range(32):
            candidate = generate_code_value()
            if db.query(UnlockCode.id).filter(UnlockCode.code == candidate).first() is None:
                code_value = candidate
                break
        if not code_value:
            raise ValueError("Could not generate a unique unlock code")
    elif db.query(UnlockCode.id).filter(UnlockCode.code == code_value).first() is not None:
        raise ValueError("Code already exists")

    row = UnlockCode(
        code=code_value,
        grant_days=int(grant_days),
        protocols=json.dumps(normalized_protocols, ensure_ascii=False),
        mode=normalized_mode,
        max_redemptions=int(max_redemptions),
        redemption_count=0,
        allowed_client_names=json.dumps(normalized_clients, ensure_ascii=False),
        target_user_id=int(target_user_id) if target_user_id is not None else None,
        code_expires_at=expires_at,
        created_by_user_id=creator.id if creator is not None else None,
        comment=(comment or "").strip() or None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def revoke_unlock_code(db: Session, code_id: int) -> None:
    row = db.get(UnlockCode, code_id)
    if row is None:
        raise ValueError("Unlock code not found")
    if row.revoked_at is None:
        row.revoked_at = _to_db_datetime(_now())
        db.commit()


def revoke_user_bound_unlock_codes(db: Session, user_id: int, *, commit: bool = False) -> int:
    """Отозвать невыкупленные ключи абонента (вызывается при удалении абонента)."""
    rows = (
        db.query(UnlockCode)
        .filter(
            UnlockCode.target_user_id == user_id,
            UnlockCode.revoked_at.is_(None),
            UnlockCode.redemption_count == 0,
        )
        .all()
    )
    now_db = _to_db_datetime(_now())
    for row in rows:
        row.revoked_at = now_db
        db.add(row)
    if commit:
        db.commit()
    return len(rows)


def list_unlock_codes(
    db: Session,
    *,
    include_revoked: bool = False,
    comment_query: str | None = None,
    limit: int | None = None,
) -> list[dict]:
    query = db.query(UnlockCode).options(
        joinedload(UnlockCode.redemptions).joinedload(UnlockCodeRedemption.node)
    )
    if not include_revoked:
        query = query.filter(UnlockCode.revoked_at.is_(None))
    if comment_query:
        needle = comment_query.strip().casefold()
        if needle:
            # SQLite ILIKE is ASCII-only; casefold the needle in Python and match
            # against lower(column) so Latin is case-insensitive; Cyrillic comments
            # are typically stored lowercase and match the casefolded needle.
            query = query.filter(func.lower(UnlockCode.comment).like(f"%{needle}%"))
    query = query.order_by(UnlockCode.created_at.desc(), UnlockCode.id.desc())
    if limit is not None:
        query = query.limit(limit)
    rows = query.all()
    target_ids = {row.target_user_id for row in rows if row.target_user_id is not None}
    target_names: dict[int, str] = {}
    if target_ids:
        target_names = dict(
            db.query(User.id, User.username).filter(User.id.in_(target_ids)).all()
        )
    return [
        _serialize_code(row, target_user_name=target_names.get(row.target_user_id))
        for row in rows
    ]


def _policy_rows_for_client(db: Session, node_id: int, client_name: str) -> dict[str, object | None]:
    return {
        "openvpn": (
            db.query(OpenVpnAccessPolicy)
            .filter(OpenVpnAccessPolicy.node_id == node_id, OpenVpnAccessPolicy.client_name == client_name)
            .first()
        ),
        "wireguard": (
            db.query(WgAccessPolicy)
            .filter(WgAccessPolicy.node_id == node_id, WgAccessPolicy.client_name == client_name)
            .first()
        ),
        "amneziawg2": (
            db.query(AmneziaWg2AccessPolicy)
            .filter(AmneziaWg2AccessPolicy.node_id == node_id, AmneziaWg2AccessPolicy.client_name == client_name)
            .first()
        ),
    }


def _client_config_name_and_protocols(db: Session, node_id: int, client_name: str) -> tuple[str, set[str]]:
    client_key = _normalize_client_name(client_name)
    rows = (
        db.query(VpnConfig.client_name, VpnConfig.vpn_type)
        .filter(
            VpnConfig.node_id == node_id,
            func.lower(VpnConfig.client_name) == client_key,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .all()
    )
    if not rows:
        canonical_name = client_key
        protocols: set[str] = set()
        openvpn_row = (
            db.query(OpenVpnAccessPolicy.client_name)
            .filter(OpenVpnAccessPolicy.node_id == node_id, func.lower(OpenVpnAccessPolicy.client_name) == client_key)
            .first()
        )
        if openvpn_row is not None:
            canonical_name = str(openvpn_row[0] or "").strip() or canonical_name
            protocols.add("openvpn")
        if (
            db.query(WgAccessPolicy.client_name)
            .filter(WgAccessPolicy.node_id == node_id, func.lower(WgAccessPolicy.client_name) == client_key)
            .first()
            is not None
        ):
            protocols.add("wireguard")
        if (
            db.query(AmneziaWg2AccessPolicy.client_name)
            .filter(AmneziaWg2AccessPolicy.node_id == node_id, func.lower(AmneziaWg2AccessPolicy.client_name) == client_key)
            .first()
            is not None
        ):
            protocols.add("amneziawg2")
        return canonical_name, protocols
    canonical_name = str(rows[0][0] or "").strip()
    protocols = {
        str(vpn_type.value if hasattr(vpn_type, "value") else vpn_type).lower()
        for (_name, vpn_type) in rows
    }
    return canonical_name, protocols


def _owner_user_id_for_client(db: Session, node_id: int, client_name: str) -> int | None:
    """Владелец клиента на узле: нужен, чтобы проверить абонентский ключ в портале клиента."""
    client_key = _normalize_client_name(client_name)
    row = (
        db.query(VpnConfig.owner_id)
        .filter(
            VpnConfig.node_id == node_id,
            func.lower(VpnConfig.client_name) == client_key,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .first()
    )
    if row is None or row[0] is None:
        return None
    return int(row[0])


def _vpn_config_client_name_for_protocol(
    db: Session,
    *,
    node_id: int,
    client_key: str,
    protocol: str,
) -> str | None:
    vpn_type = _PROTOCOL_VPN_TYPE.get(protocol)
    if vpn_type is None:
        return None
    row = (
        db.query(VpnConfig.client_name)
        .filter(
            VpnConfig.node_id == node_id,
            VpnConfig.vpn_type == vpn_type,
            VpnConfig.ha_primary_config_id.is_(None),
            func.lower(VpnConfig.client_name) == client_key,
        )
        .first()
    )
    if row is None:
        return None
    return str(row[0] or "").strip() or None


def _replicate_redeemed_access_until(
    db: Session,
    *,
    node_id: int,
    client_key: str,
    granted_until_by_protocol: dict[str, datetime],
) -> None:
    """Best-effort HA policy sync after portal redeem (same op as admin PATCH)."""
    from app.services.node_sync.policy_sync import maybe_replicate_policy_op

    for protocol, access_until in granted_until_by_protocol.items():
        vpn_type = _PROTOCOL_VPN_TYPE.get(protocol)
        if vpn_type is None or access_until is None:
            continue
        config_client_name = _vpn_config_client_name_for_protocol(
            db,
            node_id=node_id,
            client_key=client_key,
            protocol=protocol,
        )
        if not config_client_name:
            continue
        try:
            maybe_replicate_policy_op(
                db,
                node_id=node_id,
                client_name=config_client_name,
                vpn_type=vpn_type,
                op="set_access_until",
                actor="unlock_codes",
                access_until=access_until,
            )
        except Exception:
            logger.warning(
                "HA replicate access_until after unlock redeem failed protocol=%s node_id=%s client=%s",
                protocol,
                node_id,
                config_client_name,
                exc_info=True,
            )


def _clear_policy_block(row, *, actor: str) -> None:
    reason = (row.block_reason or "").strip().lower()
    # Unlock redeem extends access_until; it must never lift an admin-imposed ban.
    # Check the permanent flag even if reconcile rewrote block_reason to access_expired.
    if row.is_permanent_blocked:
        return
    # A new term does not lift an exhausted traffic limit either.
    if reason in ("manual_permanent", "manual_temp", "traffic_limit", "user_traffic_limit"):
        return
    row.is_temp_blocked = False
    row.is_permanent_blocked = False
    row.block_reason = None
    row.block_started_at = None
    row.block_days = None
    row.block_until = None
    row.updated_by = actor


def _is_manual_admin_block(row) -> bool:
    if row is None:
        return False
    reason = (row.block_reason or "").strip().lower()
    if reason in {"manual_permanent", "manual_temp", "user_suspended"}:
        return True
    if reason in USER_LEVEL_BLOCK_REASONS:
        # user_traffic_limit — не админский бан: owner продлевает через ключ продления,
        # хук продления (on_user_access_extended) снимает блок и сбрасывает счётчик.
        # user_suspended обработан выше — такая активация запрещена.
        return reason == "user_suspended"
    if row.is_permanent_blocked:
        # user_traffic_limit и per-config traffic_limit — это не админский бан:
        # owner-код может продлить через них, а хук продления снимет user_traffic_limit.
        # access_expired и прочие permanent остаются «ручными» — отказ без изменений.
        return reason not in {"user_traffic_limit", "traffic_limit"}
    if row.is_temp_blocked and reason.startswith("manual"):
        return True
    return False


def _redeem_block_message(rows) -> str | None:
    """Сообщение об отказе по блокировке (None — активация разрешена).

    Приостановка администратором (``user_suspended``) отличается от прочих
    ручных блокировок — для неё свой текст.
    """
    rows = [row for row in rows if row is not None]
    for row in rows:
        if (row.block_reason or "").strip().lower() == "user_suspended":
            return _REDEEM_SUSPENDED_MESSAGE
    for row in rows:
        if _is_manual_admin_block(row):
            return _REDEEM_MANUAL_BLOCK_MESSAGE
    return None


def _stays_closed_by_traffic(db: Session, policy_rows: dict, protocols: list[str], owner: User | None) -> bool:
    """True if a new term would not open anything: the traffic limit keeps every client closed."""
    # Extending the owner resets the owner's own counter, a client extension does not.
    closing = {"traffic_limit"} if owner is not None else {"traffic_limit", "user_traffic_limit"}
    rows = [policy_rows.get(protocol) for protocol in protocols]
    if owner is not None:
        rows = []
        for config in db.query(VpnConfig).filter(
            VpnConfig.owner_id == owner.id, VpnConfig.ha_primary_config_id.is_(None)
        ):
            protocol = config.vpn_type.value
            name = config.client_name if protocol == "openvpn" else config.client_name.lower()
            rows.append(_policy_rows_for_client(db, config.node_id, name)[protocol])
    return bool(rows) and all(row is not None and (row.block_reason or "") in closing for row in rows)


def _require_unlock_codes_enabled() -> None:
    if not get_feature_service().is_enabled("unlock_codes"):
        raise ValueError(module_disabled_message("unlock_codes"))


def _is_duplicate_redemption_error(exc: IntegrityError) -> bool:
    message = str(getattr(exc, "orig", exc)).lower()
    return (
        "uq_unlock_code_redemptions_code_user" in message
        or "uq_unlock_code_redemptions_code_client_node_orphan" in message
        or "uq_unlock_code_redemptions_code_client_node" in message
        or "uq_unlock_code_redemptions_code_client" in message
        or (
            "unlock_code_redemptions" in message
            and "code_id" in message
            and "user_id" in message
            and "unique" in message
        )
        or (
            "unlock_code_redemptions" in message
            and "code_id" in message
            and "client_name" in message
            and "unique" in message
        )
    )


def _notify_unlock_redeemed(
    db: Session, *, user_id: int | None, client_name: str, code: str, grant_days: int
) -> None:
    """Белл + Telegram: абонент активировал ключ продления. Продление не роняет."""
    try:
        from app.services.admin_notify import admin_notify_service

        user = db.get(User, user_id) if user_id is not None else None
        admin_notify_service.send(
            db,
            "unlock_redeem",
            actor_username=user.username if user is not None else client_name,
            target_name=code,
            target_type=f"{grant_days} дн.",
        )
    except Exception:  # noqa: BLE001 — уведомление не должно ломать выдачу доступа
        logger.warning("unlock redeem notify failed", exc_info=True)


def redeem_unlock_code(
    db: Session,
    *,
    code: str,
    client_name: str,
    node_id: int,
    user_id: int | None = None,
) -> dict:
    """Redeem ``code`` for one client (client portal) or for the user ``user_id`` (user portal).

    Without ``user_id`` only this client is extended, even if it has an owner.
    """
    _require_unlock_codes_enabled()
    normalized_code = _normalize_code(code)
    client_key = _normalize_client_name(client_name)
    now = _now()
    now_db = _to_db_datetime(now)
    node = db.get(Node, node_id)
    if node is None:
        raise ValueError("Узел не найден")

    policy_service = _policy_service_for_node(db, node)
    canonical_client_name = client_key
    access_until_by_protocol: dict[str, str | None] = {}
    protocols_applied: list[str] = []
    grant_days = 0
    granted_until_by_protocol: dict[str, datetime] = {}
    owner_user: User | None = None
    user_subscription = None
    user_changes: list = []
    try:
        row = db.query(UnlockCode).filter(UnlockCode.code == normalized_code).first()
        if row is None:
            raise ValueError(_REDEEM_INVALID_MESSAGE)
        if row.revoked_at is not None:
            raise ValueError(_REDEEM_REVOKED_MESSAGE)
        if row.code_expires_at is not None and _as_utc(row.code_expires_at) <= now:
            raise ValueError(_REDEEM_EXPIRED_MESSAGE)

        allowed_clients = _parse_allowed_client_names(row.allowed_client_names)
        if row.target_user_id is not None:
            # Ключ выдан конкретному абоненту: активировать может только он.
            redeemer_id = (
                user_id if user_id is not None else _owner_user_id_for_client(db, node_id, client_key)
            )
            if redeemer_id != row.target_user_id:
                raise ValueError(_REDEEM_WRONG_USER_MESSAGE)
            user_id = row.target_user_id
            allowed_clients = []
        elif allowed_clients and client_key not in allowed_clients:
            raise ValueError(_REDEEM_CLIENT_NOT_ALLOWED_MESSAGE)

        canonical_client_name, client_protocols = _client_config_name_and_protocols(db, node_id, client_key)
        if user_id is not None:
            owner_user = db.get(User, user_id)
            if owner_user is None:
                raise ValueError(_REDEEM_GENERIC_ERROR_MESSAGE)
        duplicate_query = db.query(UnlockCodeRedemption.id).filter(UnlockCodeRedemption.code_id == row.id)
        if owner_user is not None:
            duplicate_query = duplicate_query.filter(UnlockCodeRedemption.user_id == owner_user.id)
        else:
            duplicate_query = duplicate_query.filter(
                UnlockCodeRedemption.client_name == client_key,
                UnlockCodeRedemption.node_id == node_id,
                UnlockCodeRedemption.user_id.is_(None),
            )
        if duplicate_query.first() is not None:
            raise ValueError(_REDEEM_ALREADY_USED_MESSAGE)

        code_protocols = _parse_code_protocols(row.protocols)
        # Client-bound codes extend the whole profile (all protocols the client has on this node).
        # Unrestricted codes still apply only the protocols stored on the code.
        if allowed_clients or row.target_user_id is not None:
            protocols_applied = [protocol for protocol in ("openvpn", "wireguard", "amneziawg2") if protocol in client_protocols]
        else:
            protocols_applied = [protocol for protocol in code_protocols if protocol in client_protocols]
        if not protocols_applied:
            raise ValueError(_REDEEM_PROTOCOL_MISMATCH_MESSAGE)

        policy_rows = {
            "openvpn": _policy_rows_for_client(db, node_id, canonical_client_name)["openvpn"],
            "wireguard": _policy_rows_for_client(db, node_id, canonical_client_name.lower())["wireguard"],
            "amneziawg2": _policy_rows_for_client(db, node_id, canonical_client_name.lower())["amneziawg2"],
        }
        block_message = _redeem_block_message(
            policy_rows.get(protocol) for protocol in protocols_applied
        )
        if block_message is not None:
            raise ValueError(block_message)

        if _stays_closed_by_traffic(db, policy_rows, protocols_applied, owner_user):
            raise ValueError(_REDEEM_TRAFFIC_LIMIT_MESSAGE)

        # Atomic slot reservation — works on SQLite (page write lock) and Postgres.
        reserved = db.execute(
            text(
                """
                UPDATE unlock_codes
                SET redemption_count = redemption_count + 1
                WHERE id = :id
                  AND revoked_at IS NULL
                  AND redemption_count < max_redemptions
                  AND (code_expires_at IS NULL OR code_expires_at > :now)
                """
            ),
            {"id": row.id, "now": now_db},
        )
        if reserved.rowcount != 1:
            db.refresh(row)
            if row.revoked_at is not None:
                raise ValueError(_REDEEM_REVOKED_MESSAGE)
            if row.code_expires_at is not None and _as_utc(row.code_expires_at) <= now:
                raise ValueError(_REDEEM_EXPIRED_MESSAGE)
            raise ValueError(_REDEEM_LIMIT_MESSAGE)

        grant_days = row.grant_days
        grant_until_base = now
        granted_until_by_protocol = {}
        previous_access_until: datetime | None = None
        if owner_user is not None:
            from app.services import user_subscription as user_subscription

            previous_access_until = user_subscription.get_user_access_until(owner_user)
            user_access_until, user_changes = user_subscription.extend_owned_clients_for_redeem(
                db,
                owner_user,
                now=grant_until_base,
                days=grant_days,
                protocols=set(_ALLOWED_PROTOCOLS) if (allowed_clients or row.target_user_id is not None) else set(code_protocols),
                actor="unlock_codes",
                client_names=set(allowed_clients) if allowed_clients else None,
            )
            if user_access_until is None and not user_changes:
                raise ValueError(_REDEEM_NOTHING_TO_EXTEND_MESSAGE)
            for protocol in protocols_applied:
                policy_client_name = canonical_client_name if protocol == "openvpn" else canonical_client_name.lower()
                client_until = _as_utc(get_access_until(db, protocol, node_id, policy_client_name))
                access_until_by_protocol[protocol] = client_until.isoformat() if client_until else None
        else:
            profile_grant_until: datetime | None = None
            if allowed_clients:
                # One shared profile deadline: extend from the earliest current access (portal "Истекает").
                current_values = []
                for protocol in protocols_applied:
                    policy_client_name = (
                        canonical_client_name if protocol == "openvpn" else canonical_client_name.lower()
                    )
                    current_values.append(_as_utc(get_access_until(db, protocol, node_id, policy_client_name)))
                present = [value for value in current_values if value is not None]
                profile_base = min(present) if present else grant_until_base
                profile_grant_until = max(grant_until_base, profile_base) + timedelta(days=grant_days)

            for protocol in protocols_applied:
                policy_client_name = canonical_client_name if protocol == "openvpn" else canonical_client_name.lower()
                if profile_grant_until is not None:
                    grant_until = profile_grant_until
                else:
                    current = get_access_until(db, protocol, node_id, policy_client_name)
                    current_utc = _as_utc(current)
                    grant_until = max(grant_until_base, current_utc or grant_until_base) + timedelta(days=grant_days)

                policy_row = policy_rows[protocol]
                if policy_row is not None:
                    _clear_policy_block(policy_row, actor="unlock_codes")

                result = set_access_until(
                    db,
                    protocol,
                    node_id,
                    policy_client_name,
                    grant_until,
                    actor="unlock_codes",
                    commit=False,
                )
                granted_until_by_protocol[protocol] = grant_until
                access_until_by_protocol[protocol] = result.get("access_until") or grant_until.isoformat()

        redemption = UnlockCodeRedemption(
            code_id=row.id,
            user_id=owner_user.id if owner_user is not None else None,
            client_name=client_key,
            node_id=node_id,
        )
        db.add(redemption)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _is_duplicate_redemption_error(exc):
            raise ValueError(_REDEEM_ALREADY_USED_MESSAGE) from exc
        raise ValueError(_REDEEM_GENERIC_ERROR_MESSAGE) from exc
    except Exception:
        db.rollback()
        raise

    if owner_user is not None and user_subscription is not None:
        reconcile = {"synced": 0, "reconcile_errors": [], "warning": None}
        warnings: list[str] = []
        try:
            reconcile = user_subscription.reconcile_owned_clients_access_until(db, owner_user)
        except Exception as exc:  # noqa: BLE001 — код уже списан, ошибка reconcile не должна ронять ответ
            logger.warning(
                "unlock redeem owner reconcile failed user_id=%s: %s",
                owner_user.id,
                exc,
                exc_info=True,
            )
            reconcile = {
                "synced": 0,
                "reconcile_errors": [{"error": str(exc)}],
                "warning": f"Каскад срока подписки частично выполнен — reconcile: {exc}",
            }
        if reconcile.get("warning"):
            warnings.append(str(reconcile["warning"]))
        replicate_errors: list[dict] = []
        try:
            replicate_errors = user_subscription.replicate_access_until_changes(
                db, user_changes, actor="unlock_codes"
            )
        except Exception as exc:  # noqa: BLE001 — HA-репликация best-effort после коммита
            logger.warning(
                "unlock redeem owner HA replicate failed user_id=%s: %s",
                owner_user.id,
                exc,
                exc_info=True,
            )
            replicate_errors = [{"error": str(exc)}]
        if replicate_errors:
            warning = user_subscription._format_cascade_warning(
                reconcile_errors=list(reconcile.get("reconcile_errors") or []),
                replicate_errors=replicate_errors,
            )
            if warning and warning not in warnings:
                warnings.append(warning)
        # Task 7: owner redeem is an extension — reset traffic counter, lift
        # user_traffic_limit, auto-apply creations, notify owner.
        from app.services.user_access_extend import on_user_access_extended

        owned = (
            db.query(VpnConfig)
            .filter(
                VpnConfig.owner_id == owner_user.id,
                VpnConfig.ha_primary_config_id.is_(None),
            )
            .all()
        )
        try:
            on_user_access_extended(
                db,
                owner_user,
                actor="unlock_codes",
                previous_access_until=previous_access_until,
                configs_were_kept=len(owned) > 0,
            )
        except Exception as exc:  # noqa: BLE001 — побочный хук после коммита кода не должен ронять ответ
            logger.warning(
                "unlock redeem owner extension hook failed user_id=%s: %s",
                owner_user.id,
                exc,
                exc_info=True,
            )
            warnings.append(f"Продление оформлено, но хук после продления не выполнен: {exc}")
    else:
        warnings = []

    if owner_user is None:
        for protocol in protocols_applied:
            policy_client_name = canonical_client_name if protocol == "openvpn" else canonical_client_name.lower()
            try:
                _reconcile_access_until(policy_service, protocol, policy_client_name)
            except Exception as exc:  # noqa: BLE001 — код уже списан, ошибка узла не должна ронять ответ
                logger.warning(
                    "unlock redeem reconcile failed protocol=%s node_id=%s client=%s: %s",
                    protocol,
                    node_id,
                    policy_client_name,
                    exc,
                    exc_info=True,
                )
                warnings.append(
                    f"Не удалось применить политику доступа на узле ({protocol}): {exc}"
                )

    _replicate_redeemed_access_until(
        db,
        node_id=node_id,
        client_key=client_key,
        granted_until_by_protocol=granted_until_by_protocol,
    )
    if warnings:
        logger.warning(
            "unlock redeem partial failure node_id=%s client=%s owner_id=%s details=%s",
            node_id,
            client_key,
            owner_user.id if owner_user is not None else None,
            " | ".join(str(warning) for warning in warnings),
        )

    return {
        "grant_days": grant_days,
        "protocols_applied": protocols_applied,
        "access_until_by_protocol": access_until_by_protocol,
        "warnings": warnings,
    }


def redeem_unlock_code_for_user(db: Session, *, code: str, user: User) -> dict:
    """Owner-scope redeem: try every owned primary config until one fits the code."""
    configs = (
        db.query(VpnConfig)
        .filter(VpnConfig.owner_id == user.id, VpnConfig.ha_primary_config_id.is_(None))
        .order_by(VpnConfig.node_id.asc(), VpnConfig.client_name.asc(), VpnConfig.id.asc())
        .all()
    )
    if not configs:
        raise ValueError("Нет конфигураций для продления — обратитесь к администратору")
    retryable_messages = {
        _REDEEM_CLIENT_NOT_ALLOWED_MESSAGE,
        _REDEEM_PROTOCOL_MISMATCH_MESSAGE,
        _REDEEM_MANUAL_BLOCK_MESSAGE,
    }
    last_retryable_error: str | None = None
    for config in configs:
        try:
            result = redeem_unlock_code(
                db,
                code=code,
                client_name=config.client_name,
                node_id=config.node_id,
                user_id=user.id,
            )
        except ValueError as exc:
            if str(exc) in retryable_messages:
                last_retryable_error = str(exc)
                continue
            raise
        _notify_unlock_redeemed(
            db,
            user_id=user.id,
            client_name=config.client_name,
            code=code,
            grant_days=int(result.get("grant_days") or 0),
        )
        result["warnings"] = public_redeem_warnings(result.get("warnings"))
        return result
    raise ValueError(
        last_retryable_error or "Нет конфигураций для продления — обратитесь к администратору"
    )
