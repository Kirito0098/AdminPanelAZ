"""Which provider lists are switched on at least on one VPN node."""

from __future__ import annotations

import json
import logging

from app.models import Node, NodeStatus
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.cidr.constants import IP_FILES
from app.services.node_manager import get_adapter_for_node, is_vpn_node

logger = logging.getLogger(__name__)

# Last answer of every node: an offline node must not free its share of the route limit.
ENABLED_PROVIDERS_KEY = "cidr_enabled_providers_seen"


def enabled_provider_files(db) -> tuple[set[str] | None, list[str]]:
    """Return ``(files, warnings)``; ``files`` is ``None`` when no node has ever answered."""
    try:
        seen = json.loads(_get_setting(db, ENABLED_PROVIDERS_KEY, "") or "{}")
    except ValueError:
        seen = {}
    nodes = [node for node in db.query(Node).order_by(Node.id).all() if is_vpn_node(node)]
    current: dict[str, list[str]] = {}
    warnings: list[str] = []
    for node in nodes:
        key = str(node.id)
        try:
            if node.status != NodeStatus.online:
                raise RuntimeError("узел не в сети")
            overview = get_adapter_for_node(node).get_routing_overview() or {}
            current[key] = [
                str(item["filename"])
                for item in overview.get("providers") or []
                if item.get("enabled") and item.get("filename") in IP_FILES
            ]
        except Exception as exc:  # noqa: BLE001 - one silent node must not stop the build
            logger.warning("CIDR build: enabled providers of node %s unavailable: %s", node.name, exc)
            if key in seen:
                current[key] = seen[key]
            else:
                warnings.append(f"Узел «{node.name}» не ответил: его включённые провайдеры в лимите не учтены")
    if current != seen:
        _set_setting(db, ENABLED_PROVIDERS_KEY, json.dumps(current), commit=True)
    if not current:
        return None, warnings
    return {name for files in current.values() for name in files}, warnings
