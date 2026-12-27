"""Connection count samples for NOC history charts."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import ConnectionCountSample, Node, NodeStatus, VpnType
from app.schemas import OpenVpnClient, WireGuardPeer
from app.services.awg2 import Awg2NotInstalledError
from app.services.awg2_noc import peers_from_awg2_monitoring
from app.services.feature_toggles import is_awg2_enabled
from app.services.monitoring_overview import (
    _aggregation_key_for_client,
    _build_ha_monitoring_lookup,
    _merge_openvpn_status_with_sessions,
    _openvpn_session_identity,
)
from app.services.node_adapter import node_quick_read
from app.services.node_manager import is_vpn_node, get_active_node, get_adapter_for_node
from app.services.shared_helpers import utcnow_naive as _utcnow
from app.services.wireguard_status import wireguard_peer_is_online

logger = logging.getLogger(__name__)

VALID_PERIODS = frozenset({"1h", "6h", "24h"})
PERIOD_DELTAS = {
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
}
BUCKET_SECONDS = {
    "1h": 60,
    "6h": 300,
    "24h": 900,
}


def persist_connection_sample(
    db: Session,
    node_id: int,
    *,
    openvpn_count: int,
    wireguard_count: int,
    amneziawg2_count: int = 0,
    openvpn_deduped_count: int | None = None,
    wireguard_deduped_count: int | None = None,
    amneziawg2_deduped_count: int | None = None,
    commit: bool = True,
) -> ConnectionCountSample:
    sample = ConnectionCountSample(
        node_id=node_id,
        openvpn_count=max(0, int(openvpn_count)),
        wireguard_count=max(0, int(wireguard_count)),
        amneziawg2_count=max(0, int(amneziawg2_count)),
        openvpn_deduped_count=(
            None
            if openvpn_deduped_count is None
            else max(0, int(openvpn_deduped_count))
        ),
        wireguard_deduped_count=(
            None
            if wireguard_deduped_count is None
            else max(0, int(wireguard_deduped_count))
        ),
        amneziawg2_deduped_count=(
            None
            if amneziawg2_deduped_count is None
            else max(0, int(amneziawg2_deduped_count))
        ),
    )
    db.add(sample)
    if commit:
        db.commit()
        db.refresh(sample)
    return sample


def _awg2_peers_or_raise(adapter: Any) -> list[WireGuardPeer]:
    try:
        return peers_from_awg2_monitoring(adapter.get_awg2_monitoring())
    except Awg2NotInstalledError:
        return []
    except HTTPException as exc:
        # 409: AZ-AWG2 is not installed there; 404/405: the agent predates it.
        if exc.status_code in (404, 405, 409):
            return []
        raise


@node_quick_read()
def _collect_node_payload(
    db: Session,
    node: Node,
    *,
    awg2_enabled: bool,
) -> dict[str, Any] | None:
    """None when the node did not answer: a zero would read as "everyone disconnected"."""
    try:
        adapter = get_adapter_for_node(node)
        ovpn_clients, _ = adapter.get_openvpn_status_snapshot()
        ovpn_clients = _merge_openvpn_status_with_sessions(db, node.id, ovpn_clients)
        wg_peers = adapter.parse_wireguard_status()
        awg2_peers = _awg2_peers_or_raise(adapter) if awg2_enabled else []
        return {
            "node": node,
            "openvpn_clients": ovpn_clients,
            "wireguard_peers": wg_peers,
            "amneziawg2_peers": awg2_peers,
            "openvpn_count": len(ovpn_clients),
            "wireguard_count": sum(1 for peer in wg_peers if wireguard_peer_is_online(peer)),
            "amneziawg2_count": sum(
                1 for peer in awg2_peers if wireguard_peer_is_online(peer)
            ),
        }
    except Exception as exc:
        logger.warning("connection history: sample failed node_id=%s: %s", node.id, exc)
        return None


def _deduped_wireguard_counts(
    payloads: list[dict[str, Any]],
    *,
    peers_key: str,
    protocol: str,
    ha_lookup: dict,
    counts: dict[int, dict[str, int]],
    bucket: str,
) -> None:
    grouped: dict[tuple[Any, ...], list[tuple[int, WireGuardPeer]]] = {}
    for payload in payloads:
        node_id = payload["node"].id
        for peer in payload[peers_key]:
            client_name = (peer.client_name or "").strip() or peer.public_key
            agg_key, _ha = _aggregation_key_for_client(
                node_id=node_id,
                client_name=client_name,
                protocol=protocol,
                ha_lookup=ha_lookup,
            )
            grouped.setdefault(agg_key, []).append((node_id, peer))
    for entries in grouped.values():
        chosen_node_id, chosen = max(
            entries,
            key=lambda item: (
                1 if wireguard_peer_is_online(item[1]) else 0,
                item[1].transfer_rx + item[1].transfer_tx,
            ),
        )
        if wireguard_peer_is_online(chosen):
            counts[chosen_node_id][bucket] += 1


def _deduped_counts_by_node(
    db: Session,
    payloads: list[dict[str, Any]],
) -> dict[int, dict[str, int]]:
    counts = {
        payload["node"].id: {"openvpn": 0, "wireguard": 0, "amneziawg2": 0}
        for payload in payloads
    }
    if not payloads:
        return counts
    ha_lookup = _build_ha_monitoring_lookup(db)
    openvpn_groups: dict[tuple[Any, ...], list[tuple[int, OpenVpnClient]]] = {}
    for payload in payloads:
        node_id = payload["node"].id
        for client in payload["openvpn_clients"]:
            agg_key, _ha = _aggregation_key_for_client(
                node_id=node_id,
                client_name=client.common_name,
                protocol=VpnType.openvpn.value,
                ha_lookup=ha_lookup,
                identity=_openvpn_session_identity(client, node_id=node_id),
            )
            openvpn_groups.setdefault(agg_key, []).append((node_id, client))
    for entries in openvpn_groups.values():
        chosen_node_id, _chosen = max(
            entries,
            key=lambda item: (
                item[1].bytes_received + item[1].bytes_sent,
                item[1].connected_since_ts,
            ),
        )
        counts[chosen_node_id]["openvpn"] += 1
    _deduped_wireguard_counts(
        payloads,
        peers_key="wireguard_peers",
        protocol=VpnType.wireguard.value,
        ha_lookup=ha_lookup,
        counts=counts,
        bucket="wireguard",
    )
    _deduped_wireguard_counts(
        payloads,
        peers_key="amneziawg2_peers",
        protocol=VpnType.amneziawg2.value,
        ha_lookup=ha_lookup,
        counts=counts,
        bucket="amneziawg2",
    )
    return counts


def collect_connection_samples(db: Session) -> int:
    """Collect per-node connection counts via adapters. Returns samples written."""
    nodes = db.query(Node).order_by(Node.id.asc()).all()
    awg2_enabled = is_awg2_enabled(db)
    payloads: list[dict[str, Any]] = []
    for node in nodes:
        if not is_vpn_node(node):
            continue
        status = node.status.value if hasattr(node.status, "value") else str(node.status)
        if status != NodeStatus.online.value and status != "online":
            continue
        payload = _collect_node_payload(db, node, awg2_enabled=awg2_enabled)
        if payload is not None:
            payloads.append(payload)
    deduped = _deduped_counts_by_node(db, payloads)
    written = 0
    for payload in payloads:
        node = payload["node"]
        counts = deduped.get(node.id, {})
        persist_connection_sample(
            db,
            node.id,
            openvpn_count=payload["openvpn_count"],
            wireguard_count=payload["wireguard_count"],
            amneziawg2_count=payload["amneziawg2_count"],
            openvpn_deduped_count=counts.get("openvpn", 0),
            wireguard_deduped_count=counts.get("wireguard", 0),
            amneziawg2_deduped_count=counts.get("amneziawg2", 0),
            commit=False,
        )
        written += 1
    if written:
        db.commit()
    return written


def purge_old_connection_samples(db: Session) -> int:
    cutoff = _utcnow() - timedelta(days=get_settings().resource_metrics_retention_days)
    deleted = (
        db.query(ConnectionCountSample)
        .filter(ConnectionCountSample.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    if deleted:
        db.commit()
    return deleted


def _bucket_key(ts: datetime, bucket_seconds: int) -> int:
    epoch = int(ts.replace(tzinfo=timezone.utc).timestamp())
    return epoch - (epoch % bucket_seconds)


def _deduped_or_raw(deduped: int | None, raw: int) -> int:
    return max(0, int(raw if deduped is None else deduped))


def _aggregate_bucket(
    samples: list[ConnectionCountSample],
    *,
    sum_nodes: bool,
    dedupe: bool = False,
) -> dict[str, Any]:
    if not samples:
        return {}
    latest = max(samples, key=lambda s: s.created_at)
    if sum_nodes:
        # One sample per node near the bucket — sum last per node_id
        by_node: dict[int, ConnectionCountSample] = {}
        for sample in samples:
            prev = by_node.get(sample.node_id)
            if prev is None or sample.created_at >= prev.created_at:
                by_node[sample.node_id] = sample
        if dedupe:
            ovpn = sum(
                _deduped_or_raw(s.openvpn_deduped_count, s.openvpn_count)
                for s in by_node.values()
            )
            wg = sum(
                _deduped_or_raw(s.wireguard_deduped_count, s.wireguard_count)
                for s in by_node.values()
            )
            awg2 = sum(
                _deduped_or_raw(s.amneziawg2_deduped_count, s.amneziawg2_count)
                for s in by_node.values()
            )
        else:
            ovpn = sum(s.openvpn_count for s in by_node.values())
            wg = sum(s.wireguard_count for s in by_node.values())
            awg2 = sum(s.amneziawg2_count for s in by_node.values())
    else:
        ovpn = int(sum(s.openvpn_count for s in samples) / len(samples))
        wg = int(sum(s.wireguard_count for s in samples) / len(samples))
        awg2 = int(sum(s.amneziawg2_count for s in samples) / len(samples))
    return {
        "timestamp": latest.created_at,
        "openvpn": ovpn,
        "wireguard": wg,
        "amneziawg2": awg2,
        "total": ovpn + wg + awg2,
    }


def query_connection_history(
    db: Session,
    *,
    period: str,
    scope: str = "node",
    ha_mode: str = "dedupe",
) -> tuple[list[dict[str, Any]], int]:
    if period not in VALID_PERIODS:
        raise ValueError(f"Invalid period: {period}")
    if scope not in {"node", "all"}:
        raise ValueError(f"Invalid scope: {scope}")
    if ha_mode not in {"dedupe", "raw"}:
        raise ValueError(f"Invalid ha_mode: {ha_mode}")

    since = _utcnow() - PERIOD_DELTAS[period]
    query = db.query(ConnectionCountSample).filter(ConnectionCountSample.created_at >= since)
    if scope == "node":
        node = get_active_node(db)
        query = query.filter(ConnectionCountSample.node_id == node.id)

    raw_samples = query.order_by(ConnectionCountSample.created_at.asc()).all()
    raw_count = len(raw_samples)
    if not raw_samples:
        return [], 0

    bucket_seconds = BUCKET_SECONDS[period]
    buckets: dict[int, list[ConnectionCountSample]] = {}
    for sample in raw_samples:
        key = _bucket_key(sample.created_at, bucket_seconds)
        buckets.setdefault(key, []).append(sample)

    points = [
        _aggregate_bucket(
            buckets[key],
            sum_nodes=(scope == "all"),
            dedupe=(scope == "all" and ha_mode == "dedupe"),
        )
        for key in sorted(buckets)
    ]
    return points, raw_count
