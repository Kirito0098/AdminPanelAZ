"""Upstream DNS choice for the AntiZapret resolvers of the active node."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import get_db
from app.models import User
from app.schemas import DnsServersStateOut, DnsServersUpdate
from app.services.action_log import log_action
from app.services.dns_restore import remember_dns, replica_choice, show_saved_dns
from app.services.node_manager import get_active_node, get_adapter_for_node
from app.services.node_sync.groups import require_ha_primary_for_config_ops
from app.services.node_sync.replica_apply import enqueue_replica_apply

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/dns-servers", tags=["dns-servers"])


def _proxy_node_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Выберите VPN-узел: у прокси-узла нет DNS-резолверов",
    )


@router.get("", response_model=DnsServersStateOut)
def get_dns_servers(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    try:
        node = get_active_node(db)
        adapter = get_adapter_for_node(node)
        db.commit()
        state = adapter.get_dns_servers()
        show_saved_dns(db, node, state)
    except NotImplementedError as exc:
        raise _proxy_node_error() from exc
    return DnsServersStateOut(**state)


@router.put("", response_model=DnsServersStateOut)
def apply_dns_servers(
    payload: DnsServersUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    node = get_active_node(db)
    require_ha_primary_for_config_ops(db, node=node)
    try:
        adapter = get_adapter_for_node(node)
        db.commit()
        params = payload.model_dump(exclude_none=True)
        result: dict[str, Any] = adapter.apply_dns_servers(**params)
        remember_dns(db, node, params, result)
    except NotImplementedError as exc:
        raise _proxy_node_error() from exc

    result["warnings"] = [*(result.get("warnings") or [])]
    replica_task_id = _replicate_to_replicas(db, node.id, payload, result)
    log_action(
        db,
        action="dns_servers_choice",
        user_id=current_user.id,
        username=current_user.username,
        details=(
            f"antizapret={payload.antizapret};vpn={payload.vpn};"
            f"restarted={','.join(result.get('restarted') or [])}"
        ),
    )
    return DnsServersStateOut(**{**result, "ha_task_id": replica_task_id})


def _replicate_to_replicas(db: Session, node_id: int, payload: DnsServersUpdate, result: dict) -> str | None:
    """DNS на репликах — фоновой задачей; kresd.conf не входит в файловую синхронизацию."""
    return enqueue_replica_apply(
        db,
        node_id,
        "dns_servers",
        replica_choice(payload.model_dump(exclude_none=True), result),
    )
