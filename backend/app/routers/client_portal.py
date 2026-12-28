"""Admin API for permanent client portal links."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_admin
from app.config import get_settings
from app.database import get_db
from app.models import User, UserRole, VpnConfig
from app.schemas import PortalAppLinksResponse, PortalAppLinksUpdate
from app.services.client_portal import (
    _active_user_token,
    ensure_portal_user,
    get_or_create_portal_token,
    get_or_create_user_portal_token,
    link_response,
    revoke_portal_token,
    revoke_user_portal_token,
    rotate_portal_token,
    resolve_portal_base_url,
    rotate_user_portal_token,
    user_link_response,
)
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.node_manager import get_active_node
from app.services.node_sync.groups import find_sync_group_containing_node
from app.services.config_access import is_config_owner
from app.services.action_log import log_action
from app.services.ip_restriction import ip_restriction_service
from app.services.portal_app_links import (
    DEFAULT_APP_URLS,
    get_portal_app_links,
    set_portal_app_links,
)

router = APIRouter(prefix="/portal", tags=["portal"])

settings = get_settings()


def _require_portal_enabled() -> None:
    service = get_feature_service()
    if not service.is_enabled("client_portal"):
        raise HTTPException(status_code=403, detail=module_disabled_message("client_portal"))


def _require_portal_domain(db: Session) -> str:
    base = resolve_portal_base_url(db)
    if not base:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Клиентский портал ещё не готов. Задайте поддомен и нажмите "
                "«Настроить под текущую публикацию» в разделе Подписка."
            ),
        )
    return base


def _configs_for_client(db: Session, client_name: str) -> list[VpnConfig]:
    name = client_name.strip()
    active = get_active_node(db)
    group, _ = find_sync_group_containing_node(db, active.id)
    node_id = group.primary_node_id if group else active.id
    return (
        db.query(VpnConfig)
        .filter(
            VpnConfig.node_id == node_id,
            VpnConfig.client_name == name,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .all()
    )


def _audit_link_action(
    db: Session,
    request: Request,
    *,
    actor: User,
    action: str,
    details: str,
    target_user_id: int | None = None,
) -> None:
    if not settings.audit_log_enabled:
        return
    log_action(
        db,
        action=action,
        user_id=actor.id,
        username=actor.username,
        remote_addr=ip_restriction_service.get_client_ip(request),
        details=details,
        target_user_id=target_user_id,
    )


def _assert_can_manage_client(user: User, db: Session, client_name: str) -> None:
    configs = _configs_for_client(db, client_name)
    if not configs:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    if user.role == UserRole.admin:
        return
    # The link gives out every protocol of the name, a foreign one included.
    if not all(is_config_owner(user, c) for c in configs):
        # Same 404 as missing — avoid probing client names via 403 vs 404.
        raise HTTPException(status_code=404, detail="Клиент не найден")


@router.get("/app-links", response_model=PortalAppLinksResponse)
def get_app_links(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Ссылки на приложения в клиентском портале (пусто — официальные)."""
    _require_portal_enabled()
    return PortalAppLinksResponse(links=get_portal_app_links(db), defaults=DEFAULT_APP_URLS)


@router.put("/app-links", response_model=PortalAppLinksResponse)
def put_app_links(
    payload: PortalAppLinksUpdate,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_portal_enabled()
    links, warnings = set_portal_app_links(db, payload.links)
    if settings.audit_log_enabled:
        log_action(
            db,
            action="portal_app_links_update",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"protocols={sorted(links)}",
        )
    return PortalAppLinksResponse(links=links, defaults=DEFAULT_APP_URLS, warnings=warnings)


@router.post("/clients/{client_name}/link")
def create_portal_link(
    client_name: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_portal_enabled()
    _require_portal_domain(db)
    _assert_can_manage_client(current_user, db, client_name)
    row = get_or_create_portal_token(db, client_name=client_name, creator=current_user)
    _audit_link_action(
        db,
        request,
        actor=current_user,
        action="portal_link_create",
        details=f"kind=client client_name={client_name}",
    )
    return link_response(db, row)


@router.post("/clients/{client_name}/rotate")
def rotate_portal_link(
    client_name: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_portal_enabled()
    _require_portal_domain(db)
    _assert_can_manage_client(current_user, db, client_name)
    row = rotate_portal_token(db, client_name=client_name, creator=current_user)
    _audit_link_action(
        db,
        request,
        actor=current_user,
        action="portal_link_rotate",
        details=f"kind=client client_name={client_name}",
    )
    return link_response(db, row)


@router.post("/clients/{client_name}/revoke")
def revoke_portal_link(
    client_name: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_portal_enabled()
    _assert_can_manage_client(current_user, db, client_name)
    revoke_portal_token(db, client_name=client_name)
    _audit_link_action(
        db,
        request,
        actor=current_user,
        action="portal_link_revoke",
        details=f"kind=client client_name={client_name}",
    )
    return {"ok": True, "client_name": client_name}


@router.get("/users/{user_id}/link")
def get_user_portal_link(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    _require_portal_enabled()
    _require_portal_domain(db)
    ensure_portal_user(db, user_id)
    row = _active_user_token(db, user_id=user_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ссылка портала ещё не создана")
    return user_link_response(db, row)


@router.post("/users/{user_id}/link")
def create_user_portal_link(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    _require_portal_enabled()
    _require_portal_domain(db)
    ensure_portal_user(db, user_id)
    row = get_or_create_user_portal_token(db, user_id=user_id, creator=admin)
    _audit_link_action(
        db,
        request,
        actor=admin,
        action="portal_user_link_create",
        details=f"kind=user user_id={user_id}",
        target_user_id=user_id,
    )
    return user_link_response(db, row)


@router.post("/users/{user_id}/rotate")
def rotate_user_portal_link(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    _require_portal_enabled()
    _require_portal_domain(db)
    ensure_portal_user(db, user_id)
    row = rotate_user_portal_token(db, user_id=user_id, creator=admin)
    _audit_link_action(
        db,
        request,
        actor=admin,
        action="portal_user_link_rotate",
        details=f"kind=user user_id={user_id}",
        target_user_id=user_id,
    )
    return user_link_response(db, row)


@router.post("/users/{user_id}/revoke")
def revoke_user_portal_link(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    _require_portal_enabled()
    ensure_portal_user(db, user_id)
    revoke_user_portal_token(db, user_id=user_id)
    _audit_link_action(
        db,
        request,
        actor=admin,
        action="portal_user_link_revoke",
        details=f"kind=user user_id={user_id}",
        target_user_id=user_id,
    )
    return {"ok": True, "user_id": user_id}
