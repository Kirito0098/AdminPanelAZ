import logging
import os
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_admin, tg_mini_token_allowed
from app.config import get_settings
from app.database import get_db
from app.models import Node, User, UserRole, VpnConfig, VpnType
from app.services.access_policy import (
    AccessPolicyService,
)
from app.services.access_until import set_access_until as set_policy_access_until
from app.services.action_log import log_action
from app.services.admin_notify import admin_notify_service
from app.services.node_manager import (
    get_active_adapter,
    get_active_node,
    get_adapter_for_node,
    get_node_antizapret_path,
    node_metadata_dict,
)
from app.services.node_sync.groups import require_ha_primary_for_client_ops
from app.services.node_sync.client_ops_sync import (
    apply_openvpn_disconnect_on_node,
    maybe_replicate_openvpn_disconnect,
)
from app.services.node_sync.policy_sync import (
    PolicyOp,
    maybe_replicate_policy_op,
)
from app.services.notify_time import get_client_timezone_from_request
from app.services.config_access import accessible_client_names
from app.services.shared_helpers import utcnow_naive
from app.services.traffic_limit import (
    TrafficLimitExceededError,
    parse_traffic_limit_bytes,
    parse_traffic_limit_period_days,
)
from app.services import user_subscription

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/client-access", tags=["client-access"])
settings = get_settings()

# When kicking an OpenVPN session we briefly keep the client banned so its
# automatic reconnect fails (the VPN app shows an error) instead of silently
# re-establishing the tunnel. The ban is lifted automatically afterwards.
DISCONNECT_COOLDOWN_SECONDS = max(
    0, int(os.environ.get("OPENVPN_DISCONNECT_COOLDOWN_SECONDS", "15"))
)


class BlockRequest(BaseModel):
    client_name: str
    days: int | None = Field(default=None, ge=1, le=3650)


class OpenVpnDisconnectRequest(BaseModel):
    client_name: str
    node_id: int | None = None


class OpenVpnSessionDisconnectRequest(BaseModel):
    """Одна сессия (устройство) клиента: профиль OpenVPN + его Client ID."""

    profile: str = Field(min_length=1, max_length=64)
    client_id: int = Field(ge=0, le=2_147_483_647)
    node_id: int | None = None
    # Блокировка действует на клиента целиком (banned_clients по CN), не на устройство.
    client_name: str | None = Field(default=None, min_length=1, max_length=32)
    block_minutes: int | None = Field(default=None, ge=1, le=1440)


class ExpiryRequest(BaseModel):
    client_name: str
    days: int = Field(ge=1, le=3650)
    extend: bool = False
    confirm_override: bool = False


class TrafficLimitRequest(BaseModel):
    client_name: str
    limit_value: float = Field(gt=0)
    limit_unit: str = "MB"
    limit_period_days: int | None = Field(default=None)


class AccessUntilRequest(BaseModel):
    access_until: datetime | None = None
    confirm_override: bool = False


def _owner_for_client(db: Session, *, node_id: int, client_name: str) -> User | None:
    client_key = client_name.strip()
    return (
        db.query(User)
        .join(VpnConfig, VpnConfig.owner_id == User.id)
        .filter(
            VpnConfig.node_id == node_id,
            VpnConfig.ha_primary_config_id.is_(None),
            func.lower(VpnConfig.client_name) == client_key.lower(),
        )
        .order_by(User.id.asc())
        .first()
    )


def _maybe_access_until_conflict(
    db: Session,
    *,
    client_name: str,
    access_until: datetime | None,
    confirm_override: bool,
):
    node = get_active_node(db)
    owner = _owner_for_client(db, node_id=node.id, client_name=client_name)
    if confirm_override or not user_subscription.client_access_conflicts_with_owner(
        db,
        owner=owner,
        client_access_until=access_until,
    ):
        return None

    user_until = user_subscription.get_user_access_until(owner) if owner else None
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "code": "access_until_conflict",
            "user_access_until": user_until.isoformat() if user_until else None,
            "client_access_until": access_until.isoformat() if access_until else None,
        },
    )


def _service(db: Session) -> AccessPolicyService:
    node = get_active_node(db)
    require_ha_primary_for_client_ops(db, node=node)
    return AccessPolicyService(
        db,
        antizapret_path=get_node_antizapret_path(db),
        node_id=node.id,
        node_name=node.name,
        adapter=get_active_adapter(db),
    )


def _set_access_until(
    db: Session,
    *,
    protocol: str,
    client_name: str,
    access_until: datetime | None,
    actor: str,
) -> dict:
    node = get_active_node(db)
    require_ha_primary_for_client_ops(db, node=node)
    return set_policy_access_until(db, protocol, node.id, client_name, access_until, actor=actor)


def _client_ban_details(
    action: str,
    *,
    days: int | None = None,
    block_until: str | None = None,
) -> str:
    parts = [f"action={action}"]
    if days is not None:
        parts.append(f"days={days}")
    if block_until:
        parts.append(f"block_until={block_until}")
    return " ".join(parts)


def _replicate_policy_after_success(
    db: Session,
    *,
    client_name: str,
    vpn_type: VpnType,
    op: PolicyOp,
    actor: str,
    **kwargs,
) -> None:
    node = get_active_node(db)
    maybe_replicate_policy_op(
        db,
        node_id=node.id,
        client_name=client_name,
        vpn_type=vpn_type,
        op=op,
        actor=actor,
        **kwargs,
    )


def _notify_client_ban(
    db: Session,
    request: Request,
    user: User,
    *,
    client_name: str,
    target_type: str,
    action: str,
    days: int | None = None,
    block_until: str | None = None,
) -> None:
    node = get_active_node(db)
    admin_notify_service.send_client_ban(
        db,
        actor_username=user.username,
        target_name=client_name,
        target_type=target_type,
        details=_client_ban_details(action, days=days, block_until=block_until),
        node_id=node.id,
        node_name=node.name,
        client_timezone=get_client_timezone_from_request(request),
    )


@router.get("/policies")
@tg_mini_token_allowed
def list_policies(
    clients: str = "",
    traffic_period: str = "30",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return access policies for requested clients.

    Admins may query any client. Non-admins only receive policies for configs
    they own on the active node (mutations remain admin-only).
    ``traffic_period`` is the card display window: ``1``, ``7``, ``30``, ``90``
    days or ``all``. It never affects limit accounting.
    """
    names = [c.strip() for c in clients.split(",") if c.strip()] if clients else []
    return _policies_payload(db, current_user, names, traffic_period)


class PoliciesBatchRequest(BaseModel):
    clients: list[str] | str = Field(default_factory=list)
    traffic_period: str = "30"


@router.post("/policies")
@tg_mini_token_allowed
def list_policies_batch(
    payload: PoliciesBatchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Same policies as GET /policies, but the names travel in the body.

    A URL with hundreds of client names was silently cut by intermediaries.
    """
    if isinstance(payload.clients, str):
        names = [c.strip() for c in payload.clients.split(",") if c.strip()]
    else:
        names = [c.strip() for c in payload.clients if c.strip()]
    return _policies_payload(db, current_user, names, payload.traffic_period)


def _policies_payload(db: Session, current_user: User, names: list[str], traffic_period: str):
    if not names:
        return {}
    raw_period = (traffic_period or "30").strip().lower()
    if raw_period == "all":
        display_days = None
    else:
        try:
            display_days = int(raw_period)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Период трафика: 1, 7, 30, 90 дней или all",
            ) from exc
        if display_days not in (1, 7, 30, 90):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Период трафика: 1, 7, 30, 90 дней или all",
            )
    if current_user.role != UserRole.admin:
        allowed = accessible_client_names(db, current_user, node_id=get_active_node(db).id)
        allowed_lower = {name.lower() for name in allowed}
        names = [name for name in names if name.lower() in allowed_lower]
        if not names:
            return {}
    svc = _service(db)
    return svc.get_all_policies(names, traffic_display_days=display_days)


@router.get("/openvpn/{client_name}")
def get_openvpn_policy(client_name: str, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return _service(db).get_openvpn_policy(client_name)


@router.post("/openvpn/temp-block")
@tg_mini_token_allowed
def openvpn_temp_block(payload: BlockRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    if not payload.days:
        raise HTTPException(status_code=400, detail="Укажите срок блокировки")
    result = _service(db).openvpn_temp_block(payload.client_name, payload.days, actor=user.username)
    log_action(db, action="openvpn_temp_block", user_id=user.id, username=user.username,
               details=f"{payload.client_name} {payload.days}d", remote_addr=request.client.host)
    _notify_client_ban(
        db,
        request,
        user,
        client_name=payload.client_name,
        target_type="openvpn",
        action="temp_block",
        days=payload.days,
        block_until=result.get("block_until"),
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.openvpn,
        op="block_temp",
        actor=user.username,
        days=payload.days,
    )
    return result


@router.post("/openvpn/permanent-block")
@tg_mini_token_allowed
def openvpn_perm_block(payload: BlockRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    result = _service(db).openvpn_permanent_block(payload.client_name, actor=user.username)
    log_action(db, action="openvpn_perm_block", user_id=user.id, username=user.username,
               details=payload.client_name, remote_addr=request.client.host)
    _notify_client_ban(
        db,
        request,
        user,
        client_name=payload.client_name,
        target_type="openvpn",
        action="permanent_block",
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.openvpn,
        op="block_permanent",
        actor=user.username,
    )
    return result


@router.post("/openvpn/unblock")
@tg_mini_token_allowed
def openvpn_unblock(payload: BlockRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        result = _service(db).openvpn_unblock(payload.client_name, actor=user.username)
    except TrafficLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": str(exc), "error_code": exc.error_code},
        ) from exc
    log_action(db, action="openvpn_unblock", user_id=user.id, username=user.username,
               details=payload.client_name, remote_addr=request.client.host)
    _notify_client_ban(
        db,
        request,
        user,
        client_name=payload.client_name,
        target_type="openvpn",
        action="unblock",
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.openvpn,
        op="unblock",
        actor=user.username,
    )
    return result


@router.post("/openvpn/disconnect")
def openvpn_disconnect(payload: OpenVpnDisconnectRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    node = db.get(Node, payload.node_id) if payload.node_id is not None else get_active_node(db)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    client_name = payload.client_name
    cooldown = DISCONNECT_COOLDOWN_SECONDS

    try:
        result = apply_openvpn_disconnect_on_node(
            db,
            node,
            client_name,
            cooldown_seconds=cooldown,
        )
    except HTTPException:
        # Таймаут/занятость/ключ узла — уже типизированы (502/503/504/401), не переводим в 500.
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("message", "Не удалось отключить"))

    log_action(
        db,
        action="openvpn_disconnect",
        user_id=user.id,
        username=user.username,
        details=f"{client_name} ({result.get('profile', '')}) cooldown={cooldown}s",
        remote_addr=request.client.host,
    )
    maybe_replicate_openvpn_disconnect(
        db,
        node_id=node.id,
        client_name=client_name,
        cooldown_seconds=cooldown,
    )
    return result


def _apply_openvpn_temp_block(
    db: Session, node: Node, client_name: str, minutes: int, actor: str | None
) -> datetime:
    """Короткая блокировка клиента на N минут: banned_clients + авто-снятие по сроку.

    Возвращает срок: реплики HA получают тот же срок, а не своё окно «N минут от сейчас».
    """
    raw_path = node_metadata_dict(node).get("antizapret_path") or get_settings().antizapret_path
    service = AccessPolicyService(
        db,
        antizapret_path=Path(str(raw_path)),
        node_id=node.id,
        node_name=node.name,
        adapter=get_adapter_for_node(node),
    )
    until = utcnow_naive() + timedelta(minutes=int(minutes))
    service.openvpn_temp_block_until(client_name, until, actor=actor)
    return until


@router.post("/openvpn/disconnect-session")
def openvpn_disconnect_session(
    payload: "OpenVpnSessionDisconnectRequest",
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    """Отключить одно устройство (сессию) клиента, по желанию — с блокировкой на N минут.

    В отличие от ``/openvpn/disconnect`` не ставит cooldown на 15 с: рвётся ровно одна
    сессия по OpenVPN Client ID. Блокировка (``block_minutes``) действует на клиента
    целиком — OpenVPN банит common name, а не отдельное устройство.
    """
    if payload.block_minutes is not None and not payload.client_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Для блокировки укажите имя клиента",
        )
    node = db.get(Node, payload.node_id) if payload.node_id is not None else get_active_node(db)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    if payload.block_minutes is not None:
        # Блокировка — политика клиента: на реплике запрещена, срок уезжает на реплики.
        require_ha_primary_for_client_ops(db, node=node)

    adapter = get_adapter_for_node(node)
    result = adapter.kill_openvpn_session(payload.profile, payload.client_id)
    if not result.get("success"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=result.get("message", "Не удалось отключить устройство"),
        )

    block_until: datetime | None = None
    if payload.block_minutes is not None and payload.client_name:
        block_until = _apply_openvpn_temp_block(
            db, node, payload.client_name, payload.block_minutes, user.username
        )
        result["block_minutes"] = payload.block_minutes
        result["blocked_client"] = payload.client_name

    log_action(
        db,
        action="openvpn_disconnect_session",
        user_id=user.id,
        username=user.username,
        details=(
            f"profile={payload.profile} cid={payload.client_id} node={node.name}"
            + (
                f" block={payload.block_minutes}m client={payload.client_name}"
                if payload.block_minutes is not None
                else ""
            )
        ),
        remote_addr=request.client.host if request.client else None,
    )
    if block_until is not None and payload.client_name:
        maybe_replicate_policy_op(
            db,
            node_id=node.id,
            client_name=payload.client_name,
            vpn_type=VpnType.openvpn,
            op="block_temp",
            actor=user.username,
            block_until=block_until,
        )
    return result


@router.get("/wireguard/{client_name}")
def get_wg_policy(client_name: str, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return _service(db).get_wg_policy(client_name)


@router.post("/wireguard/set-expiry")
def wg_set_expiry(payload: ExpiryRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    service = _service(db)
    # expires_at is the WireGuard access deadline, so this path needs the same
    # owner conflict guard as the …/access-until endpoints.
    conflict = _maybe_access_until_conflict(
        db,
        client_name=payload.client_name,
        access_until=service.wg_expiry_target(payload.client_name, payload.days, extend=payload.extend),
        confirm_override=payload.confirm_override,
    )
    if conflict is not None:
        return conflict
    result = service.wg_set_expiry(payload.client_name, payload.days, extend=payload.extend, actor=user.username)
    log_action(db, action="wg_set_expiry", user_id=user.id, username=user.username,
               details=f"{payload.client_name} {payload.days}d", remote_addr=request.client.host)
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.wireguard,
        op="set_wg_expiry",
        actor=user.username,
        days=payload.days,
        extend=payload.extend,
    )
    return result


@router.patch("/openvpn/{client_name}/access-until")
@tg_mini_token_allowed
def openvpn_set_access_until(
    client_name: str,
    payload: AccessUntilRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    conflict = _maybe_access_until_conflict(
        db,
        client_name=client_name,
        access_until=payload.access_until,
        confirm_override=payload.confirm_override,
    )
    if conflict is not None:
        return conflict
    result = _set_access_until(
        db,
        protocol="openvpn",
        client_name=client_name,
        access_until=payload.access_until,
        actor=user.username,
    )
    log_action(
        db,
        action="openvpn_set_access_until",
        user_id=user.id,
        username=user.username,
        details=f"{client_name} {payload.access_until.isoformat() if payload.access_until else 'null'}",
        remote_addr=request.client.host,
    )
    _replicate_policy_after_success(
        db,
        client_name=client_name,
        vpn_type=VpnType.openvpn,
        op="set_access_until",
        actor=user.username,
        access_until=payload.access_until,
    )
    return result


@router.patch("/wireguard/{client_name}/access-until")
@tg_mini_token_allowed
def wg_set_access_until(
    client_name: str,
    payload: AccessUntilRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    conflict = _maybe_access_until_conflict(
        db,
        client_name=client_name,
        access_until=payload.access_until,
        confirm_override=payload.confirm_override,
    )
    if conflict is not None:
        return conflict
    result = _set_access_until(
        db,
        protocol="wireguard",
        client_name=client_name,
        access_until=payload.access_until,
        actor=user.username,
    )
    log_action(
        db,
        action="wg_set_access_until",
        user_id=user.id,
        username=user.username,
        details=f"{client_name} {payload.access_until.isoformat() if payload.access_until else 'null'}",
        remote_addr=request.client.host,
    )
    _replicate_policy_after_success(
        db,
        client_name=client_name,
        vpn_type=VpnType.wireguard,
        op="set_access_until",
        actor=user.username,
        access_until=payload.access_until,
    )
    return result


@router.patch("/amneziawg2/{client_name}/access-until")
@tg_mini_token_allowed
def awg2_set_access_until(
    client_name: str,
    payload: AccessUntilRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    conflict = _maybe_access_until_conflict(
        db,
        client_name=client_name,
        access_until=payload.access_until,
        confirm_override=payload.confirm_override,
    )
    if conflict is not None:
        return conflict
    result = _set_access_until(
        db,
        protocol="amneziawg2",
        client_name=client_name,
        access_until=payload.access_until,
        actor=user.username,
    )
    log_action(
        db,
        action="awg2_set_access_until",
        user_id=user.id,
        username=user.username,
        details=f"{client_name} {payload.access_until.isoformat() if payload.access_until else 'null'}",
        remote_addr=request.client.host,
    )
    _replicate_policy_after_success(
        db,
        client_name=client_name,
        vpn_type=VpnType.amneziawg2,
        op="set_access_until",
        actor=user.username,
        access_until=payload.access_until,
    )
    return result


@router.post("/{client_name}/access-until/sync-from-owner")
def sync_client_access_until_from_owner(
    client_name: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    node = get_active_node(db)
    require_ha_primary_for_client_ops(db, node=node)
    owner = _owner_for_client(db, node_id=node.id, client_name=client_name)
    if owner is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Клиент не найден")

    result = user_subscription.sync_client_access_until_from_owner(
        db,
        owner=owner,
        node_id=node.id,
        client_name=client_name,
        actor=user.username,
        commit=True,
    )
    log_action(
        db,
        action="client_access_until_sync_from_owner",
        user_id=user.id,
        username=user.username,
        details=f"{client_name} {result.get('access_until') or 'null'}",
        remote_addr=request.client.host,
    )
    return result


@router.post("/wireguard/temp-block")
@tg_mini_token_allowed
def wg_temp_block(payload: BlockRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    if not payload.days:
        raise HTTPException(status_code=400, detail="Укажите срок блокировки")
    result = _service(db).wg_temp_block(payload.client_name, payload.days, actor=user.username)
    log_action(db, action="wg_temp_block", user_id=user.id, username=user.username,
               details=f"{payload.client_name} {payload.days}d", remote_addr=request.client.host)
    _notify_client_ban(
        db,
        request,
        user,
        client_name=payload.client_name,
        target_type="wireguard",
        action="temp_block",
        days=payload.days,
        block_until=result.get("block_until"),
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.wireguard,
        op="block_temp",
        actor=user.username,
        days=payload.days,
    )
    return result


@router.post("/wireguard/permanent-block")
@tg_mini_token_allowed
def wg_perm_block(payload: BlockRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    result = _service(db).wg_permanent_block(payload.client_name, actor=user.username)
    log_action(db, action="wg_perm_block", user_id=user.id, username=user.username,
               details=payload.client_name, remote_addr=request.client.host)
    _notify_client_ban(
        db,
        request,
        user,
        client_name=payload.client_name,
        target_type="wireguard",
        action="permanent_block",
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.wireguard,
        op="block_permanent",
        actor=user.username,
    )
    return result


@router.post("/wireguard/unblock")
@tg_mini_token_allowed
def wg_unblock(payload: BlockRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        result = _service(db).wg_unblock(payload.client_name, actor=user.username)
    except TrafficLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": str(exc), "error_code": exc.error_code},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    log_action(db, action="wg_unblock", user_id=user.id, username=user.username,
               details=payload.client_name, remote_addr=request.client.host)
    _notify_client_ban(
        db,
        request,
        user,
        client_name=payload.client_name,
        target_type="wireguard",
        action="unblock",
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.wireguard,
        op="unblock",
        actor=user.username,
    )
    return result


@router.post("/amneziawg2/temp-block")
def awg2_temp_block(payload: BlockRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    if not payload.days:
        raise HTTPException(status_code=400, detail="Укажите срок блокировки")
    result = _service(db).awg2_temp_block(payload.client_name, payload.days, actor=user.username)
    log_action(
        db,
        action="awg2_temp_block",
        user_id=user.id,
        username=user.username,
        details=f"{payload.client_name} {payload.days}d",
        remote_addr=request.client.host,
    )
    _notify_client_ban(
        db,
        request,
        user,
        client_name=payload.client_name,
        target_type="amneziawg2",
        action="temp_block",
        days=payload.days,
        block_until=result.get("block_until"),
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.amneziawg2,
        op="block_temp",
        actor=user.username,
        days=payload.days,
    )
    return result


@router.post("/amneziawg2/permanent-block")
def awg2_perm_block(payload: BlockRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    result = _service(db).awg2_permanent_block(payload.client_name, actor=user.username)
    log_action(
        db,
        action="awg2_perm_block",
        user_id=user.id,
        username=user.username,
        details=payload.client_name,
        remote_addr=request.client.host,
    )
    _notify_client_ban(
        db,
        request,
        user,
        client_name=payload.client_name,
        target_type="amneziawg2",
        action="permanent_block",
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.amneziawg2,
        op="block_permanent",
        actor=user.username,
    )
    return result


@router.post("/amneziawg2/unblock")
def awg2_unblock(payload: BlockRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        result = _service(db).awg2_unblock(payload.client_name, actor=user.username)
    except TrafficLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": str(exc), "error_code": exc.error_code},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    log_action(
        db,
        action="awg2_unblock",
        user_id=user.id,
        username=user.username,
        details=payload.client_name,
        remote_addr=request.client.host,
    )
    _notify_client_ban(
        db,
        request,
        user,
        client_name=payload.client_name,
        target_type="amneziawg2",
        action="unblock",
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.amneziawg2,
        op="unblock",
        actor=user.username,
    )
    return result


@router.post("/amneziawg2/set-traffic-limit")
@tg_mini_token_allowed
def awg2_set_traffic_limit(
    payload: TrafficLimitRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        limit_bytes = parse_traffic_limit_bytes(payload.limit_value, payload.limit_unit)
        period_days = parse_traffic_limit_period_days(payload.limit_period_days)
        result = _service(db).awg2_set_traffic_limit(
            payload.client_name,
            limit_bytes,
            period_days=period_days,
            actor=user.username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    log_action(
        db,
        action="awg2_traffic_limit_set",
        user_id=user.id,
        username=user.username,
        details=f"{payload.client_name} {payload.limit_value}{payload.limit_unit}",
        remote_addr=request.client.host,
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.amneziawg2,
        op="set_traffic_limit",
        actor=user.username,
        limit_bytes=limit_bytes,
        period_days=period_days,
    )
    return result


@router.post("/amneziawg2/clear-traffic-limit")
def awg2_clear_traffic_limit(
    payload: BlockRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    result = _service(db).awg2_clear_traffic_limit(payload.client_name, actor=user.username)
    log_action(
        db,
        action="awg2_traffic_limit_clear",
        user_id=user.id,
        username=user.username,
        details=payload.client_name,
        remote_addr=request.client.host,
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.amneziawg2,
        op="clear_traffic_limit",
        actor=user.username,
    )
    return result


@router.post("/openvpn/set-traffic-limit")
@tg_mini_token_allowed
def openvpn_set_traffic_limit(
    payload: TrafficLimitRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        limit_bytes = parse_traffic_limit_bytes(payload.limit_value, payload.limit_unit)
        period_days = parse_traffic_limit_period_days(payload.limit_period_days)
        result = _service(db).openvpn_set_traffic_limit(
            payload.client_name,
            limit_bytes,
            period_days=period_days,
            actor=user.username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    log_action(
        db,
        action="openvpn_traffic_limit_set",
        user_id=user.id,
        username=user.username,
        details=f"{payload.client_name} {payload.limit_value}{payload.limit_unit}",
        remote_addr=request.client.host,
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.openvpn,
        op="set_traffic_limit",
        actor=user.username,
        limit_bytes=limit_bytes,
        period_days=period_days,
    )
    return result


@router.post("/openvpn/clear-traffic-limit")
def openvpn_clear_traffic_limit(
    payload: BlockRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    result = _service(db).openvpn_clear_traffic_limit(payload.client_name, actor=user.username)
    log_action(
        db,
        action="openvpn_traffic_limit_clear",
        user_id=user.id,
        username=user.username,
        details=payload.client_name,
        remote_addr=request.client.host,
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.openvpn,
        op="clear_traffic_limit",
        actor=user.username,
    )
    return result


@router.post("/wireguard/set-traffic-limit")
@tg_mini_token_allowed
def wg_set_traffic_limit(
    payload: TrafficLimitRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        limit_bytes = parse_traffic_limit_bytes(payload.limit_value, payload.limit_unit)
        period_days = parse_traffic_limit_period_days(payload.limit_period_days)
        result = _service(db).wg_set_traffic_limit(
            payload.client_name,
            limit_bytes,
            period_days=period_days,
            actor=user.username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    log_action(
        db,
        action="wg_traffic_limit_set",
        user_id=user.id,
        username=user.username,
        details=f"{payload.client_name} {payload.limit_value}{payload.limit_unit}",
        remote_addr=request.client.host,
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.wireguard,
        op="set_traffic_limit",
        actor=user.username,
        limit_bytes=limit_bytes,
        period_days=period_days,
    )
    return result


@router.post("/wireguard/clear-traffic-limit")
def wg_clear_traffic_limit(
    payload: BlockRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    result = _service(db).wg_clear_traffic_limit(payload.client_name, actor=user.username)
    log_action(
        db,
        action="wg_traffic_limit_clear",
        user_id=user.id,
        username=user.username,
        details=payload.client_name,
        remote_addr=request.client.host,
    )
    _replicate_policy_after_success(
        db,
        client_name=payload.client_name,
        vpn_type=VpnType.wireguard,
        op="clear_traffic_limit",
        actor=user.username,
    )
    return result
