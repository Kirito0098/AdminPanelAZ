import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.plural import NODES, plural_ru
from app.auth import get_current_user, require_admin
from app.config import get_settings
from app.database import get_db
from app.models import BackgroundTask, Node, NodeStatus, User, UserRole
from app.schemas import (
    ActiveNodeResponse,
    MessageResponse,
    NodeAllowFirstRemoteHostResponse,
    NodeCreate,
    NodeHaContext,
    NodeHealthResponse,
    NodeMtlsStatusResponse,
    NodeOpenVpnMultihomeBody,
    NodeOpenVpnMultihomeResponse,
    NodeRemoteHostsBody,
    NodeRemoteHostsResponse,
    NodeResponse,
    NodeRotateKeyResponse,
    NodeSshHostKeyProbe,
    NodeSshHostKeyProbeResponse,
    NodeTransportUpdate,
    NodeTransportPreflightResponse,
    NodeTransportsResponse,
    NodeUpdate,
    NodeUpdateRequest,
    NodeUpdateResult,
    NodeUpdateRollRequest,
    NodeUpdatesResponse,
    GeoRoutingHintResponse,
    ProxyDestinationBody,
    ProxyStatusResponse,
    ResourceHistoryPoint,
    ResourceHistoryResponse,
)
from app.services.resource_metrics import BUCKET_SECONDS, VALID_PERIODS, history_gaps, query_history
from app.services.node_key_rotation import rotate_node_api_key
from app.services.node_mtls_certs import get_panel_mtls_status, remove_agent_cert_for_node
from app.services.node_mtls_provision import disable_mtls, enable_mtls
from app.services.node_transport import (
    TRANSPORT_HTTP,
    TRANSPORT_MTLS,
    TRANSPORT_SSH,
    list_transports,
    resolve_transport_id,
)
from app.services.node_health import is_agent_outdated
from app.services.node_manager import (
    _node_kind,
    _resolve_active_node,
    check_node_health,
    clear_active_node_id,
    sync_local_node,
    first_active_remote_node,
    get_active_node,
    get_active_node_id,
    get_adapter_for_node,
    get_proxy_adapter,
    is_ha_replica_node,
    node_metadata_dict,
    purge_node_related,
    set_active_node_id,
    store_api_key,
    update_node_from_health,
    validate_node_host,
)
from app.services.action_log import log_action
from app.services.proxy_node_endpoint import duplicate_proxy_node_ids, require_unique_proxy_endpoint
from app.services.crypto import encrypt_secret
from app.services.feature_guards import module_disabled_message
from app.services.feature_toggles import (
    is_node_ssh_transport_enabled,
    is_nodes_enabled,
    is_openvpn_enabled,
    is_proxy_nodes_enabled,
)
from app.services.ip_restriction import ip_restriction_service
from app.services.node_update_roll import (
    NodeUpdateBusyError,
    NodeUpdateRollConflictError,
    enqueue_node_update_roll,
    node_update_lock,
    node_update_roll_enqueue_lock,
)
from app.services.background_tasks import background_task_service
from app.services.geo_routing_hint import build_geo_routing_hint
from app.services.ssh_tunnel_pool import (
    SshTunnelError,
    SshTunnelPool,
    discover_ssh_host_key_text,
    forget_ssh_host_key,
    get_ssh_tunnel_pool,
    normalize_ssh_host_key_fingerprint,
    ssh_host_key_fingerprint as compute_ssh_host_key_fingerprint,
    stored_ssh_host_key_text,
)
from app.services.telegram_transport import forget_relay_node
from app.services.node_transport_preflight import preflight_transport_switch, resolve_ssh_connection_fields
from app.services.config_apply_queue import enqueue_doall_and_replicate
from app.services.expected_node import forget_expected_node
from app.services.node_sync.groups import (
    _client_counts_by_node,
    build_ha_node_context,
    find_group_for_node,
    require_ha_primary_for_config_ops,
    require_ha_primary_for_node_activation,
)
from app.services.openvpn_remote_hosts import (
    RemoteHostsError,
    append_host_to_allow_ips,
    hosts_to_json,
    normalize_hosts,
    parse_hosts_json,
    sync_openvpn_host_from_remotes,
)

NODE_KIND_VPN = "vpn"
NODE_KIND_PROXY = "proxy"
PROXY_DEFAULT_PORT = 9101
VPN_DEFAULT_PORT = 9100

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/nodes", tags=["nodes"])
settings = get_settings()


def _validate_linked_vpn_node_id(
    db: Session,
    *,
    linked_vpn_node_id: int | None,
    node_kind: str,
) -> int | None:
    """Proxy-only optional FK to a VPN node (HA membership resolved in UI)."""
    if linked_vpn_node_id is None:
        return None
    if node_kind != NODE_KIND_PROXY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Связанный VPN-узел можно задать только для прокси-узла",
        )
    linked = db.query(Node).filter(Node.id == linked_vpn_node_id).first()
    if not linked or linked.node_kind != NODE_KIND_VPN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="linked_vpn_node_id должен ссылаться на существующий VPN-узел",
        )
    return linked_vpn_node_id


def _require_nodes_module(db) -> None:
    if not is_nodes_enabled(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=module_disabled_message("nodes"),
        )


def _require_openvpn_module() -> None:
    if not is_openvpn_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=module_disabled_message("openvpn"),
        )


def _detach_node_for_network(db: Session, node: Node) -> None:
    if node in db:
        db.refresh(node)
        db.expunge(node)
    db.commit()


def _active_node_update_roll(db: Session) -> BackgroundTask | None:
    return (
        db.query(BackgroundTask)
        .filter(
            BackgroundTask.task_type == "node_update_roll",
            BackgroundTask.status.in_(["queued", "running"]),
        )
        .first()
    )


@router.post("/update-roll")
def rolling_node_update(
    payload: NodeUpdateRollRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_nodes_module(db)
    try:
        task_id = enqueue_node_update_roll(db, node_ids=payload.node_ids, actor_username=admin.username)
    except NodeUpdateRollConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    task = background_task_service.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Не удалось создать задачу")

    if settings.audit_log_enabled:
        log_action(
            db,
            action="node_update_roll_queued",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"nodes={','.join(str(x) for x in payload.node_ids)}",
        )

    return background_task_service.build_accepted_payload(
        task,
        f"Обновление агентов: {plural_ru(len(payload.node_ids), NODES)} в очереди",
    )


def _node_transport_value(node: Node) -> str:
    try:
        return resolve_transport_id(node)
    except ValueError:
        return TRANSPORT_HTTP


def _to_response(node: Node, *, duplicate_endpoint: bool = False) -> NodeResponse:
    transport = _node_transport_value(node)
    meta = node_metadata_dict(node)
    awg2_installed = meta.get("awg2_installed")
    if awg2_installed is not None:
        awg2_installed = bool(awg2_installed)
    return NodeResponse(
        id=node.id,
        name=node.name,
        host=node.host,
        port=node.port,
        node_kind=node.node_kind,
        status=node.status,
        is_local=node.is_local,
        transport=transport,
        mtls_enabled=False if node.is_local else (transport == TRANSPORT_MTLS),
        ssh_host=getattr(node, "ssh_host", None),
        ssh_port=node.ssh_port,
        ssh_username=getattr(node, "ssh_username", None),
        ssh_key_configured=bool(node.ssh_private_key_encrypted.strip()),
        ssh_remote_agent_host=node.ssh_remote_agent_host,
        ssh_remote_agent_port=getattr(node, "ssh_remote_agent_port", None),
        ssh_host_key_fingerprint=compute_ssh_host_key_fingerprint(stored_ssh_host_key_text(node)),
        destination_ip=getattr(node, "destination_ip", None),
        linked_vpn_node_id=getattr(node, "linked_vpn_node_id", None),
        portal_label=getattr(node, "portal_label", None),
        last_seen_at=node.last_seen_at,
        metadata=meta,
        awg2_installed=awg2_installed if _node_kind(node) != NODE_KIND_PROXY else None,
        agent_outdated=not node.is_local
        and _node_kind(node) != NODE_KIND_PROXY
        and is_agent_outdated(meta.get("agent_version")),
        duplicate_proxy_endpoint=duplicate_endpoint,
        created_at=node.created_at,
        updated_at=node.updated_at,
    )


def _drop_ssh_tunnel_if_needed(node_id: int, current_transport: str) -> None:
    if current_transport == TRANSPORT_SSH:
        get_ssh_tunnel_pool().drop(node_id)


def _abort_failed_node_create(db: Session, node: Node, *, made_active: bool) -> None:
    """Remove a just-created node if post-create transport setup failed."""
    node_id = int(node.id)
    try:
        get_ssh_tunnel_pool().drop(node_id)
    except Exception as exc:
        logger.debug("node %s: ssh tunnel drop failed during create abort: %s", node_id, exc)
    try:
        db.rollback()
    except Exception as exc:
        logger.debug("node %s: rollback failed during create abort: %s", node_id, exc)
    row = db.query(Node).filter(Node.id == node_id).first()
    if row is not None:
        db.delete(row)
        db.commit()
    remove_agent_cert_for_node(node_id)
    if made_active and get_active_node_id(db) == node_id:
        clear_active_node_id(db)
        db.commit()


def _normalize_optional_text(value: str | None) -> str:
    if value is None:
        return ""
    return value.strip()


def _apply_ssh_transport_update(node: Node, body: NodeTransportUpdate, db: Session) -> Node:
    if not is_node_ssh_transport_enabled(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=module_disabled_message("node_ssh_transport"),
        )

    updates = body.model_dump(exclude_unset=True)
    has_ssh_field_updates = any(
        key in updates
        for key in (
            "ssh_host",
            "ssh_port",
            "ssh_username",
            "ssh_private_key",
            "ssh_passphrase",
            "ssh_remote_agent_host",
            "ssh_remote_agent_port",
            "ssh_host_key_fingerprint",
        )
    )
    if _node_transport_value(node) == TRANSPORT_SSH and not has_ssh_field_updates:
        return node

    fields = resolve_ssh_connection_fields(node, body)
    previous_ssh_host = _normalize_optional_text(getattr(node, "ssh_host", None))
    previous_ssh_port = node.ssh_port
    endpoint_changed = bool(previous_ssh_host) and (
        (previous_ssh_host, previous_ssh_port) != (fields.ssh_host, fields.ssh_port)
    )
    stored_pin = stored_ssh_host_key_text(node)
    pin_usable = bool(stored_pin) and not endpoint_changed
    requested_fp = normalize_ssh_host_key_fingerprint(body.ssh_host_key_fingerprint)
    new_pin_text: str | None = None
    if requested_fp or not pin_usable:
        if not requested_fp:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Подтвердите отпечаток SSH-сервера: получите отпечаток (SHA256) и передайте "
                    "его в поле ssh_host_key_fingerprint"
                ),
            )
        try:
            discovered_text = discover_ssh_host_key_text(fields.ssh_host, fields.ssh_port)
        except SshTunnelError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Не удалось получить отпечаток SSH-сервера: {exc}",
            ) from exc
        discovered_fp = compute_ssh_host_key_fingerprint(discovered_text)
        if not discovered_fp:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Не удалось вычислить отпечаток SSH-сервера",
            )
        if requested_fp != discovered_fp:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Отпечаток SSH-сервера не совпадает (сервер: {discovered_fp})",
            )
        new_pin_text = discovered_text

    if fields.private_key_plain is not None:
        node.ssh_private_key_encrypted = encrypt_secret(fields.private_key_plain, get_settings().secret_key)
    if fields.passphrase_plain is not None:
        node.ssh_passphrase_encrypted = encrypt_secret(fields.passphrase_plain, get_settings().secret_key)

    node.ssh_host = fields.ssh_host
    node.ssh_port = fields.ssh_port
    node.ssh_username = fields.ssh_username
    node.ssh_remote_agent_host = fields.ssh_remote_agent_host
    node.ssh_remote_agent_port = fields.ssh_remote_agent_port
    if endpoint_changed or new_pin_text is not None:
        forget_ssh_host_key(node)
    if new_pin_text is not None:
        SshTunnelPool.store_expected_host_key_text(node, new_pin_text)
    node.transport = TRANSPORT_SSH
    node.mtls_enabled = False
    node.updated_at = datetime.utcnow()
    db.add(node)
    db.commit()
    db.refresh(node)
    get_ssh_tunnel_pool().drop(node.id)
    return node


def _active_node_response(
    db: Session, node: Node, current_user: User, *, default_node_id: int | None = None
) -> ActiveNodeResponse:
    ha_data = build_ha_node_context(db, node.id)
    is_admin = current_user.role == UserRole.admin
    node_response = _to_response(node)
    ha = NodeHaContext(**ha_data) if ha_data else None
    if not is_admin:
        node_response = node_response.model_copy(
            update={
                "host": "hidden",
                "port": 1,
                "ssh_host": None,
                "ssh_username": None,
                "ssh_key_configured": False,
                "ssh_remote_agent_host": None,
                "ssh_remote_agent_port": None,
                "ssh_host_key_fingerprint": None,
                "destination_ip": None,
                "metadata": {},
            }
        )
        if ha is not None:
            ha = ha.model_copy(
                update={
                    "sync_group_id": 0,
                    "group_name": "",
                    "shared_domain": "",
                    "shared_domain_wireguard": None,
                    "primary_node_id": 0,
                    "primary_node_name": None,
                }
            )
    return ActiveNodeResponse(node=node_response, ha=ha, default_node_id=default_node_id if is_admin else None)


@router.get("", response_model=list[NodeResponse])
def list_nodes(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    sync_local_node(db)
    nodes = db.query(Node).order_by(Node.is_local.desc(), Node.name).all()
    duplicates = duplicate_proxy_node_ids(db)
    clients = _client_counts_by_node(db, [n.id for n in nodes])
    return [
        _to_response(n, duplicate_endpoint=n.id in duplicates).model_copy(update={"client_count": clients.get(n.id, 0)})
        for n in nodes
    ]


@router.get("/geo-routing-hint", response_model=GeoRoutingHintResponse)
def geo_routing_hint(
    request: Request,
    client_ip: str | None = Query(default=None, description="Публичный IP клиента (опционально)"),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    resolved_ip = client_ip or ip_restriction_service.get_client_ip(request)
    return build_geo_routing_hint(db, client_ip=resolved_ip)


@router.post("", response_model=NodeResponse, status_code=status.HTTP_201_CREATED)
def create_node(
    payload: NodeCreate,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_nodes_module(db)
    kind = (payload.node_kind or NODE_KIND_VPN).strip().lower()
    if kind not in (NODE_KIND_VPN, NODE_KIND_PROXY):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="node_kind должен быть vpn или proxy",
        )
    host = validate_node_host(payload.host)
    if not payload.api_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="API-ключ обязателен для удалённого узла")
    # /api/nodes is ALWAYS_ALLOWED — enforce proxy_nodes toggle at handler level.
    if kind == NODE_KIND_PROXY and not is_proxy_nodes_enabled(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=module_disabled_message("proxy_nodes"),
        )

    if payload.port is not None:
        port = payload.port
    elif kind == NODE_KIND_PROXY:
        port = PROXY_DEFAULT_PORT
    else:
        port = VPN_DEFAULT_PORT

    if kind == NODE_KIND_PROXY:
        require_unique_proxy_endpoint(db, host=host, port=port)

    linked_vpn_node_id = _validate_linked_vpn_node_id(
        db,
        linked_vpn_node_id=payload.linked_vpn_node_id,
        node_kind=kind,
    )

    destination_ip: str | None = (payload.destination_ip or "").strip() or None
    if kind == NODE_KIND_PROXY and destination_ip is not None:
        from proxy_agent.iptables_dest import validate_destination_ip

        try:
            destination_ip = validate_destination_ip(destination_ip)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc) or "DESTINATION должен быть IPv4-адресом",
            ) from exc

    wanted_transport = (payload.transport or TRANSPORT_HTTP).strip().lower()
    if wanted_transport not in (TRANSPORT_HTTP, TRANSPORT_MTLS, TRANSPORT_SSH):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Неизвестный transport: {payload.transport}",
        )

    # Fail fast before insert so a rejected SSH/mTLS request never leaves an HTTP orphan.
    if wanted_transport == TRANSPORT_SSH:
        if not is_node_ssh_transport_enabled(db):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=module_disabled_message("node_ssh_transport"),
            )
        if not (payload.ssh_username or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ssh_username обязателен для SSH transport",
            )
        if not (payload.ssh_private_key or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Для SSH transport нужен приватный ключ",
            )
        if not (payload.ssh_host_key_fingerprint or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Подтвердите отпечаток SSH-сервера: получите отпечаток (SHA256) и передайте "
                    "его в поле ssh_host_key_fingerprint"
                ),
            )

    key_hash, key_encrypted = store_api_key(payload.api_key)
    node = Node(
        name=payload.name.strip(),
        host=host,
        port=port,
        api_key_hash=key_hash,
        api_key_encrypted=key_encrypted,
        is_local=False,
        transport=TRANSPORT_HTTP,
        mtls_enabled=False,
        node_kind=kind,
        destination_ip=destination_ip,
        linked_vpn_node_id=linked_vpn_node_id,
        status=NodeStatus.unknown,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)

    # Proxy nodes must never become the active VPN node.
    made_active = False
    if kind == NODE_KIND_VPN and not get_active_node_id(db):
        set_active_node_id(db, node.id)
        db.commit()
        made_active = True

    try:
        if wanted_transport == TRANSPORT_SSH:
            ssh_data: dict = {
                "transport": TRANSPORT_SSH,
                "ssh_host": payload.ssh_host or host,
            }
            if payload.ssh_port is not None:
                ssh_data["ssh_port"] = payload.ssh_port
            if payload.ssh_username is not None:
                ssh_data["ssh_username"] = payload.ssh_username
            if payload.ssh_private_key is not None:
                ssh_data["ssh_private_key"] = payload.ssh_private_key
            if payload.ssh_passphrase is not None:
                ssh_data["ssh_passphrase"] = payload.ssh_passphrase
            if payload.ssh_remote_agent_host is not None:
                ssh_data["ssh_remote_agent_host"] = payload.ssh_remote_agent_host
            if payload.ssh_remote_agent_port is not None:
                ssh_data["ssh_remote_agent_port"] = payload.ssh_remote_agent_port
            if payload.ssh_host_key_fingerprint is not None:
                ssh_data["ssh_host_key_fingerprint"] = payload.ssh_host_key_fingerprint
            node = _apply_ssh_transport_update(node, NodeTransportUpdate(**ssh_data), db)
        elif wanted_transport == TRANSPORT_MTLS:
            try:
                node = enable_mtls(db, node, admin)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=str(exc),
                ) from exc
            except HTTPException:
                # The certificates are on the node: without the card it could not be reached again.
                if not node.mtls_enabled:
                    raise
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Не удалось включить mTLS: {exc}",
                ) from exc
    except HTTPException:
        _abort_failed_node_create(db, node, made_active=made_active)
        raise
    except Exception as exc:
        _abort_failed_node_create(db, node, made_active=made_active)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Не удалось настроить способ связи: {exc}",
        ) from exc

    health = check_node_health(node, api_key_override=payload.api_key)
    update_node_from_health(node, health, db)
    if settings.audit_log_enabled:
        log_action(
            db,
            action="node_create",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=(
                f"name={node.name}, host={node.host}, kind={kind}, "
                f"transport={_node_transport_value(node)}"
            ),
        )
    return _to_response(node)


def _should_skip_live_health_check(node: Node) -> bool:
    cache_seconds = max(0, int(settings.node_active_health_cache_seconds))
    if cache_seconds <= 0 or node.status == NodeStatus.unknown:
        return False
    if not node.last_seen_at:
        return False
    age = (datetime.utcnow() - node.last_seen_at).total_seconds()
    return age < cache_seconds


@router.get("/active", response_model=ActiveNodeResponse)
def get_active(
    force_check: bool = Query(False, description="Принудительная live-проверка node agent"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if force_check and current_user.role != UserRole.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Требуются права администратора",
        )
    # This is the request a tab learns about a switch from: it must name the new node, not refuse.
    forget_expected_node()
    sync_local_node(db)
    default_node_id = _resolve_active_node(db).id
    node = get_active_node(db)
    if force_check or not _should_skip_live_health_check(node):
        _detach_node_for_network(db, node)
        health = check_node_health(node)
        update_node_from_health(node, health, db)
        if node in db:
            db.refresh(node)
        else:
            fresh = db.query(Node).filter(Node.id == node.id).first()
            if fresh is not None:
                node = fresh
    return _active_node_response(db, node, current_user, default_node_id=default_node_id)


@router.get("/mtls/status", response_model=NodeMtlsStatusResponse)
def node_mtls_status(_: User = Depends(require_admin)):
    return NodeMtlsStatusResponse(**get_panel_mtls_status())


@router.get("/transports", response_model=NodeTransportsResponse)
def list_node_transports(_: User = Depends(require_admin)):
    return NodeTransportsResponse(items=list_transports())


@router.post("/ssh-host-key/discover", response_model=NodeSshHostKeyProbeResponse)
def discover_node_ssh_host_key(
    payload: NodeSshHostKeyProbe,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_nodes_module(db)
    if not is_node_ssh_transport_enabled(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=module_disabled_message("node_ssh_transport"),
        )
    db.commit()
    host = validate_node_host(payload.ssh_host)
    try:
        key_text = discover_ssh_host_key_text(host, payload.ssh_port)
    except SshTunnelError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Не удалось получить отпечаток SSH-сервера: {exc}",
        ) from exc
    fingerprint = compute_ssh_host_key_fingerprint(key_text)
    if not fingerprint:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Не удалось вычислить отпечаток SSH-сервера",
        )
    return NodeSshHostKeyProbeResponse(fingerprint=fingerprint)


@router.get("/{node_id}", response_model=NodeResponse)
def get_node(node_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    return _to_response(node, duplicate_endpoint=node.id in duplicate_proxy_node_ids(db))


@router.put("/{node_id}", response_model=NodeResponse)
def update_node(
    node_id: int,
    payload: NodeUpdate,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")

    kind = node.node_kind.strip().lower()
    # /api/nodes is ALWAYS_ALLOWED — enforce only the matching module at handler level.
    if kind == NODE_KIND_PROXY:
        if not is_proxy_nodes_enabled(db):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=module_disabled_message("proxy_nodes"),
            )
    else:
        _require_nodes_module(db)

    updates = payload.model_dump(exclude_unset=True)

    if payload.name is not None:
        node.name = payload.name.strip()
    if not node.is_local:
        new_host = validate_node_host(payload.host) if payload.host is not None else node.host
        new_port = payload.port if payload.port is not None else node.port
        if kind == NODE_KIND_PROXY and (payload.host is not None or payload.port is not None):
            require_unique_proxy_endpoint(db, host=new_host, port=new_port, node=node)
        node.host = new_host
        node.port = new_port
        if payload.api_key is not None:
            key_hash, key_encrypted = store_api_key(payload.api_key)
            node.api_key_hash = key_hash
            node.api_key_encrypted = key_encrypted
            node.api_key_pending_encrypted = ""
            node.api_key_rotated_at = datetime.utcnow()

    if "linked_vpn_node_id" in updates:
        node.linked_vpn_node_id = _validate_linked_vpn_node_id(
            db,
            linked_vpn_node_id=updates["linked_vpn_node_id"],
            node_kind=kind,
        )
    if "portal_label" in updates:
        label = (updates["portal_label"] or "").strip()
        node.portal_label = label or None
    if "destination_ip" in updates and kind == NODE_KIND_PROXY:
        dest = updates["destination_ip"]
        if not (dest or "").strip():
            node.destination_ip = None
        else:
            try:
                from proxy_agent.iptables_dest import validate_destination_ip

                node.destination_ip = validate_destination_ip(dest)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=str(exc) or "DESTINATION должен быть IPv4-адресом",
                ) from exc

    db.commit()
    db.refresh(node)
    if settings.audit_log_enabled:
        log_action(
            db,
            action="node_update",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"name={node.name}, id={node.id}",
        )
    return _to_response(node, duplicate_endpoint=node.id in duplicate_proxy_node_ids(db))


@router.delete("/{node_id}", response_model=MessageResponse)
def delete_node(
    node_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_nodes_module(db)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    if node.is_local:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Локальный узел нельзя удалить")

    group = find_group_for_node(db, node.id)
    if group:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Узел «{node.name}» входит в HA-группу «{group.name}». "
                f"Сначала расформируйте группу (Sync Groups → удалить)."
            ),
        )

    active_id = get_active_node_id(db)
    node_name = node.name
    had_mtls = _node_transport_value(node) == TRANSPORT_MTLS and _node_kind(node) != NODE_KIND_PROXY
    try:
        purge_node_related(db, node.id)
        db.delete(node)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Не удалось удалить узел «{node_name}»: на него ссылаются связанные данные. "
                f"Если узел входит в HA-группу — сначала расформируйте группу "
                f"(Узлы → Группы синхронизации)."
            ),
        ) from exc
    get_ssh_tunnel_pool().drop(node_id)
    remove_agent_cert_for_node(node_id)
    forget_relay_node(db, node_id)

    if active_id == node_id:
        fallback = sync_local_node(db)
        if fallback and not is_ha_replica_node(db, fallback):
            set_active_node_id(db, fallback.id)
        else:
            other = first_active_remote_node(db)
            if other:
                set_active_node_id(db, other.id)
            else:
                clear_active_node_id(db)
        db.commit()

    if settings.audit_log_enabled:
        log_action(
            db,
            action="node_delete",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"name={node_name}, id={node_id}",
        )
    message = f"Узел «{node_name}» удалён"
    if had_mtls:
        message += (
            ". Агент на сервере остался на mTLS: чтобы добавить узел снова, поставьте там "
            "NODE_AGENT_MTLS_ENABLED=false в backend/node_agent.env и перезапустите adminpanelaz-node"
        )
    return MessageResponse(message=message)


@router.post("/{node_id}/health", response_model=NodeHealthResponse)
def health_check(node_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    _require_nodes_module(db)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")

    _detach_node_for_network(db, node)
    health = check_node_health(node)
    update_node_from_health(node, health, db)
    return NodeHealthResponse(
        node_id=node.id,
        status=node.status,
        health=health,
        last_seen_at=node.last_seen_at,
    )


def _require_proxy_node(node_id: int, db: Session) -> Node:
    """Admin proxy routes: toggle on, node exists, node_kind=proxy (else 404)."""
    # /api/nodes is ALWAYS_ALLOWED — enforce proxy_nodes toggle at handler level.
    if not is_proxy_nodes_enabled(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=module_disabled_message("proxy_nodes"),
        )
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    kind = node.node_kind.strip().lower()
    if kind != NODE_KIND_PROXY:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"«{node.name}» — VPN-узел, не прокси. DESTINATION и mappings здесь недоступны.",
        )
    return node


def _sync_destination_ip(node: Node, status_payload: dict, db: Session) -> None:
    dest = status_payload.get("destination_ip") if isinstance(status_payload, dict) else None
    if dest is None:
        return
    if getattr(node, "destination_ip", None) == dest:
        return
    node.destination_ip = dest
    node.updated_at = datetime.utcnow()
    db.add(node)
    db.commit()
    db.refresh(node)


def _proxy_status_response(node: Node, *, sync: bool, db: Session) -> ProxyStatusResponse:
    adapter = get_proxy_adapter(node)
    payload = adapter.proxy_status()
    if sync:
        _sync_destination_ip(node, payload, db)
    return ProxyStatusResponse(
        installed=bool(payload.get("installed")),
        destination_ip=payload.get("destination_ip"),
        detail=payload.get("detail"),
    )


@router.get("/{node_id}/proxy/status", response_model=ProxyStatusResponse)
def get_proxy_status(
    node_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Статус агента без записи в БД: кэш destination_ip обновляет PUT."""
    node = _require_proxy_node(node_id, db)
    return _proxy_status_response(node, sync=False, db=db)


@router.put("/{node_id}/proxy/status", response_model=ProxyStatusResponse)
def refresh_proxy_status(
    node_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Обновить статус с агента и синхронизировать кэш destination_ip."""
    node = _require_proxy_node(node_id, db)
    return _proxy_status_response(node, sync=True, db=db)


@router.put("/{node_id}/proxy/destination", response_model=ProxyStatusResponse)
def put_proxy_destination(
    node_id: int,
    payload: ProxyDestinationBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    node = _require_proxy_node(node_id, db)
    try:
        from proxy_agent.iptables_dest import validate_destination_ip

        destination_ip = validate_destination_ip(payload.destination_ip)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc) or "DESTINATION должен быть IPv4-адресом",
        ) from exc

    adapter = get_proxy_adapter(node)
    status_payload = adapter.set_destination(destination_ip)
    _sync_destination_ip(node, status_payload, db)
    # Always persist requested IP on success (agent may return same status shape).
    if getattr(node, "destination_ip", None) != destination_ip:
        node.destination_ip = destination_ip
        node.updated_at = datetime.utcnow()
        db.add(node)
        db.commit()
        db.refresh(node)
    if settings.audit_log_enabled:
        log_action(
            db,
            action="proxy_destination_update",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"node_id={node_id} destination_ip={destination_ip}",
        )
    return ProxyStatusResponse(
        installed=bool(status_payload.get("installed")),
        destination_ip=status_payload.get("destination_ip"),
        detail=status_payload.get("detail"),
        persisted=status_payload.get("persisted") if isinstance(status_payload.get("persisted"), bool) else None,
        warn=status_payload.get("warn") if isinstance(status_payload.get("warn"), str) else None,
    )


@router.patch("/{node_id}/transport", response_model=NodeResponse)
def patch_node_transport(
    node_id: int,
    body: NodeTransportUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    _require_nodes_module(db)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    if node.is_local:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Способ связи не применим к локальному узлу",
        )

    wanted = body.transport.strip().lower()
    if wanted not in (TRANSPORT_HTTP, TRANSPORT_MTLS, TRANSPORT_SSH):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Неизвестный transport: {body.transport}",
        )

    current = _node_transport_value(node)
    if current == wanted and wanted != TRANSPORT_SSH:
        return _to_response(node)

    preflight = preflight_transport_switch(db, node, body)
    if not preflight.ok:
        detail = preflight.message
        if preflight.hint:
            detail = f"{detail.rstrip('.')}. {preflight.hint}"
        if preflight.probe_error:
            detail = f"{detail} ({preflight.probe_error})"
        raise HTTPException(status_code=preflight.http_status, detail=detail)

    if wanted == TRANSPORT_SSH:
        was_ssh = current == TRANSPORT_SSH
        updates = body.model_dump(exclude_unset=True)
        changed_fields = [
            key
            for key in (
                "ssh_host",
                "ssh_port",
                "ssh_username",
                "ssh_private_key",
                "ssh_passphrase",
                "ssh_remote_agent_host",
                "ssh_remote_agent_port",
                "ssh_host_key_fingerprint",
            )
            if key in updates
        ]
        node = _apply_ssh_transport_update(node, body, db)
        if settings.audit_log_enabled and (not was_ssh or changed_fields):
            log_action(
                db,
                action="node_transport_update" if was_ssh else "node_transport_ssh",
                user_id=admin.id,
                username=admin.username,
                remote_addr=ip_restriction_service.get_client_ip(request) if request else None,
                details=(
                    f"name={node.name}, id={node.id}, from={current}, to={TRANSPORT_SSH}, "
                    f"ssh_host={node.ssh_host}, ssh_port={node.ssh_port}, "
                    f"ssh_username={node.ssh_username}, fields={','.join(changed_fields) or '-'}"
                ),
            )
        return _to_response(node)

    # mTLS provision talks to node.host:port directly (not via SSH tunnel). SSH-only
    # agents listening on 127.0.0.1 cannot be enrolled this way.
    if current == TRANSPORT_SSH and wanted == TRANSPORT_MTLS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Нельзя включить mTLS напрямую с SSH: агент обычно слушает только 127.0.0.1. "
                "Сначала переключите на HTTP (публичный host:port), затем на HTTPS + mTLS."
            ),
        )

    try:
        if wanted == TRANSPORT_MTLS:
            node = enable_mtls(db, node, admin, agent_already_switched=preflight.agent_already_switched)
        else:
            node = disable_mtls(db, node, admin, agent_already_switched=preflight.agent_already_switched)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Не удалось сменить способ связи",
        ) from exc
    _drop_ssh_tunnel_if_needed(node.id, current)
    if current == TRANSPORT_SSH and wanted == TRANSPORT_HTTP and settings.audit_log_enabled:
        log_action(
            db,
            action="node_transport_http",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request) if request else None,
            details=f"name={node.name}, id={node.id}, from={TRANSPORT_SSH}, to={TRANSPORT_HTTP}",
        )

    return _to_response(node)


@router.post("/{node_id}/transport/preflight", response_model=NodeTransportPreflightResponse)
def preflight_node_transport(
    node_id: int,
    body: NodeTransportUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Probe whether switching this node to the requested transport is possible."""
    _require_nodes_module(db)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    result = preflight_transport_switch(db, node, body)
    return NodeTransportPreflightResponse(
        ok=result.ok,
        current=result.current,
        wanted=result.wanted,
        message=result.message,
        hint=result.hint,
        probe_status=result.probe_status,
        probe_error=result.probe_error,
        ssh_host_key_fingerprint=result.ssh_host_key_fingerprint,
        requires_host_key_confirmation=result.requires_host_key_confirmation,
        requires_http_confirmation=result.requires_http_confirmation,
    )


@router.get("/{node_id}/remote-hosts", response_model=NodeRemoteHostsResponse)
def get_remote_hosts(node_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    _require_openvpn_module()
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    return NodeRemoteHostsResponse(
        hosts=parse_hosts_json(node.openvpn_remote_hosts),
        apply_to_wireguard=node.wireguard_use_first_remote,
    )


@router.put("/{node_id}/remote-hosts", response_model=NodeRemoteHostsResponse)
def put_remote_hosts(
    node_id: int,
    payload: NodeRemoteHostsBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_openvpn_module()
    _require_nodes_module(db)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    require_ha_primary_for_config_ops(db, node=node)
    try:
        hosts = normalize_hosts(payload.hosts)
    except RemoteHostsError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    node.openvpn_remote_hosts = hosts_to_json(hosts) if hosts else None
    node.wireguard_use_first_remote = payload.apply_to_wireguard
    node.updated_at = datetime.utcnow()
    db.add(node)
    db.commit()
    db.refresh(node)
    _detach_node_for_network(db, node)
    warnings = sync_openvpn_host_from_remotes(
        lambda: get_adapter_for_node(node),
        hosts,
        apply_to_wireguard=payload.apply_to_wireguard,
    )
    if settings.audit_log_enabled:
        log_action(
            db,
            action="node_remote_hosts_update",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"node_id={node_id} hosts={hosts}",
        )
    return NodeRemoteHostsResponse(
        hosts=hosts,
        warnings=warnings,
        apply_to_wireguard=node.wireguard_use_first_remote,
    )


@router.post(
    "/{node_id}/remote-hosts/allow-first",
    response_model=NodeAllowFirstRemoteHostResponse,
)
def allow_first_remote_host(
    node_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Append the first saved remote host to allow-ips.txt on the VPN node."""
    _require_openvpn_module()
    _require_nodes_module(db)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    require_ha_primary_for_config_ops(db, node=node)
    hosts = parse_hosts_json(node.openvpn_remote_hosts)
    if not hosts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Сначала задайте адреса подключения",
        )
    first = hosts[0]
    _detach_node_for_network(db, node)
    adapter = get_adapter_for_node(node)
    content = adapter.read_config_file("allow-ips.txt")
    new_content, added = append_host_to_allow_ips(content, first)
    if not added:
        return NodeAllowFirstRemoteHostResponse(added=False, host=first, detail="уже есть")

    adapter.write_config_file("allow-ips.txt", new_content)
    warnings: list[str] = []
    task = enqueue_doall_and_replicate(
        node_id=node_id,
        file_keys=["allow_ips"],
        content_overrides={"allow_ips": new_content},
        created_by_username=admin.username,
        run_doall=True,
        run_replicate=True,
        queued_message="allow-ips обновлён — doall в фоне…",
    )

    if settings.audit_log_enabled:
        log_action(
            db,
            action="node_remote_hosts_allow_first",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"node_id={node_id} host={first}",
        )
    return NodeAllowFirstRemoteHostResponse(
        added=True,
        host=first,
        warnings=warnings,
        apply_task_id=task.id,
    )


@router.get("/{node_id}/openvpn-multihome", response_model=NodeOpenVpnMultihomeResponse)
def get_openvpn_multihome(
    node_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)
):
    _require_openvpn_module()
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    _detach_node_for_network(db, node)
    warnings: list[str] = []
    on_disk: bool | None = None
    try:
        adapter = get_adapter_for_node(node)
        status_payload = adapter.get_openvpn_multihome_status()
        if isinstance(status_payload, dict) and "on_disk" in status_payload:
            on_disk = bool(status_payload.get("on_disk"))
    except Exception as exc:  # noqa: BLE001 — best-effort probe
        detail = getattr(exc, "detail", None) or str(exc)
        warnings.append(f"Не удалось проверить conf на диске: {detail}")
    return NodeOpenVpnMultihomeResponse(
        enabled=bool(node.openvpn_multihome),
        on_disk=on_disk,
        warnings=warnings,
    )


@router.put("/{node_id}/openvpn-multihome", response_model=NodeOpenVpnMultihomeResponse)
def put_openvpn_multihome(
    node_id: int,
    payload: NodeOpenVpnMultihomeBody,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_openvpn_module()
    _require_nodes_module(db)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    require_ha_primary_for_config_ops(db, node=node)
    enabled = payload.enabled
    node.openvpn_multihome = enabled
    node.updated_at = datetime.utcnow()
    db.add(node)
    db.commit()
    db.refresh(node)
    _detach_node_for_network(db, node)

    warnings: list[str] = []
    on_disk: bool | None = None
    try:
        adapter = get_adapter_for_node(node)
        result = adapter.ensure_openvpn_multihome(enabled)
        if isinstance(result, dict):
            if "on_disk" in result:
                on_disk = bool(result.get("on_disk"))
            if result.get("success") is False:
                restart = result.get("restart") or {}
                failed = restart.get("failed") or []
                if failed:
                    warnings.append(
                        "multihome записан, но перезапуск OpenVPN частично не удался: "
                        + "; ".join(
                            f"{item.get('unit')}: {item.get('error')}" for item in failed if isinstance(item, dict)
                        )
                    )
                else:
                    warnings.append("ensure_openvpn_multihome вернул success=false")
    except Exception as exc:  # noqa: BLE001 — DB already saved; surface apply failure
        detail = getattr(exc, "detail", None) or str(exc)
        warnings.append(f"Флаг сохранён, но применить на узле не удалось: {detail}")

    if settings.audit_log_enabled:
        log_action(
            db,
            action="node_openvpn_multihome_update",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"node_id={node_id} enabled={enabled}",
        )
    return NodeOpenVpnMultihomeResponse(enabled=enabled, on_disk=on_disk, warnings=warnings)


@router.post("/{node_id}/rotate-key", response_model=NodeRotateKeyResponse)
def rotate_node_key(
    node_id: int,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_nodes_module(db)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    if node.is_local:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Локальный узел не поддерживает ротацию ключа")
    try:
        rotate_node_api_key(db, node, actor_username=admin.username)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Не удалось обновить ключ на узле: {exc}",
        ) from exc
    return NodeRotateKeyResponse(message="API-ключ узла успешно обновлён", node_id=node.id)


@router.post("/{node_id}/activate", response_model=ActiveNodeResponse)
def activate_node(
    node_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_nodes_module(db)
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")

    if node.node_kind == NODE_KIND_PROXY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Прокси-узел нельзя сделать активным для VPN",
        )

    require_ha_primary_for_node_activation(db, node=node)
    set_active_node_id(db, node.id)
    db.commit()
    health = check_node_health(node)
    update_node_from_health(node, health, db)
    db.refresh(node)
    if settings.audit_log_enabled:
        log_action(
            db,
            action="node_activate",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"name={node.name}, id={node.id}",
        )
    return _active_node_response(db, node, admin, default_node_id=node.id)


def _get_node_or_404(node_id: int, db: Session) -> Node:
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    return node


@router.get("/{node_id}/resource-history", response_model=ResourceHistoryResponse)
def node_resource_history(
    node_id: int,
    period: str = "1d",
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if period not in VALID_PERIODS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="period должен быть 1d, 7d или 30d",
        )
    node = _get_node_or_404(node_id, db)
    points, sample_count = query_history(db, node.id, period)
    return ResourceHistoryResponse(
        node_id=node.id,
        node_name=node.name,
        period=period,
        sample_count=sample_count,
        points=[ResourceHistoryPoint(**p) for p in points],
        gaps=history_gaps(
            [point["timestamp"] for point in points],
            BUCKET_SECONDS[period],
            interval_seconds=int(settings.resource_metrics_interval_seconds or 60),
        ),
    )


@router.get("/{node_id}/updates", response_model=NodeUpdatesResponse)
def check_node_updates(node_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    _require_nodes_module(db)
    node = _get_node_or_404(node_id, db)
    if node.is_local:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Локальный узел обновляется вместе с панелью — отдельное обновление агента не требуется",
        )
    if node.status == NodeStatus.offline:
        _detach_node_for_network(db, node)
        health = check_node_health(node)
        update_node_from_health(node, health, db)
        if node.status == NodeStatus.offline:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Узел недоступен")

    _detach_node_for_network(db, node)
    adapter = get_adapter_for_node(node)
    updates = adapter.check_updates()
    return NodeUpdatesResponse(
        node_id=node.id,
        agent=updates.get("agent", {}),
    )


@router.post("/{node_id}/update", response_model=NodeUpdateResult)
def apply_node_update_endpoint(
    node_id: int,
    _payload: NodeUpdateRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_nodes_module(db)
    node = _get_node_or_404(node_id, db)
    if node.is_local:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Локальный узел обновляется вместе с панелью — отдельное обновление агента не требуется",
        )
    if _active_node_update_roll(db) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Обновление агентов уже выполняется — дождитесь завершения",
        )
    if node.status == NodeStatus.offline:
        _detach_node_for_network(db, node)
        health = check_node_health(node)
        update_node_from_health(node, health, db)
        if node.status == NodeStatus.offline:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Узел недоступен")

    _detach_node_for_network(db, node)
    adapter = get_adapter_for_node(node)
    try:
        with node_update_lock(node.id):
            # The early check above runs before the per-node lock: re-check under
            # both locks so a rolling update queued in between cannot overlap.
            with node_update_roll_enqueue_lock(db):
                db.commit()
                if _active_node_update_roll(db) is not None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Обновление агентов уже выполняется — дождитесь завершения",
                    )
            result = adapter.apply_update()
    except NodeUpdateBusyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    if not result.get("success"):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="; ".join(result.get("errors") or [result.get("message", "Ошибка обновления")]),
        )

    if not result.get("restarting"):
        _detach_node_for_network(db, node)
        health = check_node_health(node)
        update_node_from_health(node, health, db)

    if settings.audit_log_enabled:
        log_action(
            db,
            action="node_update_apply",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"node={node.name}",
        )
    return NodeUpdateResult(
        node_id=node.id,
        success=True,
        message=result.get("message", "Обновление выполнено"),
        restarting=bool(result.get("restarting")),
        before=result.get("before", {}),
        after=result.get("after", {}),
        detail=result.get("detail", {}),
        errors=result.get("errors", []),
    )


@router.post("/{node_id}/restart-agent", response_model=NodeUpdateResult)
def restart_node_agent_endpoint(
    node_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_nodes_module(db)
    node = _get_node_or_404(node_id, db)
    if node.is_local:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Локальный узел не использует отдельный node agent — перезапуск не требуется",
        )
    if node.status == NodeStatus.offline:
        _detach_node_for_network(db, node)
        health = check_node_health(node)
        update_node_from_health(node, health, db)
        if node.status == NodeStatus.offline:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Узел недоступен")

    _detach_node_for_network(db, node)
    adapter = get_adapter_for_node(node)
    result = adapter.restart_agent()

    if not result.get("success"):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=result.get("message", "Ошибка перезапуска node agent"),
        )

    if settings.audit_log_enabled:
        log_action(
            db,
            action="node_restart_agent",
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=f"node={node.name}",
        )
    return NodeUpdateResult(
        node_id=node.id,
        success=True,
        message=result.get("message", "Перезапуск node agent запланирован"),
        restarting=bool(result.get("restarting", True)),
    )
