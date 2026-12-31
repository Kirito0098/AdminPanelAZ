"""Resolve currently online traffic client names for a node."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from threading import Lock

from sqlalchemy import true
from sqlalchemy.orm import Session

from app.models import Node, TrafficSessionState, User, UserRole, VpnConfig
from app.services.protocols import protocol_from_profile
from app.services.node_manager import is_vpn_node, get_adapter_for_node
from app.services.traffic.collector import _summary_protocol_key, protocol_type_from_profile
from app.services.wireguard_status import wireguard_peer_is_online

logger = logging.getLogger(__name__)

PROTOCOL_KEYS = ("openvpn", "wireguard", "amneziawg2")

# Coalesce rapid /traffic/active-clients + overview?live=true probes (UI + Telegram).
_LIVE_ACTIVE_TTL_SECONDS = 8.0
_live_active_lock = Lock()
_live_active_cache: dict[int, tuple[float, dict[str, frozenset[str]]]] = {}


def _empty_by_protocol() -> dict[str, set[str]]:
    return {protocol: set() for protocol in PROTOCOL_KEYS}


def union_active_names(by_protocol: dict[str, set[str]]) -> set[str]:
    return set().union(*by_protocol.values())


def db_active_names_by_protocol(db: Session, node_id: int) -> dict[str, set[str]]:
    """Active session names split by protocol, derived from the session profile."""
    rows = (
        db.query(TrafficSessionState.common_name, TrafficSessionState.profile)
        .filter(TrafficSessionState.node_id == node_id, TrafficSessionState.is_active == true())
        .distinct()
        .all()
    )
    result = _empty_by_protocol()
    for name, profile in rows:
        if name:
            result[_summary_protocol_key(protocol_type_from_profile(profile))].add(name)
    return result


def live_active_names_by_protocol_for_node(
    db: Session,
    node: Node,
    *,
    ttl_seconds: float | None = _LIVE_ACTIVE_TTL_SECONDS,
) -> dict[str, set[str]]:
    """Live OVPN/WG/AWG2 online names per protocol, with DB session fallback if the probe is empty.

    Short TTL cache avoids duplicate adapter status reads when TrafficPage,
    Telegram, or overview?live=true hit the same node within a few seconds.
    """
    if not is_vpn_node(node):
        return db_active_names_by_protocol(db, node.id)

    ttl = 0.0 if ttl_seconds is None else max(0.0, float(ttl_seconds))
    now = time.monotonic()
    if ttl > 0:
        with _live_active_lock:
            entry = _live_active_cache.get(node.id)
            if entry is not None and now < entry[0]:
                return {protocol: set(names) for protocol, names in entry[1].items()}

    active = _empty_by_protocol()
    try:
        adapter = get_adapter_for_node(node)
        ovpn = adapter.parse_openvpn_status()
        wg = adapter.parse_wireguard_status()
        active["openvpn"] = {c.common_name for c in ovpn if c.common_name}
        active["wireguard"] = {
            p.client_name for p in wg if p.client_name and wireguard_peer_is_online(p)
        }
        try:
            from app.services.awg2_noc import fetch_awg2_peers_for_adapter
            from app.services.feature_toggles import is_awg2_enabled

            if is_awg2_enabled(db):
                awg2 = fetch_awg2_peers_for_adapter(adapter)
                active["amneziawg2"] = {
                    p.client_name for p in awg2 if p.client_name and wireguard_peer_is_online(p)
                }
        except Exception:
            logger.debug("active clients: awg2 probe failed node_id=%s", node.id, exc_info=True)
    except Exception:
        logger.debug("active clients: live probe failed node_id=%s", node.id, exc_info=True)
        active = _empty_by_protocol()

    if not union_active_names(active):
        active = db_active_names_by_protocol(db, node.id)

    if ttl > 0:
        with _live_active_lock:
            _live_active_cache[node.id] = (
                now + ttl,
                {protocol: frozenset(names) for protocol, names in active.items()},
            )

    return active


def live_active_names_for_node(
    db: Session,
    node: Node,
    *,
    ttl_seconds: float | None = _LIVE_ACTIVE_TTL_SECONDS,
) -> set[str]:
    """Protocol-agnostic union of :func:`live_active_names_by_protocol_for_node`."""
    return union_active_names(live_active_names_by_protocol_for_node(db, node, ttl_seconds=ttl_seconds))


def db_online_owner_ids(db: Session, now: datetime, *, subscribers_only: bool = False) -> set[int]:
    """Match fresh sessions to their owners by node, name and VPN family.

    HA shadows share the primary's owner. Sessions on either node count once.
    """
    rows = (
        db.query(VpnConfig.owner_id, VpnConfig.vpn_type, TrafficSessionState.profile)
        .select_from(TrafficSessionState)
        .join(
            VpnConfig,
            (VpnConfig.node_id == TrafficSessionState.node_id)
            & (VpnConfig.client_name == TrafficSessionState.common_name),
        )
        .filter(
            TrafficSessionState.is_active == true(),
            TrafficSessionState.last_seen_at >= now - timedelta(minutes=5),
            TrafficSessionState.common_name != "",
        )
    )
    if subscribers_only:
        rows = rows.join(User, User.id == VpnConfig.owner_id).filter(
            User.role == UserRole.user, User.provision_state != "pending_deletion"
        )
    return {owner_id for owner_id, vpn_type, profile in rows if vpn_type.value == protocol_from_profile(profile)}
