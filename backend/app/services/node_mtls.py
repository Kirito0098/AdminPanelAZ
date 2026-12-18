"""mTLS configuration for panel ↔ node agent HTTP calls."""

from __future__ import annotations

import ssl
import threading
from pathlib import Path

from app.config import get_settings
from app.services.node_mtls_certs import agent_cert_path_for_node


class NodeMtlsMaterialsError(RuntimeError):
    """mTLS is enabled for a node but the required panel/agent certificates are missing."""


def node_agent_mtls_enabled() -> bool:
    """Deprecated global flag; prefer per-node ``Node.mtls_enabled``."""
    settings = get_settings()
    return settings.node_agent_mtls_enabled


_ssl_context_cache: dict[tuple, ssl.SSLContext] = {}
_ssl_context_lock = threading.Lock()


def _file_revision(path: Path) -> tuple[str, int, int]:
    try:
        stat = path.stat()
    except OSError:
        return (str(path), -1, -1)
    return (str(path), stat.st_mtime_ns, stat.st_size)


def clear_node_agent_ssl_context_cache() -> None:
    with _ssl_context_lock:
        _ssl_context_cache.clear()


def _context_key(
    *,
    ca: Path,
    cert: Path,
    key: Path,
    agent_cert: Path | None,
) -> tuple:
    parts = [
        _file_revision(ca),
        _file_revision(cert),
        _file_revision(key),
    ]
    if agent_cert is not None:
        parts.append(_file_revision(agent_cert))
    return tuple(parts)


def _build_context(
    *,
    ca: Path,
    cert: Path,
    key: Path,
    agent_cert: Path | None,
) -> ssl.SSLContext:
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
    ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
    if agent_cert is not None:
        # Trust only this node's leaf certificate (partial chain): a valid certificate issued
        # by the shared CA for another node must not be accepted as this agent.
        ctx.load_verify_locations(cafile=str(agent_cert))
        if hasattr(ssl, "VERIFY_X509_PARTIAL_CHAIN"):
            ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    else:
        ctx.load_verify_locations(cafile=str(ca))
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def build_node_agent_ssl_context(
    *,
    mtls_enabled: bool,
    node_id: int | None = None,
) -> ssl.SSLContext | None:
    """Return the SSL context for httpx, or None if mTLS is disabled for this node.

    With ``node_id`` the context trusts only that node's ``agent.crt`` (certificate pinning),
    so another node's CA-signed certificate cannot impersonate it. Missing materials raise
    :class:`NodeMtlsMaterialsError` instead of silently falling back to plain HTTP.
    Without ``node_id`` the context trusts the shared CA; this remains only for legacy/flag-only
    proxy mTLS where the panel has no copy of the agent certificate.
    """
    if not mtls_enabled:
        return None

    settings = get_settings()
    ca = Path(settings.node_agent_mtls_ca_cert)
    cert = Path(settings.node_agent_mtls_client_cert)
    key = Path(settings.node_agent_mtls_client_key)
    agent_cert: Path | None = None
    if node_id is not None:
        agent_cert = agent_cert_path_for_node(node_id)

    missing = [str(path) for path in (ca, cert, key) if not path.is_file()]
    if agent_cert is not None and not agent_cert.is_file():
        missing.append(str(agent_cert))
    if missing:
        raise NodeMtlsMaterialsError(
            "mTLS включён для узла, но сертификаты панели/узла отсутствуют: " + ", ".join(missing)
        )

    key_tuple = _context_key(ca=ca, cert=cert, key=key, agent_cert=agent_cert)
    with _ssl_context_lock:
        ctx = _ssl_context_cache.get(key_tuple)
        if ctx is None:
            ctx = _build_context(ca=ca, cert=cert, key=key, agent_cert=agent_cert)
            _ssl_context_cache[key_tuple] = ctx
        return ctx


def node_agent_base_scheme(*, mtls_enabled: bool) -> str:
    return "https" if mtls_enabled else "http"
