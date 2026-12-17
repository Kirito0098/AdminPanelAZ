"""Mini App «Мои конфиги»: каталог владельца по всем узлам + файлы/отправка с узла конфига.

В отличие от админского ``/tg-mini/configs`` (активный узел), маршруты ``/me/configs``
показывают только собственные конфиги текущего пользователя на всех его узлах,
HA-тени (``ha_primary_config_id IS NOT NULL``) скрыты из списка.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_tg_mini_user
from app.database import get_db
from app.models import Node, User, VpnConfig
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.client_names import parse_plan_indexes, plan_name_for_index
from app.services.node_manager import get_adapter_for_node
from app.services.profile_download_name import enrich_profile_files
from app.services.vpn_profile_visibility import (
    EMPTY_CATALOG_MESSAGE,
    filter_profile_files,
    profile_file_allowed,
    resolve_effective_visible_vpn_profiles,
)

from .helpers import SendConfigResponse, SendConfigV2Request, _send_config_file

router = APIRouter()


def _owned_primary_config_or_404(db: Session, config_id: int, user: User) -> VpnConfig:
    """Собственный не-теневой конфиг; иначе 404 с текстом «не найдено» (без утечки)."""
    config = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.id == config_id,
            VpnConfig.owner_id == user.id,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .first()
    )
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Конфигурация не найдена"
        )
    return config


def _node_for_config(db: Session, config: VpnConfig) -> Node:
    node = db.get(Node, config.node_id)
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Конфигурация не найдена"
        )
    return node


def _user_status(db: Session, user: User) -> dict:
    """Срок доступа, остаток дней, приостановка и остаток трафика для Mini App."""
    from app.services.user_traffic_limit import user_consumed_bytes

    now = datetime.now(timezone.utc)
    until = user.access_until
    if until is not None and until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    days_left = None
    if until is not None:
        days_left = max(0, math.ceil((until - now).total_seconds() / 86400))
    limit = user.traffic_limit_bytes
    consumed = user_consumed_bytes(db, user) if limit else None
    left = max(int(limit) - int(consumed), 0) if (limit is not None and consumed is not None) else None
    return {
        "access_until": until.isoformat() if until else None,
        "access_days_left": days_left,
        "access_expired": bool(until is not None and until <= now),
        "suspended": user.suspended_at is not None,
        "suspend_reason": user.suspend_reason if user.suspend_reason_visible else None,
        "traffic_limit_bytes": limit,
        "traffic_consumed_bytes": consumed,
        "traffic_bytes_left": left,
        "traffic_limit_exceeded": bool(user.traffic_limit_blocked),
    }


@router.get("/me/configs")
def me_configs(
    current_user: User = Depends(get_tg_mini_user), db: Session = Depends(get_db)
):
    """Собственные конфиги пользователя по всем узлам, сгруппированные по имени."""
    rows = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.owner_id == current_user.id,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .all()
    )
    node_ids = {config.node_id for config in rows}
    nodes = {
        node.id: node
        for node in (db.query(Node).filter(Node.id.in_(node_ids)).all() if node_ids else [])
    }

    by_name: dict[str, list[dict]] = defaultdict(list)
    for config in rows:
        node = nodes.get(config.node_id)
        by_name[config.client_name or ""].append(
            {
                "node_id": config.node_id,
                "node_label": node.name if node else str(config.node_id),
                "vpn_type": config.vpn_type.value,
                "config_id": config.id,
            }
        )

    configs_out = [
        {
            "name": name,
            "nodes": sorted(entries, key=lambda entry: (entry["node_label"], entry["vpn_type"])),
        }
        for name, entries in sorted(by_name.items())
    ]
    from app.services.user_closed_access import closed_access_payload

    base_name = (current_user.client_base_name or "").strip()
    plan_indexes = parse_plan_indexes(current_user.plan_config_indexes)
    plan_names = (
        [{"index": index, "name": plan_name_for_index(base_name, index)} for index in plan_indexes]
        if base_name
        else []
    )
    return {
        "configs": configs_out,
        "closed_access": closed_access_payload(db, current_user),
        "status": _user_status(db, current_user),
        "plan_names": plan_names,
    }


@router.get("/me/configs/{config_id}/files")
def me_config_files(
    config_id: int,
    current_user: User = Depends(get_tg_mini_user),
    db: Session = Depends(get_db),
):
    """Файлы профиля с узла конфига (не активного узла)."""
    config = _owned_primary_config_or_404(db, config_id, current_user)
    node = _node_for_config(db, config)
    adapter = get_adapter_for_node(node)
    client_name = config.client_name
    vpn_type = config.vpn_type
    db.commit()  # сетевой вызов к узлу не идёт при открытой read-транзакции SQLite
    files = adapter.get_profile_files(client_name, vpn_type)
    policy = resolve_effective_visible_vpn_profiles(db, current_user)
    files = filter_profile_files(files, policy)
    if not files:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=EMPTY_CATALOG_MESSAGE)
    return {"files": enrich_profile_files(client_name, files)}


@router.post("/me/configs/{config_id}/send", response_model=SendConfigResponse)
def me_send_config(
    config_id: int,
    payload: SendConfigV2Request,
    current_user: User = Depends(get_tg_mini_user),
    db: Session = Depends(get_db),
):
    if not get_feature_service().is_enabled("qr_downloads"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=module_disabled_message("qr_downloads"))
    config = _owned_primary_config_or_404(db, config_id, current_user)
    node = _node_for_config(db, config)
    adapter = get_adapter_for_node(node)
    client_name = config.client_name
    vpn_type = config.vpn_type
    db.commit()  # сетевой вызов к узлу не идёт при открытой read-транзакции SQLite
    files = adapter.get_profile_files(client_name, vpn_type)
    match = next((item for item in files if item.get("path") == payload.path), None)
    policy = resolve_effective_visible_vpn_profiles(db, current_user)
    if match is None or not profile_file_allowed(
        policy,
        protocol=match.get("protocol", ""),
        variant=match.get("variant", ""),
        path=match.get("path", ""),
        kind=match.get("kind", ""),
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=EMPTY_CATALOG_MESSAGE)
    return _send_config_file(
        db,
        config,
        current_user,
        path=payload.path,
        destination=payload.destination,
        install_platform=payload.platform,
    )
