"""Shared helpers for user-level VPN blocks: apply_user_block / lift_user_block.

Blocks every owned primary config with a sticky reason (user_suspended /
user_traffic_limit) and HA-replicates the op. Offline nodes are counted as
skipped, not failed.

The desired state lives on the User row (``suspended_at`` / ``traffic_limit_blocked``);
policy rows on nodes are its projection. ``reconcile_user_blocks_for_node`` replays the
projection when a node is reachable, so a block or unblock skipped on an offline node is
applied as soon as the node returns.

Stacked-reasons contract (one block_reason per policy row):
- lifting user_suspended clears the User suspend fields; if
  traffic_limit_blocked is still true, immediately applies user_traffic_limit.
- lifting user_traffic_limit clears only that flag/reason; user_suspended stays.
- a manual permanent ban is independent: user-level reasons never overwrite or lift it.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Literal

from sqlalchemy.orm import Session

from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    NodeStatus,
    OpenVpnAccessPolicy,
    User,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.services.access_policy import USER_LEVEL_BLOCK_REASONS, AccessPolicyService, policy_service_for_node
from app.services.node_manager import get_adapter_for_node, is_vpn_node
from app.services.node_sync.group_status import group_is_pending
from app.services.node_sync.groups import (
    find_sync_group_for_primary,
    group_member_node_ids,
    is_auto_sync_enabled,
    require_ha_primary_for_client_ops,
)
from app.services.node_sync.policy_sync import apply_confirmed_block, maybe_replicate_policy_op

logger = logging.getLogger(__name__)

_VPN_PROTOCOLS = {
    VpnType.openvpn: "openvpn",
    VpnType.wireguard: "wireguard",
    VpnType.amneziawg2: "amneziawg2",
}

_POLICY_MODELS = {
    "openvpn": OpenVpnAccessPolicy,
    "wireguard": WgAccessPolicy,
    "amneziawg2": AmneziaWg2AccessPolicy,
}


def _policy_service(db: Session, node: Node) -> AccessPolicyService:
    return policy_service_for_node(db, node, adapter=get_adapter_for_node(node))


def _owned_primary_configs(db: Session, user_id: int) -> list[VpnConfig]:
    return (
        db.query(VpnConfig)
        .filter(VpnConfig.owner_id == user_id, VpnConfig.ha_primary_config_id.is_(None))
        .order_by(VpnConfig.node_id, VpnConfig.client_name, VpnConfig.vpn_type)
        .all()
    )


def _replicate(
    db: Session,
    *,
    node_id: int,
    client_name: str,
    vpn_type: VpnType,
    op: str,
    reason: str,
    actor: str,
) -> None:
    maybe_replicate_policy_op(
        db,
        node_id=node_id,
        client_name=client_name,
        vpn_type=vpn_type,
        op=op,  # type: ignore[arg-type]
        reason=reason,
        actor=actor,
    )


def _replicate_past_offline_primary(db: Session, config: VpnConfig, *, op: str, reason: str, actor: str) -> None:
    """The primary gets the change from ``reconcile_user_blocks_for_node``; its replicas serve clients right now."""
    config_id = config.id
    try:
        _replicate(
            db,
            node_id=config.node_id,
            client_name=config.client_name,
            vpn_type=config.vpn_type,
            op=op,
            reason=reason,
            actor=actor,
        )
    except Exception as exc:  # noqa: BLE001 - one config must not abort the whole user
        db.rollback()
        logger.warning("%s for replicas failed config=%s: %s", op, config_id, exc)


def _set_config_block(
    db: Session, node: Node, client_name: str, vpn_type: VpnType, protocol: str, reason: str, actor: str
) -> None:
    _policy_service(db, node).set_reason_block(protocol, client_name, reason, actor=actor)
    _replicate(
        db,
        node_id=node.id,
        client_name=client_name,
        vpn_type=vpn_type,
        op="set_block_reason",
        reason=reason,
        actor=actor,
    )


def _lift_config_block(
    db: Session, node: Node, client_name: str, vpn_type: VpnType, protocol: str, reason: str, actor: str
) -> None:
    _policy_service(db, node).lift_reason_block(protocol, client_name, reason, actor=actor)
    _replicate(
        db,
        node_id=node.id,
        client_name=client_name,
        vpn_type=vpn_type,
        op="lift_block_reason",
        reason=reason,
        actor=actor,
    )


def format_user_block_warning(result: dict, *, action: Literal["block", "lift"]) -> str | None:
    """Russian admin warning when a user-level block/unblock was not applied everywhere right away."""
    skipped = int(result.get("skipped_offline") or 0)
    errors = result.get("errors") or []
    if not skipped and not errors:
        return None
    done = "Приостановка сохранена" if action == "block" else "Возобновление сохранено"
    todo = "блокировка ещё не применена" if action == "block" else "блокировка ещё не снята"
    parts: list[str] = []
    if skipped:
        parts.append(f"на недоступных узлах ({skipped}) {todo}")
    if errors:
        parts.append(f"не удалось обработать конфигураций: {len(errors)}")
    return f"{done}, но " + "; ".join(parts) + ". Панель применит её автоматически, когда узел вернётся в сеть."


def apply_user_block(db: Session, user: User, reason: str, *, actor: str) -> dict:
    """Block every owned primary config with sticky reason; HA replicate.

    Offline nodes are counted as skipped and replayed by ``reconcile_user_blocks_for_node``
    once the node is back. Returns {"blocked": int, "skipped_offline": int, "errors": list}.
    """
    if reason not in USER_LEVEL_BLOCK_REASONS:
        raise ValueError(f"unsupported reason: {reason}")
    blocked = skipped_offline = 0
    errors: list[dict] = []
    for config in _owned_primary_configs(db, user.id):
        node = db.get(Node, config.node_id)
        if node is None or not is_vpn_node(node):
            continue
        protocol = _VPN_PROTOCOLS.get(config.vpn_type)
        if protocol is None:
            continue
        if node.status != NodeStatus.online:
            skipped_offline += 1
            _replicate_past_offline_primary(db, config, op="set_block_reason", reason=reason, actor=actor)
            continue
        try:
            _set_config_block(db, node, config.client_name, config.vpn_type, protocol, reason, actor)
            blocked += 1
        except Exception as exc:  # noqa: BLE001 - one config must not abort the whole user
            logger.warning("apply_user_block failed user=%s config=%s: %s", user.id, config.id, exc)
            errors.append({"config_id": config.id, "error": str(exc)})
    return {"blocked": blocked, "skipped_offline": skipped_offline, "errors": errors}


def lift_user_block(db: Session, user: User, reason: str, *, actor: str) -> dict:
    """Lift only the matching reason on every owned primary config; HA replicate.

    Returns {"lifted": int, "skipped_offline": int, "errors": list}.
    """
    if reason not in USER_LEVEL_BLOCK_REASONS:
        raise ValueError(f"unsupported reason: {reason}")
    lifted = skipped_offline = 0
    errors: list[dict] = []
    for config in _owned_primary_configs(db, user.id):
        node = db.get(Node, config.node_id)
        if node is None or not is_vpn_node(node):
            continue
        protocol = _VPN_PROTOCOLS.get(config.vpn_type)
        if protocol is None:
            continue
        if node.status != NodeStatus.online:
            skipped_offline += 1
            _replicate_past_offline_primary(db, config, op="lift_block_reason", reason=reason, actor=actor)
            continue
        try:
            _lift_config_block(db, node, config.client_name, config.vpn_type, protocol, reason, actor)
            lifted += 1
        except Exception as exc:  # noqa: BLE001 - one config must not abort the whole user
            logger.warning("lift_user_block failed user=%s config=%s: %s", user.id, config.id, exc)
            errors.append({"config_id": config.id, "error": str(exc)})

    # Stacked-reasons contract: lift of suspend re-applies traffic block when still needed.
    if reason == "user_suspended":
        user.suspended_at = None
        user.suspend_reason = None
        user.suspend_reason_visible = False
        db.add(user)
        if user.traffic_limit_blocked:
            for config in _owned_primary_configs(db, user.id):
                node = db.get(Node, config.node_id)
                protocol = _VPN_PROTOCOLS.get(config.vpn_type)
                if node is None or not is_vpn_node(node) or protocol is None:
                    continue
                if node.status != NodeStatus.online:
                    _replicate_past_offline_primary(
                        db, config, op="set_block_reason", reason="user_traffic_limit", actor=actor
                    )
                    continue
                try:
                    _set_config_block(
                        db, node, config.client_name, config.vpn_type, protocol, "user_traffic_limit", actor
                    )
                    lifted += 1
                except Exception as exc:  # noqa: BLE001 - one config must not abort the whole user
                    logger.warning(
                        "lift_user_block re-apply traffic failed user=%s config=%s: %s",
                        user.id,
                        config.id,
                        exc,
                    )
                    errors.append({"config_id": config.id, "error": str(exc)})
    elif reason == "user_traffic_limit":
        user.traffic_limit_blocked = False
        db.add(user)

    db.commit()
    return {"lifted": lifted, "skipped_offline": skipped_offline, "errors": errors}


def _desired_user_block_reason(user: User) -> str | None:
    if user.suspended_at is not None:
        return "user_suspended"
    if user.traffic_limit_blocked:
        return "user_traffic_limit"
    return None


def apply_owner_block_to_config(db: Session, config: VpnConfig, *, actor: str) -> None:
    """Bring the user-level block of a client in line with its new owner.

    An offline node or an error is left to ``reconcile_user_blocks_for_node``.
    """
    protocol = _VPN_PROTOCOLS.get(config.vpn_type)
    node = db.get(Node, config.node_id)
    owner = db.get(User, config.owner_id) if config.owner_id else None
    if protocol is None or owner is None or node is None or not is_vpn_node(node) or node.status != NodeStatus.online:
        return
    model = _POLICY_MODELS[protocol]
    current = (
        db.query(model.block_reason)
        .filter(model.node_id == node.id, model.client_name == _policy_key(protocol, config.client_name))
        .scalar()
    )
    desired = _desired_user_block_reason(owner)
    if desired == current or (desired is None and current not in USER_LEVEL_BLOCK_REASONS):
        return
    config_id = config.id
    try:
        if desired is not None:
            _set_config_block(db, node, config.client_name, config.vpn_type, protocol, desired, actor)
        else:
            _lift_config_block(db, node, config.client_name, config.vpn_type, protocol, current, actor)
    except Exception as exc:  # noqa: BLE001 - the owner is already changed; the node check retries
        db.rollback()
        logger.warning("owner block was not applied config=%s: %s", config_id, exc)


def transfer_targets(db: Session, user_id: int) -> dict[int, set[int]]:
    """Only complete primary/shadow sets may change owner in a bulk delete."""
    from app.services.user_provisioning import is_node_offline

    owned = db.query(VpnConfig).filter_by(owner_id=user_id).all()
    targets = {}
    for config in owned:
        node = db.get(Node, config.node_id)
        if node is None or not is_vpn_node(node) or is_node_offline(node):
            raise RuntimeError(f"{config.client_name}: VPN-узел недоступен")
        if config.ha_primary_config_id is not None:
            continue
        require_ha_primary_for_client_ops(db, node=node)
        group = find_sync_group_for_primary(db, node.id)
        replicas = group_member_node_ids(group) - {node.id} if group else set()
        shadows = [c for c in owned if c.ha_primary_config_id == config.id]
        if (
            (group and (not replicas or not is_auto_sync_enabled(group) or group_is_pending(db, group)))
            or (config.sync_group_id and (not group or group.id != config.sync_group_id))
            or {c.node_id for c in shadows} != replicas
            or any(c.client_name != config.client_name or c.vpn_type != config.vpn_type
                   or c.sync_group_id != group.id for c in shadows)
        ):
            raise RuntimeError(f"{config.client_name}: нельзя подтвердить блокировку всех копий HA")
        targets[config.id] = replicas
    if any(c.ha_primary_config_id is not None and c.ha_primary_config_id not in targets for c in owned):
        raise RuntimeError("Не найден основной профиль HA для передачи")
    return targets


def block_for_transfer(db: Session, user_id: int, *, actor: str) -> int:
    targets = transfer_targets(db, user_id)
    for config_id, replicas in targets.items():
        config = db.get(VpnConfig, config_id)
        node = db.get(Node, config.node_id)
        apply_confirmed_block(_policy_service(db, node), config, actor=actor)
        if replicas:
            result = maybe_replicate_policy_op(
                db, node_id=node.id, client_name=config.client_name, vpn_type=config.vpn_type,
                op="block_permanent", actor=actor, require_confirmation=True,
            )
            if (not result or result["skipped"] or result["errors"]
                    or {item["node_id"] for item in result["applied"]} != replicas):
                raise RuntimeError(f"{config.client_name}: не все копии HA подтвердили блокировку")
    return len(targets)


def verify_transfer_blocks(db: Session, user_id: int) -> None:
    """Recheck under the final write lock; a policy may have changed during network I/O."""
    transfer_targets(db, user_id)
    for cfg in db.query(VpnConfig).filter_by(owner_id=user_id):
        model = _POLICY_MODELS[cfg.vpn_type.value]
        name = cfg.client_name if cfg.vpn_type == VpnType.openvpn else cfg.client_name.strip().lower()
        row = db.query(model).filter_by(node_id=cfg.node_id, client_name=name).first()
        if (not row or not row.is_permanent_blocked or row.block_reason != "manual_permanent"
                or getattr(row, "runtime_pending", False)):
            raise RuntimeError(f"{name}: постоянная блокировка не подтверждена")


def active_config_blocks(db: Session, configs: list[VpnConfig]) -> dict[int, datetime | None]:
    """Configs blocked right now: id → end of a temporary block, ``None`` for a permanent one."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    blocks: dict[int, datetime | None] = {}
    for vpn_type, protocol in _VPN_PROTOCOLS.items():
        by_key = {
            (config.node_id, _policy_key(protocol, config.client_name)): config.id
            for config in configs
            if config.vpn_type == vpn_type
        }
        if not by_key:
            continue
        model = _POLICY_MODELS[protocol]
        rows = db.query(model).filter(
            model.node_id.in_({node_id for node_id, _ in by_key}),
            model.client_name.in_({name for _, name in by_key}),
        )
        for row in rows:
            config_id = by_key.get((row.node_id, row.client_name))
            if config_id is None:
                continue
            if row.is_permanent_blocked:
                blocks[config_id] = None
            elif row.is_temp_blocked and row.block_until and row.block_until > now:
                blocks[config_id] = row.block_until
    return blocks


def _policy_key(protocol: str, client_name: str) -> str:
    return client_name if protocol == "openvpn" else client_name.strip().lower()


def reconcile_user_blocks_for_node(db: Session, node: Node, *, actor: str = "user_block_reconcile") -> dict:
    """Bring policy rows of owned configs on ``node`` in line with each owner's desired block.

    Replays blocks/unblocks that apply_user_block/lift_user_block skipped while the node was
    offline (or failed). Idempotent: only configs whose sticky reason differs are touched, and
    a manual permanent ban is never overwritten or lifted. Returns
    {"applied": int, "lifted": int, "errors": list}.
    """
    result: dict = {"applied": 0, "lifted": 0, "errors": []}
    if not is_vpn_node(node) or node.status != NodeStatus.online:
        return result

    node_id = node.id
    current: dict[tuple[str, str], tuple[str, bool]] = {}
    for protocol, model in _POLICY_MODELS.items():
        for name, block_reason, is_permanent in db.query(
            model.client_name, model.block_reason, model.is_permanent_blocked
        ).filter(model.node_id == node_id):
            current[(protocol, _policy_key(protocol, name))] = ((block_reason or "").strip(), bool(is_permanent))

    plan: list[tuple[str, int, str, VpnType, str, str]] = []
    owned = (
        db.query(VpnConfig, User)
        .join(User, User.id == VpnConfig.owner_id)
        .filter(VpnConfig.node_id == node_id, VpnConfig.ha_primary_config_id.is_(None))
        .order_by(VpnConfig.client_name, VpnConfig.vpn_type)
        .all()
    )
    for config, user in owned:
        protocol = _VPN_PROTOCOLS.get(config.vpn_type)
        if protocol is None:
            continue
        reason, is_permanent = current.get((protocol, _policy_key(protocol, config.client_name)), ("", False))
        desired = _desired_user_block_reason(user)
        if desired is not None:
            if is_permanent and reason in (desired, "manual_permanent"):
                continue
            plan.append(("set", config.id, config.client_name, config.vpn_type, protocol, desired))
        elif reason in USER_LEVEL_BLOCK_REASONS:
            plan.append(("lift", config.id, config.client_name, config.vpn_type, protocol, reason))
    # End the read transaction: node calls below must not run inside an open DB transaction.
    db.commit()
    if not plan:
        return result

    node = db.get(Node, node_id)
    for op, config_id, client_name, vpn_type, protocol, reason in plan:
        try:
            if op == "set":
                _set_config_block(db, node, client_name, vpn_type, protocol, reason, actor)
                result["applied"] += 1
            else:
                _lift_config_block(db, node, client_name, vpn_type, protocol, reason, actor)
                result["lifted"] += 1
        except Exception as exc:  # noqa: BLE001 - next tick retries; one config must not stop the rest
            logger.warning("user block reconcile failed node=%s config=%s: %s", node_id, config_id, exc)
            result["errors"].append({"config_id": config_id, "error": str(exc)})
    return result
