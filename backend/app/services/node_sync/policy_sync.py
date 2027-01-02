"""HA auto-sync for client access policies (primary → replicas)."""

from __future__ import annotations

import logging
from typing import Any, Literal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Node,
    NodeSyncGroup,
    OpenVpnAccessPolicy,
    VpnConfig,
    VpnType,
)
from app.services.access_policy import AccessPolicyService, is_node_default_policy_client, policy_service_for_node
from app.services.access_until import set_access_until as set_policy_access_until
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.groups import find_sync_group_for_primary, get_replica_nodes, is_auto_sync_enabled
from app.services.node_sync.replicate import ReplicateOperation, ReplicateResult, finalize_replicate_outcome, get_shadow_configs
from app.services.node_sync.shadow_link import link_shadow_configs_for_group
from app.services.policy_import import copy_access_policies_from_node, copy_single_client_policy

logger = logging.getLogger(__name__)

PolicyOp = Literal[
    "block_temp",
    "block_permanent",
    "unblock",
    "set_traffic_limit",
    "clear_traffic_limit",
    "set_wg_expiry",
    "set_access_until",
    "set_block_reason",
    "lift_block_reason",
]

_COPY_OPS = frozenset({"set_traffic_limit", "clear_traffic_limit", "set_access_until"})

_PROTOCOL_BY_VPN_TYPE = {
    VpnType.openvpn: "openvpn",
    VpnType.wireguard: "wireguard",
    VpnType.amneziawg2: "amneziawg2",
}


def _policy_service(db: Session, node: Node, adapter) -> AccessPolicyService:
    return policy_service_for_node(db, node, adapter=adapter)


def apply_confirmed_block(svc: AccessPolicyService, config: VpnConfig, *, actor: str) -> None:
    svc.require_block_confirmation = True
    try:
        state = _apply_policy_op(svc, config, "block_permanent", actor=actor)
        if not state or state.get("is_blocked") is not True or state.get("block_mode") != "permanent":
            raise RuntimeError("Узел не подтвердил постоянную блокировку")
    finally:
        svc.require_block_confirmation = False


def _apply_policy_op(
    svc: AccessPolicyService,
    primary_config: VpnConfig,
    op: PolicyOp,
    **kwargs: Any,
) -> dict:
    client_name = primary_config.client_name
    actor = kwargs.get("actor")
    protocol = _PROTOCOL_BY_VPN_TYPE[primary_config.vpn_type]

    if op == "set_block_reason":
        return svc.set_reason_block(protocol, client_name, kwargs["reason"], actor=actor)
    if op == "lift_block_reason":
        return svc.lift_reason_block(protocol, client_name, kwargs["reason"], actor=actor)

    if primary_config.vpn_type == VpnType.openvpn:
        if op == "block_temp":
            block_until = kwargs.get("block_until")
            if block_until is not None:
                # Короткий блок (минуты): реплика получает точный срок primary, а не своё окно.
                return svc.openvpn_temp_block_until(client_name, block_until, actor=actor)
            return svc.openvpn_temp_block(client_name, int(kwargs["days"]), actor=actor)
        if op == "block_permanent":
            return svc.openvpn_permanent_block(client_name, actor=actor)
        if op == "unblock":
            return svc.openvpn_unblock(client_name, actor=actor)
        if op == "set_traffic_limit":
            return svc.openvpn_set_traffic_limit(
                client_name,
                int(kwargs["limit_bytes"]),
                period_days=kwargs.get("period_days"),
                actor=actor,
            )
        if op == "clear_traffic_limit":
            return svc.openvpn_clear_traffic_limit(client_name, actor=actor)
        if op == "set_access_until":
            return set_policy_access_until(
                svc.db,
                "openvpn",
                svc.node_id,
                client_name,
                kwargs.get("access_until"),
                actor=actor,
            )
        raise ValueError(f"Unsupported OpenVPN policy op: {op}")

    if primary_config.vpn_type == VpnType.amneziawg2:
        if op == "block_temp":
            return svc.awg2_temp_block(client_name, int(kwargs["days"]), actor=actor)
        if op == "block_permanent":
            return svc.awg2_permanent_block(client_name, actor=actor)
        if op == "unblock":
            return svc.awg2_unblock(client_name, actor=actor)
        if op == "set_traffic_limit":
            return svc.awg2_set_traffic_limit(
                client_name,
                int(kwargs["limit_bytes"]),
                period_days=kwargs.get("period_days"),
                actor=actor,
            )
        if op == "clear_traffic_limit":
            return svc.awg2_clear_traffic_limit(client_name, actor=actor)
        if op == "set_access_until":
            return set_policy_access_until(
                svc.db,
                "amneziawg2",
                svc.node_id,
                client_name,
                kwargs.get("access_until"),
                actor=actor,
            )
        raise ValueError(f"Unsupported AmneziaWG2 policy op: {op}")

    if op == "set_wg_expiry":
        return svc.wg_set_expiry(
            client_name,
            int(kwargs["days"]),
            extend=bool(kwargs.get("extend", False)),
            actor=actor,
        )
    if op == "block_temp":
        return svc.wg_temp_block(client_name, int(kwargs["days"]), actor=actor)
    if op == "block_permanent":
        return svc.wg_permanent_block(client_name, actor=actor)
    if op == "unblock":
        return svc.wg_unblock(client_name, actor=actor)
    if op == "set_traffic_limit":
        return svc.wg_set_traffic_limit(
            client_name,
            int(kwargs["limit_bytes"]),
            period_days=kwargs.get("period_days"),
            actor=actor,
        )
    if op == "clear_traffic_limit":
        return svc.wg_clear_traffic_limit(client_name, actor=actor)
    if op == "set_access_until":
        return set_policy_access_until(
            svc.db,
            "wireguard",
            svc.node_id,
            client_name,
            kwargs.get("access_until"),
            actor=actor,
        )
    raise ValueError(f"Unsupported WireGuard policy op: {op}")


def _validate_policy_op(primary_config: VpnConfig, op: PolicyOp, *, block_until: Any = None) -> None:
    if op == "set_wg_expiry" and primary_config.vpn_type != VpnType.wireguard:
        raise ValueError("set_wg_expiry applies only to WireGuard clients")
    if block_until is not None and (op != "block_temp" or primary_config.vpn_type != VpnType.openvpn):
        raise ValueError("block_until applies only to OpenVPN block_temp")


def replicate_policy_op(
    db: Session,
    group: NodeSyncGroup,
    primary_config: VpnConfig,
    op: PolicyOp,
    **kwargs: Any,
) -> dict[str, Any]:
    """Apply the same access-policy operation on all replica shadows (sync, blocking)."""
    if not is_auto_sync_enabled(group):
        return {"applied": [], "errors": [], "skipped": True}
    if not get_settings().node_sync_auto_replicate_policies:
        return {"applied": [], "errors": [], "skipped": True}

    _validate_policy_op(primary_config, op, block_until=kwargs.get("block_until"))

    primary_node = db.get(Node, group.primary_node_id)
    if primary_node is None:
        raise ValueError(f"Primary node {group.primary_node_id} not found")

    shadow_by_node_id = {shadow.node_id: shadow for shadow in get_shadow_configs(db, group, primary_config)}
    result = ReplicateResult(operation=ReplicateOperation.POLICY_APPLY)

    for replica_node in get_replica_nodes(db, group):
        shadow = shadow_by_node_id.get(replica_node.id)
        if shadow is None:
            message = (
                f"shadow VpnConfig not found for client {primary_config.client_name} "
                f"on replica {replica_node.name}"
            )
            logger.warning("HA policy sync skipped replica %s: %s", replica_node.name, message)
            result.errors.append(
                {"node_id": replica_node.id, "node_name": replica_node.name, "error": message}
            )
            continue

        try:
            adapter = get_adapter_for_node(replica_node)
            if op in _COPY_OPS:
                copy_single_client_policy(
                    db,
                    primary_node,
                    replica_node,
                    primary_config.client_name,
                    vpn_type=primary_config.vpn_type,
                )
            svc = _policy_service(db, replica_node, adapter)
            if op == "block_permanent" and kwargs.get("require_confirmation"):
                apply_confirmed_block(svc, primary_config, actor=kwargs["actor"])
            else:
                _apply_policy_op(svc, primary_config, op, **kwargs)
        except Exception as exc:
            logger.warning(
                "HA policy sync %s failed on replica %s: %s",
                op,
                replica_node.name,
                exc,
            )
            result.errors.append(
                {"node_id": replica_node.id, "node_name": replica_node.name, "error": str(exc)}
            )
            continue

        result.successes.append({"node_id": replica_node.id, "config_id": shadow.id})

    finalize_replicate_outcome(
        db,
        group,
        result,
        payload={"primary_config": primary_config, "policy_op": op},
        set_synced_on_success=True,
        audit_on_partial_failure=True,
    )
    return {"applied": result.successes, "errors": result.errors, "skipped": False}


def maybe_replicate_policy_op(
    db: Session,
    *,
    node_id: int,
    client_name: str,
    vpn_type: VpnType,
    op: PolicyOp,
    **kwargs: Any,
) -> dict[str, Any] | None:
    """Replicate a policy op to HA replicas when active node is primary in auto sync group."""
    group = find_sync_group_for_primary(db, node_id)
    if not group or not is_auto_sync_enabled(group):
        return None

    name_filter = (
        VpnConfig.client_name == client_name
        if vpn_type == VpnType.openvpn
        else func.lower(VpnConfig.client_name) == client_name.strip().lower()
    )
    primary_config = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.node_id == node_id,
            name_filter,
            VpnConfig.vpn_type == vpn_type,
        )
        .first()
    )
    if primary_config is None:
        return None

    return replicate_policy_op(db, group, primary_config, op, **kwargs)


def heal_policy_drift(
    db: Session,
    group: NodeSyncGroup,
    *,
    replica_ids: set[int] | None = None,
) -> dict[str, Any]:
    """Incremental reconcile heal: copy all access policies from primary to replicas."""
    if not is_auto_sync_enabled(group):
        return {"success": False, "skipped": True, "errors": [], "applied": []}
    if not get_settings().node_sync_auto_replicate_policies:
        return {"success": False, "skipped": True, "errors": [], "applied": []}

    primary_node = db.get(Node, group.primary_node_id)
    if primary_node is None:
        return {
            "success": False,
            "skipped": False,
            "errors": [{"error": f"Primary node {group.primary_node_id} not found"}],
            "applied": [],
        }

    # Восстановить потерянные shadow-строки до копирования политик: без них
    # последующие policy-операции пропускают реплику.
    link_shadow_configs_for_group(db, group, only_replica_ids=replica_ids)
    result = ReplicateResult(operation=ReplicateOperation.POLICY_COPY_ALL)
    replica_nodes = get_replica_nodes(db, group)
    if replica_ids is not None:
        replica_nodes = [node for node in replica_nodes if node.id in replica_ids]
    for replica_node in replica_nodes:
        try:
            copy_access_policies_from_node(db, primary_node, replica_node)
            adapter = get_adapter_for_node(replica_node)
            svc = _policy_service(db, replica_node, adapter)
            # Один пересчёт banned_clients и один пакетный re-block на реплику; runtime
            # применяется только изменившимся клиентам, а не всем строкам подряд.
            svc.reconcile_openvpn_many(
                [
                    row.client_name
                    for row in db.query(OpenVpnAccessPolicy).filter_by(node_id=replica_node.id).all()
                    if not is_node_default_policy_client(row.client_name)
                ]
            )
            svc.reconcile_all_wg_policies(apply_runtime=True, node_id=replica_node.id)
            svc.reconcile_all_awg2_policies(apply_runtime=True, node_id=replica_node.id)
        except Exception as exc:
            logger.warning(
                "HA policy heal failed on replica %s: %s",
                replica_node.name,
                exc,
            )
            result.errors.append(
                {"node_id": replica_node.id, "node_name": replica_node.name, "error": str(exc)}
            )
            continue
        result.successes.append({"node_id": replica_node.id, "node_name": replica_node.name})

    finalize_replicate_outcome(
        db,
        group,
        result,
        payload={"heal": "policy_drift"},
        set_synced_on_success=False,
        audit_on_partial_failure=True,
    )
    return {
        "success": not result.errors,
        "skipped": False,
        "errors": result.errors,
        "applied": result.successes,
    }
