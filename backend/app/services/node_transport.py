"""Per-node transport registry (HTTP / mTLS; SSH stub for later)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from app.services.feature_toggles import is_node_ssh_transport_enabled

TRANSPORT_HTTP = "http"
TRANSPORT_MTLS = "mtls"
TRANSPORT_SSH = "ssh"
KNOWN_TRANSPORTS = frozenset({TRANSPORT_HTTP, TRANSPORT_MTLS, TRANSPORT_SSH})


@runtime_checkable
class NodeTransport(Protocol):
    is_tls: bool


@dataclass(frozen=True)
class HttpTransport:
    is_tls: bool = False


@dataclass(frozen=True)
class MtlsTransport:
    is_tls: bool = True


@dataclass(frozen=True)
class SshTransport:
    is_tls: bool = False


def list_transports() -> list[dict[str, Any]]:
    return [
        {"id": TRANSPORT_HTTP, "label": "HTTP", "available": True},
        {"id": TRANSPORT_MTLS, "label": "HTTPS + mTLS", "available": True},
        {"id": TRANSPORT_SSH, "label": "SSH tunnel", "available": is_node_ssh_transport_enabled()},
    ]


def resolve_transport_id(node: Any) -> str:
    """Single source of truth for a node's transport id (display + adapters)."""
    if bool(getattr(node, "is_local", False)):
        return TRANSPORT_HTTP
    raw = getattr(node, "transport", None)
    if isinstance(raw, str):
        raw = raw.strip().lower()
    else:
        raw = ""
    if raw in KNOWN_TRANSPORTS:
        return raw
    if not raw:
        # Legacy rows before/without transport column value
        return TRANSPORT_MTLS if bool(getattr(node, "mtls_enabled", False)) else TRANSPORT_HTTP
    raise ValueError(f"unsupported node transport: {raw}")


def get_transport(node: Any) -> NodeTransport:
    tid = resolve_transport_id(node)
    if tid == TRANSPORT_HTTP:
        return HttpTransport()
    if tid == TRANSPORT_MTLS:
        return MtlsTransport()
    if tid == TRANSPORT_SSH:
        return SshTransport()
    raise ValueError(f"unsupported node transport: {tid}")


def node_uses_tls(node: Any) -> bool:
    """Whether panel should speak TLS to this node (False for local / resolve errors)."""
    if bool(getattr(node, "is_local", False)):
        return False
    try:
        return get_transport(node).is_tls
    except ValueError:
        return False
