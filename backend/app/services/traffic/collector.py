"""Traffic snapshot collector and persistence (ported from AdminAntizapret)."""

import json
from datetime import datetime, timedelta, timezone
import time
from threading import Lock

from sqlalchemy import func, true
from sqlalchemy.orm import Session

from app.models import Node, TrafficSessionState, User, UserTrafficSample, UserTrafficStatProtocol, VpnConfig
from app.schemas import (
    OpenVpnClient,
    TrafficClientRow,
    TrafficHaNodeBreakdown,
    TrafficSummary,
    VpnConfigHaInfo,
    WireGuardPeer,
)
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.openvpn_group import (
    OPENVPN_PROTOCOL_LEGACY,
    OPENVPN_PROTOCOL_TCP,
    OPENVPN_PROTOCOL_UDP,
    is_openvpn_protocol_type,
)
from app.services.protocols import protocol_from_profile
from app.config import get_settings
from app.services.traffic.sample_query import created_at_not_indexed
from app.services.traffic.period import TrafficPeriodWindow, resolve_traffic_period
from app.services.wireguard_status import wireguard_peer_is_online

# Coalesce rapid Traffic overview polls (UI + Telegram) that re-aggregate 30d samples.
_RECENT_USAGE_TTL_SECONDS = 12.0
_recent_usage_lock = Lock()
_recent_usage_cache: dict[tuple, tuple[float, dict]] = {}
# Past ~3 days, scanning the node's covering index in group order beats sorting the window.
_CLIENT_INDEX_MIN_WINDOW = timedelta(days=3)
_LAST_POLL_SETTING = "traffic_last_poll_by_node"



def protocol_type_from_profile(profile: str | None) -> str:
    """Derive persisted ``protocol_type`` from a collector profile name.

    Examples: ``antizapret-udp`` → ``openvpn-udp``, ``vpn-tcp`` → ``openvpn-tcp``,
    ``antizapret-wg`` → ``wireguard``, ``antizapret-awg2`` → ``amneziawg2``.
    Legacy combined OpenVPN profiles without a transport suffix stay as ``openvpn``.
    """
    name = (profile or "").strip().lower()
    family = protocol_from_profile(name)
    if family != "openvpn":
        return family
    if name.endswith("-udp"):
        return OPENVPN_PROTOCOL_UDP
    if name.endswith("-tcp"):
        return OPENVPN_PROTOCOL_TCP
    return OPENVPN_PROTOCOL_LEGACY


def _summary_protocol_key(protocol_type: str | None) -> str:
    """Collapse openvpn / openvpn-udp / openvpn-tcp into one summary row."""
    if is_openvpn_protocol_type(protocol_type):
        return OPENVPN_PROTOCOL_LEGACY
    return (protocol_type or OPENVPN_PROTOCOL_LEGACY).strip().lower() or OPENVPN_PROTOCOL_LEGACY


def _parse_status_timestamp(value, fallback: datetime) -> datetime:
    """Parse a protocol-reported activity timestamp (e.g. WireGuard handshake).

    Returns a naive UTC datetime clamped to ``fallback`` (scan time) so a real
    last-connection time is used for ``last_seen_at`` instead of the moment the
    collector happened to run. Falls back to ``fallback`` when the value is
    missing or unparseable.
    """
    if not value:
        return fallback
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return fallback
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    # Never report a future activity time (clock skew / rounding).
    return min(parsed, fallback)


def build_status_rows(
    openvpn_clients: list[OpenVpnClient],
    wireguard_peers: list[WireGuardPeer],
    amneziawg2_peers: list | None = None,
) -> list[dict]:
    """Convert monitoring data into status rows for traffic persistence."""
    rows: list[dict] = []

    ovpn_by_profile: dict[str, list[dict]] = {}
    for client in openvpn_clients:
        profile = (client.profile or "").strip()
        if not profile:
            profile = "antizapret-udp" if client.common_name.startswith("antizapret") else "vpn-udp"
        ovpn_by_profile.setdefault(profile, []).append({
            "common_name": client.common_name,
            "real_address": client.real_address,
            "virtual_address": client.virtual_address,
            "bytes_received": client.bytes_received,
            "bytes_sent": client.bytes_sent,
            "connected_since_ts": int(client.connected_since_ts or 0),
            "session_kind": "openvpn",
        })

    for profile, clients in ovpn_by_profile.items():
        rows.append({"profile": profile, "traffic_clients": clients})

    for peer in wireguard_peers:
        if not peer.client_name or not wireguard_peer_is_online(peer):
            continue
        profile = "antizapret-wg" if peer.interface == "antizapret" else "vpn-wg"
        rows.append({
            "profile": profile,
            "traffic_clients": [{
                "common_name": peer.client_name,
                "real_address": peer.endpoint or "",
                "virtual_address": peer.allowed_ips or "",
                "bytes_received": peer.transfer_rx,
                "bytes_sent": peer.transfer_tx,
                "connected_since_ts": 0,
                "session_kind": "wireguard",
                "peer_public_key": peer.public_key,
                "last_seen_iso": peer.latest_handshake,
            }],
        })

    for peer in amneziawg2_peers or []:
        if not peer.client_name or not wireguard_peer_is_online(peer):
            continue
        profile = (
            "antizapret-awg2"
            if "antizapret" in (peer.interface or "").lower()
            else "vpn-awg2"
        )
        rows.append({
            "profile": profile,
            "traffic_clients": [{
                "common_name": peer.client_name,
                "real_address": peer.endpoint or "",
                "virtual_address": peer.allowed_ips or "",
                "bytes_received": peer.transfer_rx,
                "bytes_sent": peer.transfer_tx,
                "connected_since_ts": 0,
                "session_kind": "amneziawg2",
                "peer_public_key": peer.public_key,
                "last_seen_iso": peer.latest_handshake,
            }],
        })

    return rows


def build_session_key(profile: str, client: dict) -> str:
    session_kind = (client.get("session_kind") or "").strip().lower()
    if (
        session_kind in {"wireguard", "amneziawg2"}
        or str(profile).endswith("-wg")
        or str(profile).endswith("-awg2")
    ):
        return (
            f"{profile}|wg|{client.get('common_name', '-')}|"
            f"{client.get('peer_public_key', '-')}|{client.get('virtual_address', '-')}"
        )
    return (
        f"{profile}|{client.get('common_name', '-')}|{client.get('real_address', '-')}|"
        f"{client.get('virtual_address', '-')}|{int(client.get('connected_since_ts') or 0)}"
    )


_SESSION_KEY_CHUNK = 500


def load_relevant_sessions(db: Session, node_id: int, session_keys: set[str]) -> dict[str, TrafficSessionState]:
    """Active sessions plus those in the current snapshot; finished history is not needed to persist it."""
    base = db.query(TrafficSessionState).filter(TrafficSessionState.node_id == node_id)
    # `= 1` (not `IS 1`) so SQLite can use the partial index ix_traffic_session_state_node_active.
    sessions = {row.session_key: row for row in base.filter(TrafficSessionState.is_active == true()).all()}
    keys = sorted(session_keys - sessions.keys())
    for start in range(0, len(keys), _SESSION_KEY_CHUNK):
        chunk = keys[start : start + _SESSION_KEY_CHUNK]
        for row in base.filter(TrafficSessionState.session_key.in_(chunk)).all():
            sessions[row.session_key] = row
    return sessions


def record_traffic_poll(db: Session, node_ids: list[int]) -> None:
    """Remember when each node last answered: a quiet night brings no samples but is not a fault."""
    if not node_ids:
        return
    stamp = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    polls = _traffic_polls(db)
    polls.update({str(node_id): stamp for node_id in node_ids})
    _set_setting(db, _LAST_POLL_SETTING, json.dumps(polls), commit=True)


def _traffic_polls(db: Session) -> dict[str, str]:
    try:
        polls = json.loads(_get_setting(db, _LAST_POLL_SETTING, "{}") or "{}")
    except ValueError:
        return {}
    return polls if isinstance(polls, dict) else {}


def last_traffic_poll(db: Session, node_ids: list[int] | None = None) -> datetime | None:
    """Latest successful collection (naive UTC); the newest sample until the first poll is recorded."""
    wanted = None if node_ids is None else {str(node_id) for node_id in node_ids}
    stamps = [stamp for node_id, stamp in _traffic_polls(db).items() if wanted is None or node_id in wanted]
    if stamps:
        return datetime.fromisoformat(max(stamps))
    query = db.query(func.max(UserTrafficSample.created_at))
    if node_ids is not None:
        query = query.filter(UserTrafficSample.node_id.in_(node_ids))
    return query.scalar()


class TrafficCollectorService:
    def __init__(self, db: Session, node_id: int):
        self.db = db
        self.node_id = node_id

    def persist_snapshot(self, status_rows: list[dict]) -> dict:
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        snapshot_keys = {
            build_session_key(status_row.get("profile", "unknown"), client)
            for status_row in status_rows
            for client in status_row.get("traffic_clients", [])
        }
        sessions = load_relevant_sessions(self.db, self.node_id, snapshot_keys)
        previously_active = {k for k, r in sessions.items() if r.is_active}

        stats = {
            (row.common_name, row.protocol_type): row
            for row in self.db.query(UserTrafficStatProtocol).filter(
                UserTrafficStatProtocol.node_id == self.node_id
            ).all()
        }

        # A client created after the previous poll has no earlier traffic to skip.
        previous_poll = last_traffic_poll(self.db, [self.node_id])
        created_since_poll = {
            (name.strip().lower(), vpn_type.value)
            for name, vpn_type in self.db.query(VpnConfig.client_name, VpnConfig.vpn_type).filter(
                VpnConfig.node_id == self.node_id, VpnConfig.created_at > previous_poll
            )
        } if previous_poll else set()

        seen_keys: set[str] = set()
        samples_added = 0
        used_by_client: dict[tuple[str, str], int] = {}

        for status_row in status_rows:
            profile = status_row.get("profile", "unknown")
            for client in status_row.get("traffic_clients", []):
                session_key = build_session_key(profile, client)
                if session_key in seen_keys:
                    continue
                seen_keys.add(session_key)

                current_rx = int(client.get("bytes_received") or 0)
                current_tx = int(client.get("bytes_sent") or 0)
                common_name = (client.get("common_name") or "-").strip()
                is_antizapret = str(profile).startswith("antizapret")
                protocol_type = protocol_type_from_profile(profile)
                is_handshake_protocol = protocol_type in {"wireguard", "amneziawg2"}

                # Real last-connection time reported by the protocol (WireGuard
                # handshake); OpenVPN clients in the status are connected right
                # now, so they fall back to scan time.
                client_seen = _parse_status_timestamp(client.get("last_seen_iso"), now)

                session_state = sessions.get(session_key)
                is_new = session_state is None
                was_inactive = bool(session_state and not session_state.is_active)

                connected_ts = int(client.get("connected_since_ts") or 0)
                if is_handshake_protocol and connected_ts <= 0:
                    connected_ts = int(client_seen.timestamp())

                if is_new:
                    session_state = TrafficSessionState(
                        node_id=self.node_id,
                        session_key=session_key,
                        profile=profile,
                        common_name=common_name,
                        real_address=(client.get("real_address") or "").strip() or None,
                        virtual_address=(client.get("virtual_address") or "").strip() or None,
                        connected_since_ts=connected_ts,
                        last_bytes_received=current_rx,
                        last_bytes_sent=current_tx,
                        is_active=True,
                        last_seen_at=client_seen,
                    )
                    self.db.add(session_state)
                    sessions[session_key] = session_state
                    if is_handshake_protocol and (common_name.lower(), protocol_type) not in created_since_poll:
                        delta_rx, delta_tx = 0, 0
                    else:
                        delta_rx, delta_tx = max(current_rx, 0), max(current_tx, 0)
                else:
                    last_rx = int(session_state.last_bytes_received or 0)
                    last_tx = int(session_state.last_bytes_sent or 0)
                    if not is_handshake_protocol and 0 < connected_ts == int(session_state.connected_since_ts or 0):
                        # Same OpenVPN session: its counters only grow, a smaller value is a late snapshot.
                        current_rx = max(current_rx, last_rx)
                        current_tx = max(current_tx, last_tx)
                    delta_rx = current_rx - last_rx
                    delta_tx = current_tx - last_tx
                    if delta_rx < 0:
                        delta_rx = max(current_rx, 0)
                    if delta_tx < 0:
                        delta_tx = max(current_tx, 0)
                    session_state.last_bytes_received = current_rx
                    session_state.last_bytes_sent = current_tx
                    session_state.last_seen_at = client_seen
                    session_state.real_address = (
                        (client.get("real_address") or "").strip() or session_state.real_address
                    )
                    if is_handshake_protocol and (was_inactive or int(session_state.connected_since_ts or 0) <= 0):
                        session_state.connected_since_ts = connected_ts
                    session_state.is_active = True
                    session_state.ended_at = None

                stat_key = (common_name, protocol_type)
                user_stat = stats.get(stat_key)
                if user_stat is None:
                    user_stat = UserTrafficStatProtocol(
                        node_id=self.node_id,
                        common_name=common_name,
                        protocol_type=protocol_type,
                        first_seen_at=client_seen,
                        last_seen_at=client_seen,
                    )
                    self.db.add(user_stat)
                    stats[stat_key] = user_stat

                user_stat.total_received = int(user_stat.total_received or 0) + max(delta_rx, 0)
                user_stat.total_sent = int(user_stat.total_sent or 0) + max(delta_tx, 0)

                if max(delta_rx, 0) > 0 or max(delta_tx, 0) > 0:
                    self.db.add(UserTrafficSample(
                        node_id=self.node_id,
                        common_name=common_name,
                        network_type="antizapret" if is_antizapret else "vpn",
                        protocol_type=protocol_type,
                        delta_received=max(delta_rx, 0),
                        delta_sent=max(delta_tx, 0),
                        created_at=now,
                    ))
                    samples_added += 1
                    client_key = (common_name.lower(), protocol_from_profile(profile))
                    used_by_client[client_key] = (
                        used_by_client.get(client_key, 0) + max(delta_rx, 0) + max(delta_tx, 0)
                    )

                if is_antizapret:
                    user_stat.total_received_antizapret = int(user_stat.total_received_antizapret or 0) + max(delta_rx, 0)
                    user_stat.total_sent_antizapret = int(user_stat.total_sent_antizapret or 0) + max(delta_tx, 0)
                else:
                    user_stat.total_received_vpn = int(user_stat.total_received_vpn or 0) + max(delta_rx, 0)
                    user_stat.total_sent_vpn = int(user_stat.total_sent_vpn or 0) + max(delta_tx, 0)
                user_stat.last_seen_at = (
                    client_seen
                    if user_stat.last_seen_at is None
                    else max(user_stat.last_seen_at, client_seen)
                )
                if is_new:
                    user_stat.total_sessions = int(user_stat.total_sessions or 0) + 1

        for session_key, session_state in sessions.items():
            if session_key in seen_keys or session_key not in previously_active:
                continue
            if session_state.is_active:
                session_state.is_active = False
                session_state.ended_at = now

        self._add_to_owner_counters(used_by_client)
        self.db.commit()
        return {"samples_added": samples_added, "active_sessions": len(seen_keys)}

    def _add_to_owner_counters(self, used_by_client: dict[tuple[str, str], int]) -> None:
        """Count traffic to the owner of the client on this very node; HA replica rows carry the same owner."""
        if not used_by_client:
            return
        used_by_owner: dict[int, int] = {}
        for client_name, vpn_type, owner_id in self.db.query(
            VpnConfig.client_name, VpnConfig.vpn_type, VpnConfig.owner_id
        ).filter(VpnConfig.node_id == self.node_id, VpnConfig.owner_id.isnot(None)):
            used = used_by_client.get((client_name.strip().lower(), vpn_type.value), 0)
            if used:
                used_by_owner[owner_id] = used_by_owner.get(owner_id, 0) + used
        for owner_id, used in used_by_owner.items():
            self.db.query(User).filter(User.id == owner_id).update(
                {User.traffic_used_bytes: User.traffic_used_bytes + used}, synchronize_session=False
            )

    def get_summary(
        self,
        active_names: set[str],
        stale_seconds: int = 600,
        *,
        node_ids: list[int] | None = None,
        ha_info: VpnConfigHaInfo | None = None,
        node_names: dict[int, str] | None = None,
        active_by_node_protocol: dict[int, dict[str, set[str]]] | None = None,
        period_window: TrafficPeriodWindow | None = None,
    ) -> tuple[list[TrafficClientRow], TrafficSummary]:
        """Aggregate persisted traffic stats into per-client rows.

        When ``node_ids`` spans more than one node (an HA Sync Group), rows for
        the same logical client (``common_name`` + ``protocol_type``, matched
        case-insensitively) are summed across nodes and tagged with ``ha`` /
        ``ha_aggregated`` metadata plus a per-node breakdown.
        """
        now = datetime.utcnow()
        scope_ids = node_ids or [self.node_id]
        node_names = node_names or {}

        if period_window is None:
            period_window = resolve_traffic_period(
                period="30d",
                from_s=None,
                to_s=None,
                retention_days=get_settings().traffic_sample_retention_days,
                tz_name="UTC",
            )

        active_folded = {
            node_id: {protocol: {name.lower() for name in names} for protocol, names in by_protocol.items()}
            for node_id, by_protocol in (active_by_node_protocol or {}).items()
        }

        def _node_active(node_id: int, name: str, protocol: str) -> bool:
            if active_by_node_protocol is not None:
                return name.lower() in active_folded.get(node_id, {}).get(protocol, set())
            return name in active_names

        stats = (
            self.db.query(UserTrafficStatProtocol)
            .filter(UserTrafficStatProtocol.node_id.in_(scope_ids))
            .order_by(UserTrafficStatProtocol.total_received.desc())
            .all()
        )

        recent_usage = self._recent_usage(
            scope_ids,
            since_utc=period_window.since_utc,
            until_utc=period_window.until_utc,
            # Custom windows are rare/explicit — do not coalesce via TTL cache.
            ttl_seconds=None if period_window.mode == "custom" else _RECENT_USAGE_TTL_SECONDS,
            # Preset polls use a sliding "now" for until_utc; key by period label so
            # TTL can hit across refreshes (same as pre-custom-period behavior).
            cache_period=period_window.period if period_window.mode == "preset" else None,
        )

        aggregates: dict[tuple[str, str], dict] = {}
        order: list[tuple[str, str]] = []

        for row in stats:
            client_lower = (row.common_name or "").lower()
            protocol = _summary_protocol_key(row.protocol_type)
            key = (client_lower, protocol)
            agg = aggregates.get(key)
            if agg is None:
                agg = {
                    "display_name": row.common_name,
                    "display_bytes": -1,
                    "protocol_type": protocol,
                    "rx": 0,
                    "tx": 0,
                    "rx_vpn": 0,
                    "tx_vpn": 0,
                    "rx_az": 0,
                    "tx_az": 0,
                    "traffic_period": 0,
                    "has_period_samples": False,
                    "period_rx": 0,
                    "period_tx": 0,
                    "total_sessions": 0,
                    "first_seen_at": None,
                    "last_seen_at": None,
                    "is_active": False,
                    "breakdown": [],
                }
                aggregates[key] = agg
                order.append(key)

            rx = int(row.total_received or 0)
            tx = int(row.total_sent or 0)
            row_total = rx + tx
            if row_total > agg["display_bytes"]:
                agg["display_bytes"] = row_total
                agg["display_name"] = row.common_name

            agg["rx"] += rx
            agg["tx"] += tx
            agg["rx_vpn"] += int(row.total_received_vpn or 0)
            agg["tx_vpn"] += int(row.total_sent_vpn or 0)
            agg["rx_az"] += int(row.total_received_antizapret or 0)
            agg["tx_az"] += int(row.total_sent_antizapret or 0)
            agg["total_sessions"] += int(row.total_sessions or 0)

            # Samples keep transport-specific protocol_type; look up raw key.
            recent = recent_usage.get((row.node_id, client_lower, row.protocol_type), {})
            agg["has_period_samples"] |= bool(recent)
            node_period = int(recent.get("period", 0))
            agg["traffic_period"] += node_period
            agg["period_rx"] += int(recent.get("rx", 0))
            agg["period_tx"] += int(recent.get("tx", 0))

            if row.first_seen_at is not None:
                if agg["first_seen_at"] is None or row.first_seen_at < agg["first_seen_at"]:
                    agg["first_seen_at"] = row.first_seen_at
            if row.last_seen_at is not None:
                if agg["last_seen_at"] is None or row.last_seen_at > agg["last_seen_at"]:
                    agg["last_seen_at"] = row.last_seen_at

            node_active = _node_active(row.node_id, row.common_name, protocol)
            if node_active:
                agg["is_active"] = True

            if ha_info is not None:
                agg["breakdown"].append(
                    {
                        "node_id": row.node_id,
                        "node_name": node_names.get(row.node_id) or f"node-{row.node_id}",
                        "total_bytes": row_total,
                        "traffic_period": node_period,
                        "has_period_samples": bool(recent),
                        "is_active": node_active,
                    }
                )

        rows_out: list[TrafficClientRow] = []
        total_rx = total_tx = 0
        total_rx_vpn = total_tx_vpn = 0
        total_rx_az = total_tx_az = 0
        total_period_rx = total_period_tx = 0

        for key in order:
            agg = aggregates[key]
            rx = agg["rx"]
            tx = agg["tx"]
            rx_vpn = agg["rx_vpn"]
            tx_vpn = agg["tx_vpn"]
            rx_az = agg["rx_az"]
            tx_az = agg["tx_az"]
            total_rx += rx
            total_tx += tx
            total_rx_vpn += rx_vpn
            total_tx_vpn += tx_vpn
            total_rx_az += rx_az
            total_tx_az += tx_az
            total_period_rx += agg["period_rx"]
            total_period_tx += agg["period_tx"]

            breakdown = None
            if ha_info is not None and agg["breakdown"]:
                breakdown = [
                    TrafficHaNodeBreakdown(**item)
                    for item in sorted(
                        agg["breakdown"], key=lambda i: i["total_bytes"], reverse=True
                    )
                ]

            rows_out.append(
                TrafficClientRow(
                    common_name=agg["display_name"],
                    protocol_type=agg["protocol_type"],
                    total_received=rx,
                    total_sent=tx,
                    total_bytes=rx + tx,
                    total_received_vpn=rx_vpn,
                    total_sent_vpn=tx_vpn,
                    total_bytes_vpn=rx_vpn + tx_vpn,
                    total_received_antizapret=rx_az,
                    total_sent_antizapret=tx_az,
                    total_bytes_antizapret=rx_az + tx_az,
                    traffic_period=agg["traffic_period"],
                    has_period_samples=agg["has_period_samples"],
                    period_received=agg["period_rx"],
                    period_sent=agg["period_tx"],
                    total_sessions=agg["total_sessions"],
                    first_seen_at=agg["first_seen_at"].isoformat() if agg["first_seen_at"] else None,
                    last_seen_at=agg["last_seen_at"].isoformat() if agg["last_seen_at"] else None,
                    is_active=agg["is_active"],
                    ha=ha_info,
                    ha_aggregated=ha_info is not None,
                    ha_node_breakdown=breakdown,
                )
            )

        latest_sample = last_traffic_poll(self.db, scope_ids)
        db_age_seconds = None
        if latest_sample:
            db_age_seconds = max(int((now - latest_sample).total_seconds()), 0)

        summary = TrafficSummary(
            users_count=len(rows_out),
            active_users_count=sum(1 for r in rows_out if r.is_active),
            total_received=total_rx,
            total_sent=total_tx,
            total_received_vpn=total_rx_vpn,
            total_sent_vpn=total_tx_vpn,
            total_received_antizapret=total_rx_az,
            total_sent_antizapret=total_tx_az,
            period_received=total_period_rx,
            period_sent=total_period_tx,
            latest_sample_at=latest_sample.isoformat() if latest_sample else None,
            db_age_seconds=db_age_seconds,
            db_is_stale=db_age_seconds is not None and db_age_seconds > stale_seconds,
        )
        return rows_out, summary

    def _recent_usage(
        self,
        node_ids: list[int] | None = None,
        *,
        since_utc: datetime,
        until_utc: datetime,
        ttl_seconds: float | None = _RECENT_USAGE_TTL_SECONDS,
        cache_period: str | None = None,
    ) -> dict:
        scope_ids = node_ids or [self.node_id]
        scope_key = tuple(sorted(int(n) for n in scope_ids))
        period_key = (cache_period or "").strip().lower()
        if period_key:
            # Stable key for 1d/7d/30d polls (until_utc moves every request).
            cache_key: tuple = (scope_key, "preset", period_key)
        else:
            cache_key = (scope_key, "window", since_utc, until_utc)
        ttl = 0.0 if ttl_seconds is None else max(0.0, float(ttl_seconds))
        now_mono = time.monotonic()
        if ttl > 0:
            with _recent_usage_lock:
                entry = _recent_usage_cache.get(cache_key)
                if entry is not None and now_mono < entry[0]:
                    return entry[1]

        delta = func.coalesce(UserTrafficSample.delta_received, 0) + func.coalesce(
            UserTrafficSample.delta_sent, 0
        )
        created_at = UserTrafficSample.created_at
        if until_utc - since_utc > _CLIENT_INDEX_MIN_WINDOW:
            # SQLite then streams the per-client index in GROUP BY order.
            created_at = created_at_not_indexed()

        # Group by the raw name (index order), fold case variants below.
        rows = (
            self.db.query(
                UserTrafficSample.node_id,
                func.lower(UserTrafficSample.common_name).label("cn"),
                UserTrafficSample.protocol_type,
                func.sum(delta).label("period_bytes"),
                func.sum(func.coalesce(UserTrafficSample.delta_received, 0)).label("rx_bytes"),
                func.sum(func.coalesce(UserTrafficSample.delta_sent, 0)).label("tx_bytes"),
            )
            .filter(
                UserTrafficSample.node_id.in_(scope_ids),
                created_at >= since_utc,
                created_at < until_utc,
            )
            .group_by(
                UserTrafficSample.node_id,
                UserTrafficSample.common_name,
                UserTrafficSample.protocol_type,
            )
            .all()
        )

        result: dict[tuple[int, str, str], dict[str, int]] = {}
        for row in rows:
            key = (row.node_id, row.cn or "", row.protocol_type)
            entry = result.setdefault(key, {"period": 0, "rx": 0, "tx": 0})
            entry["period"] += int(row.period_bytes or 0)
            entry["rx"] += int(row.rx_bytes or 0)
            entry["tx"] += int(row.tx_bytes or 0)
        if ttl > 0:
            with _recent_usage_lock:
                _recent_usage_cache[cache_key] = (now_mono + ttl, result)
        return result


def collect_traffic_snapshot_for_node(db: Session, node_id: int) -> dict:
    """Fetch live status from node adapter and persist traffic snapshot (best-effort)."""
    from app.services.awg2_noc import fetch_awg2_peers_for_adapter
    from app.services.feature_toggles import is_awg2_enabled
    from app.services.node_manager import is_vpn_node, get_adapter_for_node

    node = db.get(Node, node_id)
    if node is None or not is_vpn_node(node):
        return {"samples_added": 0, "active_sessions": 0, "skipped": True}

    adapter = get_adapter_for_node(node)
    awg2_peers = fetch_awg2_peers_for_adapter(adapter) if is_awg2_enabled(db) else []
    status_rows = build_status_rows(
        adapter.parse_openvpn_status(),
        adapter.parse_wireguard_status(),
        awg2_peers,
    )
    collector = TrafficCollectorService(db, node_id)
    result = collector.persist_snapshot(status_rows)
    result["skipped"] = False
    return result
