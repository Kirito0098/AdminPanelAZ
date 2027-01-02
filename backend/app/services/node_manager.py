import ipaddress
import json
import logging
import socket
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from cryptography.fernet import InvalidToken
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_password_hash
from app.config import get_settings
from app.models import (
    AmneziaWg2AccessPolicy,
    AlertRule,
    ClientPortalToken,
    ClientTemplate,
    ConfigTag,
    ConnectionCountSample,
    Node,
    NodeResourceSample,
    WarperDoctorRun,
    NodeStatus,
    OpenVpnAccessPolicy,
    OpenVpnBufferGuardEvent,
    OpenVpnBufferGuardSettings,
    TrafficLimitNotifyState,
    TrafficSessionState,
    UnlockCodeRedemption,
    User,
    UserNodeAssignment,
    UserTrafficSample,
    UserTrafficStatProtocol,
    VpnConfig,
    WgAccessPolicy,
)
from app.services.crypto import decrypt_secret, encrypt_secret
from app.services.expected_node import (
    confirm_work_node,
    confirmed_node_id,
    ensure_expected_node,
    forget_expected_node,
    work_node_id,
    work_node_unavailable,
)
from app.services.antizapret import AntiZapretService
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.node_adapter import LocalNodeAdapter, NodeAdapter, RemoteNodeAdapter
from app.services.node_http_gate import NodeHttpBusy, NodeHttpTimeout
from app.services.node_health import CLOCK_SKEW_WARN_SECONDS, HEALTH_METADATA_KEYS, clock_skew_seconds
from app.services.node_transport import TRANSPORT_SSH, get_transport, node_uses_tls, resolve_transport_id
from app.services.proxy_node_adapter import ProxyNodeAdapter

logger = logging.getLogger(__name__)
settings = get_settings()
ACTIVE_NODE_KEY = "active_node_id"
NODE_KIND_VPN = "vpn"
NODE_KIND_PROXY = "proxy"
# Old agents have no awg2_installed in /health; probe /awg2/health at most this often.
AWG2_PROBE_TTL_SECONDS = 300


def validate_node_host(host: str) -> str:
    host = host.strip()
    if not host:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Хост не может быть пустым")
    if len(host) > 255:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Слишком длинный хост")

    forbidden_schemes = ("http://", "https://", "ftp://", "file://")
    if host.lower().startswith(forbidden_schemes):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите хост без схемы URL")

    # Bare IPv6 ("::1") breaks urlparse("//::1"); bracket form "[::1]" / "[::1]:port" is fine.
    if host.startswith("[") and "]" in host:
        literal_or_name = host[1 : host.index("]")]
    else:
        literal_or_name = host

    try:
        hostname = str(ipaddress.ip_address(literal_or_name))
    except ValueError:
        try:
            parsed = urlparse(f"//{host}" if "://" not in host else host)
            if parsed.scheme and parsed.scheme not in ("http", "https"):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Недопустимая схема URL")
            hostname = parsed.hostname or host.split(":")[0]
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректный хост") from exc

    if not hostname:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректный хост")

    if not settings.allow_internal_nodes:
        blocked = "Внутренние IP-адреса запрещены (ALLOW_INTERNAL_NODES=true для разрешения)"

        def _reject_if_internal(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
            if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=blocked)

        # Literal IP first — gethostbyname is IPv4-only and fails on ::1
        try:
            _reject_if_internal(ipaddress.ip_address(hostname))
        except ValueError:
            try:
                for info in socket.getaddrinfo(hostname, None):
                    _reject_if_internal(ipaddress.ip_address(info[4][0]))
            except socket.gaierror:
                if hostname.lower() in ("localhost", "127.0.0.1", "::1"):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="localhost запрещён для удалённых узлов",
                    )
    return hostname


def hash_api_key(api_key: str) -> str:
    return get_password_hash(api_key)


def store_api_key(api_key: str) -> tuple[str, str]:
    return hash_api_key(api_key), encrypt_secret(api_key, get_settings().secret_key)


def get_api_key_plain(node: Node) -> str | None:
    if node.is_local or not node.api_key_encrypted:
        return None
    try:
        return decrypt_secret(node.api_key_encrypted, get_settings().secret_key)
    except InvalidToken:
        logger.warning("node %s: api key does not decrypt with current SECRET_KEY", node.id)
        return None


def store_pending_api_key(node: Node, api_key: str) -> None:
    node.api_key_pending_encrypted = encrypt_secret(api_key, get_settings().secret_key)


def get_pending_api_key_plain(node: Node) -> str | None:
    if not node.api_key_pending_encrypted:
        return None
    try:
        return decrypt_secret(node.api_key_pending_encrypted, get_settings().secret_key)
    except InvalidToken:
        logger.warning("node %s: pending api key does not decrypt with current SECRET_KEY", node.id)
        return None


def node_metadata_dict(node: Node) -> dict:
    try:
        return json.loads(node.node_metadata or "{}")
    except json.JSONDecodeError:
        return {}


def get_active_node_id(db: Session) -> int | None:
    raw = _get_setting(db, ACTIVE_NODE_KEY)
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def is_vpn_node(node: Node) -> bool:
    return _node_kind(node) == NODE_KIND_VPN


def proxy_is_not_vpn_message(node: Node) -> str:
    name = node.name or "без имени"
    return (
        f"«{name}» — прокси-узел (российский вход, proxy_agent), а не VPN-сервер. "
        "OpenVPN и WireGuard на нём не запускаются. "
        "Статус и DESTINATION смотрите в карточке прокси."
    )


def vpn_is_not_proxy_message(node: Node) -> str:
    name = node.name or "без имени"
    return (
        f"«{name}» — VPN-узел (node_agent), а не прокси. "
        "DESTINATION и таблица прокси-подключений доступны только у прокси-узлов."
    )


def is_ha_replica_node(db: Session, node: Node) -> bool:
    """Node is a replica in an HA sync group: it may never be the active VPN node."""
    from app.services.node_sync.groups import find_sync_group_containing_node

    _group, role = find_sync_group_containing_node(db, node.id)
    return role == "replica"


def first_active_remote_node(db: Session) -> Node | None:
    """First remote VPN node by id that may be active (never an HA replica)."""
    for remote in (
        db.query(Node)
        .filter(Node.is_local.is_(False), Node.node_kind == "vpn")
        .order_by(Node.id)
        .all()
    ):
        if not is_ha_replica_node(db, remote):
            return remote
    return None


def set_active_node_id(db: Session, node_id: int) -> None:
    """Set active VPN node. Rejects proxy nodes and HA replicas for all callers (HTTP, TG, mini)."""
    node = db.query(Node).filter(Node.id == node_id).first()
    if node is not None:
        if not is_vpn_node(node):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Прокси-узел нельзя сделать активным для VPN: у него нет OpenVPN/WireGuard.",
            )
        from app.services.node_sync.groups import require_ha_primary_for_node_activation

        require_ha_primary_for_node_activation(db, node=node)
    _set_setting(db, ACTIVE_NODE_KEY, str(node_id))
    forget_expected_node()


def clear_active_node_id(db: Session) -> None:
    _set_setting(db, ACTIVE_NODE_KEY, "")
    forget_expected_node()


def get_active_node(db: Session) -> Node:
    """Return the active VPN node. Never returns ``node_kind=proxy``.

    A request that names the node shown in its UI (``X-Expected-Node-Id``) gets ``409``
    when the active node was switched elsewhere in the meantime. Once the check passed, later
    lookups in the same request return that node.

    A web-panel admin's own choice (``X-Work-Node-Id``) wins over both.
    """
    work_id = work_node_id()
    if work_id is not None:
        return _resolve_work_node(db, work_id)
    confirmed_id = confirmed_node_id()
    if confirmed_id is not None:
        confirmed = db.query(Node).filter(Node.id == confirmed_id).first()
        if confirmed is not None:
            return confirmed
    node = _resolve_active_node(db)
    ensure_expected_node(node)
    return node


def _resolve_work_node(db: Session, node_id: int) -> Node:
    node = db.query(Node).filter(Node.id == node_id).first()
    if node is not None and confirmed_node_id() == node_id:
        return node
    if (
        node is None
        or not is_vpn_node(node)
        or (node.is_local and not settings.local_antizapret_enabled)
        or is_ha_replica_node(db, node)
    ):
        raise work_node_unavailable()
    confirm_work_node(node)
    return node


def repair_stale_active_node(db: Session) -> None:
    """Drop an active-node choice that points at an HA replica (state from an older panel).

    Runs once at startup: the per-request resolution must stay query-free here, and
    ``set_active_node_id`` already refuses replicas for every new write.
    """
    node_id = get_active_node_id(db)
    if not node_id:
        return
    node = db.query(Node).filter(Node.id == node_id).first()
    if node is not None and is_ha_replica_node(db, node):
        _set_setting(db, ACTIVE_NODE_KEY, "")
        db.commit()
        logger.info("active node %s is an HA replica - cleared at startup", node_id)


def _resolve_active_node(db: Session) -> Node:
    node_id = get_active_node_id(db)
    if node_id:
        node = db.query(Node).filter(Node.id == node_id).first()
        if node:
            if not is_vpn_node(node):
                _set_setting(db, ACTIVE_NODE_KEY, "")
                db.commit()
            elif node.is_local and not settings.local_antizapret_enabled:
                _set_setting(db, ACTIVE_NODE_KEY, "")
                db.commit()
            else:
                return node

    if settings.local_antizapret_enabled:
        local = (
            db.query(Node)
            .filter(Node.is_local.is_(True), Node.node_kind == "vpn")
            .first()
        )
        if local and not is_ha_replica_node(db, local):
            _set_setting(db, ACTIVE_NODE_KEY, str(local.id))
            db.commit()
            return local

    remote = first_active_remote_node(db)
    if remote:
        _set_setting(db, ACTIVE_NODE_KEY, str(remote.id))
        db.commit()
        return remote
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Нет активного узла. Добавьте удалённый VPN-узел (node agent).",
    )


def _node_kind(node: Node) -> str:
    return (node.node_kind or NODE_KIND_VPN).strip().lower()


def _remote_http_endpoint(node: Node) -> tuple[str, int, bool]:
    if resolve_transport_id(node) == TRANSPORT_SSH:
        from app.services.node_link_errors import raise_link_error
        from app.services.ssh_tunnel_pool import SshTunnelError, get_ssh_tunnel_pool

        try:
            ensured = get_ssh_tunnel_pool().ensure(node)
        except SshTunnelError as exc:
            code = str(getattr(exc, "code", "") or "node_ssh_tunnel")
            raise_link_error(code, str(exc))
        local_port = ensured.local_port if hasattr(ensured, "local_port") else int(ensured)
        return "127.0.0.1", local_port, False
    transport = get_transport(node)
    return node.host, node.port, transport.is_tls


def get_proxy_adapter(node: Node, api_key_override: str | None = None) -> ProxyNodeAdapter:
    """HTTP adapter for ``node_kind=proxy`` (proxy_agent). Not a NodeAdapter."""
    if _node_kind(node) != NODE_KIND_PROXY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=vpn_is_not_proxy_message(node),
        )
    if node.is_local:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Прокси-узел не может быть локальным",
        )
    api_key = api_key_override or get_api_key_plain(node)
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"API-ключ узла '{node.name}' недоступен",
        )
    host, port, mtls_enabled = _remote_http_endpoint(node)
    return ProxyNodeAdapter(
        host=host,
        port=port,
        api_key=api_key,
        mtls_enabled=mtls_enabled,
        node_id=node.id,
    )


def get_adapter_for_node(node: Node) -> NodeAdapter:
    if _node_kind(node) == NODE_KIND_PROXY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=proxy_is_not_vpn_message(node),
        )
    if node.is_local:
        meta = node_metadata_dict(node)
        raw_path = meta.get("antizapret_path")
        base_path = Path(str(raw_path)) if raw_path else settings.antizapret_path
        return LocalNodeAdapter(AntiZapretService(base_path=base_path))
    api_key = get_api_key_plain(node)
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"API-ключ узла '{node.name}' недоступен",
        )
    host, port, mtls_enabled = _remote_http_endpoint(node)
    return RemoteNodeAdapter(
        host=host,
        port=port,
        api_key=api_key,
        mtls_enabled=mtls_enabled,
        node_id=node.id,
        ssh_tunnel=resolve_transport_id(node) == TRANSPORT_SSH,
    )


def get_active_adapter(db: Session) -> NodeAdapter:
    return get_adapter_for_node(get_active_node(db))


def get_node_antizapret_path(db: Session) -> Path:
    node = get_active_node(db)
    meta = node_metadata_dict(node)
    raw = meta.get("antizapret_path")
    if raw:
        return Path(str(raw))
    return settings.antizapret_path


def purge_node_related(db: Session, node_id: int) -> None:
    # Clear proxy→VPN ownership links before deleting the VPN (or proxy) node.
    db.query(Node).filter(Node.linked_vpn_node_id == node_id).update(
        {Node.linked_vpn_node_id: None},
        synchronize_session=False,
    )

    config_ids = [
        row[0] for row in db.query(VpnConfig.id).filter(VpnConfig.node_id == node_id).all()
    ]
    if config_ids:
        db.query(VpnConfig).filter(VpnConfig.ha_primary_config_id.in_(config_ids)).update(
            {VpnConfig.ha_primary_config_id: None},
            synchronize_session=False,
        )

    # «Уже погашен» для владельца проверяется по (код, пользователь): запись переносится, а не удаляется,
    # иначе после удаления узла тот же код можно погасить снова.
    fallback = (
        db.query(Node.id)
        .filter(Node.id != node_id)
        .order_by(Node.is_local.desc(), Node.id)
        .first()
    )
    owner_redemptions = db.query(UnlockCodeRedemption).filter(
        UnlockCodeRedemption.node_id == node_id,
        UnlockCodeRedemption.user_id.isnot(None),
    )
    if fallback is not None:
        owner_redemptions.update({UnlockCodeRedemption.node_id: fallback[0]}, synchronize_session=False)
    else:
        # No other node to move to: keep owner marks unattached instead of deleting them.
        owner_redemptions.update({UnlockCodeRedemption.node_id: None}, synchronize_session=False)
    # Orphan (client-only) redemptions are scoped to this node and go away with it.
    db.query(UnlockCodeRedemption).filter(
        UnlockCodeRedemption.node_id == node_id,
        UnlockCodeRedemption.user_id.is_(None),
    ).delete(synchronize_session=False)

    for model in (
        ClientPortalToken,
        OpenVpnBufferGuardEvent,
        OpenVpnBufferGuardSettings,
        VpnConfig,
        TrafficSessionState,
        TrafficLimitNotifyState,
        UserTrafficStatProtocol,
        WgAccessPolicy,
        OpenVpnAccessPolicy,
        AmneziaWg2AccessPolicy,
        NodeResourceSample,
        WarperDoctorRun,
        UserTrafficSample,
        ConnectionCountSample,
        ConfigTag,
        ClientTemplate,
        AlertRule,
    ):
        db.query(model).filter(model.node_id == node_id).delete(synchronize_session=False)

    # Присвоения пользователей к узлу удаляются; пользователи с планом переходят в pending.
    assignment_rows = db.query(UserNodeAssignment).filter(
        UserNodeAssignment.node_id == node_id
    ).all()
    affected_user_ids = {row.user_id for row in assignment_rows}
    db.query(UserNodeAssignment).filter(
        UserNodeAssignment.node_id == node_id
    ).delete(synchronize_session=False)

    if affected_user_ids:
        from app.services.user_provisioning import user_has_plan

        for user_id in affected_user_ids:
            user_row = db.get(User, user_id)
            if user_row is not None and user_has_plan(user_row):
                user_row.provision_state = "pending"

    # Шаблоны предоставления доступа не должны ссылаться на удалённый узел.
    from app.services.provisioning_presets import remove_node_from_presets

    remove_node_from_presets(db, node_id)


def _remove_local_node(db: Session, local: Node) -> None:
    from app.services.node_sync.groups import find_group_for_node

    group = find_group_for_node(db, local.id)
    if group is not None:
        logger.warning(
            "local node %s is a member of HA group %s - kept; dissolve the group first",
            local.id,
            group.name,
        )
        return
    active_id = get_active_node_id(db)
    node_id = local.id
    purge_node_related(db, node_id)
    db.delete(local)
    db.commit()
    if active_id == node_id:
        remote = first_active_remote_node(db)
        if remote:
            set_active_node_id(db, remote.id)
        else:
            _set_setting(db, ACTIVE_NODE_KEY, "")
        db.commit()


def ensure_local_node(db: Session) -> Node:
    local = db.query(Node).filter(Node.is_local.is_(True)).first()
    if local:
        return local

    hostname = socket.gethostname()
    local = Node(
        name="Локальный сервер",
        host="127.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        is_local=True,
        status=NodeStatus.unknown,
        node_metadata=json.dumps({"hostname": hostname, "antizapret_path": str(settings.antizapret_path)}),
    )
    db.add(local)
    db.commit()
    db.refresh(local)

    if not get_active_node_id(db):
        set_active_node_id(db, local.id)
        db.commit()
    return local


def sync_local_node(db: Session) -> Node | None:
    """Создать или удалить локальный узел в соответствии с LOCAL_ANTIZAPRET_ENABLED.

    Узел в HA-группе не удаляется: группа осталась бы с висящим участником, поэтому
    сначала её нужно расформировать (``_remove_local_node`` только логирует отказ).
    """
    local = db.query(Node).filter(Node.is_local.is_(True)).first()
    if settings.local_antizapret_enabled:
        return local if local else ensure_local_node(db)

    if local:
        _remove_local_node(db, local)
    return None


def check_node_health(node: Node, api_key_override: str | None = None) -> dict:
    try:
        if _node_kind(node) == NODE_KIND_PROXY:
            adapter = get_proxy_adapter(node, api_key_override=api_key_override)
            health = adapter.health()
            health["status"] = "online"
            return health
        if node.is_local:
            adapter = LocalNodeAdapter()
        else:
            api_key = api_key_override or get_api_key_plain(node)
            if not api_key:
                return {
                    "status": "offline",
                    "error": "API-ключ не задан",
                    "error_code": "node_auth",
                    "link_error": {
                        "code": "node_auth",
                        "message": "API-ключ не задан",
                        "hint": "Задайте API-ключ узла.",
                    },
                }
            host, port, mtls_enabled = _remote_http_endpoint(node)
            adapter = RemoteNodeAdapter(
                host=host,
                port=port,
                api_key=api_key,
                mtls_enabled=mtls_enabled,
                node_id=node.id,
            )
        health = adapter.health_check()
        health["status"] = "online"
        return health
    except NodeHttpBusy:
        # Slot held by create/UI — caller must skip status update (do not mark offline).
        raise
    except NodeHttpTimeout:
        return {
            "status": "busy",
            "error": "Агент занят другим запросом, повторите позже",
            "error_code": "node_busy",
            "link_error": {
                "code": "node_busy",
                "message": "Агент занят другим запросом",
                "hint": "Повторите проверку позже.",
            },
        }
    except ValueError as exc:
        from app.services.node_link_errors import classify_ssh_error, link_error_detail

        ssh_error = classify_ssh_error(exc)
        if ssh_error:
            code, message = ssh_error
            return {
                "status": "offline",
                "error": message,
                "error_code": code,
                "link_error": link_error_detail(code, message),
            }
        # Unsupported/corrupt transport — fail closed without killing the health loop.
        return {
            "status": "offline",
            "error": str(exc),
            "error_code": "node_error",
            "link_error": {
                "code": "node_error",
                "message": str(exc),
                "hint": "Проверьте поле transport узла (http/mtls).",
            },
        }
    except HTTPException as exc:
        from app.services.node_link_errors import CODE_BUSY, parse_link_error_from_http_detail

        parsed = parse_link_error_from_http_detail(exc.detail)
        if parsed and parsed["code"] == CODE_BUSY:
            # Agent slot is held by another operation: the node is busy, not down.
            raise
        if parsed:
            return {
                "status": "offline",
                "error": parsed["message"],
                "error_code": parsed["code"],
                "link_error": parsed,
            }
        return {"status": "offline", "error": str(exc.detail)}
    except Exception as exc:
        return {"status": "offline", "error": str(exc)}


def _awg2_probe_due(meta: dict, *, now: datetime) -> bool:
    """Fallback probe for agents whose /health has no ``awg2_installed``: at most once per TTL."""
    raw = meta.get("awg2_checked_at")
    if not isinstance(raw, str):
        return True
    try:
        checked = datetime.fromisoformat(raw)
    except ValueError:
        return True
    if checked.tzinfo is not None:
        checked = checked.replace(tzinfo=None)
    return (now - checked).total_seconds() >= AWG2_PROBE_TTL_SECONDS


def update_node_from_health(node: Node, health: dict, db: Session) -> None:
    from app.services.node_status_notify import evaluate_node_offline_notify

    if health.get("status") == "busy":
        return
    prev_status = node.status
    status_str = health.get("status", "offline")
    new_status = NodeStatus.online if status_str == "online" else NodeStatus.offline
    node.status = new_status
    now_iso = datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    if status_str == "online":
        node.last_seen_at = datetime.utcnow()
        meta = node_metadata_dict(node)
        updates: dict = {}
        deletes: list[str] = []

        def set_meta(key: str, value) -> None:
            meta[key] = value
            updates[key] = value
            if key in deletes:
                deletes.remove(key)

        def del_meta(key: str) -> None:
            meta.pop(key, None)
            updates.pop(key, None)
            if key not in deletes:
                deletes.append(key)

        for key in HEALTH_METADATA_KEYS:
            if key in health and health[key] is not None:
                set_meta(key, health[key])
        set_meta("last_health_ok_at", now_iso)
        del_meta("last_link_error")
        skew = clock_skew_seconds(health.get("timestamp"))
        if abs(skew) >= CLOCK_SKEW_WARN_SECONDS:
            set_meta("clock_skew_seconds", skew)
        else:
            del_meta("clock_skew_seconds")
        if health.get("error"):
            set_meta("last_error", health["error"])
        else:
            del_meta("last_error")
        expected_tls = node_uses_tls(node)
        set_meta("expected_tls", expected_tls)
        if "listen_tls" in health and health["listen_tls"] is not None:
            set_meta("tls_mismatch", bool(expected_tls) != bool(health["listen_tls"]))
        else:
            del_meta("tls_mismatch")
        if _node_kind(node) == NODE_KIND_VPN:
            if health.get("awg2_installed") is not None:
                # New agents report it in /health; no second round-trip and no stale "not installed".
                set_meta("awg2_installed", bool(health["awg2_installed"]))
                set_meta("awg2_checked_at", now_iso)
            elif _awg2_probe_due(meta, now=datetime.utcnow()):
                from app.services.node_http_gate import NodeHttpBusy, node_http_gate_nonblocking

                try:
                    with node_http_gate_nonblocking():
                        awg2_health = get_adapter_for_node(node).get_awg2_health()
                except NodeHttpBusy:
                    logger.debug("awg2 probe skipped on node %s: agent slot busy", node.id)
                except Exception as exc:  # noqa: BLE001 - a probe failure must not flip a known value
                    logger.warning("awg2 probe failed on node %s: %s", node.id, exc)
                    # Keep the last known value; only the check time moves, so the probe backs off.
                    set_meta("awg2_checked_at", now_iso)
                else:
                    set_meta("awg2_installed", bool(awg2_health.get("installed")))
                    set_meta("awg2_checked_at", now_iso)
        if isinstance(db, Session):
            from app.services.node_status_notify import _update_meta

            if updates or deletes:
                _update_meta(db, node, updates=updates, deletes=deletes)
        else:
            node.node_metadata = json.dumps(meta)
    elif health.get("error") or health.get("link_error"):
        meta = node_metadata_dict(node)
        updates = {}
        deletes = []
        link_error = health.get("link_error")
        if isinstance(link_error, dict) and link_error.get("code"):
            meta["last_link_error"] = {
                "code": str(link_error.get("code")),
                "message": str(link_error.get("message") or health.get("error") or ""),
                "hint": str(link_error.get("hint") or ""),
                "at": now_iso,
            }
            meta["last_error"] = meta["last_link_error"]["message"]
        else:
            message = str(health.get("error") or "offline")
            meta["last_error"] = message
            meta["last_link_error"] = {
                "code": str(health.get("error_code") or "node_error"),
                "message": message,
                "hint": "",
                "at": now_iso,
            }
        updates = {key: meta[key] for key in ("last_link_error", "last_error") if key in meta}
        if isinstance(db, Session):
            from app.services.node_status_notify import _update_meta

            _update_meta(db, node, updates=updates)
        else:
            node.node_metadata = json.dumps(meta)
    node.updated_at = datetime.utcnow()
    db.add(node)
    db.commit()
    db.refresh(node)
    error = health.get("error") if isinstance(health.get("error"), str) else None
    evaluate_node_offline_notify(
        db,
        node,
        prev_status=prev_status,
        new_status=new_status,
        error=error,
    )


