"""Shared node health payload for local adapter and node agent."""

from __future__ import annotations

import platform
import socket
from datetime import datetime, timezone
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.antizapret import AntiZapretService

HEALTH_METADATA_KEYS = (
    "hostname",
    "antizapret_path",
    "antizapret_version",
    "server_ip",
    "services_active",
    "services_total",
    "os",
    "agent_version",
    "started_at",
    "uptime_sec",
    "listen_tls",
    # AZ-AWG2 presence changes once in a node's life; the panel reads it from /health
    # instead of probing /awg2/health on every poll (old agents omit it -> panel probes).
    "awg2_installed",
)

# Keep in sync with node agent HTTP API; shared by local adapter and node_agent/main.py.
NODE_AGENT_VERSION = "1.20.0"


def is_agent_outdated(version: object) -> bool:
    """True when the agent is older than the one of this panel; an unknown version is not a complaint."""
    try:
        return tuple(map(int, str(version).split("."))) < tuple(map(int, NODE_AGENT_VERSION.split(".")))
    except ValueError:
        return False


CLOCK_SKEW_WARN_SECONDS = 60


def clock_skew_seconds(agent_timestamp: object) -> int:
    """How far the node clock is ahead of the panel; 0 when the agent does not report its time."""
    try:
        ahead = datetime.fromisoformat(str(agent_timestamp)) - datetime.now(timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError):
        return 0
    return int(ahead.total_seconds())


_PROCESS_STARTED_AT = datetime.now(timezone.utc)


def build_health_payload(
    service: AntiZapretService,
    *,
    agent_version: str = NODE_AGENT_VERSION,
    listen_tls: bool | None = None,
    awg2_installed: bool | None = None,
) -> dict:
    services = service.get_service_status()
    active_count = sum(1 for s in services if s.active)
    now = datetime.now(timezone.utc)
    payload: dict = {
        "hostname": socket.gethostname(),
        "antizapret_path": str(service.base_path),
        "antizapret_version": service.get_antizapret_version(),
        "server_ip": service.get_server_ip(),
        "services_active": active_count,
        "services_total": len(services),
        "os": platform.system(),
        "agent_version": agent_version,
        "started_at": _PROCESS_STARTED_AT.isoformat().replace("+00:00", "Z"),
        "uptime_sec": max(0, int((now - _PROCESS_STARTED_AT).total_seconds())),
    }
    if listen_tls is not None:
        payload["listen_tls"] = bool(listen_tls)
    if awg2_installed is not None:
        payload["awg2_installed"] = bool(awg2_installed)
    return payload
