from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session

from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    OpenVpnAccessPolicy,
    User,
    UserRole,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.services.access_policy import is_technical_deadline
from app.services.access_until import (
    _policy_service_for_node,
    _reconcile_access_until,
    _row_access_until,
    set_access_until,
    write_access_until,
)
from app.services.shared_helpers import as_utc as _as_utc
from app.services.unlock_codes import _is_manual_admin_block

logger = logging.getLogger(__name__)

# Верхняя граница срока доступа: 10 лет (максимальный срок сертификата OpenVPN).
MAX_ACCESS_TERM_DAYS = 3650

_VPN_PROTOCOLS = {
    VpnType.openvpn: "openvpn",
    VpnType.wireguard: "wireguard",
    VpnType.amneziawg2: "amneziawg2",
}
_PROTOCOL_VPN_TYPE = {protocol: vpn_type for vpn_type, protocol in _VPN_PROTOCOLS.items()}


def _to_db_datetime(dt: datetime | None) -> datetime | None:
    value = _as_utc(dt)
    if value is None:
        return None
    return value.replace(tzinfo=None)


def normalize_access_until(value: datetime | None) -> datetime | None:
    """UTC-normalized deadline so equal moments compare equal regardless of tzinfo."""
    return _as_utc(value)


_END_OF_DAY = time(23, 59, 59, 999999)


def resolve_access_until_input(
    value: datetime | date | None, tz_name: str | None
) -> datetime | None:
    """Turn a request value into the naive-UTC access deadline.

    A bare calendar date (old panel builds, CLI, bot) means the end of that day in the
    panel timezone: the panel maps the stored moment back to the same day, so loading
    and saving a date without edits does not move the deadline. Explicit datetimes are
    already unambiguous and only get normalized to UTC.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        deadline = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    else:
        try:
            tz = ZoneInfo(tz_name) if tz_name else timezone.utc
        except (ZoneInfoNotFoundError, ValueError):
            tz = timezone.utc
        deadline = datetime.combine(value, _END_OF_DAY, tzinfo=tz)
    return deadline.astimezone(timezone.utc).replace(tzinfo=None)


def get_user_access_until(user: User) -> datetime | None:
    return _as_utc(getattr(user, "access_until", None))


def admin_config_access_term(config: VpnConfig) -> datetime:
    """Срок блокировки для конфигов самого админа.

    Админ не продлевает свои конфиги, поэтому берём максимальный срок
    сертификата (notAfter), TTL AWG2 или 10 лет по умолчанию.
    """
    if config.vpn_type == VpnType.openvpn and config.cert_expires_at is not None:
        value = _as_utc(config.cert_expires_at)
        if value is not None:
            return value
    if config.expires_at is not None:
        value = _as_utc(config.expires_at)
        if value is not None:
            return value
    return datetime.now(timezone.utc) + timedelta(days=MAX_ACCESS_TERM_DAYS)


def user_subscription_expired(user: User, *, now: datetime | None = None) -> bool:
    deadline = get_user_access_until(user)
    if deadline is None:
        return False
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return deadline <= current


def _policy_model(protocol: str):
    if protocol == "openvpn":
        return OpenVpnAccessPolicy
    if protocol == "wireguard":
        return WgAccessPolicy
    if protocol == "amneziawg2":
        return AmneziaWg2AccessPolicy
    raise ValueError(f"Unsupported protocol: {protocol}")


def _policy_client_name(protocol: str, client_name: str) -> str:
    normalized = (client_name or "").strip()
    if protocol == "openvpn":
        return normalized
    return normalized.lower()


def _owned_configs(db: Session, user_id: int) -> list[VpnConfig]:
    return (
        db.query(VpnConfig)
        .filter(
            VpnConfig.owner_id == user_id,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .order_by(VpnConfig.node_id.asc(), VpnConfig.client_name.asc(), VpnConfig.vpn_type.asc())
        .all()
    )


def _policy_row(db: Session, *, protocol: str, node_id: int, client_name: str):
    model = _policy_model(protocol)
    return (
        db.query(model)
        .filter_by(node_id=node_id, client_name=_policy_client_name(protocol, client_name))
        .first()
    )


def client_access_conflicts_with_owner(
    *,
    owner: User | None,
    client_access_until: datetime | None,
) -> bool:
    if owner is None:
        return False
    user_until = get_user_access_until(owner)
    if user_until is None:
        return False
    return _as_utc(client_access_until) != user_until


def list_owned_client_targets(db: Session, user_id: int) -> list[tuple[int, str]]:
    targets: list[tuple[int, str]] = []
    seen: set[tuple[int, str]] = set()
    for config in _owned_configs(db, user_id):
        target = (config.node_id, config.client_name)
        if target in seen:
            continue
        seen.add(target)
        targets.append(target)
    return targets


def _reconcile_owned_client_queue(db: Session, queued: list[tuple[int, str, str]]) -> dict:
    """Reconcile each queued policy target; isolate adapter failures per target (I9)."""
    services: dict[int, object] = {}
    synced = 0
    errors: list[dict] = []

    for node_id, protocol, client_name in queued:
        try:
            service = services.get(node_id)
            if service is None:
                node = db.get(Node, node_id)
                if node is None:
                    errors.append(
                        {
                            "node_id": node_id,
                            "protocol": protocol,
                            "client_name": client_name,
                            "error": "Узел не найден",
                        }
                    )
                    continue
                service = _policy_service_for_node(db, node)
                services[node_id] = service
            _reconcile_access_until(service, protocol, client_name)
            synced += 1
        except Exception as exc:
            logger.warning(
                "subscription cascade reconcile failed node_id=%s protocol=%s client=%s: %s",
                node_id,
                protocol,
                client_name,
                exc,
                exc_info=True,
            )
            errors.append(
                {
                    "node_id": node_id,
                    "protocol": protocol,
                    "client_name": client_name,
                    "error": str(exc),
                }
            )

    return {"synced": synced, "errors": errors}


def _replicate_access_until_queue(
    db: Session,
    *,
    queued_configs: list[tuple[int, str, str, VpnType]],
    access_until: datetime | None,
    actor: str,
) -> list[dict]:
    """Best-effort HA policy sync for cascade writes (I8).

    ``queued_configs`` items are ``(node_id, protocol, vpn_config_client_name, vpn_type)``.
    """
    from app.services.node_sync.policy_sync import maybe_replicate_policy_op

    errors: list[dict] = []
    for node_id, protocol, client_name, vpn_type in queued_configs:
        try:
            result = maybe_replicate_policy_op(
                db,
                node_id=node_id,
                client_name=client_name,
                vpn_type=vpn_type,
                op="set_access_until",
                actor=actor,
                access_until=access_until,
            )
            if isinstance(result, dict):
                errors.extend(
                    {
                        "node_id": replica_error.get("node_id"),
                        "protocol": protocol,
                        "client_name": client_name,
                        "error": replica_error.get("error"),
                    }
                    for replica_error in result.get("errors") or []
                )
        except Exception as exc:
            logger.warning(
                "HA replicate access_until after subscription cascade failed "
                "protocol=%s node_id=%s client=%s: %s",
                protocol,
                node_id,
                client_name,
                exc,
                exc_info=True,
            )
            errors.append(
                {
                    "node_id": node_id,
                    "protocol": protocol,
                    "client_name": client_name,
                    "error": str(exc),
                }
            )
    return errors


def _format_cascade_warning(*, reconcile_errors: list[dict], replicate_errors: list[dict]) -> str | None:
    parts: list[str] = []
    if reconcile_errors:
        sample = reconcile_errors[0]
        parts.append(
            f"reconcile: {len(reconcile_errors)} сбой(ев), "
            f"первый {sample.get('client_name')}@{sample.get('node_id')}: {sample.get('error')}"
        )
    if replicate_errors:
        sample = replicate_errors[0]
        parts.append(
            f"HA: {len(replicate_errors)} сбой(ев), "
            f"первый {sample.get('client_name')}@{sample.get('node_id')}: {sample.get('error')}"
        )
    if not parts:
        return None
    return "Каскад срока подписки частично выполнен — " + "; ".join(parts)


def apply_owner_access_until_to_config(
    db: Session,
    config: VpnConfig,
    *,
    actor: str,
    commit: bool = True,
    replicate: bool = True,
) -> dict:
    """I7: after creating a VPN profile, stamp owner ``access_until`` onto its policy."""
    if not config.owner_id:
        return {"applied": False, "reason": "no_owner"}
    # Prefer query() over Session.get — unit tests use lightweight FakeDb stubs.
    owner = db.query(User).filter(User.id == config.owner_id).first()
    if owner is None:
        return {"applied": False, "reason": "no_owner"}
    access_until = get_user_access_until(owner)
    if access_until is None:
        if owner.role != UserRole.admin:
            return {"applied": False, "reason": "owner_unlimited"}
        # Конфиги админа не продлеваются: сроком блокировки служит срок
        # сертификата (до 10 лет), а не «бесконечность».
        access_until = admin_config_access_term(config)
    protocol = _VPN_PROTOCOLS.get(config.vpn_type)
    if protocol is None:
        return {"applied": False, "reason": "unsupported_vpn_type"}

    policy_client = _policy_client_name(protocol, config.client_name)
    set_access_until(
        db,
        protocol,
        config.node_id,
        policy_client,
        access_until,
        actor=actor,
        commit=False,
    )
    if commit:
        db.commit()
    else:
        db.flush()

    reconcile = {"synced": 0, "errors": []}
    if commit:
        reconcile = _reconcile_owned_client_queue(db, [(config.node_id, protocol, policy_client)])

    replicate_errors: list[dict] = []
    if commit and replicate:
        replicate_errors = _replicate_access_until_queue(
            db,
            queued_configs=[(config.node_id, protocol, config.client_name, config.vpn_type)],
            access_until=access_until,
            actor=actor,
        )

    return {
        "applied": True,
        "access_until": access_until.isoformat(),
        "synced": reconcile.get("synced", 0),
        "reconcile_errors": reconcile.get("errors", []),
        "replicate_errors": replicate_errors,
        "warning": _format_cascade_warning(
            reconcile_errors=list(reconcile.get("errors") or []),
            replicate_errors=replicate_errors,
        ),
    }


def apply_new_owner_access_until(
    db: Session, config: VpnConfig, *, previous_until: datetime | None, actor: str
) -> None:
    """A client handed over to another owner lives by the new owner's term, not by the previous one's.

    A term chosen for this very client stays while it is not later than the new owner's.
    Node errors are collected, not raised: the periodic passes repeat the block or unblock.
    """
    protocol = _VPN_PROTOCOLS.get(config.vpn_type)
    owner = db.get(User, config.owner_id) if config.owner_id else None
    if protocol is None or owner is None:
        return
    row = _policy_row(db, protocol=protocol, node_id=config.node_id, client_name=config.client_name)
    deadline = _row_access_until(protocol, row)
    target = get_user_access_until(owner)
    chosen = deadline is not None and deadline != previous_until and not is_technical_deadline(config, deadline)
    if chosen and (target is None or deadline <= target):
        return
    if target is None and owner.role == UserRole.admin:
        target = admin_config_access_term(config)
    if target == deadline:
        return
    policy_client = _policy_client_name(protocol, config.client_name)
    write_access_until(db, protocol, config.node_id, policy_client, target, actor=actor)
    db.commit()
    _reconcile_owned_client_queue(db, [(config.node_id, protocol, policy_client)])
    _replicate_access_until_queue(
        db,
        queued_configs=[(config.node_id, protocol, config.client_name, config.vpn_type)],
        access_until=target,
        actor=actor,
    )


def _owned_client_protocol_targets(
    db: Session,
    *,
    user_id: int,
    node_id: int,
    client_name: str,
) -> list[tuple[int, str, str]]:
    targets: list[tuple[int, str, str]] = []
    seen: set[tuple[int, str, str]] = set()
    client_key = (client_name or "").strip().lower()

    for config in _owned_configs(db, user_id):
        if config.node_id != node_id:
            continue
        if (config.client_name or "").strip().lower() != client_key:
            continue
        protocol = _VPN_PROTOCOLS.get(config.vpn_type)
        if protocol is None:
            continue
        target = (config.node_id, protocol, _policy_client_name(protocol, config.client_name))
        if target in seen:
            continue
        seen.add(target)
        targets.append(target)

    return targets


def reconcile_owned_clients_access_until(db: Session, user: User) -> dict:
    queued: list[tuple[int, str, str]] = []

    for config in _owned_configs(db, user.id):
        protocol = _VPN_PROTOCOLS.get(config.vpn_type)
        if protocol is None:
            continue
        queued.append((config.node_id, protocol, _policy_client_name(protocol, config.client_name)))

    reconcile = _reconcile_owned_client_queue(db, queued)
    return {
        "targets": len(list_owned_client_targets(db, user.id)),
        "synced": reconcile["synced"],
        "reconcile_errors": reconcile["errors"],
        "warning": _format_cascade_warning(reconcile_errors=reconcile["errors"], replicate_errors=[]),
    }


def sync_owned_clients_access_until(db: Session, user: User, *, actor: str, commit: bool = True) -> dict:
    access_until = get_user_access_until(user)
    queued: list[tuple[int, str, str]] = []
    replicate_queue: list[tuple[int, str, str, VpnType]] = []

    for config in _owned_configs(db, user.id):
        protocol = _VPN_PROTOCOLS.get(config.vpn_type)
        if protocol is None:
            continue
        client_name = _policy_client_name(protocol, config.client_name)
        set_access_until(
            db,
            protocol,
            config.node_id,
            client_name,
            access_until,
            actor=actor,
            commit=False,
        )
        queued.append((config.node_id, protocol, client_name))
        replicate_queue.append((config.node_id, protocol, config.client_name, config.vpn_type))

    if commit:
        db.commit()
    else:
        db.flush()

    reconcile = {"synced": 0, "errors": []}
    replicate_errors: list[dict] = []
    if commit:
        reconcile = _reconcile_owned_client_queue(db, queued)
        replicate_errors = _replicate_access_until_queue(
            db,
            queued_configs=replicate_queue,
            access_until=access_until,
            actor=actor,
        )

    return {
        "targets": len(list_owned_client_targets(db, user.id)),
        "synced": reconcile["synced"],
        "reconcile_errors": reconcile["errors"],
        "replicate_errors": replicate_errors,
        "warning": _format_cascade_warning(
            reconcile_errors=list(reconcile.get("errors") or []),
            replicate_errors=replicate_errors,
        ),
    }


def sync_client_access_until_from_owner(
    db: Session,
    *,
    owner: User,
    node_id: int,
    client_name: str,
    actor: str,
    commit: bool = True,
) -> dict:
    access_until = get_user_access_until(owner)
    queued = _owned_client_protocol_targets(
        db,
        user_id=owner.id,
        node_id=node_id,
        client_name=client_name,
    )
    replicate_queue: list[tuple[int, str, str, VpnType]] = []
    for target_node_id, protocol, normalized_client_name in queued:
        set_access_until(
            db,
            protocol,
            target_node_id,
            normalized_client_name,
            access_until,
            actor=actor,
            commit=False,
        )
        vpn_type = _PROTOCOL_VPN_TYPE.get(protocol)
        if vpn_type is not None:
            # Prefer VpnConfig.client_name casing for HA lookup.
            replicate_queue.append((target_node_id, protocol, client_name, vpn_type))

    if commit:
        db.commit()
    else:
        db.flush()

    reconcile = {"synced": 0, "errors": []}
    replicate_errors: list[dict] = []
    if commit:
        reconcile = _reconcile_owned_client_queue(db, queued)
        replicate_errors = _replicate_access_until_queue(
            db,
            queued_configs=replicate_queue,
            access_until=access_until,
            actor=actor,
        )

    return {
        "client_name": client_name,
        "targets": len(queued),
        "protocols": [protocol for (_node_id, protocol, _client_name) in queued],
        "synced": reconcile["synced"],
        "reconcile_errors": reconcile["errors"],
        "replicate_errors": replicate_errors,
        "access_until": access_until.isoformat() if access_until else None,
        "warning": _format_cascade_warning(
            reconcile_errors=list(reconcile.get("errors") or []),
            replicate_errors=replicate_errors,
        ),
    }


def apply_user_subscription_expiry(
    db: Session,
    user: User,
    *,
    actor: str = "access_expiry_worker",
    commit: bool = True,
) -> dict:
    if not user_subscription_expired(user):
        return {
            "targets": len(list_owned_client_targets(db, user.id)),
            "expired": 0,
            "skipped_manual": 0,
            "skipped_not_expired": 1,
        }

    access_until = get_user_access_until(user)
    queued: list[tuple[int, str, str]] = []
    seed_missing_rows: list[tuple[int, str, str]] = []
    skipped_manual = 0
    skipped_not_expired = 0

    for config in _owned_configs(db, user.id):
        protocol = _VPN_PROTOCOLS.get(config.vpn_type)
        if protocol is None:
            continue
        row = _policy_row(db, protocol=protocol, node_id=config.node_id, client_name=config.client_name)
        if _is_manual_admin_block(row):
            skipped_manual += 1
            continue
        client_name = _policy_client_name(protocol, config.client_name)
        queued.append((config.node_id, protocol, client_name))
        deadline = _row_access_until(protocol, row)
        # A client handed over from an admin before the owner's term was applied on hand-over.
        if deadline is None or (deadline > access_until and is_technical_deadline(config, deadline)):
            seed_missing_rows.append((config.node_id, protocol, client_name))

    for node_id, protocol, client_name in seed_missing_rows:
        set_access_until(
            db,
            protocol,
            node_id,
            client_name,
            access_until,
            actor=actor,
            commit=False,
        )

    # End the read snapshot before atomic claims so concurrent redeem/PATCH can win.
    if commit:
        db.commit()
    else:
        db.flush()

    expired = 0
    for node_id, protocol, client_name in queued:
        result = set_access_until(
            db,
            protocol,
            node_id,
            client_name,
            None,
            actor=actor,
            require_deadline_lte=access_until,
            commit=commit,
        )
        if result is None:
            skipped_not_expired += 1
            continue
        if (result.get("block_mode") or "").strip().lower() == "access_expired":
            expired += 1

    return {
        "targets": len(list_owned_client_targets(db, user.id)),
        "expired": expired,
        "skipped_manual": skipped_manual,
        "skipped_not_expired": skipped_not_expired,
    }


def apply_due_user_subscription_blocks(db: Session) -> dict[str, int]:
    now = datetime.now(timezone.utc)
    counts = {
        "users_due": 0,
        "cascaded": 0,
        "skipped": 0,
        "errors": 0,
    }

    due_user_ids = [
        user_id
        for (user_id,) in db.query(User.id)
        .filter(
            User.access_until.isnot(None),
            User.access_until <= now.replace(tzinfo=None),
        )
        .all()
    ]

    # End the read snapshot so each user refresh sees concurrent extensions.
    db.commit()
    db.expire_all()

    for user_id in due_user_ids:
        counts["users_due"] += 1
        try:
            user = db.get(User, user_id)
            if user is None or not user_subscription_expired(user, now=now):
                counts["skipped"] += 1
                continue
            result = apply_user_subscription_expiry(db, user, commit=True)
        except Exception:
            db.rollback()
            logger.exception("subscription expiry failed user_id=%s", user_id)
            counts["errors"] += 1
            continue
        counts["cascaded"] += result["expired"]
        counts["skipped"] += result["skipped_manual"]
        counts["skipped"] += result["skipped_not_expired"]

    return counts


def extend_owned_clients_for_redeem(
    db: Session,
    user: User,
    *,
    now: datetime,
    days: int,
    protocols: set[str],
    actor: str,
    client_names: set[str] | None = None,
) -> tuple[datetime | None, list[tuple[int, str, str, VpnType, datetime]]]:
    """Promo redeem in the user portal: deadlines only grow.

    With a subscription it moves to ``max(now, subscription) + days`` and every limited client
    deadline is raised to at least it. Without one, each limited client deadline in ``protocols``
    moves to ``max(now, deadline) + days``. Unlimited clients stay unlimited, longer deadlines stay.
    ``client_names`` (lower-case) limits the redeem to those clients and leaves the subscription alone.
    Returns the new subscription deadline and ``(node_id, protocol, config_client_name, vpn_type,
    access_until)`` for every written policy. Writes are flushed, not committed.
    """
    current = get_user_access_until(user)
    user_until: datetime | None = None
    if current is not None and client_names is None:
        user_until = max(now, current) + timedelta(days=days)
        user.access_until = _to_db_datetime(user_until)
        db.add(user)

    changed: list[tuple[int, str, str, VpnType, datetime]] = []
    for config in _owned_configs(db, user.id):
        protocol = _VPN_PROTOCOLS.get(config.vpn_type)
        if protocol is None or (user_until is None and protocol not in protocols):
            continue
        if client_names is not None and (config.client_name or "").strip().lower() not in client_names:
            continue
        row = _policy_row(db, protocol=protocol, node_id=config.node_id, client_name=config.client_name)
        deadline = _row_access_until(protocol, row)
        if deadline is None:
            continue
        if user_until is not None:
            new_until = max(deadline, user_until)
        else:
            new_until = max(now, deadline) + timedelta(days=days)
        if new_until == deadline:
            continue
        set_access_until(
            db,
            protocol,
            config.node_id,
            _policy_client_name(protocol, config.client_name),
            new_until,
            actor=actor,
            commit=False,
        )
        changed.append((config.node_id, protocol, config.client_name, config.vpn_type, new_until))
    db.flush()
    return user_until, changed


def replicate_access_until_changes(
    db: Session,
    changes: list[tuple[int, str, str, VpnType, datetime]],
    *,
    actor: str,
) -> list[dict]:
    errors: list[dict] = []
    for node_id, protocol, client_name, vpn_type, access_until in changes:
        errors.extend(
            _replicate_access_until_queue(
                db,
                queued_configs=[(node_id, protocol, client_name, vpn_type)],
                access_until=access_until,
                actor=actor,
            )
        )
    return errors


def set_user_access_until(
    db: Session,
    user: User,
    access_until: datetime | None,
    *,
    actor: str,
    sync_clients: bool = True,
    commit: bool = True,
) -> tuple[User, dict | None]:
    prev = get_user_access_until(user)
    user.access_until = _to_db_datetime(access_until)
    db.add(user)
    if commit:
        db.commit()
        db.refresh(user)
    else:
        db.flush()
    cascade: dict | None = None
    if sync_clients:
        cascade = sync_owned_clients_access_until(db, user, actor=actor, commit=commit)
    # Task 7: extension hook fires only when the deadline grows
    # (future set, or past/None moved into the future). Clearing to NULL is not
    # an extension and must not reset the traffic counter.
    new = get_user_access_until(user)
    if prev != new and new is not None and (prev is None or new > prev):
        from app.services.user_access_extend import on_user_access_extended

        owned = _owned_configs(db, user.id)
        on_user_access_extended(
            db,
            user,
            actor=actor,
            previous_access_until=prev,
            configs_were_kept=len(owned) > 0,
        )
    return user, cascade
