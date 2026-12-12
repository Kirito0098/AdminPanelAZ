"""Background sync of real OpenVPN certificate expiry dates from nodes into the DB."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from app.config import get_settings
from app.database import SessionLocal
from app.models import Node, VpnConfig, VpnType
from app.services.node_manager import is_vpn_node, get_adapter_for_node
from app.services.openvpn_cert import resolve_openvpn_cert_not_after, to_naive_utc
from app.services.openvpn_pki import load_cert_expiry_map
from app.services.background_gate import run_background_step

logger = logging.getLogger(__name__)

# Give the app and node agents time to come up before the first pass.
INITIAL_DELAY_SECONDS = 15

# A client whose CN is missing from a good expiry map is probed through its .ovpn — but only
# a few per node: a node that answers the map badly must not turn one tick into hundreds of calls.
MAX_EXPIRY_FALLBACKS_PER_NODE = 10


def _is_cert_sync_enabled() -> bool:
    """Runtime gate — CERT_SYNC_ENABLED can flip via profile/.env without relying on startup only."""
    return bool(get_settings().cert_sync_enabled)


def _is_openvpn_module_enabled() -> bool:
    """Skip remote cert probes when the OpenVPN module toggle is off."""
    from app.services.feature_guards import get_feature_service

    return get_feature_service().is_enabled("openvpn")


def _sync_node(db, node: Node) -> int:
    configs = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.node_id == node.id,
            VpnConfig.vpn_type == VpnType.openvpn,
        )
        .all()
    )
    if not configs:
        return 0
    stored = [(config.id, config.client_name, config.cert_expires_at) for config in configs]
    # Detach the rows and close the read transaction before the node's network calls:
    # commit alone would expire every row and re-query it one by one afterwards.
    db.expunge_all()
    db.commit()

    adapter = get_adapter_for_node(node)
    # One remote round-trip (GET /openvpn/certs/expiry or index.txt) covers every client.
    expiry_by_cn: dict[str, datetime] | None
    try:
        expiry_by_cn = load_cert_expiry_map(adapter)
    except Exception:
        logger.exception(
            "cert_sync: failed to load expiry map from node id=%s name=%s local=%s",
            node.id,
            node.name,
            node.is_local,
        )
        expiry_by_cn = None

    updates: dict[int, datetime] = {}
    fallback_attempts = 0
    fallback_skipped = 0
    for config_id, client_name, cert_expires_at in stored:
        not_after = expiry_by_cn.get(client_name) if expiry_by_cn is not None else None
        if not_after is None and expiry_by_cn is not None:
            if fallback_attempts >= MAX_EXPIRY_FALLBACKS_PER_NODE:
                fallback_skipped += 1
                continue
            # Rare: CN not in index — read that client's .ovpn once.
            fallback_attempts += 1
            not_after = resolve_openvpn_cert_not_after(adapter, client_name)
        if not_after is None:
            continue
        naive = to_naive_utc(not_after)
        if cert_expires_at != naive:
            updates[config_id] = naive

    if updates:
        for config in db.query(VpnConfig).filter(VpnConfig.id.in_(list(updates))).all():
            config.cert_expires_at = updates[config.id]

    if expiry_by_cn is None:
        logger.warning(
            "cert_sync: expiry map unavailable on node %s — %s config(s) left with their stored date",
            node.name,
            len(stored),
        )
    if fallback_attempts:
        logger.info(
            "cert_sync: node %s used .ovpn fallback for %s client(s)",
            node.name,
            fallback_attempts,
        )
    if fallback_skipped:
        logger.warning(
            "cert_sync: node %s: %s client(s) without a certificate in index.txt were not probed individually",
            node.name,
            fallback_skipped,
        )
    return len(updates)


def sync_cert_expiry(db) -> int:
    """Refresh cert_expires_at for OpenVPN configs on nodes that have them. Returns update count."""
    node_ids = [
        row[0]
        for row in db.query(VpnConfig.node_id)
        .filter(VpnConfig.vpn_type == VpnType.openvpn)
        .distinct()
        .all()
    ]
    updated = 0
    for node_id in node_ids:
        node = db.get(Node, node_id)
        if node is None or not is_vpn_node(node):
            continue
        try:
            from app.services.node_http_gate import NodeHttpBusy, node_http_gate_nonblocking

            with node_http_gate_nonblocking():
                count = _sync_node(db, node)
            # One commit per node: the next node's network calls must not hold this read snapshot.
            db.commit()
            updated += count
            if count:
                logger.info(
                    "cert_sync: node %s refreshed %s config(s) (local=%s)",
                    node.name,
                    count,
                    node.is_local,
                )
        except NodeHttpBusy:
            db.rollback()
            logger.debug("cert_sync: skip node %s: agent slot busy", node.name)
        except Exception:
            db.rollback()
            logger.exception("cert_sync: skip node id=%s name=%s", node.id, node.name)
    return updated


def _sync_cert_expiry_once() -> None:
    db = SessionLocal()
    try:
        count = sync_cert_expiry(db)
        if count:
            logger.info(
                "cert_sync: refreshed cert_expires_at for %s configs total",
                count,
            )
    finally:
        db.close()


async def run_cert_sync_loop() -> None:
    """Cert sync loop — re-checks CERT_SYNC_ENABLED / openvpn each tick."""
    await asyncio.sleep(INITIAL_DELAY_SECONDS)
    while True:
        settings = get_settings()
        interval = max(60, int(settings.cert_sync_interval_seconds or 43200))
        try:
            if not _is_cert_sync_enabled():
                logger.debug("cert_sync skipped — CERT_SYNC_ENABLED disabled")
            elif not _is_openvpn_module_enabled():
                logger.debug("cert_sync skipped — openvpn module disabled")
            else:
                # Reads certificates from every OpenVPN node over the agent API.
                await run_background_step(_sync_cert_expiry_once)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("cert_sync failed")
        await asyncio.sleep(interval)
