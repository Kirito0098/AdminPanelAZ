"""Proxy NOC enrichment: match session endpoints to conntrack client IPs."""

from __future__ import annotations

import ipaddress
import logging
from typing import Any, Callable

from app.services.ip_geo import parse_client_endpoint
from app.services.node_remote_cache import get_cached_monitoring_overview

logger = logging.getLogger(__name__)

PROXY_MAPPINGS_CACHE_TTL_SEC = 45


def normalize_proxy_host(host: str) -> str | None:
    """Return normalized IPv4 literal, or None if not a usable IPv4 host."""
    value = (host or "").strip()
    if not value:
        return None
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return None
    if addr.version != 4:
        return None
    return str(addr)


def match_client_ip(
    endpoint: str | None,
    mappings: list[dict],
    proxy_ips: set[str],
) -> tuple[str | None, bool, bool]:
    """Match a VPN session endpoint against proxy IPs and sport mappings.

    Returns ``(resolved_ip_or_None, via_proxy, proxy_resolved)``.
    """
    parsed = parse_client_endpoint(endpoint)
    lookup_ip = parsed.get("lookup_ip")
    if not lookup_ip or lookup_ip not in proxy_ips:
        return None, False, False

    port_raw = parsed.get("port")
    if port_raw is None:
        return None, True, False

    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        return None, True, False

    for item in mappings or []:
        sport = item.get("proxy_sport")
        if sport is None:
            continue
        try:
            if int(sport) != port:
                continue
        except (TypeError, ValueError):
            continue
        client_ip = item.get("client_ip")
        if not client_ip:
            continue
        return str(client_ip), True, True

    return None, True, False


def get_mappings_for_proxy(
    adapter_factory: Callable[[int], Any],
    node_id: int,
) -> list[dict]:
    """Fetch proxy mappings with a process-local TTL cache (best-effort)."""

    def _fetch() -> list[dict]:
        try:
            payload = adapter_factory(node_id).mappings()
        except Exception:  # noqa: BLE001 - enrichment is optional; the overview must still build
            logger.debug("proxy mappings fetch failed for node_id=%s", node_id, exc_info=True)
            return []
        if not isinstance(payload, dict):
            return []
        if payload.get("error"):
            logger.warning("Client IPs behind proxy node %s are unknown: %s", node_id, payload["error"])
        raw = payload.get("mappings")
        mappings = [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []
        if "error" not in payload:
            # Agents before 1.1.2 report their listen port as proxy_sport. The kernel keeps the
            # client port when it is free, so that one is the best guess.
            mappings = [{**m, "proxy_sport": m.get("client_port")} for m in mappings]
        return mappings

    mappings, _from_cache = get_cached_monitoring_overview(
        f"proxy:mappings:{node_id}", PROXY_MAPPINGS_CACHE_TTL_SEC, _fetch, share_build=True
    )
    return mappings
