"""Monitoring overview builders with endpoint formatting and geo enrichment."""

from __future__ import annotations

import contextvars
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Literal, TypeVar

from fastapi import HTTPException
from sqlalchemy import true
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Node, NodeStatus, NodeSyncGroup, TrafficSessionState, VpnConfig, VpnType
from app.schemas import (
    HaNodePresence,
    MonitoringNodeSummary,
    MonitoringOverview,
    MonitoringService,
    OpenVpnClient,
    OpenVpnGlobalStats,
    VpnConfigHaInfo,
    WireGuardPeer,
)
from app.services.awg2_noc import fetch_awg2_peers_for_adapter
from app.services.client_owners import (
    ClientOwner,
    OwnerMap,
    find_client_owner,
    load_client_owners,
    owner_fields,
)
from app.services.feature_toggles import is_awg2_enabled, is_proxy_nodes_enabled
from app.services.node_sync.groups import build_ha_metadata
from app.services.ip_geo import is_local_geoip_loaded, lookup_ips_geo, parse_client_endpoint
from app.services.node_adapter import node_quick_read
from app.services.node_health_score import compute_node_health_score
from app.services.node_manager import (
    NODE_KIND_PROXY,
    is_vpn_node,
    _resolve_active_node,
    get_adapter_for_node,
    get_proxy_adapter,
    node_metadata_dict,
)
from app.services.node_compare_metrics import extract_cidr_routes_count, get_traffic_totals_by_node
from app.services.proxy_noc_enrich import get_mappings_for_proxy, match_client_ip, normalize_proxy_host
from app.services.resource_metrics import get_latest_samples_by_node
from app.services.wireguard_status import wireguard_peer_is_online as _wg_is_online

logger = logging.getLogger(__name__)

HaMode = Literal["dedupe", "raw"]
T = TypeVar("T")

MAX_PARALLEL_NODES = 4
# Traffic accounting refreshes sessions every minute or so.
_SESSION_FRESH = timedelta(minutes=5)


def resolve_geoip_mode() -> Literal["local_mmdb", "ip_api", "none"]:
    if is_local_geoip_loaded():
        return "local_mmdb"
    return "ip_api"


def _node_status_value(node: Node) -> str:
    return node.status.value


def _exc_message(exc: BaseException) -> str:
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict) and detail.get("message"):
        return str(detail["message"])
    if detail is not None:
        return str(detail)
    return str(exc)


def _proxy_service_from_cache(
    node: Node,
    *,
    active: bool,
    version: str | None = None,
    detail: str | None = None,
) -> MonitoringService:
    """Build proxy_agent service row using DB-cached DESTINATION (no iptables-save)."""
    bits: list[str] = []
    if version:
        bits.append(str(version))
    if node.destination_ip:
        bits.append(f"DESTINATION={node.destination_ip}")
    if detail:
        bits.append(detail)
    return MonitoringService(
        name="proxy_agent",
        status="active" if active else "inactive",
        active=active,
        description="; ".join(bits) or None,
    )


def _probe_proxy_node(node: Node) -> tuple[list[MonitoringService], str | None, str | None]:
    """Health-only probe for a proxy node. Never uses the VPN adapter.

    DESTINATION comes from the panel DB cache (synced by Nodes UI refresh/PUT),
    not from ``proxy_status`` / ``iptables-save`` on every dashboard poll.
    """
    adapter = get_proxy_adapter(node)
    health = adapter.health()
    ok = bool(health.get("ok", True))
    version = health.get("version")
    error = None if ok else "proxy_agent health failed"
    return (
        [_proxy_service_from_cache(node, active=ok, version=str(version) if version else None)],
        error,
        node.host,
    )


def _load_awg2_peers_for_node(db: Session, adapter: Any) -> list[WireGuardPeer]:
    if not is_awg2_enabled(db):
        return []
    return fetch_awg2_peers_for_adapter(adapter)


def _known_offline(node: Node) -> bool:
    """The health check already marked the node offline; asking again would only cost a timeout."""
    return (
        not node.is_local
        and node.status == NodeStatus.offline
        and get_settings().node_health_sync_enabled
    )


def _ask_nodes(nodes: list[Node], ask: Callable[[Node], T]) -> list[T]:
    """Run ``ask`` for several nodes at once; one hung node must not delay the others.

    ``ask`` runs in worker threads: it must not touch the DB session and must not raise.
    """

    def _ask(node: Node) -> T:
        with node_quick_read():
            return ask(node)

    if len(nodes) <= 1:
        return [_ask(node) for node in nodes]
    with ThreadPoolExecutor(
        max_workers=min(MAX_PARALLEL_NODES, len(nodes)), thread_name_prefix="node-monitoring"
    ) as pool:
        # The node gate and the timeout cap live in context variables.
        futures = [pool.submit(contextvars.copy_context().run, _ask, node) for node in nodes]
        return [future.result() for future in futures]


def _ask_node_state(node: Node, *, awg2_enabled: bool) -> dict[str, Any]:
    try:
        if not is_vpn_node(node):
            services, error, server_ip = _probe_proxy_node(node)
            return {"services": services, "error": error, "server_ip": server_ip}
        adapter = get_adapter_for_node(node)
        ovpn_clients, _ = adapter.get_openvpn_status_snapshot()
        return {
            "ovpn_clients": ovpn_clients,
            "wireguard_peers": adapter.parse_wireguard_status(),
            "amneziawg2_peers": fetch_awg2_peers_for_adapter(adapter) if awg2_enabled else [],
            "services": adapter.get_service_status(),
            "server_ip": adapter.get_server_ip(),
            "cidr_routes_count": extract_cidr_routes_count(adapter, node_id=node.id),
        }
    except Exception as exc:  # noqa: BLE001 - shown on the node card; other nodes keep working
        return {"error": _exc_message(exc)}


def _collect_nodes_monitoring_data(db: Session) -> list[dict]:
    nodes = db.query(Node).order_by(Node.id.asc()).all()
    latest_metrics = get_latest_samples_by_node(db)
    traffic_totals = get_traffic_totals_by_node(db)
    awg2_enabled = is_awg2_enabled(db)
    proxy_enabled = is_proxy_nodes_enabled(db)

    states: dict[int, dict[str, Any]] = {}
    to_ask: list[Node] = []
    for node in nodes:
        if not is_vpn_node(node) and not proxy_enabled:
            # Module off: keep the card visible, do not hit proxy_agent.
            states[node.id] = {
                "services": [
                    _proxy_service_from_cache(node, active=False, detail="модуль proxy_nodes выключен")
                ],
                "server_ip": node.host,
            }
        elif _known_offline(node):
            states[node.id] = {"error": node_metadata_dict(node).get("last_error") or "Узел недоступен"}
        else:
            to_ask.append(node)
    answers = _ask_nodes(to_ask, lambda node: _ask_node_state(node, awg2_enabled=awg2_enabled))
    states.update({node.id: answer for node, answer in zip(to_ask, answers, strict=True)})

    node_payloads: list[dict] = []
    for node in nodes:
        sample = latest_metrics.get(node.id)
        payload = {
            "node": node,
            "ovpn_clients": [],
            "wireguard_peers": [],
            "amneziawg2_peers": [],
            "services": [],
            "server_ip": None,
            "error": None,
            "cpu_percent": round(sample.cpu_percent, 1) if sample else None,
            "memory_percent": round(sample.memory_percent, 1) if sample else None,
            "total_traffic_bytes": traffic_totals.get(node.id),
            "cidr_routes_count": None,
            **states[node.id],
        }
        if payload["error"]:
            # The last sample is as old as the outage; it must not look current.
            payload["cpu_percent"] = payload["memory_percent"] = None
        # A node that did not answer has no known clients: old sessions would show it as working.
        if is_vpn_node(node) and not payload["error"]:
            try:
                payload["ovpn_clients"] = _merge_openvpn_status_with_sessions(
                    db, node.id, payload["ovpn_clients"]
                )
            except Exception as exc:  # noqa: BLE001 - keep what the node itself reported
                logger.debug("openvpn session merge failed node_id=%s", node.id, exc_info=True)
                payload["error"] = payload["error"] or _exc_message(exc)
        node_payloads.append(payload)

    return node_payloads


def _build_node_summary(payload: dict) -> MonitoringNodeSummary:
    node: Node = payload["node"]
    ovpn_clients: list[OpenVpnClient] = payload["ovpn_clients"]
    wireguard_peers: list[WireGuardPeer] = payload["wireguard_peers"]
    amneziawg2_peers: list[WireGuardPeer] = payload.get("amneziawg2_peers") or []
    services: list[MonitoringService] = payload["services"]
    status = _node_status_value(node)
    active_services = sum(1 for service in services if service.active)
    total_services = len(services)
    health_score, health_level = compute_node_health_score(
        status=status,
        error=payload.get("error"),
        cpu_percent=payload.get("cpu_percent"),
        memory_percent=payload.get("memory_percent"),
        active_services=active_services,
        total_services=total_services,
    )
    return MonitoringNodeSummary(
        node_id=node.id,
        node_name=node.name,
        status=status,
        server_ip=payload.get("server_ip"),
        connected_openvpn=len(ovpn_clients),
        connected_wireguard=sum(1 for peer in wireguard_peers if _wg_is_online(peer)),
        connected_amneziawg2=sum(1 for peer in amneziawg2_peers if _wg_is_online(peer)),
        active_services=active_services,
        total_services=total_services,
        cpu_percent=payload.get("cpu_percent"),
        memory_percent=payload.get("memory_percent"),
        total_traffic_bytes=payload.get("total_traffic_bytes"),
        cidr_routes_count=payload.get("cidr_routes_count"),
        error=payload["error"],
        health_score=health_score,
        health_level=health_level,
    )


def _load_proxy_noc_context(db: Session) -> tuple[set[str], dict[str, list[dict[str, Any]]]]:
    """Load proxy IPs and per-proxy mappings when proxy_nodes is enabled.

    Returns ``(proxy_ips, mappings_by_proxy_ip)``. Mapping lists are shallow-copied
    so callers cannot mutate the process-local cache.
    """
    if not is_proxy_nodes_enabled(db):
        return set(), {}

    by_ip = {
        proxy_ip: node
        for node in db.query(Node).filter(Node.node_kind == NODE_KIND_PROXY).all()
        if (proxy_ip := normalize_proxy_host(node.host))
    }
    online = {proxy_ip: node for proxy_ip, node in by_ip.items() if not _known_offline(node)}
    mappings = _ask_nodes(
        list(online.values()),
        # Copy list — get_mappings_for_proxy may return a shared cached reference.
        lambda node: list(get_mappings_for_proxy(lambda _node_id: get_proxy_adapter(node), node.id)),
    )
    proxy_ips = set(by_ip)
    mappings_by_proxy_ip = {proxy_ip: [] for proxy_ip in by_ip} | dict(zip(online, mappings, strict=True))

    return proxy_ips, mappings_by_proxy_ip


def _match_endpoint_proxy(
    endpoint: str | None,
    proxy_ips: set[str],
    mappings_by_proxy_ip: dict[str, list[dict[str, Any]]],
) -> tuple[str | None, bool, bool]:
    """Match endpoint using only mappings for the proxy IP that owns the endpoint."""
    if not proxy_ips:
        return None, False, False
    parsed = parse_client_endpoint(endpoint)
    lookup_ip = parsed.get("lookup_ip")
    if not lookup_ip or lookup_ip not in proxy_ips:
        return None, False, False
    mappings = mappings_by_proxy_ip.get(lookup_ip) or []
    return match_client_ip(endpoint, mappings, {lookup_ip})


def _geo_lookup_ip_for_endpoint(
    endpoint: str | None,
    proxy_ips: set[str],
    mappings_by_proxy_ip: dict[str, list[dict[str, Any]]],
) -> str | None:
    resolved_ip, _via, proxy_resolved = _match_endpoint_proxy(
        endpoint, proxy_ips, mappings_by_proxy_ip
    )
    if proxy_resolved and resolved_ip:
        return resolved_ip
    parsed = parse_client_endpoint(endpoint)
    return parsed.get("lookup_ip")


def _collect_lookup_ips(
    openvpn_clients: list[OpenVpnClient],
    wireguard_peers: list[WireGuardPeer],
    *,
    amneziawg2_peers: list[WireGuardPeer] | None = None,
    proxy_ips: set[str] | None = None,
    mappings_by_proxy_ip: dict[str, list[dict[str, Any]]] | None = None,
) -> list[str | None]:
    proxy_ips = proxy_ips or set()
    mappings_by_proxy_ip = mappings_by_proxy_ip or {}
    ips: list[str | None] = []
    for client in openvpn_clients:
        ips.append(
            _geo_lookup_ip_for_endpoint(client.real_address, proxy_ips, mappings_by_proxy_ip)
        )
    for peer in wireguard_peers:
        ips.append(_geo_lookup_ip_for_endpoint(peer.endpoint, proxy_ips, mappings_by_proxy_ip))
    for peer in amneziawg2_peers or []:
        ips.append(_geo_lookup_ip_for_endpoint(peer.endpoint, proxy_ips, mappings_by_proxy_ip))
    return ips


def _apply_geo_fields(
    *,
    endpoint: str | None,
    geo_map: dict[str, dict[str, str | None]],
    extra: dict | None = None,
    lookup_ip_override: str | None = None,
) -> dict:
    parsed = parse_client_endpoint(endpoint)
    lookup_ip = (lookup_ip_override or parsed.get("lookup_ip") or "").strip("[]")
    geo = geo_map.get(lookup_ip, {}) if lookup_ip else {}
    payload = {
        "display_address": parsed.get("display_address"),
        "client_ip": parsed.get("client_ip"),
        "city": geo.get("city"),
        "country": geo.get("country"),
        "isp": geo.get("isp"),
        "location_label": geo.get("location_label"),
        "geo_label": geo.get("geo_label"),
    }
    if extra:
        payload.update(extra)
    return payload


def _proxy_enrich_extra(
    endpoint: str | None,
    proxy_ips: set[str],
    mappings_by_proxy_ip: dict[str, list[dict[str, Any]]],
) -> tuple[dict, str | None]:
    """Build via_proxy fields and optional geo lookup override (home IP when resolved)."""
    resolved_ip, via_proxy, proxy_resolved = _match_endpoint_proxy(
        endpoint, proxy_ips, mappings_by_proxy_ip
    )
    extra: dict = {
        "via_proxy": via_proxy,
        "proxy_resolved": proxy_resolved,
    }
    lookup_override: str | None = None
    if proxy_resolved and resolved_ip:
        extra["display_address"] = resolved_ip
        extra["client_ip"] = resolved_ip
        lookup_override = resolved_ip
    return extra, lookup_override


def enrich_openvpn_clients(
    clients: list[OpenVpnClient],
    geo_map: dict[str, dict[str, str | None]],
    *,
    node_id: int | None = None,
    node_name: str | None = None,
    proxy_ips: set[str] | None = None,
    mappings_by_proxy_ip: dict[str, list[dict[str, Any]]] | None = None,
) -> list[OpenVpnClient]:
    proxy_ips = proxy_ips or set()
    mappings_by_proxy_ip = mappings_by_proxy_ip or {}
    enriched: list[OpenVpnClient] = []
    for client in clients:
        extra, lookup_override = _proxy_enrich_extra(
            client.real_address, proxy_ips, mappings_by_proxy_ip
        )
        if node_id is not None:
            extra["node_id"] = node_id
            extra["node_name"] = node_name
        enriched.append(
            client.model_copy(
                update=_apply_geo_fields(
                    endpoint=client.real_address,
                    geo_map=geo_map,
                    extra=extra,
                    lookup_ip_override=lookup_override,
                ),
            )
        )
    return enriched


def enrich_wireguard_peers(
    peers: list[WireGuardPeer],
    geo_map: dict[str, dict[str, str | None]],
    *,
    node_id: int | None = None,
    node_name: str | None = None,
    proxy_ips: set[str] | None = None,
    mappings_by_proxy_ip: dict[str, list[dict[str, Any]]] | None = None,
) -> list[WireGuardPeer]:
    proxy_ips = proxy_ips or set()
    mappings_by_proxy_ip = mappings_by_proxy_ip or {}
    enriched: list[WireGuardPeer] = []
    for peer in peers:
        extra, lookup_override = _proxy_enrich_extra(
            peer.endpoint, proxy_ips, mappings_by_proxy_ip
        )
        if node_id is not None:
            extra["node_id"] = node_id
            extra["node_name"] = node_name
        enriched.append(
            peer.model_copy(
                update=_apply_geo_fields(
                    endpoint=peer.endpoint,
                    geo_map=geo_map,
                    extra=extra,
                    lookup_ip_override=lookup_override,
                ),
            )
        )
    return enriched


def _with_client_owner(
    item: OpenVpnClient | WireGuardPeer,
    owners: OwnerMap,
    node_ids: list[int],
) -> OpenVpnClient | WireGuardPeer:
    name = getattr(item, "common_name", None) or getattr(item, "client_name", None)
    owner: ClientOwner | None = find_client_owner(owners, node_ids, name)
    if owner is None:
        return item
    return item.model_copy(update=owner_fields(owner))


def _attach_client_owners(
    items: list[OpenVpnClient] | list[WireGuardPeer],
    owners: OwnerMap,
    node_ids: list[int] | None = None,
) -> list:
    """Copy owner fields onto connections that have a matching config."""
    attached = []
    for item in items:
        scope = node_ids
        if scope is None:
            node_id = getattr(item, "node_id", None)
            scope = [node_id] if node_id is not None else []
        attached.append(_with_client_owner(item, owners, scope))
    return attached


_OPENVPN_PROTOCOL_TYPES = frozenset({"openvpn", "openvpn-udp", "openvpn-tcp"})
# Bare protocol names some writers may use; a suffix-less "wireguard" must not fall
# into the legacy-openvpn default of protocol_type_from_profile().
_NON_OPENVPN_PROFILES = frozenset({"wireguard", "amneziawg", "amneziawg2"})


def _is_openvpn_session_profile(profile: str | None) -> bool:
    from app.services.traffic.collector import protocol_type_from_profile

    name = (profile or "").strip().lower()
    if not name or name in _NON_OPENVPN_PROFILES:
        return False
    return protocol_type_from_profile(name) in _OPENVPN_PROTOCOL_TYPES


def _openvpn_clients_from_sessions(db: Session, node_id: int) -> list[OpenVpnClient]:
    """Connected OpenVPN clients known to traffic accounting for this node.

    The management socket may be unreachable (missing socket, restart, permissions);
    an active traffic session seen lately still proves the client is connected right now.
    """
    rows = (
        db.query(TrafficSessionState)
        .filter(
            TrafficSessionState.node_id == node_id,
            TrafficSessionState.is_active == true(),
            TrafficSessionState.last_seen_at >= datetime.utcnow() - _SESSION_FRESH,
        )
        .all()
    )
    return [
        OpenVpnClient(
            common_name=row.common_name,
            real_address=row.real_address or "",
            virtual_address=row.virtual_address or "",
            bytes_received=int(row.last_bytes_received or 0),
            bytes_sent=int(row.last_bytes_sent or 0),
            connected_since="",
            connected_since_ts=int(row.connected_since_ts or 0),
            profile=row.profile,
            data_source="db_fallback",
        )
        for row in rows
        if _is_openvpn_session_profile(row.profile)
    ]


def _merge_openvpn_status_with_sessions(
    db: Session,
    node_id: int,
    clients: list[OpenVpnClient],
) -> list[OpenVpnClient]:
    """Union management-socket clients with active traffic sessions.

    Socket may list only some profiles (one unit down) while sessions still
    track the rest — empty-only fallback would miss those and leave cards offline.
    """
    session_clients = _openvpn_clients_from_sessions(db, node_id)
    if not clients:
        return session_clients
    if not session_clients:
        return clients
    known = {(c.common_name or "").strip().lower() for c in clients if c.common_name}
    merged = list(clients)
    for extra in session_clients:
        key = (extra.common_name or "").strip().lower()
        if key and key not in known:
            merged.append(extra)
            known.add(key)
    return merged


@node_quick_read()
def build_monitoring_overview_for_node(db: Session, node: Node) -> MonitoringOverview:
    if not is_vpn_node(node):
        try:
            if not is_proxy_nodes_enabled(db):
                services = [
                    _proxy_service_from_cache(
                        node,
                        active=False,
                        detail="модуль proxy_nodes выключен",
                    )
                ]
                server_ip = node.host
            else:
                services, _error, server_ip = _probe_proxy_node(node)
        except Exception as exc:
            services = [
                MonitoringService(
                    name="proxy_agent",
                    status="inactive",
                    active=False,
                    description=_exc_message(exc),
                )
            ]
            server_ip = node.host
        return MonitoringOverview(
            scope="node",
            services=services,
            openvpn_clients=[],
            wireguard_peers=[],
            amneziawg2_peers=[],
            server_ip=server_ip,
            timestamp=datetime.utcnow(),
            node_id=node.id,
            node_name=node.name,
            openvpn_data_source="none",
            nodes_summary=[],
            nodes_online=1 if node.status == NodeStatus.online else 0,
            nodes_total=1,
            total_connected_openvpn=0,
            total_connected_wireguard=0,
            total_connected_amneziawg2=0,
            served_from_cache=False,
            geoip_mode=resolve_geoip_mode(),
            ha_mode="dedupe",
        )

    adapter = get_adapter_for_node(node)
    ovpn_clients, openvpn_data_source = adapter.get_openvpn_status_snapshot()
    before = len(ovpn_clients)
    ovpn_clients = _merge_openvpn_status_with_sessions(db, node.id, ovpn_clients)
    if ovpn_clients and before == 0:
        openvpn_data_source = "db_fallback"
    elif ovpn_clients and len(ovpn_clients) > before:
        openvpn_data_source = f"{openvpn_data_source}+db_sessions"
    try:
        openvpn_global_stats: OpenVpnGlobalStats | None = OpenVpnGlobalStats(
            **adapter.get_openvpn_global_stats()
        )
    except Exception as exc:  # старый агент без эндпоинта — не ломаем обзор
        logger.debug("openvpn global stats unavailable node_id=%s: %s", node.id, exc)
        openvpn_global_stats = None
    wireguard_peers = adapter.parse_wireguard_status()
    amneziawg2_peers = _load_awg2_peers_for_node(db, adapter)
    services = adapter.get_service_status()
    proxy_ips, mappings_by_proxy_ip = _load_proxy_noc_context(db)
    geo_map = lookup_ips_geo(
        _collect_lookup_ips(
            ovpn_clients,
            wireguard_peers,
            amneziawg2_peers=amneziawg2_peers,
            proxy_ips=proxy_ips,
            mappings_by_proxy_ip=mappings_by_proxy_ip,
        )
    )
    owners = load_client_owners(db, [node.id])
    enriched_awg2 = enrich_wireguard_peers(
        amneziawg2_peers,
        geo_map,
        node_id=node.id,
        node_name=node.name,
        proxy_ips=proxy_ips,
        mappings_by_proxy_ip=mappings_by_proxy_ip,
    )
    enriched_openvpn = enrich_openvpn_clients(
        ovpn_clients,
        geo_map,
        node_id=node.id,
        node_name=node.name,
        proxy_ips=proxy_ips,
        mappings_by_proxy_ip=mappings_by_proxy_ip,
    )
    enriched_wireguard = enrich_wireguard_peers(
        wireguard_peers,
        geo_map,
        node_id=node.id,
        node_name=node.name,
        proxy_ips=proxy_ips,
        mappings_by_proxy_ip=mappings_by_proxy_ip,
    )
    return MonitoringOverview(
        scope="node",
        services=services,
        openvpn_clients=_attach_client_owners(enriched_openvpn, owners, [node.id]),
        wireguard_peers=_attach_client_owners(enriched_wireguard, owners, [node.id]),
        amneziawg2_peers=_attach_client_owners(enriched_awg2, owners, [node.id]),
        server_ip=adapter.get_server_ip(),
        timestamp=datetime.utcnow(),
        node_id=node.id,
        node_name=node.name,
        openvpn_data_source=openvpn_data_source,
        openvpn_global_stats=openvpn_global_stats,
        nodes_summary=[],
        nodes_online=1 if node.status == NodeStatus.online else 0,
        nodes_total=1,
        total_connected_openvpn=len(ovpn_clients),
        total_connected_wireguard=sum(1 for peer in wireguard_peers if _wg_is_online(peer)),
        total_connected_amneziawg2=sum(1 for peer in enriched_awg2 if _wg_is_online(peer)),
        served_from_cache=False,
        geoip_mode=resolve_geoip_mode(),
        ha_mode="dedupe",
    )


_HaLookupKey = tuple[int, str, str]
_AggregationKey = tuple[str, ...]


def _build_ha_monitoring_lookup(db: Session) -> dict[_HaLookupKey, tuple[_AggregationKey, VpnConfigHaInfo]]:
    configs = (
        db.query(VpnConfig)
        .filter(
            (VpnConfig.sync_group_id.isnot(None)) | (VpnConfig.ha_primary_config_id.isnot(None)),
        )
        .all()
    )
    if not configs:
        return {}

    primary_ids = {config.ha_primary_config_id for config in configs if config.ha_primary_config_id}
    primaries = {
        config.id: config
        for config in db.query(VpnConfig).filter(VpnConfig.id.in_(primary_ids)).all()
    } if primary_ids else {}

    group_ids = {config.sync_group_id for config in configs if config.sync_group_id}
    for config in configs:
        if config.ha_primary_config_id:
            primary = primaries.get(config.ha_primary_config_id)
            if primary and primary.sync_group_id:
                group_ids.add(primary.sync_group_id)
    groups = {
        group.id: group
        for group in db.query(NodeSyncGroup).filter(NodeSyncGroup.id.in_(group_ids)).all()
    } if group_ids else {}

    lookup: dict[_HaLookupKey, tuple[_AggregationKey, VpnConfigHaInfo]] = {}
    for config in configs:
        sync_group_id = config.sync_group_id
        if config.ha_primary_config_id:
            primary = primaries.get(config.ha_primary_config_id)
            sync_group_id = primary.sync_group_id if primary else sync_group_id
        if not sync_group_id:
            continue
        group = groups.get(sync_group_id)
        meta = build_ha_metadata(group)
        if not meta:
            continue
        protocol = config.vpn_type.value
        client_lower = config.client_name.lower()
        agg_key = ("ha", sync_group_id, protocol, client_lower)
        lookup[(config.node_id, client_lower, protocol)] = (agg_key, VpnConfigHaInfo(**meta))
    return lookup


def _openvpn_session_identity(
    client: OpenVpnClient,
    *,
    node_id: int | None = None,
) -> tuple[str, ...]:
    resolved_node_id = node_id if node_id is not None else client.node_id
    return (
        str(resolved_node_id if resolved_node_id is not None else ""),
        (client.client_id or "").strip(),
        (client.peer_id or "").strip(),
        (client.real_address or "").strip(),
        (client.virtual_address or "").strip(),
        (client.profile or "").strip(),
    )


def _aggregation_key_for_client(
    *,
    node_id: int | None,
    client_name: str,
    protocol: str,
    ha_lookup: dict[_HaLookupKey, tuple[_AggregationKey, VpnConfigHaInfo]],
    identity: tuple[str, ...] = (),
) -> tuple[_AggregationKey, VpnConfigHaInfo | None]:
    client_lower = client_name.lower()
    if node_id is not None:
        entry = ha_lookup.get((node_id, client_lower, protocol))
        if entry:
            agg_key, ha = entry
            return (agg_key + identity, ha)
    return (("solo", node_id or 0, protocol, client_lower) + identity, None)


def _ha_nodes_from_group(group_clients: list[OpenVpnClient] | list[WireGuardPeer]) -> list[HaNodePresence]:
    seen: dict[int, HaNodePresence] = {}
    for item in group_clients:
        node_id = item.node_id
        if node_id is None:
            continue
        node_name = item.node_name or f"node-{node_id}"
        seen[node_id] = HaNodePresence(node_id=node_id, node_name=node_name, online=True)
    return list(seen.values())


def _aggregate_ha_openvpn_clients(
    clients: list[OpenVpnClient],
    ha_lookup: dict[_HaLookupKey, tuple[_AggregationKey, VpnConfigHaInfo]],
) -> list[OpenVpnClient]:
    grouped: dict[_AggregationKey, list[OpenVpnClient]] = {}
    ha_by_key: dict[_AggregationKey, VpnConfigHaInfo] = {}
    for client in clients:
        agg_key, ha = _aggregation_key_for_client(
            node_id=client.node_id,
            client_name=client.common_name,
            protocol=VpnType.openvpn.value,
            ha_lookup=ha_lookup,
            identity=_openvpn_session_identity(client, node_id=client.node_id),
        )
        grouped.setdefault(agg_key, []).append(client)
        if ha:
            ha_by_key[agg_key] = ha

    aggregated: list[OpenVpnClient] = []
    for agg_key, group_clients in grouped.items():
        chosen = max(group_clients, key=lambda item: (item.bytes_received + item.bytes_sent, item.connected_since_ts))
        ha = ha_by_key.get(agg_key)
        updates: dict = {"ha": ha}
        if ha:
            updates["active_node_id"] = chosen.node_id
            updates["active_node_name"] = chosen.node_name
            updates["ha_nodes"] = _ha_nodes_from_group(group_clients)
            updates["node_id"] = chosen.node_id
            updates["node_name"] = chosen.node_name
        aggregated.append(chosen.model_copy(update=updates))
    return aggregated


def _aggregate_ha_wireguard_peers(
    peers: list[WireGuardPeer],
    ha_lookup: dict[_HaLookupKey, tuple[_AggregationKey, VpnConfigHaInfo]],
    *,
    protocol: str = VpnType.wireguard.value,
) -> list[WireGuardPeer]:
    grouped: dict[_AggregationKey, list[WireGuardPeer]] = {}
    ha_by_key: dict[_AggregationKey, VpnConfigHaInfo] = {}
    for peer in peers:
        client_name = (peer.client_name or "").strip() or peer.public_key
        agg_key, ha = _aggregation_key_for_client(
            node_id=peer.node_id,
            client_name=client_name,
            protocol=protocol,
            ha_lookup=ha_lookup,
        )
        grouped.setdefault(agg_key, []).append(peer)
        if ha:
            ha_by_key[agg_key] = ha

    aggregated: list[WireGuardPeer] = []
    for agg_key, group_peers in grouped.items():
        chosen = max(
            group_peers,
            key=lambda item: (
                1 if _wg_is_online(item) else 0,
                item.transfer_rx + item.transfer_tx,
            ),
        )
        ha = ha_by_key.get(agg_key)
        updates: dict = {"ha": ha}
        if ha:
            updates["active_node_id"] = chosen.node_id
            updates["active_node_name"] = chosen.node_name
            updates["ha_nodes"] = _ha_nodes_from_group(group_peers)
            updates["node_id"] = chosen.node_id
            updates["node_name"] = chosen.node_name
        aggregated.append(chosen.model_copy(update=updates))
    return aggregated


def _aggregate_ha_amneziawg2_peers(
    peers: list[WireGuardPeer],
    ha_lookup: dict[_HaLookupKey, tuple[_AggregationKey, VpnConfigHaInfo]],
) -> list[WireGuardPeer]:
    return _aggregate_ha_wireguard_peers(
        peers, ha_lookup, protocol=VpnType.amneziawg2.value
    )


def _annotate_raw_ha_clients(
    clients: list[OpenVpnClient],
    ha_lookup: dict[_HaLookupKey, tuple[_AggregationKey, VpnConfigHaInfo]],
) -> list[OpenVpnClient]:
    annotated: list[OpenVpnClient] = []
    for client in clients:
        _agg_key, ha = _aggregation_key_for_client(
            node_id=client.node_id,
            client_name=client.common_name,
            protocol=VpnType.openvpn.value,
            ha_lookup=ha_lookup,
        )
        updates: dict = {
            "ha": ha,
            "active_node_id": client.node_id,
            "active_node_name": client.node_name,
        }
        if ha and client.node_id is not None:
            updates["ha_nodes"] = [
                HaNodePresence(
                    node_id=client.node_id,
                    node_name=client.node_name or f"node-{client.node_id}",
                    online=True,
                )
            ]
        annotated.append(client.model_copy(update=updates))
    return annotated


def _annotate_raw_ha_peers(
    peers: list[WireGuardPeer],
    ha_lookup: dict[_HaLookupKey, tuple[_AggregationKey, VpnConfigHaInfo]],
    *,
    protocol: str = VpnType.wireguard.value,
) -> list[WireGuardPeer]:
    annotated: list[WireGuardPeer] = []
    for peer in peers:
        client_name = (peer.client_name or "").strip() or peer.public_key
        _agg_key, ha = _aggregation_key_for_client(
            node_id=peer.node_id,
            client_name=client_name,
            protocol=protocol,
            ha_lookup=ha_lookup,
        )
        updates: dict = {
            "ha": ha,
            "active_node_id": peer.node_id,
            "active_node_name": peer.node_name,
        }
        if ha and peer.node_id is not None:
            updates["ha_nodes"] = [
                HaNodePresence(
                    node_id=peer.node_id,
                    node_name=peer.node_name or f"node-{peer.node_id}",
                    online=True,
                )
            ]
        annotated.append(peer.model_copy(update=updates))
    return annotated


def _annotate_raw_ha_amneziawg2_peers(
    peers: list[WireGuardPeer],
    ha_lookup: dict[_HaLookupKey, tuple[_AggregationKey, VpnConfigHaInfo]],
) -> list[WireGuardPeer]:
    return _annotate_raw_ha_peers(peers, ha_lookup, protocol=VpnType.amneziawg2.value)


def build_federated_monitoring_overview(
    db: Session,
    *,
    ha_mode: HaMode = "dedupe",
) -> MonitoringOverview:
    node_payloads = _collect_nodes_monitoring_data(db)
    proxy_ips, mappings_by_proxy_ip = _load_proxy_noc_context(db)
    owners = load_client_owners(db)
    lookup_ips: list[str | None] = []
    for payload in node_payloads:
        lookup_ips.extend(
            _collect_lookup_ips(
                payload["ovpn_clients"],
                payload["wireguard_peers"],
                amneziawg2_peers=payload.get("amneziawg2_peers") or [],
                proxy_ips=proxy_ips,
                mappings_by_proxy_ip=mappings_by_proxy_ip,
            ),
        )

    geo_map = lookup_ips_geo(lookup_ips)
    all_openvpn: list[OpenVpnClient] = []
    all_wireguard: list[WireGuardPeer] = []
    all_amneziawg2: list[WireGuardPeer] = []
    nodes_summary: list[MonitoringNodeSummary] = []
    nodes_online = 0
    total_connected_openvpn = 0
    total_connected_wireguard = 0
    total_connected_amneziawg2 = 0
    server_ips: list[str] = []

    for payload in node_payloads:
        node: Node = payload["node"]
        ovpn_clients: list[OpenVpnClient] = payload["ovpn_clients"]
        wireguard_peers: list[WireGuardPeer] = payload["wireguard_peers"]
        amneziawg2_peers: list[WireGuardPeer] = payload.get("amneziawg2_peers") or []
        summary = _build_node_summary(payload)
        if node.status == NodeStatus.online:
            nodes_online += 1
        total_connected_openvpn += summary.connected_openvpn
        total_connected_wireguard += summary.connected_wireguard
        total_connected_amneziawg2 += summary.connected_amneziawg2
        if payload["server_ip"]:
            server_ips.append(payload["server_ip"])
        all_openvpn.extend(
            _attach_client_owners(
                enrich_openvpn_clients(
                    ovpn_clients,
                    geo_map,
                    node_id=node.id,
                    node_name=node.name,
                    proxy_ips=proxy_ips,
                    mappings_by_proxy_ip=mappings_by_proxy_ip,
                ),
                owners,
            )
        )
        all_wireguard.extend(
            _attach_client_owners(
                enrich_wireguard_peers(
                    wireguard_peers,
                    geo_map,
                    node_id=node.id,
                    node_name=node.name,
                    proxy_ips=proxy_ips,
                    mappings_by_proxy_ip=mappings_by_proxy_ip,
                ),
                owners,
            )
        )
        all_amneziawg2.extend(
            _attach_client_owners(
                enrich_wireguard_peers(
                    amneziawg2_peers,
                    geo_map,
                    node_id=node.id,
                    node_name=node.name,
                    proxy_ips=proxy_ips,
                    mappings_by_proxy_ip=mappings_by_proxy_ip,
                ),
                owners,
            )
        )
        nodes_summary.append(summary)

    ha_lookup = _build_ha_monitoring_lookup(db)
    if ha_mode == "raw":
        all_openvpn = _annotate_raw_ha_clients(all_openvpn, ha_lookup)
        all_wireguard = _annotate_raw_ha_peers(all_wireguard, ha_lookup)
        all_amneziawg2 = _annotate_raw_ha_amneziawg2_peers(all_amneziawg2, ha_lookup)
        total_connected_openvpn = len(all_openvpn)
        total_connected_wireguard = sum(1 for peer in all_wireguard if _wg_is_online(peer))
        total_connected_amneziawg2 = sum(1 for peer in all_amneziawg2 if _wg_is_online(peer))
    else:
        all_openvpn = _aggregate_ha_openvpn_clients(all_openvpn, ha_lookup)
        all_wireguard = _aggregate_ha_wireguard_peers(all_wireguard, ha_lookup)
        all_amneziawg2 = _aggregate_ha_amneziawg2_peers(all_amneziawg2, ha_lookup)
        total_connected_openvpn = len(all_openvpn)
        total_connected_wireguard = sum(1 for peer in all_wireguard if _wg_is_online(peer))
        total_connected_amneziawg2 = sum(1 for peer in all_amneziawg2 if _wg_is_online(peer))

    nodes = [payload["node"] for payload in node_payloads]
    active_node = None
    try:
        active_node = _resolve_active_node(db)  # covers all nodes: the node a tab shows does not matter
    except HTTPException:
        active_node = nodes[0] if nodes else None

    return MonitoringOverview(
        scope="all",
        services=[],
        openvpn_clients=all_openvpn,
        wireguard_peers=all_wireguard,
        amneziawg2_peers=all_amneziawg2,
        server_ip=", ".join(sorted(set(server_ips))) if server_ips else None,
        timestamp=datetime.utcnow(),
        node_id=active_node.id if active_node else None,
        node_name=active_node.name if active_node else None,
        openvpn_data_source="federated",
        nodes_summary=nodes_summary,
        nodes_online=nodes_online,
        nodes_total=len(nodes),
        total_connected_openvpn=total_connected_openvpn,
        total_connected_wireguard=total_connected_wireguard,
        total_connected_amneziawg2=total_connected_amneziawg2,
        served_from_cache=False,
        geoip_mode=resolve_geoip_mode(),
        ha_mode=ha_mode,
    )
