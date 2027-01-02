"""Изменение и удаление одного клиента: общие правила панели и Mini App.

Панель работает с активным узлом, Mini App абонента — с узлом самого конфига; какой узел
проверять на роль реплики, решает вызывающий. Клиент меняется всегда на своём узле.
"""

from __future__ import annotations

from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session

from app.models import Node, User, UserRole, VpnConfig, VpnType
from app.schemas import VpnConfigUpdate
from app.services.access_policy import RESTRICTED_CONFIG_DETAIL, has_own_restriction
from app.services.action_log import log_action
from app.services.config_access import can_mutate_config
from app.services.config_ownership import hand_over_client
from app.services.config_provisioning import deprovision_config
from app.services.ip_restriction import ip_restriction_service
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.client_sync import (
    enqueue_maybe_replicate_cert_renew,
    maybe_replicate_config_metadata,
)
from app.services.node_sync.groups import require_ha_primary_for_client_ops
from app.services.openvpn_cert import refresh_config_cert_expiry, revoke_superseded_client_certs
from app.services.openvpn_profile_repair import finalize_openvpn_profiles_after_add
from app.services.profile_delivery import load_node_remote_hosts
from app.services.self_service import openvpn_cert_days_for_actor
from app.services.user_provisioning import (
    enqueue_user_provision,
    is_in_plan_config,
    recompute_provision_state,
)


def _remote_addr(request: Request | None) -> str | None:
    return ip_restriction_service.get_client_ip(request) if request is not None else None


def _ensure_can_mutate(db: Session, actor: User, config: VpnConfig, *, plan_detail: str) -> None:
    if actor.role != UserRole.admin and is_in_plan_config(db, actor, config):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=plan_detail)
    if can_mutate_config(actor, config):
        return
    if (
        actor.role == UserRole.user
        and config.owner_id == actor.id
        and not bool(getattr(actor, "can_manage_configs", False))
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Управление конфигурациями отключено администратором",
        )
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав")


def update_managed_config(
    db: Session,
    *,
    config: VpnConfig,
    actor: User,
    payload: VpnConfigUpdate,
    guard_node: Node,
    request: Request | None = None,
) -> tuple[str | None, str | None]:
    """Описание, владелец, срок сертификата. Возвращает (ha_sync_task_id, cert_renew_warning)."""
    _ensure_can_mutate(
        db,
        actor,
        config,
        plan_detail=(
            "Конфиг из плана нельзя менять напрямую — удалите конфиг целиком в Мои конфиги "
            "или обратитесь к администратору"
        ),
    )
    require_ha_primary_for_client_ops(db, node=guard_node)

    new_owner: User | None = None
    if payload.owner_id is not None:
        if actor.role != UserRole.admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Только администратор может менять владельца"
            )
        new_owner = db.get(User, payload.owner_id)
        if new_owner is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Владелец не найден")

    renewed_days: int | None = None
    cert_renew_warning: str | None = None
    if payload.cert_expire_days is not None and config.vpn_type == VpnType.openvpn:
        client_name = config.client_name
        adapter = get_adapter_for_node(db.get(Node, config.node_id))
        renewed_days = openvpn_cert_days_for_actor(actor, payload.cert_expire_days)
        hosts = load_node_remote_hosts(db, config.node_id)
        db.commit()  # выпуск сертификата на узле не идёт при открытой транзакции SQLite
        adapter.add_openvpn_client(client_name, renewed_days)
        finalize_openvpn_profiles_after_add(adapter, client_names=[client_name], hosts=hosts)
        config.cert_expire_days = renewed_days
        refresh_config_cert_expiry(config, adapter)
        cert_renew_warning = revoke_superseded_client_certs(adapter, client_name)

    metadata_changed = False
    if "device" in payload.model_fields_set:
        config.device = payload.device or None
        metadata_changed = True
    if "os" in payload.model_fields_set:
        config.os = payload.os or None
        metadata_changed = True
    if payload.description is not None:
        config.description = payload.description
        metadata_changed = True
    db.commit()
    if new_owner is not None and config.owner_id != new_owner.id:
        hand_over_client(db, config=config, new_owner=new_owner, actor=actor.username)
    db.refresh(config)

    ha_sync_task_id: str | None = None
    if renewed_days is not None:
        queued = enqueue_maybe_replicate_cert_renew(
            db,
            node_id=config.node_id,
            primary_config=config,
            cert_expire_days=renewed_days,
            created_by_username=actor.username,
        )
        if queued:
            ha_sync_task_id = str(queued.get("task_id") or "") or None
    if metadata_changed:
        maybe_replicate_config_metadata(db, node_id=config.node_id, primary_config=config)

    log_action(
        db,
        action="config_update",
        user_id=actor.id,
        username=actor.username,
        remote_addr=_remote_addr(request),
        details=f"id={config.id}, client={config.client_name}, owner={config.owner_id}",
    )
    return ha_sync_task_id, cert_renew_warning


def delete_managed_config(
    db: Session,
    *,
    config: VpnConfig,
    actor: User,
    guard_node: Node,
    request: Request | None = None,
) -> str:
    """Удалить клиента на его узле. Возвращает имя удалённого клиента."""
    _ensure_can_mutate(
        db,
        actor,
        config,
        plan_detail=(
            "Конфиг из плана нельзя удалять напрямую — удалите конфиг целиком в Мои конфиги "
            "или обратитесь к администратору"
        ),
    )
    if actor.role != UserRole.admin and has_own_restriction(db, config):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=RESTRICTED_CONFIG_DETAIL)
    require_ha_primary_for_client_ops(db, node=guard_node)

    deleted_id = config.id
    client_name = config.client_name
    owner = db.get(User, config.owner_id)
    was_in_plan = owner is not None and is_in_plan_config(db, owner, config)
    deprovision_config(db, config=config, actor_username=actor.username, notify=True, request=request)
    if was_in_plan and owner is not None:
        owner.provision_state = recompute_provision_state(db, owner)
        db.commit()
        enqueue_user_provision(
            db,
            user_id=owner.id,
            actor_username=actor.username,
            confirm_deletions=False,
        )
    log_action(
        db,
        action="config_delete",
        user_id=actor.id,
        username=actor.username,
        remote_addr=_remote_addr(request),
        details=f"id={deleted_id}, client={client_name}",
    )
    return client_name
