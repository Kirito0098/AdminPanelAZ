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
from app.services.kresd_dns_choice import DnsServersUnsupportedError
from app.services.node_manager import get_active_adapter, get_active_node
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
        state = get_active_adapter(db).get_dns_servers()
    except NotImplementedError as exc:
        raise _proxy_node_error() from exc
    return DnsServersStateOut(**state)


@router.put("", response_model=DnsServersStateOut)
def apply_dns_servers(
    payload: DnsServersUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    require_ha_primary_for_config_ops(db)
    node = get_active_node(db)
    try:
        result: dict[str, Any] = get_active_adapter(db).apply_dns_servers(
            antizapret=payload.antizapret, vpn=payload.vpn
        )
    except NotImplementedError as exc:
        raise _proxy_node_error() from exc

    result["warnings"] = [*(result.get("warnings") or [])]
    replica_task_id = _replicate_to_replicas(db, node.id, payload)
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


def _replicate_to_replicas(db: Session, node_id: int, payload: DnsServersUpdate) -> str | None:
    """DNS на репликах — фоновой задачей; kresd.conf не входит в файловую синхронизацию."""
    return enqueue_replica_apply(
        db,
        node_id,
        lambda adapter: adapter.apply_dns_servers(antizapret=payload.antizapret, vpn=payload.vpn),
        label="DNS-серверы",
    )
