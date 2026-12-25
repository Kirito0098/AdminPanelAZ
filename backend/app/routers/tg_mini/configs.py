"""Config catalog and delivery endpoints for Telegram Mini App."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.auth import get_tg_mini_user
from app.database import get_db
from app.models import User, UserRole, VpnConfig
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.node_manager import get_active_adapter, get_active_node
from app.services.profile_download_name import enrich_profile_files
from app.services.vpn_profile_visibility import (
    EMPTY_CATALOG_MESSAGE,
    can_create_vpn_type,
    filter_profile_files,
    profile_file_allowed,
    resolve_effective_visible_vpn_profiles,
)

from .helpers import (
    SendConfigResponse,
    SendConfigV2Request,
    _get_accessible_config,
    _send_config_file,
)

router = APIRouter()


@router.get("/configs")
def mini_configs(current_user: User = Depends(get_tg_mini_user), db: Session = Depends(get_db)):
    from app.services.config_access import list_accessible_configs

    node = get_active_node(db)
    query = db.query(VpnConfig).filter(VpnConfig.node_id == node.id).options(joinedload(VpnConfig.owner))
    rows = list_accessible_configs(db, current_user, query)
    policy = resolve_effective_visible_vpn_profiles(db, current_user)
    visible_rows = [
        c
        for c in rows
        if can_create_vpn_type(policy, c.vpn_type)
    ]
    is_admin = current_user.role == UserRole.admin
    configs_out = []
    for c in visible_rows:
        show_owner = is_admin or c.owner_id == current_user.id
        configs_out.append(
            {
                "id": c.id,
                "client_name": c.client_name,
                "vpn_type": c.vpn_type.value,
                "owner_username": (c.owner.username if c.owner else None) if show_owner else None,
                "is_mine": c.owner_id == current_user.id,
                "owner_telegram_linked": (
                    bool((c.owner.telegram_id or "").strip()) if c.owner else False
                )
                if show_owner
                else False,
            }
        )
    return {"configs": configs_out}


@router.get("/configs/{config_id}/files")
def mini_config_files(
    config_id: int,
    current_user: User = Depends(get_tg_mini_user),
    db: Session = Depends(get_db),
):
    config = _get_accessible_config(db, config_id, current_user)
    adapter = get_active_adapter(db)
    client_name = config.client_name
    vpn_type = config.vpn_type
    db.commit()  # сетевой вызов к узлу не идёт при открытой read-транзакции SQLite
    files = adapter.get_profile_files(client_name, vpn_type)
    policy = resolve_effective_visible_vpn_profiles(db, current_user)
    files = filter_profile_files(files, policy)
    if not files:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=EMPTY_CATALOG_MESSAGE)
    return {"files": enrich_profile_files(config.client_name, files)}


@router.post("/configs/{config_id}/send", response_model=SendConfigResponse)
def mini_send_config(
    config_id: int,
    payload: SendConfigV2Request,
    current_user: User = Depends(get_tg_mini_user),
    db: Session = Depends(get_db),
):
    if not get_feature_service().is_enabled("qr_downloads"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=module_disabled_message("qr_downloads"))
    config = _get_accessible_config(db, config_id, current_user)
    adapter = get_active_adapter(db)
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
