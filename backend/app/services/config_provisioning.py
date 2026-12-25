"""provision_config / deprovision_config — extracted from POST /configs and DELETE /configs/{id}.

Both take an explicit node and use ``get_adapter_for_node(node)`` instead of the active node.
The routers stay thin wrappers and behave exactly as before.
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

from app.config import get_settings
from app.models import Node, User, UserRole, VpnConfig, VpnType
from app.services.access_policy import (
    AccessPolicyService,
    forget_deleted_openvpn_client,
    reapply_wireguard_blocks,
)
from app.services.admin_notify import admin_notify_service
from app.services.awg2 import compute_expires_at, require_awg2_installed
from app.services.client_names import (
    assert_name_not_reserved_by_other_user,
    validate_new_client_name,
)
from app.services.client_portal import cleanup_deleted_client_records
from app.services.feature_guards import get_feature_service, require_vpn_type
from app.services.node_manager import get_adapter_for_node, node_metadata_dict
from app.services.node_sync.client_sync import (
    enqueue_maybe_replicate_create,
    enqueue_maybe_replicate_delete,
    purge_ha_shadow_configs,
)
from app.services.node_sync.groups import find_sync_group_for_primary
from app.services.notify_time import get_client_timezone_from_request
from app.services.openvpn_cert import refresh_config_cert_expiry
from app.services.openvpn_profile_repair import finalize_openvpn_profiles_after_add
from app.services.profile_delivery import load_node_remote_hosts
from app.services.traffic.maintenance import purge_traffic_history_for_reused_name
from app.services.user_subscription import apply_owner_access_until_to_config
from app.services.vpn_profile_visibility import enforce_can_create_vpn_type

_VPN_PROTOCOLS = {
    VpnType.openvpn: "openvpn",
    VpnType.wireguard: "wireguard",
    VpnType.amneziawg2: "amneziawg2",
}


def _delete_client_on_node(adapter, config: VpnConfig) -> None:
    if config.vpn_type == VpnType.openvpn:
        adapter.delete_openvpn_client(config.client_name)
    elif config.vpn_type == VpnType.amneziawg2:
        adapter.awg2_delete_client(config.client_name)
    else:
        adapter.delete_wireguard_client(config.client_name)


def _remove_client_after_failed_commit(adapter, client_name: str, vpn_type: VpnType) -> bool:
    try:
        if vpn_type == VpnType.openvpn:
            adapter.delete_openvpn_client(client_name)
        elif vpn_type == VpnType.amneziawg2:
            adapter.awg2_delete_client(client_name)
        else:
            adapter.delete_wireguard_client(client_name)
        return True
    except Exception as exc:  # noqa: BLE001 — the commit error is the one to report; a leftover client is warned about
        logger.warning(
            "provision rollback: could not delete client %s on the node: %s", client_name, exc
        )
        return False


def inherit_owner_access_restrictions(
    db: Session,
    config: VpnConfig,
    *,
    actor: User,
    node: Node,
    adapter,
    antizapret_path: Path | None = None,
) -> dict:
    """Stamp a freshly created config with the owner's access deadline and sticky block."""
    inherit = apply_owner_access_until_to_config(
        db, config, actor=actor.username, commit=True, replicate=False
    )

    owner = db.query(User).filter(User.id == config.owner_id).first() if config.owner_id else None
    if owner is not None:
        protocol = _VPN_PROTOCOLS.get(config.vpn_type)
        if protocol is not None:
            if owner.suspended_at is not None:
                reason = "user_suspended"
            elif owner.traffic_limit_blocked:
                reason = "user_traffic_limit"
            else:
                reason = None
            if reason is not None:
                if antizapret_path is None:
                    antizapret_path = Path(
                        str(
                            node_metadata_dict(node).get("antizapret_path")
                            or get_settings().antizapret_path
                        )
                    )
                svc = AccessPolicyService(
                    db,
                    antizapret_path=antizapret_path,
                    node_id=node.id,
                    node_name=node.name,
                    adapter=adapter,
                )
                svc.set_reason_block(protocol, config.client_name, reason, actor=actor.username)
    return inherit


def provision_config(
    db: Session,
    *,
    node: Node,
    client_name: str,
    vpn_type: VpnType,
    owner: User,
    actor: User,
    notify: bool,
    cert_expire_days: int | None = None,
    ttl: int | None = None,
    description: str | None = None,
) -> tuple[VpnConfig, str | None, str | None]:
    """Create a client profile on an explicit node.

    Returns ``(config, ha_replicate_warning, ha_sync_task_id)``.
    Never consults the active node. HA crypto sync runs in a background task.
    """
    existing = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.node_id == node.id,
            VpnConfig.client_name == client_name,
            VpnConfig.vpn_type == vpn_type,
        )
        .first()
    )
    if existing:
        raise ValueError("Конфигурация уже существует")
    validate_new_client_name(db, node_id=node.id, client_name=client_name, owner_id=owner.id)
    assert_name_not_reserved_by_other_user(db, client_name, owner_id=owner.id)

    require_vpn_type(vpn_type.value, service=get_feature_service())
    enforce_can_create_vpn_type(db, actor, vpn_type)
    adapter = get_adapter_for_node(node)

    awg2_expires_at = None
    resolved_cert_days = cert_expire_days
    if vpn_type == VpnType.openvpn:
        # Не передавать None в Easy-RSA (становится строкой "None" → интерактивный сбой).
        if actor.role == UserRole.admin:
            resolved_cert_days = cert_expire_days or 3650
        else:
            resolved_cert_days = 3650
        adapter.add_openvpn_client(client_name, resolved_cert_days)
        finalize_openvpn_profiles_after_add(
            adapter,
            client_names=[client_name],
            hosts=load_node_remote_hosts(db, node.id),
        )
    elif vpn_type == VpnType.wireguard:
        adapter.add_wireguard_client(client_name)
    elif vpn_type == VpnType.amneziawg2:
        require_awg2_installed(adapter)
        try:
            awg2_expires_at = compute_expires_at(ttl)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        if ttl:
            adapter.awg2_add_client(client_name, ttl=ttl)
        else:
            adapter.awg2_add_client(client_name)
    else:
        raise ValueError("Неизвестный тип VPN")

    config = VpnConfig(
        node_id=node.id,
        client_name=client_name,
        vpn_type=vpn_type,
        owner_id=owner.id,
        cert_expire_days=resolved_cert_days,
        expires_at=awg2_expires_at,
        description=description,
    )
    refresh_config_cert_expiry(config, adapter)
    purge_traffic_history_for_reused_name(db, node_id=node.id, client_name=client_name)
    db.add(config)
    try:
        db.commit()
    except Exception as exc:  # noqa: BLE001 — the node client already exists and must not stay unmanaged
        db.rollback()
        removed = _remove_client_after_failed_commit(adapter, client_name, vpn_type)
        if removed:
            detail = f"Не удалось сохранить конфигурацию «{client_name}»: клиент на узле удалён, повторите создание"
        else:
            detail = (
                f"Не удалось сохранить конфигурацию «{client_name}»: клиент остался на узле — "
                "удалите его в разделе клиентов и повторите создание"
            )
        if vpn_type == VpnType.wireguard:
            reapply_wireguard_blocks(db, node, adapter)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail) from exc
    if vpn_type == VpnType.wireguard:
        reapply_wireguard_blocks(db, node, adapter)
    db.refresh(config)

    inherit = inherit_owner_access_restrictions(
        db, config, actor=actor, node=node, adapter=adapter
    )

    ha_replicate_warning: str | None = None
    ha_sync_task_id: str | None = None
    group = find_sync_group_for_primary(db, node_id=node.id)
    if group:
        try:
            queued = enqueue_maybe_replicate_create(
                db,
                node_id=node.id,
                primary_config=config,
                created_by_username=actor.username,
            )
            if queued:
                ha_sync_task_id = str(queued.get("task_id") or "") or None
        except Exception as exc:  # noqa: BLE001 — create already succeeded on primary
            ha_replicate_warning = f"Не удалось поставить HA sync в очередь: {exc}"

    if inherit.get("warning"):
        if ha_replicate_warning:
            ha_replicate_warning = f"{ha_replicate_warning}; {inherit['warning']}"
        else:
            ha_replicate_warning = inherit["warning"]

    if notify:
        admin_notify_service.send_config_create(
            db,
            actor_username=actor.username,
            target_name=config.client_name,
            target_type=config.vpn_type.value,
            node_id=node.id,
            node_name=node.name,
            client_timezone=get_client_timezone_from_request(None),
        )
    return config, ha_replicate_warning, ha_sync_task_id


def deprovision_config(
    db: Session,
    *,
    config: VpnConfig,
    actor_username: str,
    notify: bool,
    request: Request | None = None,
    reapply_blocks: bool = True,
) -> str | None:
    """Delete a client profile on its own node. Never consults the active node.

    ``reapply_blocks=False`` is for bulk deletion: the caller re-applies WireGuard blocks once.
    Returns optional ``ha_sync_task_id`` when HA disk sync was queued.
    """
    node = db.get(Node, config.node_id)
    adapter = get_adapter_for_node(node)
    try:
        _delete_client_on_node(adapter, config)
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise
        # The client is already gone on the node (a previous attempt deleted it, or the agent
        # lost the profile): the DB row must still go away, otherwise the panel keeps a dead client.
        logger.warning(
            "deprovision: client %s already absent on node %s: %s",
            config.client_name,
            config.node_id,
            exc.detail,
        )
    if config.vpn_type == VpnType.openvpn:
        forget_deleted_openvpn_client(db, adapter, node_id=config.node_id, client_name=config.client_name)

    client_name = config.client_name
    vpn_type = config.vpn_type.value
    config_is_wireguard = config.vpn_type == VpnType.wireguard
    ha_sync_task_id: str | None = None

    sync_group = find_sync_group_for_primary(db, node.id)
    if sync_group:
        try:
            queued = enqueue_maybe_replicate_delete(
                db,
                node_id=node.id,
                primary_config=config,
                created_by_username=actor_username,
            )
            if queued:
                ha_sync_task_id = str(queued.get("task_id") or "") or None
        except Exception as exc:  # noqa: BLE001 — primary delete must finish
            logger.warning("HA delete enqueue failed: %s", exc)

    purge_ha_shadow_configs(db, config.id)
    db.delete(config)
    cleanup_deleted_client_records(db, config)
    try:
        db.commit()
    except Exception as exc:  # noqa: BLE001 — report that the node is already clean and keep the row for a retry
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                f"Клиент «{client_name}» удалён на узле, но запись в панели не удалена — "
                "повторите удаление"
            ),
        ) from exc
    if config_is_wireguard and reapply_blocks:
        reapply_wireguard_blocks(db, node, adapter)

    if notify:
        admin_notify_service.send_config_delete(
            db,
            actor_username=actor_username,
            target_name=client_name,
            target_type=vpn_type,
            node_id=node.id,
            node_name=node.name,
            client_timezone=get_client_timezone_from_request(request),
        )
    return ha_sync_task_id
