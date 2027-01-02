import atexit
import ipaddress
import json
import logging
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException, status

from app.models import VpnType
from app.services.profile_files import profile_files_batch_key
from app.services.runtime_peer_batch import CLIENTS_PER_REQUEST
from app.schemas import MonitoringService, OpenVpnClient, WireGuardPeer
from app.config import get_settings
from app.paths import get_cidr_list_dir
from app.services.node_mtls import (
    NodeMtlsMaterialsError,
    build_node_agent_ssl_context,
    node_agent_base_scheme,
)
from app.services.node_mtls_certs import MtlsProvisionBundle
from app.services.antizapret import (
    AntiZapretService,
    apply_agent_timeout_seconds,
    checked_client_list,
    client_subnets_agent_timeout_seconds,
    dns_servers_agent_timeout_seconds,
    openvpn_conf_patch_agent_timeout_seconds,
    openvpn_multihome_agent_timeout_seconds,
    openvpn_patch_build_agent_timeout_seconds,
    openvpn_protocols_agent_timeout_seconds,
    recreate_profiles_agent_timeout_seconds,
)
from app.services.antizapret_backup import backup_agent_timeout_seconds
from app.services.awg2 import (
    awg2_client_agent_timeout_seconds,
    awg2_client_exists_message,
    awg2_obfuscation_agent_timeout_seconds,
    awg2_runtime_agent_timeout_seconds,
)
from app.services.node_update import check_updates_agent_timeout_seconds, node_update_agent_timeout_seconds
from app.services.antizapret_settings import (
    choice_updates_for_agent,
    read_antizapret_settings,
    update_antizapret_settings,
)
from app.services.cidr.service import CidrRoutingService
from app.services.file_editor import AGENT_GATED_FILES, KRESD_CUSTOM_UNITS, ConfigFileUnsupportedError
from app.services.kresd_dns_choice import DnsServersUnsupportedError
from app.services.kresd_subnets import ClientSubnetsUnsupportedError
from app.services.openvpn_tuning import OpenVpnTuningUnsupportedError
from app.services.node_health import NODE_AGENT_VERSION, build_health_payload
from app.services.node_update import apply_node_update, resolve_repo_root
from app.services.openvpn_management import openvpn_management_service
from app.services.openvpn_ban_hook import ensure_openvpn_ban_check
from app.services.openvpn_buffer_guard import fetch_unit_journal, normalize_watch_unit
from app.services.server_monitor import get_server_monitor
from app.services.local_vpn_status_cache import (
    LocalVpnClientsSnapshot,
    get_local_vpn_clients_snapshot,
)
from app.services.node_remote_cache import get_cached_monitoring_overview, monitoring_overview_cache_key
from app.services.wg_runtime import block_client_runtime, unblock_client_runtime
from app.services.wg_runtime import block_clients_runtime as wg_block_clients_runtime
from app.services.awg2_runtime import (
    block_client_runtime as awg2_block_client_runtime,
    block_clients_runtime as awg2_block_clients_runtime,
    unblock_client_runtime as awg2_unblock_client_runtime,
)
from app.services.warper import WarperService, build_ip_ranges_text_from_items, build_user_domains_text_from_items
from app.services.awg2 import Awg2Service, is_awg2_installed, is_awg2_profile_path

_settings = get_settings()
logger = logging.getLogger(__name__)

HTTP_TIMEOUT = 120.0
# The agent may wait 20 s for its lock and then run the client script for 120 s. Dropping the request
# earlier reports a failure for a client that does get created.
CLIENT_SCRIPT_TIMEOUT = 150.0
# A switched-off node must fail fast even when the operation itself may run for minutes.
NODE_CONNECT_TIMEOUT_SECONDS = 10.0
# Status screens (monitoring, bot): a hung node must not hold the caller and the node slot.
QUICK_READ_CONNECT_SECONDS = 5.0
QUICK_READ_TIMEOUT_SECONDS = 20.0
_STREAM_CHUNK_SIZE = 1024 * 1024
_TELEGRAM_OIDC_RELAY_TIMEOUT = httpx.Timeout(30.0, connect=5.0)
MAX_AGENT_JSON_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_AGENT_BINARY_RESPONSE_BYTES = 256 * 1024 * 1024
MAX_MONITORING_OVERVIEW_BYTES = 8 * 1024 * 1024
_MAX_AGENT_ERROR_BODY_BYTES = 1024 * 1024
_AWG2_ROUTES_OLD_AGENT_DETAIL = (
    "Обновите node agent панели на узле — обновление маршрутов AWG2 "
    "на удалённом узле поддерживается с node agent 1.18.2"
)

# (connect, everything else)
_request_timeout_cap: ContextVar[tuple[float, float] | None] = ContextVar("node_request_timeout_cap", default=None)


def url_host(host: str) -> str:
    """Host part of a URL: IPv6 literals need ``[..]``, names and IPv4 stay as stored."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    return f"[{host}]" if address.version == 6 else host


@contextmanager
def node_request_timeout_cap(seconds: float, *, connect: float | None = None) -> Iterator[None]:
    """Caps every agent request timeout in this context, explicit ``timeout=`` included."""
    token = _request_timeout_cap.set((seconds if connect is None else connect, seconds))
    try:
        yield
    finally:
        _request_timeout_cap.reset(token)


def node_quick_read() -> AbstractContextManager[None]:
    """Short limits for read-only status requests. Never wrap calls that change the node."""
    return node_request_timeout_cap(QUICK_READ_TIMEOUT_SECONDS, connect=QUICK_READ_CONNECT_SECONDS)


def _capped(value: float | None, cap: float | None) -> float | None:
    if cap is None:
        return value
    return cap if value is None else min(float(value), cap)


def _effective_timeout(timeout: float | httpx.Timeout | None) -> httpx.Timeout:
    parts = timeout if isinstance(timeout, httpx.Timeout) else httpx.Timeout(timeout)
    connect_cap, cap = _request_timeout_cap.get() or (NODE_CONNECT_TIMEOUT_SECONDS, None)
    return httpx.Timeout(
        connect=_capped(parts.connect, min(connect_cap, NODE_CONNECT_TIMEOUT_SECONDS)),
        read=_capped(parts.read, cap),
        write=_capped(parts.write, cap),
        pool=_capped(parts.pool, cap),
    )


# Requests allowed to run for minutes (patch build, backups, config apply, node update)
# bypass the per-node slot: holding it for their whole duration would stall the node UI.
LONG_REQUEST_TIMEOUT_SECONDS = 180.0

# One keep-alive client per node endpoint: every call for the same node reuses the
# connection pool instead of opening a new TCP/TLS session per request.
_HTTP_CLIENTS: dict[tuple[str, bool, float], httpx.Client] = {}
_HTTP_CLIENTS_LOCK = threading.Lock()


def shared_http_client(
    base_url: str,
    mtls_enabled: bool,
    verify,
    *,
    timeout: float,
) -> httpx.Client:
    key = (base_url, mtls_enabled, float(timeout), verify)
    with _HTTP_CLIENTS_LOCK:
        client = _HTTP_CLIENTS.get(key)
        if client is None:
            kwargs: dict[str, Any] = {}
            if verify is not None:
                kwargs["verify"] = verify
            client = httpx.Client(timeout=timeout, **kwargs)
            _HTTP_CLIENTS[key] = client
        return client


def close_shared_http_clients() -> None:
    with _HTTP_CLIENTS_LOCK:
        clients = list(_HTTP_CLIENTS.values())
        _HTTP_CLIENTS.clear()
    for client in clients:
        try:
            client.close()
        except Exception:
            logger.debug("Failed to close shared node HTTP client", exc_info=True)


atexit.register(close_shared_http_clients)


def _timeout_seconds(timeout: float | httpx.Timeout | None) -> float:
    if not isinstance(timeout, httpx.Timeout):
        return float(timeout or 0)
    parts = (timeout.connect, timeout.read, timeout.write, timeout.pool)
    return max((float(p) for p in parts if p is not None), default=0.0)


@contextmanager
def node_request_slot(
    gate_key: str,
    timeout: float | httpx.Timeout | None,
    *,
    force_slot: bool = False,
) -> Iterator[None]:
    # Long admin requests bypass the slot; a full interactive wait becomes node_busy.
    from app.services.node_http_gate import (
        NodeHttpTimeout,
        hold_node_http,
        node_http_gate_bypass,
    )
    from app.services.node_link_errors import CODE_BUSY, raise_link_error

    try:
        if not force_slot and _timeout_seconds(timeout) >= LONG_REQUEST_TIMEOUT_SECONDS:
            with node_http_gate_bypass():
                yield
            return
        with hold_node_http(gate_key):
            yield
    except NodeHttpTimeout:
        raise_link_error(CODE_BUSY, "Узел занят другой операцией — повторите через несколько секунд")


class _AgentResponseTooLargeError(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(limit)
        self.limit = limit


def _read_limited_response_body(
    response: httpx.Response,
    max_bytes: int,
    *,
    truncate: bool = False,
) -> bytes:
    declared = response.headers.get("content-length")
    if declared is not None and declared.strip().isdigit() and int(declared) > max_bytes:
        if not truncate:
            raise _AgentResponseTooLargeError(max_bytes)
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes(_STREAM_CHUNK_SIZE):
        if total + len(chunk) > max_bytes:
            if not truncate:
                raise _AgentResponseTooLargeError(max_bytes)
            remaining = max_bytes - total
            if remaining > 0:
                chunks.append(chunk[:remaining])
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def _bounded_bytes(data: bytes, max_bytes: int, *, truncate: bool = False) -> bytes:
    if len(data) <= max_bytes:
        return data
    if truncate:
        return data[:max_bytes]
    raise _AgentResponseTooLargeError(max_bytes)


def _decode_success_body(status_code: int, body: bytes, *, raw: bool) -> Any:
    if raw:
        return body
    if status_code == 204 or not body:
        return None
    return json.loads(body)


def _raise_agent_http_error(status_code: int, body: bytes, *, mtls_enabled: bool) -> None:
    from app.services.node_link_errors import classify_http_status, raise_link_error

    detail = body.decode("utf-8", errors="replace")
    from_agent = False
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    if isinstance(data, dict):
        detail = data.get("detail", detail)
        from_agent = True
    code, message = classify_http_status(
        status_code,
        detail,
        mtls_enabled=mtls_enabled,
        from_agent=from_agent,
    )
    raise_link_error(code, message, upstream_status=status_code)


def _raise_response_too_large(limit: int) -> None:
    from app.services.node_link_errors import CODE_ERROR, raise_link_error

    limit_mb = max(1, limit // (1024 * 1024))
    raise_link_error(CODE_ERROR, f"Ответ агента узла превышает допустимый размер ({limit_mb} МБ)")


def _hold_ssh_tunnel(url: str) -> AbstractContextManager[None]:
    from app.services.ssh_tunnel_pool import hold_tunnel_for_url

    try:
        return hold_tunnel_for_url(url)
    except ValueError:
        # An unbuildable address is reported by the request itself.
        return nullcontext()


def node_agent_request(
    method: str,
    url: str,
    *,
    client: httpx.Client,
    headers: dict[str, str],
    timeout: float | httpx.Timeout | None,
    mtls_enabled: bool,
    gate_key: str | None = None,
    force_slot: bool = False,
    raw: bool = False,
    stream_to: Path | None = None,
    max_response_bytes: int | None = None,
    agent_label: str | None = None,
    **kwargs: Any,
) -> Any:
    """One agent HTTP call with link-error classification.

    ``gate_key`` enables the per-node concurrency slot, ``raw`` returns bytes,
    ``stream_to`` copies the body to that file instead of holding it in memory, and
    ``agent_label`` rewrites «агенту узла» in error texts (proxy_agent).
    """
    from app.services.node_link_errors import CODE_ERROR, classify_request_error, raise_link_error

    limit = max_response_bytes if max_response_bytes is not None else (
        MAX_AGENT_BINARY_RESPONSE_BYTES if raw else MAX_AGENT_JSON_RESPONSE_BYTES
    )
    slot = (
        node_request_slot(gate_key, timeout, force_slot=force_slot)
        if gate_key is not None
        else nullcontext()
    )
    supports_stream = callable(getattr(client, "stream", None))
    with slot, _hold_ssh_tunnel(url):
        try:
            if not supports_stream:
                response = client.request(
                    method,
                    url,
                    headers=headers,
                    timeout=timeout,
                    **kwargs,
                )
                if response.status_code >= 400:
                    error_body = _bounded_bytes(
                        response.content or b"", _MAX_AGENT_ERROR_BODY_BYTES, truncate=True
                    )
                    _raise_agent_http_error(
                        response.status_code, error_body, mtls_enabled=mtls_enabled
                    )
                if stream_to is not None:
                    sink_path = Path(stream_to)
                    payload = response.content or b""
                    if len(payload) > limit:
                        sink_path.unlink(missing_ok=True)
                        raise _AgentResponseTooLargeError(limit)
                    try:
                        sink_path.write_bytes(payload)
                    except BaseException:
                        sink_path.unlink(missing_ok=True)
                        raise
                    return None
                body = _bounded_bytes(response.content or b"", limit)
                return _decode_success_body(response.status_code, body, raw=raw)
            if stream_to is None:
                with client.stream(method, url, headers=headers, timeout=timeout, **kwargs) as response:
                    if response.status_code >= 400:
                        error_body = _read_limited_response_body(
                            response, _MAX_AGENT_ERROR_BODY_BYTES, truncate=True
                        )
                        _raise_agent_http_error(
                            response.status_code, error_body, mtls_enabled=mtls_enabled
                        )
                    body = _read_limited_response_body(response, limit)
                    return _decode_success_body(response.status_code, body, raw=raw)
            with client.stream(method, url, headers=headers, timeout=timeout, **kwargs) as streamed:
                if streamed.status_code < 400:
                    sink_path = Path(stream_to)
                    written = 0
                    try:
                        with sink_path.open("wb") as sink:
                            for chunk in streamed.iter_bytes(_STREAM_CHUNK_SIZE):
                                written += len(chunk)
                                if written > limit:
                                    raise _AgentResponseTooLargeError(limit)
                                sink.write(chunk)
                    except BaseException:
                        sink_path.unlink(missing_ok=True)
                        raise
                    return None
                error_body = _read_limited_response_body(
                    streamed, _MAX_AGENT_ERROR_BODY_BYTES, truncate=True
                )
                _raise_agent_http_error(streamed.status_code, error_body, mtls_enabled=mtls_enabled)
        except httpx.InvalidURL:
            # Not a RequestError: an unbuildable URL used to escape as an unhandled 500.
            raise_link_error(CODE_ERROR, f"Некорректный адрес узла: {url}")
        except httpx.RequestError as exc:
            code, message = classify_request_error(exc, mtls_enabled=mtls_enabled)
            if agent_label:
                message = message.replace("агенту узла", agent_label).replace("агента узла", agent_label)
            raise_link_error(code, message)
        except _AgentResponseTooLargeError as exc:
            _raise_response_too_large(exc.limit)


class NodeAdapter(ABC):
    @abstractmethod
    def health_check(self) -> dict[str, Any]: ...

    @abstractmethod
    def add_openvpn_client(self, client_name: str, cert_expire_days: int = 3650) -> str: ...

    @abstractmethod
    def delete_openvpn_client(self, client_name: str) -> str: ...

    @abstractmethod
    def list_openvpn_clients(self) -> list[str]: ...

    @abstractmethod
    def add_wireguard_client(self, client_name: str) -> str: ...

    @abstractmethod
    def delete_wireguard_client(self, client_name: str) -> str: ...

    @abstractmethod
    def list_wireguard_clients(self) -> list[str]: ...

    @abstractmethod
    def awg2_add_client(self, client_name: str, ttl: str | None = None) -> str: ...

    @abstractmethod
    def awg2_delete_client(self, client_name: str) -> str: ...

    @abstractmethod
    def awg2_list_clients(self, tunnel: str = "antizapret") -> list[str]: ...

    @abstractmethod
    def list_amneziawg2_clients(self) -> list[str]: ...

    @abstractmethod
    def awg2_expire_check(self) -> str: ...

    @abstractmethod
    def awg2_expiry_map(self) -> dict[str, datetime]: ...

    @abstractmethod
    def recreate_profiles(self) -> str: ...

    @abstractmethod
    def create_antizapret_backup(self) -> dict[str, str]: ...

    def download_antizapret_backup(self, archive_name: str) -> bytes:
        raise NotImplementedError

    def download_antizapret_backup_to(self, path: Path, archive_name: str) -> Path:
        """Copy the node archive into ``path``; adapters that stream override this to skip the bytes copy."""
        Path(path).write_bytes(self.download_antizapret_backup(archive_name))
        return Path(path)

    @contextmanager
    def antizapret_backup_file(self, backup: dict[str, str]) -> Iterator[Path]:
        """The archive from ``create_antizapret_backup`` as a file on the panel host.

        ``archive_path`` is a path on the node, so it is fetched through the agent into a temp file.
        """
        archive_name = backup.get("archive_name") or Path(backup.get("archive_path") or "").name
        with tempfile.TemporaryDirectory(prefix="az-backup-") as tmp:
            path = Path(tmp) / "archive.tar.gz"
            self.download_antizapret_backup_to(path, archive_name)
            yield path

    @abstractmethod
    def get_profile_files(self, client_name: str, vpn_type: VpnType) -> list[dict[str, str]]: ...

    def get_profile_files_batch(
        self,
        clients: list[tuple[str, VpnType]],
    ) -> dict[str, list[dict[str, str]]]:
        return {
            profile_files_batch_key(name, vpn_type): self.get_profile_files(name, vpn_type)
            for name, vpn_type in clients
        }

    def get_openvpn_cert_expiry_map(self) -> dict[str, datetime]:
        """CN → aware UTC notAfter for still-valid OpenVPN client certificates on this node."""
        raise NotImplementedError

    def get_profile_cert_statuses(self, client_names: list[str] | None = None) -> list[dict[str, object]] | None:
        """Serial and notAfter of every profile in one request; ``None`` when unsupported."""
        return None

    def patch_openvpn_profile_remote_hosts(
        self, hosts: list[str], paths: list[str]
    ) -> dict[str, object] | None:
        """Rewrite ``remote`` lines inside .ovpn files on the node; ``None`` when unsupported."""
        return None

    @abstractmethod
    def read_profile_file(self, path: str) -> str: ...

    @abstractmethod
    def read_config_file(self, filename: str) -> str: ...

    @abstractmethod
    def write_config_file(self, filename: str, content: str) -> None: ...

    @abstractmethod
    def apply_config_changes(self, *, ips_only: bool = False) -> str: ...

    def get_dns_servers(self) -> dict[str, Any]:
        """Выбор DNS-резолверов: есть только у VPN-узлов (LocalAdapter / RemoteAdapter)."""
        raise NotImplementedError("выбор DNS-серверов доступен только на VPN-узле")

    def apply_dns_servers(
        self, *, antizapret: int | str, vpn: int | str, custom: dict[str, list[str]] | None = None,
        expected_revision: str | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError("выбор DNS-серверов доступен только на VPN-узле")

    def apply_client_subnets(
        self, *, alternative_client_ip: bool, alternative_fake_ip: bool
    ) -> dict[str, Any]:
        """Подсети клиентов в kresd.conf, fake-IP в proxy.py и services.env AZ-AWG2."""
        raise NotImplementedError("подсети клиентов доступны только на VPN-узле")

    def get_antizapret_update_status(self) -> dict[str, Any]:
        raise NotImplementedError("Обновление списков доступно только на VPN-узле")

    def get_openvpn_tuning(self) -> dict[str, Any]:
        """Состояние server conf OpenVPN: дубликаты, логи, MTU, DCO, патч."""
        raise NotImplementedError("настройки OpenVPN доступны только на VPN-узле")

    def apply_openvpn_tuning(self, *, duplicate: bool, logs: bool) -> dict[str, Any]:
        raise NotImplementedError("настройки OpenVPN доступны только на VPN-узле")

    def apply_mtu(self, *, openvpn_mtu: int | None = None, wireguard_mtu: int | None = None) -> dict[str, Any]:
        raise NotImplementedError("MTU доступен только на VPN-узле")

    def apply_dco(self, enabled: bool) -> dict[str, Any]:
        raise NotImplementedError("DCO доступен только на VPN-узле")

    def apply_protocols(self, targets: dict[str, bool]) -> dict[str, Any]:
        raise NotImplementedError("протоколы доступны только на VPN-узле")

    def apply_openvpn_patch(self, algorithm: int) -> dict[str, Any]:
        raise NotImplementedError("патч OpenVPN доступен только на VPN-узле")

    @abstractmethod
    def get_server_ip(self) -> str | None: ...

    @abstractmethod
    def get_service_status(self) -> list[MonitoringService]: ...

    @abstractmethod
    def parse_openvpn_status(self) -> list[OpenVpnClient]: ...

    @abstractmethod
    def get_openvpn_status_snapshot(self) -> tuple[list[OpenVpnClient], str]: ...

    @abstractmethod
    def get_openvpn_management_events(self) -> list[dict]: ...

    @abstractmethod
    def get_openvpn_socket_status(self) -> list[dict]: ...

    @abstractmethod
    def sample_openvpn_journal(self, unit: str, window_seconds: int) -> dict: ...

    @abstractmethod
    def parse_wireguard_status(self) -> list[WireGuardPeer]: ...

    @abstractmethod
    def restart_service(self, service_name: str) -> str: ...

    @abstractmethod
    def reboot(self) -> str: ...

    @abstractmethod
    def get_routing_overview(self) -> dict: ...

    @abstractmethod
    def get_provider_content(self, filename: str) -> dict: ...

    @abstractmethod
    def save_provider_content(self, filename: str, content: str) -> dict: ...

    @abstractmethod
    def set_provider_enabled(self, filename: str, enabled: bool) -> dict: ...

    @abstractmethod
    def sync_cidr_providers(self) -> dict: ...

    @abstractmethod
    def get_route_result_files(self) -> dict: ...

    @abstractmethod
    def get_route_result_content(self, key: str) -> dict: ...

    @abstractmethod
    def get_antizapret_settings(self) -> dict[str, str]: ...

    @abstractmethod
    def update_antizapret_settings(self, updates: dict) -> dict: ...

    @abstractmethod
    def get_server_metrics(self, *, accurate_cpu: bool = False) -> dict: ...

    @abstractmethod
    def get_server_bandwidth(self, iface: str = "eth0", range_key: str = "1d") -> dict: ...

    @abstractmethod
    def list_server_interfaces(self) -> dict: ...

    @abstractmethod
    def get_server_live_throughput(
        self,
        *,
        interval: float = 0.8,
        max_interfaces: int = 6,
        interface_names: list[str] | None = None,
    ) -> dict: ...

    @abstractmethod
    def block_wireguard_client_runtime(self, client_name: str) -> dict: ...

    @abstractmethod
    def unblock_wireguard_client_runtime(self, client_name: str) -> dict: ...

    @abstractmethod
    def block_wireguard_clients_runtime(self, client_names: list[str]) -> dict[str, dict]: ...

    @abstractmethod
    def block_awg2_client_runtime(self, client_name: str) -> dict: ...

    @abstractmethod
    def unblock_awg2_client_runtime(self, client_name: str) -> dict: ...

    @abstractmethod
    def block_awg2_clients_runtime(self, client_names: list[str]) -> dict[str, dict]: ...

    @abstractmethod
    def kill_openvpn_client(self, unit: str, client_name: str) -> dict: ...

    @abstractmethod
    def kill_openvpn_session(self, unit: str, client_id: int) -> dict: ...

    @abstractmethod
    def get_openvpn_global_stats(self) -> dict[str, Any]: ...

    @abstractmethod
    def disconnect_openvpn_client(self, client_name: str) -> dict: ...

    @abstractmethod
    def check_updates(self) -> dict[str, Any]: ...

    @abstractmethod
    def apply_update(self) -> dict[str, Any]: ...

    @abstractmethod
    def restart_agent(self) -> dict[str, Any]: ...

    @abstractmethod
    def ensure_openvpn_ban_check(self) -> dict: ...

    @abstractmethod
    def ensure_openvpn_multihome(self, enabled: bool, *, restart_if_unchanged: bool = True) -> dict: ...

    @abstractmethod
    def get_openvpn_multihome_status(self) -> dict: ...

    @abstractmethod
    def warper_exits_action(self, action: str, payload: dict) -> dict: ...

    @abstractmethod
    def get_warper_health(self) -> dict: ...

    @abstractmethod
    def get_awg2_health(self) -> dict: ...

    @abstractmethod
    def get_awg2_status(self) -> dict: ...

    @abstractmethod
    def export_awg2_state_archive(self) -> bytes: ...

    @abstractmethod
    def import_awg2_state_archive(self, data: bytes) -> None: ...

    @abstractmethod
    def apply_awg2_runtime(self) -> dict: ...

    @abstractmethod
    def export_awg2_backup(self) -> bytes: ...

    @abstractmethod
    def restore_awg2_backup(self, data: bytes, archive_name: str = "az-awg2-backup.tar.gz") -> dict: ...

    @abstractmethod
    def get_awg2_obfuscation(self) -> dict: ...

    @abstractmethod
    def awg2_obfuscation_regenerate(self) -> dict: ...

    @abstractmethod
    def awg2_obfuscation_apply(
        self,
        *,
        preset: str,
        template: str,
        mtu: int | None = None,
        host: str | None = None,
        fp: str | None = None,
    ) -> dict: ...

    @abstractmethod
    def get_awg2_monitoring(self) -> dict: ...

    def awg2_refresh_client_routes(self, *, dry_run: bool = False) -> dict:
        """Refresh client AllowedIPs from the current CIDR list (local overlay only)."""
        raise RuntimeError("Обновление маршрутов AWG2 доступно только на локальном узле")

    @abstractmethod
    def awg2_iter_install_stream(
        self,
        mode: str,
        *,
        preset: str | None = None,
        template: str | None = None,
        mtu: int | None = None,
        az_port: int | None = None,
        vpn_port: int | None = None,
    ): ...

    @abstractmethod
    def get_warper_status(self) -> dict: ...

    @abstractmethod
    def get_warper_doctor(self) -> list: ...

    @abstractmethod
    def warper_toggle(self) -> dict: ...

    @abstractmethod
    def get_warper_domains(self) -> list: ...

    @abstractmethod
    def get_warper_domains_bundle(self) -> dict: ...

    @abstractmethod
    def add_warper_domain(self, domain: str) -> dict: ...

    @abstractmethod
    def remove_warper_domain(self, domain: str) -> dict: ...

    @abstractmethod
    def set_warper_domain_list(self, name: str, *, enable: bool) -> dict: ...

    @abstractmethod
    def get_warper_user_domains_text(self) -> str: ...

    @abstractmethod
    def save_warper_user_domains_text(self, text: str) -> dict: ...

    @abstractmethod
    def get_warper_ip_ranges(self) -> list: ...

    @abstractmethod
    def add_warper_ip_range(self, cidr: str) -> dict: ...

    @abstractmethod
    def remove_warper_ip_range(self, cidr: str) -> dict: ...

    @abstractmethod
    def get_warper_ip_ranges_text(self) -> str: ...

    @abstractmethod
    def save_warper_ip_ranges_text(self, text: str) -> dict: ...

    @abstractmethod
    def set_warper_ip_route_mode(self, mode: str) -> dict: ...

    @abstractmethod
    def set_warper_ip_export(self, *, enable: bool) -> dict: ...

    @abstractmethod
    def get_warper_traffic(self, period: str = "today") -> dict: ...

    @abstractmethod
    def get_warper_logs(self, lines: int = 200) -> list: ...

    @abstractmethod
    def get_warper_mode(self) -> dict: ...

    @abstractmethod
    def get_warper_settings_options(self) -> dict: ...

    @abstractmethod
    def set_warper_mode_warp(self, key_source: str | None = None) -> dict: ...

    @abstractmethod
    def set_warper_mode_slave(
        self,
        host: str | None = None,
        port: int | None = None,
        key: str | None = None,
        *,
        link: str | None = None,
    ) -> dict: ...

    @abstractmethod
    def set_warper_mode_wg(self, config_path: str) -> dict: ...

    @abstractmethod
    def set_warper_mode_vless(self, link: str) -> dict: ...

    @abstractmethod
    def set_warper_mode_hy2(self, link: str) -> dict: ...

    @abstractmethod
    def set_warper_mode_openvpn(
        self,
        config_path: str,
        username: str | None = None,
        password: str | None = None,
    ) -> dict: ...

    @abstractmethod
    def warper_forget_ovpn_credentials(self, config_path: str) -> dict: ...

    @abstractmethod
    def set_warper_fullvpn(self, *, enable: bool) -> dict: ...

    @abstractmethod
    def set_warper_autopatch(self, *, enable: bool) -> dict: ...

    @abstractmethod
    def warper_resync(self) -> dict: ...

    @abstractmethod
    def warper_restart_kresd(self) -> dict: ...

    @abstractmethod
    def warper_update_lists(self) -> dict: ...

    @abstractmethod
    def get_warper_auto_resolve(self) -> dict: ...

    @abstractmethod
    def set_warper_auto_resolve(self, *, enable: bool) -> dict: ...

    @abstractmethod
    def warper_resolve_sync(self, *, force: bool = False) -> dict: ...

    @abstractmethod
    def warper_resolve_clean(self, domain: str | None = None) -> dict: ...

    @abstractmethod
    def get_warper_ip_routes(self) -> list: ...

    @abstractmethod
    def warper_clear_ip_routes(self) -> dict: ...

    @abstractmethod
    def get_warper_subnets(self) -> dict: ...

    @abstractmethod
    def get_warper_singbox_status(self) -> dict: ...

    @abstractmethod
    def set_warper_subnet(self, subnet: str) -> dict: ...

    @abstractmethod
    def set_warper_mtu(self, mtu: int) -> dict: ...

    @abstractmethod
    def set_warper_log_level(self, level: str) -> dict: ...

    @abstractmethod
    def warper_singbox_action(self, action: str) -> dict: ...

    @abstractmethod
    def warper_catalog_search(self, query: str = "") -> list: ...

    @abstractmethod
    def warper_catalog_show(self, name: str) -> dict: ...

    @abstractmethod
    def warper_catalog_add(self, name: str) -> dict: ...

    @abstractmethod
    def warper_catalog_remove(self, name: str) -> dict: ...

    @abstractmethod
    def warper_catalog_update(self, name: str = "") -> dict: ...

    @abstractmethod
    def warper_catalog_list_installed(self) -> list: ...

    @abstractmethod
    def warper_catalog_refresh_cache(self) -> dict: ...

    @abstractmethod
    def warper_check_for_updates(self, *, force: bool = False) -> dict: ...

    @abstractmethod
    def warper_iter_update_stream(self): ...


class LocalNodeAdapter(NodeAdapter):
    def __init__(
        self,
        service: AntiZapretService | None = None,
        warper: WarperService | None = None,
        awg2: Awg2Service | None = None,
    ):
        self._service = service or AntiZapretService()
        self._warper = warper or WarperService()
        self._awg2 = awg2 or Awg2Service()
        self._cidr = CidrRoutingService(self._service.base_path, get_cidr_list_dir())
        self._monitor = get_server_monitor()

    def health_check(self) -> dict[str, Any]:
        return build_health_payload(
            self._service,
            agent_version=NODE_AGENT_VERSION,
            listen_tls=False,
            awg2_installed=is_awg2_installed(),
        )

    def add_openvpn_client(self, client_name: str, cert_expire_days: int = 3650) -> str:
        return self._service.add_openvpn_client(client_name, cert_expire_days)

    def delete_openvpn_client(self, client_name: str) -> str:
        return self._service.delete_openvpn_client(client_name)

    def revoke_superseded_openvpn_certs(self, client_name: str) -> int:
        return self._service.revoke_superseded_openvpn_certs(client_name)

    def list_openvpn_clients(self) -> list[str]:
        return self._service.list_openvpn_clients()

    def add_wireguard_client(self, client_name: str) -> str:
        return self._service.add_wireguard_client(client_name)

    def delete_wireguard_client(self, client_name: str) -> str:
        return self._service.delete_wireguard_client(client_name)

    def list_wireguard_clients(self) -> list[str]:
        return self._service.list_wireguard_clients()

    def awg2_add_client(self, client_name: str, ttl: str | None = None) -> str:
        if ttl is None:
            return self._awg2.add_client(client_name)
        return self._awg2.add_client(client_name, ttl=ttl)

    def awg2_delete_client(self, client_name: str) -> str:
        return self._awg2.delete_client(client_name)

    def awg2_list_clients(self, tunnel: str = "antizapret") -> list[str]:
        return self._awg2.list_clients(tunnel)

    def list_amneziawg2_clients(self) -> list[str]:
        return self._awg2.list_all_client_names()

    def awg2_expire_check(self) -> str:
        return self._awg2.expire_check()

    def awg2_expiry_map(self) -> dict[str, datetime]:
        return self._awg2.read_expiry_map()

    def recreate_profiles(self) -> str:
        return self._service.recreate_profiles()

    def read_wireguard_server_config(self, interface: str) -> str:
        return self._service.read_wireguard_server_config(interface)

    def write_wireguard_server_config(self, interface: str, content: str) -> None:
        self._service.write_wireguard_server_config(interface, content)

    def apply_wireguard_runtime(self) -> dict:
        return self._service.apply_wireguard_runtime()

    def list_wireguard_server_config_files(self) -> list[str]:
        return self._service.list_wireguard_server_config_files()

    def delete_wireguard_server_config_file(self, filename: str) -> None:
        self._service.delete_wireguard_server_config_file(filename)

    def export_easyrsa3_archive(self) -> bytes:
        return self._service.export_easyrsa3_archive()

    def import_easyrsa3_archive(self, data: bytes) -> None:
        self._service.import_easyrsa3_archive(data)

    def create_antizapret_backup(self) -> dict[str, str]:
        return self._service.create_antizapret_backup()

    @contextmanager
    def antizapret_backup_file(self, backup: dict[str, str]) -> Iterator[Path]:
        yield Path(backup["archive_path"])

    def download_antizapret_backup(self, archive_name: str) -> bytes:
        from app.services.antizapret_backup import resolve_backup_archive

        path = resolve_backup_archive(archive_name, [self._service.base_path])
        if path is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Архив AntiZapret не найден: {archive_name}",
            )
        return path.read_bytes()

    def restore_antizapret_backup(
        self,
        archive: str | bytes,
        archive_name: str = "restore.tar.gz",
        *,
        ha_replica: bool = False,
    ) -> dict[str, str]:
        import os
        import tempfile

        if isinstance(archive, bytes):
            with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
                tmp.write(archive)
                path = tmp.name
            try:
                if ha_replica:
                    return self._service.restore_antizapret_backup_for_ha_replica(path)
                return self._service.restore_antizapret_backup(path)
            finally:
                os.unlink(path)
        if ha_replica:
            return self._service.restore_antizapret_backup_for_ha_replica(str(archive))
        return self._service.restore_antizapret_backup(str(archive))

    def get_antizapret_fingerprints(self) -> dict[str, str]:
        return self._service.get_antizapret_fingerprints()

    def get_config_file_fingerprints(self) -> dict[str, str]:
        return self._service.get_config_file_fingerprints()

    def get_profile_files(self, client_name: str, vpn_type: VpnType) -> list[dict[str, str]]:
        if vpn_type == VpnType.amneziawg2:
            return self._awg2.get_profile_files(client_name)
        return self._service.get_profile_files(client_name, vpn_type)

    def get_profile_files_batch(
        self,
        clients: list[tuple[str, VpnType]],
    ) -> dict[str, list[dict[str, str]]]:
        files = self._service.get_profile_files_batch([item for item in clients if item[1] != VpnType.amneziawg2])
        for name, vpn_type in clients:
            if vpn_type == VpnType.amneziawg2:
                files[profile_files_batch_key(name, vpn_type)] = self._awg2.get_profile_files(name)
        return files

    def read_profile_file(self, path: str) -> str:
        if is_awg2_profile_path(path):
            return self._awg2.read_profile_file(path)
        return self._service.read_profile_file(path)

    def write_profile_file(self, path: str, content: str) -> None:
        if is_awg2_profile_path(path):
            self._awg2.write_profile_file(path, content)
            return
        self._service.write_profile_file(path, content)

    def export_wireguard_client_profiles_archive(self) -> bytes:
        return self._service.export_wireguard_client_profiles_archive()

    def import_wireguard_client_profiles_archive(self, data: bytes) -> None:
        self._service.import_wireguard_client_profiles_archive(data)

    def export_awg2_state_archive(self) -> bytes:
        return self._awg2.export_state_archive()

    def import_awg2_state_archive(self, data: bytes) -> None:
        self._awg2.import_state_archive(data)

    def apply_awg2_runtime(self) -> dict:
        return self._awg2.apply_runtime()

    def export_awg2_backup(self) -> bytes:
        return self._awg2.export_narrow_backup()

    def restore_awg2_backup(self, data: bytes, archive_name: str = "az-awg2-backup.tar.gz") -> dict:
        _ = archive_name
        self._awg2.import_narrow_backup(data)
        return self._awg2.apply_runtime()

    def get_awg2_obfuscation(self) -> dict:
        return self._awg2.get_obfuscation()

    def awg2_obfuscation_regenerate(self) -> dict:
        return self._awg2.regenerate_obfuscation()

    def awg2_obfuscation_apply(
        self,
        *,
        preset: str,
        template: str,
        mtu: int | None = None,
        host: str | None = None,
        fp: str | None = None,
    ) -> dict:
        return self._awg2.apply_obfuscation(
            preset=preset,
            template=template,
            mtu=mtu,
            host=host,
            fp=fp,
        )

    def get_awg2_monitoring(self) -> dict:
        return self._awg2.get_monitoring()

    def awg2_iter_install_stream(
        self,
        mode: str,
        *,
        preset: str | None = None,
        template: str | None = None,
        mtu: int | None = None,
        az_port: int | None = None,
        vpn_port: int | None = None,
    ):
        return self._awg2.iter_install_stream_events(
            mode,
            az_port=az_port,
            vpn_port=vpn_port,
            preset=preset,
            template=template,
            mtu=mtu,
        )

    def read_easyrsa_index(self) -> str:
        return self._service.read_easyrsa_index()

    def get_openvpn_cert_expiry_map(self) -> dict[str, datetime]:
        from app.services.openvpn_cert import expiry_map_from_iso_dict

        return expiry_map_from_iso_dict(self._service.get_openvpn_cert_expiry_map())

    def get_profile_cert_statuses(self, client_names: list[str] | None = None) -> list[dict[str, object]]:
        from app.services.openvpn_pki import collect_profile_cert_statuses, profile_cert_status_payload

        return profile_cert_status_payload(collect_profile_cert_statuses(self, client_names))

    def patch_openvpn_profile_remote_hosts(self, hosts: list[str], paths: list[str]) -> dict[str, object]:
        from app.services.profile_delivery import patch_remote_hosts_in_files

        return patch_remote_hosts_in_files(self, hosts, paths)

    def export_openvpn_client_profiles_archive(self) -> bytes:
        return self._service.export_openvpn_client_profiles_archive()

    def import_openvpn_client_profiles_archive(self, data: bytes) -> None:
        self._service.import_openvpn_client_profiles_archive(data)

    def read_config_file(self, filename: str) -> str:
        return self._service.read_config_file(filename)

    def write_config_file(self, filename: str, content: str) -> None:
        return self._service.write_config_file(filename, content)

    def apply_config_changes(self, *, ips_only: bool = False) -> str:
        return self._service.apply_config_changes(ips_only=ips_only)

    def get_dns_servers(self) -> dict[str, Any]:
        return self._service.get_dns_servers()

    def apply_dns_servers(
        self, *, antizapret: int | str, vpn: int | str, custom: dict[str, list[str]] | None = None,
        expected_revision: str | None = None,
    ) -> dict[str, Any]:
        return self._service.apply_dns_servers(
            antizapret=antizapret, vpn=vpn, custom=custom, expected_revision=expected_revision
        )

    def apply_client_subnets(
        self, *, alternative_client_ip: bool, alternative_fake_ip: bool
    ) -> dict[str, Any]:
        return self._service.apply_client_subnets(
            alternative_client_ip=alternative_client_ip,
            alternative_fake_ip=alternative_fake_ip,
        )

    def get_antizapret_update_status(self) -> dict[str, Any]:
        from app.services.antizapret_updates import timer_status

        return timer_status()

    def get_openvpn_tuning(self) -> dict[str, Any]:
        return self._service.get_openvpn_tuning()

    def apply_openvpn_tuning(self, *, duplicate: bool, logs: bool) -> dict[str, Any]:
        return self._service.apply_openvpn_tuning(duplicate=duplicate, logs=logs)

    def apply_mtu(self, *, openvpn_mtu: int | None = None, wireguard_mtu: int | None = None) -> dict[str, Any]:
        return self._service.apply_mtu(openvpn_mtu=openvpn_mtu, wireguard_mtu=wireguard_mtu)

    def apply_dco(self, enabled: bool) -> dict[str, Any]:
        return self._service.apply_dco(enabled)

    def apply_protocols(self, targets: dict[str, bool]) -> dict[str, Any]:
        return self._service.apply_protocols(targets)

    def apply_openvpn_patch(self, algorithm: int) -> dict[str, Any]:
        return self._service.apply_openvpn_patch(algorithm)

    def get_server_ip(self) -> str | None:
        return self._service.get_server_ip()

    def get_service_status(self) -> list[MonitoringService]:
        return self._service.get_service_status()

    def _local_vpn_clients_snapshot(self) -> LocalVpnClientsSnapshot:
        def fetch() -> LocalVpnClientsSnapshot:
            clients, source = self._service.parse_openvpn_status()
            peers = self._service.parse_wireguard_status()
            return LocalVpnClientsSnapshot(
                openvpn_clients=tuple(clients),
                openvpn_data_source=source,
                wireguard_peers=tuple(peers),
            )

        return get_local_vpn_clients_snapshot(fetch)

    def parse_openvpn_status(self) -> list[OpenVpnClient]:
        clients, _ = self.get_openvpn_status_snapshot()
        return clients

    def get_openvpn_status_snapshot(self) -> tuple[list[OpenVpnClient], str]:
        snap = self._local_vpn_clients_snapshot()
        return list(snap.openvpn_clients), snap.openvpn_data_source

    def get_openvpn_management_events(self) -> list[dict]:
        return openvpn_management_service.collect_events()

    def get_openvpn_socket_status(self) -> list[dict]:
        return openvpn_management_service.get_socket_status()

    def sample_openvpn_journal(self, unit: str, window_seconds: int) -> dict:
        return fetch_unit_journal(unit, window_seconds)

    def parse_wireguard_status(self) -> list[WireGuardPeer]:
        return list(self._local_vpn_clients_snapshot().wireguard_peers)

    def restart_service(self, service_name: str) -> str:
        return self._service.restart_service(service_name)

    def reboot(self) -> str:
        return self._service.reboot()

    def get_routing_overview(self) -> dict:
        return self._cidr.get_overview()

    def get_provider_content(self, filename: str) -> dict:
        return self._cidr.get_provider_content(filename)

    def save_provider_content(self, filename: str, content: str) -> dict:
        return self._cidr.save_provider_content(filename, content)

    def set_provider_enabled(self, filename: str, enabled: bool) -> dict:
        return self._cidr.set_provider_enabled(filename, enabled)

    def sync_cidr_providers(
        self, *, only: list[str] | None = None, contents: dict[str, str] | None = None
    ) -> dict:
        """``only`` limits the files; ``contents`` replaces the lists of LIST_DIR (local node only)."""
        return self._cidr.sync_providers(only=only, contents=contents)

    def get_route_result_files(self) -> dict:
        return self._cidr.get_result_files()

    def get_route_result_content(self, key: str) -> dict:
        return self._cidr.get_result_content(key)

    def get_antizapret_settings(self) -> dict[str, str]:
        return read_antizapret_settings(self._service.base_path / "setup")

    def update_antizapret_settings(self, updates: dict) -> dict:
        return update_antizapret_settings(self._service.base_path / "setup", updates)

    def get_server_metrics(self, *, accurate_cpu: bool = False) -> dict:
        return self._monitor.get_metrics(accurate_cpu=accurate_cpu)

    def get_server_bandwidth(self, iface: str = "eth0", range_key: str = "1d") -> dict:
        return self._monitor.get_bandwidth(iface, range_key)

    def list_server_interfaces(self) -> dict:
        return self._monitor.list_interfaces()

    def get_server_live_throughput(
        self,
        *,
        interval: float = 0.8,
        max_interfaces: int = 6,
        interface_names: list[str] | None = None,
    ) -> dict:
        return self._monitor.get_live_throughput(
            interval=interval,
            max_interfaces=max_interfaces,
            interface_names=interface_names,
        )

    def block_wireguard_client_runtime(self, client_name: str) -> dict:
        return block_client_runtime(client_name)

    def unblock_wireguard_client_runtime(self, client_name: str) -> dict:
        return unblock_client_runtime(client_name)

    def block_wireguard_clients_runtime(self, client_names: list[str]) -> dict[str, dict]:
        return wg_block_clients_runtime(client_names)

    def block_awg2_client_runtime(self, client_name: str) -> dict:
        return awg2_block_client_runtime(client_name)

    def unblock_awg2_client_runtime(self, client_name: str) -> dict:
        return awg2_unblock_client_runtime(client_name)

    def block_awg2_clients_runtime(self, client_names: list[str]) -> dict[str, dict]:
        return awg2_block_clients_runtime(client_names)

    def kill_openvpn_client(self, unit: str, client_name: str) -> dict:
        profile_key = normalize_watch_unit(unit) or unit
        return openvpn_management_service.kill_client(profile_key, client_name)

    def kill_openvpn_session(self, unit: str, client_id: int) -> dict:
        profile_key = normalize_watch_unit(unit) or unit
        return openvpn_management_service.kill_client_by_id(profile_key, client_id)

    def get_openvpn_global_stats(self) -> dict[str, Any]:
        return openvpn_management_service.collect_global_stats()

    def disconnect_openvpn_client(self, client_name: str) -> dict:
        return openvpn_management_service.disconnect_client(client_name)

    def check_updates(self) -> dict[str, Any]:
        return {
            "agent": {
                "error": "Локальный узел обновляется вместе с панелью — отдельная проверка обновлений агента не требуется",
                "updates_available": False,
            }
        }

    def apply_update(self) -> dict[str, Any]:
        return apply_node_update(agent_version=NODE_AGENT_VERSION, repo_root=resolve_repo_root())

    def restart_agent(self) -> dict[str, Any]:
        from app.services.node_update import (
            SYSTEMD_UNIT,
            resolve_repo_root,
            schedule_agent_restart,
            systemd_unit_installed,
        )

        if not systemd_unit_installed(SYSTEMD_UNIT):
            return {
                "success": False,
                "message": "Служба adminpanelaz-node не установлена на локальном узле — перезапуск недоступен",
                "restarting": False,
            }
        repo_root = resolve_repo_root()
        if repo_root is None:
            return {
                "success": False,
                "message": "Репозиторий node agent не найден для перезапуска",
                "restarting": False,
            }
        schedule_agent_restart(repo_root)
        return {
            "success": True,
            "message": "Перезапуск node agent запланирован",
            "restarting": True,
        }

    def ensure_openvpn_ban_check(self) -> dict:
        return ensure_openvpn_ban_check(self._service.base_path)

    def ensure_openvpn_multihome(self, enabled: bool, *, restart_if_unchanged: bool = True) -> dict:
        return self._service.ensure_openvpn_multihome(
            bool(enabled), restart_if_unchanged=bool(restart_if_unchanged)
        )

    def get_openvpn_multihome_status(self) -> dict:
        return self._service.get_openvpn_multihome_status()

    def warper_exits_action(self, action: str, payload: dict) -> dict:
        return self._warper.exits_action(action, payload)

    def get_warper_health(self) -> dict:
        return self._warper.get_health()

    def get_awg2_health(self) -> dict:
        return self._awg2.get_health()

    def awg2_refresh_client_routes(self, *, dry_run: bool = False) -> dict:
        from app.services.awg2_routes import refresh_client_routes

        return refresh_client_routes(dry_run=dry_run)

    def get_awg2_status(self) -> dict:
        return self._awg2.get_status()

    def get_warper_status(self) -> dict:
        return self._warper.get_status()

    def get_warper_doctor(self) -> list:
        return self._warper.doctor()

    def warper_toggle(self) -> dict:
        return self._warper.toggle()

    def get_warper_domains(self) -> list:
        return self._warper.list_domains()

    def get_warper_domains_bundle(self) -> dict:
        return self._warper.get_domains_bundle()

    def add_warper_domain(self, domain: str) -> dict:
        return self._warper.add_domain(domain)

    def remove_warper_domain(self, domain: str) -> dict:
        return self._warper.remove_domain(domain)

    def set_warper_domain_list(self, name: str, *, enable: bool) -> dict:
        return self._warper.set_domain_list(name, enable=enable)

    def get_warper_user_domains_text(self) -> str:
        return self._warper.get_user_domains_text()

    def save_warper_user_domains_text(self, text: str) -> dict:
        return self._warper.save_user_domains_text(text)

    def get_warper_ip_ranges(self) -> list:
        return self._warper.list_ip_ranges()

    def add_warper_ip_range(self, cidr: str) -> dict:
        return self._warper.add_ip_range(cidr)

    def remove_warper_ip_range(self, cidr: str) -> dict:
        return self._warper.remove_ip_range(cidr)

    def get_warper_ip_ranges_text(self) -> str:
        return self._warper.get_ip_ranges_text()

    def save_warper_ip_ranges_text(self, text: str) -> dict:
        return self._warper.save_ip_ranges_text(text)

    def set_warper_ip_route_mode(self, mode: str) -> dict:
        return self._warper.set_ip_route_mode(mode)

    def set_warper_ip_export(self, *, enable: bool) -> dict:
        return self._warper.set_ip_export(enable=enable)

    def get_warper_traffic(self, period: str = "today") -> dict:
        return self._warper.get_traffic(period)

    def get_warper_logs(self, lines: int = 200) -> list:
        return self._warper.get_logs(lines)

    def get_warper_mode(self) -> dict:
        return self._warper.get_mode()

    def get_warper_settings_options(self) -> dict:
        return {
            "warp_keys": self._warper.list_warp_keys(),
            "warp_key_items": self._warper.list_warp_key_items(),
            "wg_configs": self._warper.list_wg_configs(),
            "ovpn_configs": self._warper.list_ovpn_configs(),
        }

    def set_warper_mode_warp(self, key_source: str | None = None) -> dict:
        return self._warper.set_mode_warp(key_source)

    def set_warper_mode_slave(
        self,
        host: str | None = None,
        port: int | None = None,
        key: str | None = None,
        *,
        link: str | None = None,
    ) -> dict:
        return self._warper.set_mode_slave(host, port, key, link=link)

    def set_warper_mode_wg(self, config_path: str) -> dict:
        return self._warper.set_mode_wg(config_path)

    def set_warper_mode_vless(self, link: str) -> dict:
        return self._warper.set_mode_vless(link)

    def set_warper_mode_hy2(self, link: str) -> dict:
        return self._warper.set_mode_hy2(link)

    def set_warper_mode_openvpn(
        self,
        config_path: str,
        username: str | None = None,
        password: str | None = None,
    ) -> dict:
        return self._warper.set_mode_openvpn(config_path, username, password)

    def warper_forget_ovpn_credentials(self, config_path: str) -> dict:
        return self._warper.forget_ovpn_credentials(config_path)

    def set_warper_fullvpn(self, *, enable: bool) -> dict:
        return self._warper.set_fullvpn(enable=enable)

    def set_warper_autopatch(self, *, enable: bool) -> dict:
        return self._warper.set_autopatch(enable=enable)

    def warper_resync(self) -> dict:
        return self._warper.resync()

    def warper_restart_kresd(self) -> dict:
        return self._warper.restart_kresd()

    def warper_update_lists(self) -> dict:
        return self._warper.update_lists()

    def get_warper_auto_resolve(self) -> dict:
        return self._warper.get_auto_resolve()

    def set_warper_auto_resolve(self, *, enable: bool) -> dict:
        return self._warper.set_auto_resolve(enable=enable)

    def warper_resolve_sync(self, *, force: bool = False) -> dict:
        return self._warper.resolve_sync(force=force)

    def warper_resolve_clean(self, domain: str | None = None) -> dict:
        return self._warper.resolve_clean(domain)

    def get_warper_ip_routes(self) -> list:
        return self._warper.list_ip_routes()

    def warper_clear_ip_routes(self) -> dict:
        return self._warper.clear_ip_routes()

    def get_warper_subnets(self) -> dict:
        return self._warper.get_subnets()

    def get_warper_singbox_status(self) -> dict:
        return self._warper.singbox_status()

    def set_warper_subnet(self, subnet: str) -> dict:
        return self._warper.set_subnet(subnet)

    def set_warper_mtu(self, mtu: int) -> dict:
        return self._warper.set_mtu(mtu)

    def set_warper_log_level(self, level: str) -> dict:
        return self._warper.set_log_level(level)

    def warper_singbox_action(self, action: str) -> dict:
        return self._warper.singbox_action(action)  # type: ignore[arg-type]

    def warper_catalog_search(self, query: str = "") -> list:
        return self._warper.catalog_search(query)

    def warper_catalog_show(self, name: str) -> dict:
        return self._warper.catalog_show(name)

    def warper_catalog_add(self, name: str) -> dict:
        return self._warper.catalog_add(name)

    def warper_catalog_remove(self, name: str) -> dict:
        return self._warper.catalog_remove(name)

    def warper_catalog_update(self, name: str = "") -> dict:
        return self._warper.catalog_update(name)

    def warper_catalog_list_installed(self) -> list:
        return self._warper.catalog_list_installed()

    def warper_catalog_refresh_cache(self) -> dict:
        return self._warper.catalog_refresh_cache()

    def warper_check_for_updates(self, *, force: bool = False) -> dict:
        return self._warper.check_for_updates(force=force)

    def warper_iter_update_stream(self):
        return self._warper.iter_update_stream_events()


def _handshakes_in_panel_time(overview: dict[str, Any]) -> dict[str, Any]:
    """Shift WireGuard handshakes by the node clock error: minutes of it hide every peer."""
    try:
        skew = datetime.utcnow() - datetime.fromisoformat(overview["timestamp"])
    except (KeyError, TypeError, ValueError):
        return overview
    if abs(skew) < timedelta(seconds=5):
        return overview
    for peer in overview.get("wireguard_peers") or []:
        try:
            peer["latest_handshake"] = (datetime.fromisoformat(peer["latest_handshake"]) + skew).isoformat()
        except (KeyError, TypeError, ValueError):
            continue
    return overview


class RemoteNodeAdapter(NodeAdapter):
    def __init__(
        self,
        host: str,
        port: int,
        api_key: str,
        *,
        mtls_enabled: bool = False,
        node_id: int | None = None,
        ssh_tunnel: bool = False,
    ):
        self._mtls_enabled = mtls_enabled
        # A plain loopback URL is not sufficient proof of a managed SSH tunnel.
        self._ssh_tunnel = ssh_tunnel and host == "127.0.0.1"
        self.node_id = node_id
        scheme = node_agent_base_scheme(mtls_enabled=mtls_enabled)
        self.base_url = f"{scheme}://{url_host(host)}:{port}"
        self.api_key = api_key
        try:
            self._verify = build_node_agent_ssl_context(mtls_enabled=mtls_enabled, node_id=node_id)
        except NodeMtlsMaterialsError as exc:
            from app.services.node_link_errors import CODE_TLS_MISMATCH, raise_link_error

            raise_link_error(CODE_TLS_MISMATCH, str(exc))
        self._overview_cache_key = monitoring_overview_cache_key(host, port)
        from app.services.node_http_gate import node_http_gate_key

        self._http_gate_key = node_http_gate_key(host, port)

    def _get_http_client(self) -> httpx.Client:
        return shared_http_client(
            self.base_url,
            self._mtls_enabled,
            self._verify,
            timeout=HTTP_TIMEOUT,
        )

    def close(self) -> None:
        """The client is shared per endpoint and closed at process shutdown."""

    def _get_monitoring_overview(self) -> dict[str, Any]:
        ttl = max(0, int(_settings.monitoring_overview_cache_ttl_seconds))
        overview, _from_cache = get_cached_monitoring_overview(
            self._overview_cache_key,
            ttl,
            lambda: _handshakes_in_panel_time(
                self._request(
                    "GET",
                    "/monitoring/overview",
                    max_response_bytes=MAX_MONITORING_OVERVIEW_BYTES,
                )
            ),
        )
        return overview

    def _headers(self) -> dict[str, str]:
        return {"X-Node-Key": self.api_key}

    def _client_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if self._verify is not None:
            kwargs["verify"] = self._verify
        return kwargs

    def _request(
        self,
        method: str,
        path: str,
        *,
        raw: bool = False,
        max_response_bytes: int | None = None,
        **kwargs,
    ) -> Any:
        timeout = _effective_timeout(kwargs.pop("timeout", HTTP_TIMEOUT))
        return node_agent_request(
            method,
            f"{self.base_url}{path}",
            client=self._get_http_client(),
            headers={**self._headers(), **kwargs.pop("headers", {})},
            timeout=timeout,
            mtls_enabled=self._mtls_enabled,
            gate_key=self._http_gate_key,
            raw=raw,
            max_response_bytes=max_response_bytes,
            **kwargs,
        )

    def telegram_bot_api(
        self, token: str, method: str, body: bytes, content_type: str, *, timeout: httpx.Timeout
    ) -> dict:
        # Relay traffic (including long-poll getUpdates) is not agent VPN work.
        from app.services.node_http_gate import node_http_gate_bypass

        with node_http_gate_bypass():
            return self._request(
                "POST",
                f"/telegram/bot-api/{method}",
                content=body,
                headers={"X-Telegram-Bot-Token": token, "Content-Type": content_type},
                timeout=timeout,
            )

    def telegram_oidc_token(self, body: bytes, authorization: str) -> dict:
        return self._request(
            "POST",
            "/telegram/oidc/token",
            content=body,
            headers={
                "X-Telegram-Oidc-Authorization": authorization,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            timeout=_TELEGRAM_OIDC_RELAY_TIMEOUT,
        )

    def telegram_oidc_jwks(self) -> dict:
        return self._request("GET", "/telegram/oidc/jwks", timeout=_TELEGRAM_OIDC_RELAY_TIMEOUT)

    def telegram_bot_api_file(self, token: str, file_path: str) -> bytes:
        from app.services.node_http_gate import node_http_gate_bypass
        from app.services.telegram_api import MAX_FILE_BYTES

        with node_http_gate_bypass():
            return self._request(
                "GET",
                "/telegram/file",
                params={"file_path": file_path},
                headers={"X-Telegram-Bot-Token": token},
                timeout=_TELEGRAM_OIDC_RELAY_TIMEOUT,
                raw=True,
                max_response_bytes=MAX_FILE_BYTES + 1024,
            )

    def _request_bytes(self, method: str, path: str, **kwargs) -> bytes:
        return self._request(method, path, raw=True, **kwargs)

    def health_check(self) -> dict[str, Any]:
        return self._request("GET", "/health", timeout=10.0)

    def add_openvpn_client(self, client_name: str, cert_expire_days: int = 3650) -> str:
        data = self._request(
            "POST",
            "/clients/openvpn",
            json={"client_name": client_name, "cert_expire_days": cert_expire_days},
            timeout=CLIENT_SCRIPT_TIMEOUT,
        )
        return data.get("message", "ok")

    def delete_openvpn_client(self, client_name: str) -> str:
        data = self._request("DELETE", f"/clients/openvpn/{client_name}", timeout=CLIENT_SCRIPT_TIMEOUT)
        return data.get("message", "ok")

    def revoke_superseded_openvpn_certs(self, client_name: str) -> int | None:
        """Revoked count; ``None`` for agents older than 1.18.1 that lack the endpoint."""
        try:
            data = self._request("POST", "/openvpn/certs/revoke-superseded", json={"client_name": client_name})
        except HTTPException as exc:
            if exc.status_code in (status.HTTP_404_NOT_FOUND, status.HTTP_405_METHOD_NOT_ALLOWED):
                return None
            raise
        return int(data.get("revoked", 0))

    def list_openvpn_clients(self) -> list[str]:
        data = self._request("GET", "/clients/openvpn")
        return checked_client_list(data.get("clients"))

    def add_wireguard_client(self, client_name: str) -> str:
        data = self._request(
            "POST", "/clients/wireguard", json={"client_name": client_name}, timeout=CLIENT_SCRIPT_TIMEOUT
        )
        return data.get("message", "ok")

    def delete_wireguard_client(self, client_name: str) -> str:
        data = self._request("DELETE", f"/clients/wireguard/{client_name}", timeout=CLIENT_SCRIPT_TIMEOUT)
        return data.get("message", "ok")

    def list_wireguard_clients(self) -> list[str]:
        data = self._request("GET", "/clients/wireguard")
        return checked_client_list(data.get("clients"))

    def awg2_add_client(self, client_name: str, ttl: str | None = None) -> str:
        # Агенты до 1.18.4 при отказе «имя занято» откатом удаляют чужого клиента.
        if client_name in self.list_amneziawg2_clients():
            raise ValueError(awg2_client_exists_message(client_name))
        payload: dict[str, str] = {"client_name": client_name}
        if ttl is not None:
            payload["ttl"] = ttl
        data = self._request(
            "POST",
            "/clients/amneziawg2",
            json=payload,
            timeout=awg2_client_agent_timeout_seconds(),
        )
        return data.get("message", "ok")

    def awg2_delete_client(self, client_name: str) -> str:
        data = self._request(
            "DELETE",
            f"/clients/amneziawg2/{client_name}",
            timeout=awg2_client_agent_timeout_seconds(),
        )
        return data.get("message", "ok")

    def awg2_list_clients(self, tunnel: str = "antizapret") -> list[str]:
        data = self._request("GET", "/clients/amneziawg2", params={"tunnel": tunnel})
        return data.get("clients", [])

    def list_amneziawg2_clients(self) -> list[str]:
        names = set(self.awg2_list_clients("antizapret")) | set(self.awg2_list_clients("vpn"))
        return sorted(names)

    def awg2_expire_check(self) -> str:
        data = self._request("POST", "/awg2/expire-check", timeout=120.0)
        return data.get("detail") or data.get("message", "ok")

    def awg2_expiry_map(self) -> dict[str, datetime]:
        data = self._request("GET", "/awg2/expiry", timeout=60.0)
        result: dict[str, datetime] = {}
        for name, raw in (data.get("expiry") or {}).items():
            try:
                result[name] = datetime.fromisoformat(str(raw))
            except ValueError:
                continue
        return result

    def recreate_profiles(self) -> str:
        data = self._request("POST", "/configs/recreate-profiles", timeout=recreate_profiles_agent_timeout_seconds())
        return data.get("detail") or data.get("message", "ok")

    def read_wireguard_server_config(self, interface: str) -> str:
        data = self._request("GET", f"/wireguard/server-config/{interface}", timeout=60.0)
        return data.get("content", "")

    def write_wireguard_server_config(self, interface: str, content: str) -> None:
        self._request(
            "PUT",
            f"/wireguard/server-config/{interface}",
            json={"content": content},
            timeout=60.0,
        )

    def apply_wireguard_runtime(self) -> dict:
        return self._request("POST", "/wireguard/apply-runtime", timeout=60.0)

    def list_wireguard_server_config_files(self) -> list[str]:
        data = self._request("GET", "/wireguard/server-config-files", timeout=60.0)
        return list(data.get("files") or [])

    def delete_wireguard_server_config_file(self, filename: str) -> None:
        self._request("DELETE", f"/wireguard/server-config-file/{filename}", timeout=60.0)

    def export_easyrsa3_archive(self) -> bytes:
        return self._request_bytes("GET", "/openvpn/easyrsa3/export", timeout=120.0)

    def import_easyrsa3_archive(self, data: bytes) -> None:
        self._request(
            "POST",
            "/openvpn/easyrsa3/import",
            files={"archive": ("easyrsa3.tar.gz", data, "application/gzip")},
            timeout=120.0,
        )

    def create_antizapret_backup(self) -> dict[str, str]:
        data = self._request("POST", "/backups/antizapret", timeout=backup_agent_timeout_seconds())
        return {
            "archive_path": data.get("archive_path", ""),
            "archive_name": data.get("archive_name", ""),
        }

    def download_antizapret_backup(self, archive_name: str) -> bytes:
        return self._request_bytes(
            "GET",
            "/backups/antizapret/download",
            params={"name": archive_name},
            timeout=backup_agent_timeout_seconds(),
        )

    def download_antizapret_backup_to(self, path: Path, archive_name: str) -> Path:
        self._request(
            "GET",
            "/backups/antizapret/download",
            params={"name": archive_name},
            timeout=backup_agent_timeout_seconds(),
            stream_to=Path(path),
        )
        return Path(path)

    def restore_antizapret_backup(
        self,
        archive: str | bytes,
        archive_name: str = "restore.tar.gz",
        *,
        ha_replica: bool = False,
    ) -> dict[str, str]:
        params = {"ha_replica": "true"} if ha_replica else None
        # A plain restore runs client.sh 7 and then doall.sh on the agent: both budgets fit inside.
        timeout = backup_agent_timeout_seconds(steps=1 if ha_replica else 2)
        if isinstance(archive, bytes):
            data = self._request(
                "POST",
                "/backups/antizapret/restore",
                files={"archive": (archive_name, archive, "application/gzip")},
                params=params,
                timeout=timeout,
            )
        else:
            with Path(archive).open("rb") as handle:
                data = self._request(
                    "POST",
                    "/backups/antizapret/restore",
                    files={"archive": (archive_name, handle, "application/gzip")},
                    params=params,
                    timeout=timeout,
                )
        return {
            "archive_path": data.get("archive_path", ""),
            "archive_name": data.get("archive_name", archive_name),
            "detail": data.get("detail", data.get("message", "")),
        }

    def get_antizapret_fingerprints(self) -> dict[str, str]:
        data = self._request("GET", "/backups/antizapret/fingerprints", timeout=60.0)
        return dict(data.get("fingerprints") or {})

    def get_config_file_fingerprints(self) -> dict[str, str]:
        try:
            data = self._request("GET", "/backups/antizapret/config-file-fingerprints", timeout=60.0)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_404_NOT_FOUND:
                return {}
            raise
        return dict(data.get("files") or {})

    def get_profile_files(self, client_name: str, vpn_type: VpnType) -> list[dict[str, str]]:
        data = self._request(
            "GET",
            "/profiles/files",
            params={"client_name": client_name, "vpn_type": vpn_type.value},
        )
        return data.get("files", [])

    def get_profile_files_batch(
        self,
        clients: list[tuple[str, VpnType]],
    ) -> dict[str, list[dict[str, str]]]:
        if not clients:
            return {}
        payload = {
            "clients": [
                {"client_name": name, "vpn_type": vpn_type.value}
                for name, vpn_type in clients
            ]
        }
        data = self._request("POST", "/profiles/files/batch", json=payload)
        raw = data.get("files_by_client", {})
        return {str(key): list(value or []) for key, value in raw.items()}

    def read_profile_file(self, path: str) -> str:
        data = self._request("GET", "/profiles/download", params={"path": path})
        return data.get("content", "")

    def write_profile_file(self, path: str, content: str) -> None:
        self._request("PUT", "/profiles/upload", json={"path": path, "content": content}, timeout=60.0)

    def export_wireguard_client_profiles_archive(self) -> bytes:
        return self._request_bytes("GET", "/profiles/wireguard/export", timeout=120.0)

    def import_wireguard_client_profiles_archive(self, data: bytes) -> None:
        self._request(
            "POST",
            "/profiles/wireguard/import",
            files={"archive": ("wireguard-profiles.tar.gz", data, "application/gzip")},
            timeout=120.0,
        )

    def read_easyrsa_index(self) -> str:
        data = self._request("GET", "/openvpn/easyrsa3/index")
        return data.get("content", "")

    def get_openvpn_cert_expiry_map(self) -> dict[str, datetime]:
        """Prefer the batch agent endpoint; fall back to parsing index.txt for older agents."""
        from app.services.openvpn_cert import expiry_map_from_iso_dict
        from app.services.openvpn_pki import cert_expiry_map_by_cn, parse_easyrsa_index

        try:
            data = self._request("GET", "/openvpn/certs/expiry", timeout=30.0)
            return expiry_map_from_iso_dict(data.get("expires_by_cn") or {})
        except HTTPException as exc:
            if exc.status_code != status.HTTP_404_NOT_FOUND:
                raise
        index_txt = self.read_easyrsa_index()
        return cert_expiry_map_by_cn(parse_easyrsa_index(index_txt))

    def get_profile_cert_statuses(self, client_names: list[str] | None = None) -> list[dict[str, object]] | None:
        """One request per node; ``None`` for agents predating ``/openvpn/certs/status``."""
        from app.services.openvpn_pki import profile_cert_status_agent_timeout_seconds

        payload = {"clients": list(client_names) if client_names is not None else None}
        try:
            data = self._request(
                "POST",
                "/openvpn/certs/status",
                json=payload,
                timeout=profile_cert_status_agent_timeout_seconds(),
            )
        except HTTPException as exc:
            if exc.status_code in (status.HTTP_404_NOT_FOUND, status.HTTP_405_METHOD_NOT_ALLOWED):
                return None
            raise
        return list(data.get("profiles") or [])

    def patch_openvpn_profile_remote_hosts(
        self, hosts: list[str], paths: list[str]
    ) -> dict[str, object] | None:
        """Read/patch/write on the node; ``None`` for agents predating the patch route."""
        payload = {"hosts": list(hosts), "paths": list(paths)}
        try:
            data = self._request(
                "POST", "/profiles/openvpn/patch-remote-hosts", json=payload, timeout=180.0
            )
        except HTTPException as exc:
            if exc.status_code in (status.HTTP_404_NOT_FOUND, status.HTTP_405_METHOD_NOT_ALLOWED):
                return None
            raise
        return dict(data or {})

    def export_openvpn_client_profiles_archive(self) -> bytes:
        return self._request_bytes("GET", "/profiles/openvpn/export", timeout=120.0)

    def import_openvpn_client_profiles_archive(self, data: bytes) -> None:
        self._request(
            "POST",
            "/profiles/openvpn/import",
            files={"archive": ("openvpn-profiles.tar.gz", data, "application/gzip")},
            timeout=120.0,
        )

    @contextmanager
    def _config_file_request(self, filename: str) -> Iterator[None]:
        """Only «this agent does not know the file» is an unsupported-file answer.

        Older agents reject names their allowlist predates with 400, so 400 stays gated by
        ``AGENT_GATED_FILES``. A file the agent supports that failed to apply (kresd did not
        come back up) is answered 409 by the agent and propagates as a real error — it used to
        be classified here as «обновите node agent» and silently skipped.
        """
        try:
            yield
        except HTTPException as exc:
            if exc.status_code == status.HTTP_400_BAD_REQUEST and filename in AGENT_GATED_FILES:
                raise ConfigFileUnsupportedError(filename) from exc
            raise

    def read_config_file(self, filename: str) -> str:
        with self._config_file_request(filename):
            data = self._request("GET", f"/configs/files/{filename}")
        return data.get("content", "")

    def write_config_file(self, filename: str, content: str) -> None:
        # Restarting kresd after custom.lua (plus a rollback) can outlast the default timeout.
        timeout = 180.0 if filename in KRESD_CUSTOM_UNITS else HTTP_TIMEOUT
        with self._config_file_request(filename):
            self._request("PUT", f"/configs/files/{filename}", json={"content": content}, timeout=timeout)

    def apply_config_changes(self, *, ips_only: bool = False) -> str:
        """``ips_only`` asks for a CIDR-only doall; old agents answer 404/422 → full doall.

        The panel timeout outlives the agent timeout, otherwise a slow but alive node is
        reported as failed while the agent keeps writing its config.
        """
        timeout = apply_agent_timeout_seconds()
        try:
            data = self._request(
                "POST", "/configs/apply", json={"ips_only": bool(ips_only)}, timeout=timeout
            )
        except HTTPException as exc:
            if not ips_only or exc.status_code not in (
                status.HTTP_404_NOT_FOUND,
                status.HTTP_422_UNPROCESSABLE_ENTITY,
            ):
                raise
            logger.warning(
                "node agent %s: ips_only не поддерживается (HTTP %s) — выполняется полный doall.sh",
                self.base_url,
                exc.status_code,
            )
            data = self._request("POST", "/configs/apply", timeout=timeout)
        return data.get("detail") or data.get("message", "ok")

    def _dns_servers_request(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            if method == "GET":
                return self._request("GET", "/configs/dns-servers")
            return self._request(
                "PUT",
                "/configs/dns-servers",
                json=payload or {},
                timeout=dns_servers_agent_timeout_seconds(),
            )
        except HTTPException as exc:
            if exc.status_code == status.HTTP_404_NOT_FOUND:
                raise DnsServersUnsupportedError() from exc
            raise

    def get_dns_servers(self) -> dict[str, Any]:
        return self._dns_servers_request("GET")

    def apply_dns_servers(
        self, *, antizapret: int | str, vpn: int | str, custom: dict[str, list[str]] | None = None,
        expected_revision: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"antizapret": antizapret, "vpn": vpn}
        if expected_revision:
            payload["expected_revision"] = expected_revision
        if custom:
            if not self.get_dns_servers().get("custom_supported"):
                raise HTTPException(status_code=409, detail="Для своих DNS обновите агент и проверьте kresd.conf на узле")
            payload["custom"] = custom
        return self._dns_servers_request("PUT", payload)

    def apply_client_subnets(
        self, *, alternative_client_ip: bool, alternative_fake_ip: bool
    ) -> dict[str, Any]:
        payload = {
            "alternative_client_ip": alternative_client_ip,
            "alternative_fake_ip": alternative_fake_ip,
        }
        try:
            return self._request(
                "PUT",
                "/configs/client-subnets",
                json=payload,
                timeout=client_subnets_agent_timeout_seconds(),
            )
        except HTTPException as exc:
            if exc.status_code == status.HTTP_404_NOT_FOUND:
                raise ClientSubnetsUnsupportedError() from exc
            raise

    def _openvpn_request(
        self, method: str, path: str, payload: dict[str, Any] | None = None, *, timeout: float = 60.0
    ) -> dict[str, Any]:
        try:
            return self._request(method, path, json=payload or {}, timeout=timeout)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_404_NOT_FOUND:
                raise OpenVpnTuningUnsupportedError() from exc
            raise

    def get_antizapret_update_status(self) -> dict[str, Any]:
        return self._request("GET", "/routing/antizapret-settings/updates")

    def get_openvpn_tuning(self) -> dict[str, Any]:
        return self._openvpn_request("GET", "/openvpn/tuning")

    def apply_openvpn_tuning(self, *, duplicate: bool, logs: bool) -> dict[str, Any]:
        return self._openvpn_request(
            "PUT",
            "/openvpn/tuning",
            {"duplicate": duplicate, "logs": logs},
            timeout=openvpn_conf_patch_agent_timeout_seconds(units=4),
        )

    def apply_mtu(self, *, openvpn_mtu: int | None = None, wireguard_mtu: int | None = None) -> dict[str, Any]:
        return self._openvpn_request(
            "PUT",
            "/openvpn/mtu",
            {"openvpn": openvpn_mtu, "wireguard": wireguard_mtu},
            timeout=openvpn_conf_patch_agent_timeout_seconds(units=6),
        )

    def apply_dco(self, enabled: bool) -> dict[str, Any]:
        return self._openvpn_request(
            "PUT",
            "/openvpn/dco",
            {"enabled": enabled},
            timeout=openvpn_conf_patch_agent_timeout_seconds(units=4),
        )

    def apply_protocols(self, targets: dict[str, bool]) -> dict[str, Any]:
        return self._openvpn_request(
            "PUT",
            "/openvpn/protocols",
            {"units": targets},
            timeout=openvpn_protocols_agent_timeout_seconds(),
        )

    def apply_openvpn_patch(self, algorithm: int) -> dict[str, Any]:
        return self._openvpn_request(
            "POST",
            "/openvpn/patch",
            {"algorithm": algorithm},
            timeout=openvpn_patch_build_agent_timeout_seconds(),
        )

    def get_server_ip(self) -> str | None:
        try:
            overview = self._get_monitoring_overview()
            ip = overview.get("server_ip")
            if ip:
                return str(ip)
        except Exception:  # noqa: BLE001 - older agents may only support the dedicated IP endpoint
            logger.debug("Monitoring overview unavailable; falling back to /server/ip")
        data = self._request("GET", "/server/ip")
        return data.get("server_ip")

    def get_service_status(self) -> list[MonitoringService]:
        from app.services.antizapret_settings import filter_vpn_monitor_services

        overview = self._get_monitoring_overview()
        services = [MonitoringService(**s) for s in overview.get("services", [])]
        try:
            settings = self.get_antizapret_settings()
            services = filter_vpn_monitor_services(services, settings)
        except Exception:  # noqa: BLE001 - optional filtering must not hide the agent's service list
            logger.debug("VPN settings unavailable; returning unfiltered service status")
        return services

    def parse_openvpn_status(self) -> list[OpenVpnClient]:
        clients, _ = self.get_openvpn_status_snapshot()
        return clients

    def get_openvpn_status_snapshot(self) -> tuple[list[OpenVpnClient], str]:
        overview = self._get_monitoring_overview()
        clients = [OpenVpnClient(**c) for c in overview.get("openvpn_clients", [])]
        return clients, overview.get("openvpn_data_source", "status_log")

    def get_openvpn_management_events(self) -> list[dict]:
        data = self._request("GET", "/openvpn/management/events")
        return data.get("profiles", [])

    def get_openvpn_socket_status(self) -> list[dict]:
        data = self._request("GET", "/openvpn/management/sockets")
        return data.get("sockets", [])

    def sample_openvpn_journal(self, unit: str, window_seconds: int) -> dict:
        return self._request(
            "POST",
            "/openvpn/buffer-guard/journal-sample",
            json={"unit": unit, "window_seconds": int(window_seconds)},
            timeout=60.0,
        )

    def kill_openvpn_client(self, unit: str, client_name: str) -> dict:
        payload = {"unit": unit, "client_name": client_name}
        return self._request(
            "POST",
            "/openvpn/management/kill",
            json=payload,
            timeout=30.0,
        )

    def kill_openvpn_session(self, unit: str, client_id: int) -> dict:
        payload = {"unit": unit, "client_id": int(client_id)}
        return self._request(
            "POST",
            "/openvpn/management/client-kill",
            json=payload,
            timeout=30.0,
        )

    def get_openvpn_global_stats(self) -> dict[str, Any]:
        return self._request("GET", "/openvpn/management/global-stats", timeout=30.0)

    def parse_wireguard_status(self) -> list[WireGuardPeer]:
        overview = self._get_monitoring_overview()
        return [WireGuardPeer(**p) for p in overview.get("wireguard_peers", [])]

    def restart_service(self, service_name: str) -> str:
        data = self._request("POST", "/services/restart", json={"service_name": service_name})
        return data.get("detail") or data.get("message", "ok")

    def reboot(self) -> str:
        data = self._request("POST", "/reboot")
        return data.get("detail") or data.get("message", "ok")

    def get_routing_overview(self) -> dict:
        return self._request("GET", "/routing/overview")

    def get_provider_content(self, filename: str) -> dict:
        return self._request("GET", f"/routing/providers/{filename}")

    def save_provider_content(self, filename: str, content: str) -> dict:
        return self._request("PUT", f"/routing/providers/{filename}", json={"content": content})

    def set_provider_enabled(self, filename: str, enabled: bool) -> dict:
        return self._request("POST", f"/routing/providers/{filename}/enabled", json={"enabled": enabled})

    def sync_cidr_providers(self) -> dict:
        return self._request("POST", "/routing/sync")

    def get_route_result_files(self) -> dict:
        return self._request("GET", "/routing/results")

    def get_route_result_content(self, key: str) -> dict:
        return self._request("GET", f"/routing/results/{key}")

    def get_antizapret_settings(self) -> dict[str, str]:
        data = self._request("GET", "/routing/antizapret-settings")
        return data.get("settings", {})

    def update_antizapret_settings(self, updates: dict) -> dict:
        return self._request("PUT", "/routing/antizapret-settings", json=choice_updates_for_agent(updates))

    def get_server_metrics(self, *, accurate_cpu: bool = False) -> dict:
        return self._request(
            "GET",
            "/server-monitor/metrics",
            params={"accurate": "true" if accurate_cpu else "false"},
            timeout=30.0,
        )

    def get_server_bandwidth(self, iface: str = "eth0", range_key: str = "1d") -> dict:
        return self._request(
            "GET",
            "/server-monitor/bandwidth",
            params={"iface": iface, "range_key": range_key},
            timeout=30.0,
        )

    def list_server_interfaces(self) -> dict:
        return self._request("GET", "/server-monitor/interfaces", timeout=15.0)

    def get_server_live_throughput(
        self,
        *,
        interval: float = 0.8,
        max_interfaces: int = 6,
        interface_names: list[str] | None = None,
    ) -> dict:
        params: dict[str, str] = {
            "interval": str(interval),
            "max_interfaces": str(max_interfaces),
        }
        names = [str(n).strip() for n in (interface_names or []) if str(n).strip()]
        if names:
            params["iface"] = names[0]
        return self._request(
            "GET",
            "/server-monitor/live-throughput",
            params=params,
            timeout=30.0,
        )

    def block_wireguard_client_runtime(self, client_name: str) -> dict:
        return self._request("POST", f"/clients/wireguard/{client_name}/block", timeout=30.0)

    def unblock_wireguard_client_runtime(self, client_name: str) -> dict:
        return self._request("POST", f"/clients/wireguard/{client_name}/unblock", timeout=30.0)

    def _block_clients_runtime_batched(self, path: str, client_names: list[str]) -> dict[str, dict]:
        names = list(client_names)
        results: dict[str, dict] = {}
        for start in range(0, len(names), CLIENTS_PER_REQUEST):
            data = self._request(
                "POST",
                path,
                json={"client_names": names[start : start + CLIENTS_PER_REQUEST]},
                timeout=60.0,
            )
            results.update((data or {}).get("results") or {})
        return results

    def block_wireguard_clients_runtime(self, client_names: list[str]) -> dict[str, dict]:
        return self._block_clients_runtime_batched("/clients/wireguard/runtime/block-batch", client_names)

    def block_awg2_client_runtime(self, client_name: str) -> dict:
        return self._request("POST", f"/clients/amneziawg2/{client_name}/block", timeout=30.0)

    def unblock_awg2_client_runtime(self, client_name: str) -> dict:
        return self._request("POST", f"/clients/amneziawg2/{client_name}/unblock", timeout=30.0)

    def block_awg2_clients_runtime(self, client_names: list[str]) -> dict[str, dict]:
        return self._block_clients_runtime_batched("/clients/amneziawg2/runtime/block-batch", client_names)

    def disconnect_openvpn_client(self, client_name: str) -> dict:
        return self._request(
            "POST",
            "/openvpn/management/disconnect",
            json={"client_name": client_name},
            timeout=30.0,
        )

    def check_updates(self) -> dict[str, Any]:
        return self._request("GET", "/system/updates", timeout=check_updates_agent_timeout_seconds())

    def apply_update(self) -> dict[str, Any]:
        return self._request("POST", "/system/update", json={}, timeout=node_update_agent_timeout_seconds())

    def restart_agent(self) -> dict[str, Any]:
        return self.restart_agent_after_mtls()

    def ensure_openvpn_ban_check(self) -> dict:
        return self._request("POST", "/system/ensure-openvpn-ban-check", timeout=30.0)

    def ensure_openvpn_multihome(self, enabled: bool, *, restart_if_unchanged: bool = True) -> dict:
        return self._request(
            "POST",
            "/openvpn/multihome",
            json={"enabled": bool(enabled), "restart_if_unchanged": bool(restart_if_unchanged)},
            timeout=openvpn_multihome_agent_timeout_seconds(),
        )

    def get_openvpn_multihome_status(self) -> dict:
        return self._request("GET", "/openvpn/multihome", timeout=30.0)

    def _require_warper_secret_transport(self) -> None:
        if not (self._mtls_enabled or self._ssh_tunnel):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Для передачи данных подключения AZ-WARP настройте mTLS или SSH на VPN-узле.",
            )

    def warper_exits_action(self, action: str, payload: dict) -> dict:
        # Validate before sending, including invalid requests rejected later by the agent.
        source = payload.get("source", "")
        local_source = source in ("", "system", "root", "wgcf") or (
            isinstance(source, str) and source.startswith("/") and "://" not in source
        )
        if payload.get("password") or payload.get("username") or not local_source:
            self._require_warper_secret_transport()
        try:
            return self._request("POST", f"/warper/exits/{action}", json=payload, timeout=180.0)
        except HTTPException as exc:
            if exc.status_code in (404, 405):
                raise HTTPException(501, "Обновите агент VPN-узла для управления выходами AZ-WARP") from exc
            raise

    def get_warper_health(self) -> dict:
        return self._request("GET", "/warper/health")

    def get_awg2_health(self) -> dict:
        return self._request("GET", "/awg2/health")

    def get_awg2_status(self) -> dict:
        return self._request("GET", "/awg2/status")

    def export_awg2_state_archive(self) -> bytes:
        return self._request_bytes("GET", "/awg2/state/archive", timeout=120.0)

    def import_awg2_state_archive(self, data: bytes) -> None:
        self._request(
            "POST",
            "/awg2/state/archive",
            content=data,
            timeout=awg2_client_agent_timeout_seconds(),
        )

    def apply_awg2_runtime(self) -> dict:
        return self._request("POST", "/awg2/runtime/apply", timeout=awg2_runtime_agent_timeout_seconds())

    def export_awg2_backup(self) -> bytes:
        return self._request_bytes("POST", "/awg2/backup", timeout=120.0)

    def restore_awg2_backup(self, data: bytes, archive_name: str = "az-awg2-backup.tar.gz") -> dict:
        return self._request(
            "POST",
            "/awg2/restore",
            files={"archive": (archive_name, data, "application/gzip")},
            timeout=awg2_client_agent_timeout_seconds(),
        )

    def get_awg2_obfuscation(self) -> dict:
        return self._request("GET", "/awg2/obfuscation", timeout=60.0)

    def awg2_obfuscation_regenerate(self) -> dict:
        return self._request(
            "POST",
            "/awg2/obfuscation/regenerate",
            timeout=awg2_obfuscation_agent_timeout_seconds(),
        )

    def awg2_obfuscation_apply(
        self,
        *,
        preset: str,
        template: str,
        mtu: int | None = None,
        host: str | None = None,
        fp: str | None = None,
    ) -> dict:
        payload: dict = {"preset": preset, "template": template}
        if mtu is not None:
            payload["mtu"] = mtu
        if host is not None:
            payload["host"] = host
        if fp is not None:
            payload["fp"] = fp
        return self._request(
            "POST",
            "/awg2/obfuscation/apply",
            json=payload,
            timeout=awg2_obfuscation_agent_timeout_seconds(),
        )

    def get_awg2_monitoring(self) -> dict:
        return self._request("GET", "/awg2/monitoring", timeout=60.0)

    def awg2_refresh_client_routes(self, *, dry_run: bool = False) -> dict:
        try:
            result = self._request(
                "POST",
                "/awg2/clients/routes/refresh",
                json={"dry_run": dry_run},
                timeout=awg2_client_agent_timeout_seconds(),
            )
        except HTTPException as exc:
            if exc.status_code not in {
                status.HTTP_404_NOT_FOUND,
                status.HTTP_405_METHOD_NOT_ALLOWED,
            }:
                raise
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=_AWG2_ROUTES_OLD_AGENT_DETAIL,
            ) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=_AWG2_ROUTES_OLD_AGENT_DETAIL,
            ) from exc
        if not isinstance(result, dict):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=_AWG2_ROUTES_OLD_AGENT_DETAIL,
            )
        return result

    def _iter_agent_sse(
        self,
        path: str,
        params: dict[str, str] | None = None,
        *,
        timeout: float = 660.0,
    ):
        """One agent SSE stream, with link errors classified instead of leaking httpx text.

        Deliberately bypasses the per-node slot and ``node_request_timeout_cap``: a long
        install must not block the node (see ``awg2_iter_install_stream``).
        """
        import json

        from app.services.node_link_errors import CODE_TIMEOUT, classify_request_error

        deadline = time.monotonic() + float(timeout)
        try:
            with _hold_ssh_tunnel(self.base_url), httpx.stream(
                "GET",
                f"{self.base_url}{path}",
                headers=self._headers(),
                params=params,
                timeout=httpx.Timeout(timeout, connect=NODE_CONNECT_TIMEOUT_SECONDS),
                **self._client_kwargs(),
            ) as response:
                if response.status_code >= 400:
                    detail = response.read().decode("utf-8", errors="replace")
                    yield {"event": "error", "detail": detail or f"HTTP {response.status_code}"}
                    return
                for line in response.iter_lines():
                    if time.monotonic() > deadline:
                        yield {
                            "event": "error",
                            "detail": "Таймаут потока агента узла: операция прервана",
                            "code": CODE_TIMEOUT,
                        }
                        return
                    if not line or not line.startswith("data: "):
                        continue
                    try:
                        yield json.loads(line[6:])
                    except json.JSONDecodeError:
                        continue
        except httpx.RequestError as exc:
            code, message = classify_request_error(exc, mtls_enabled=self._mtls_enabled)
            yield {"event": "error", "detail": message, "code": code}

    def awg2_iter_install_stream(
        self,
        mode: str,
        *,
        preset: str | None = None,
        template: str | None = None,
        mtu: int | None = None,
        az_port: int | None = None,
        vpn_port: int | None = None,
    ):
        params: dict[str, str] = {"mode": mode}
        if az_port is not None or vpn_port is not None:
            if mode != "install" or az_port is None or vpn_port is None:
                raise ValueError("Оба UDP-порта задаются только при первой установке")
            # Older FastAPI agents silently ignore unknown query parameters.
            if self.get_awg2_health().get("install_ports_supported") is not True:
                raise ValueError("Для выбора UDP-портов обновите агент узла")
            params.update(az_port=str(az_port), vpn_port=str(vpn_port))
        if preset is not None:
            params["preset"] = preset
        if template is not None:
            params["template"] = template
        if mtu is not None:
            params["mtu"] = str(mtu)
        yield from self._iter_agent_sse("/awg2/install/stream", params)

    def get_warper_status(self) -> dict:
        return self._request("GET", "/warper/status")

    def get_warper_doctor(self) -> list:
        data = self._request("GET", "/warper/doctor")
        return data.get("items", [])

    def warper_toggle(self) -> dict:
        return self._request("POST", "/warper/toggle")

    def get_warper_domains(self) -> list:
        data = self._request("GET", "/warper/domains")
        return data.get("domains", [])

    def get_warper_domains_bundle(self) -> dict:
        data = self._request("GET", "/warper/domains")
        lists = data.get("lists", {}) if isinstance(data, dict) else {}
        domains = data.get("domains", []) if isinstance(data, dict) else []
        user_text = data.get("user_text") if isinstance(data, dict) else None
        if not isinstance(user_text, str) or not user_text:
            user_text = build_user_domains_text_from_items(
                domains if isinstance(domains, list) else []
            )
        return {
            "domains": domains if isinstance(domains, list) else [],
            "lists": {
                "gemini": bool(lists.get("gemini")) if isinstance(lists, dict) else False,
                "chatgpt": bool(lists.get("chatgpt")) if isinstance(lists, dict) else False,
            },
            "user_text": user_text,
        }

    def add_warper_domain(self, domain: str) -> dict:
        return self._request("POST", "/warper/domains", json={"domain": domain})

    def remove_warper_domain(self, domain: str) -> dict:
        from urllib.parse import quote

        return self._request("DELETE", f"/warper/domains/{quote(domain, safe='')}")

    def set_warper_domain_list(self, name: str, *, enable: bool) -> dict:
        return self._request("POST", f"/warper/domains/lists/{name}", json={"enable": enable})

    def get_warper_user_domains_text(self) -> str:
        try:
            data = self._request("GET", "/warper/domains/text")
            return str(data.get("content", ""))
        except HTTPException as exc:
            if exc.status_code != status.HTTP_405_METHOD_NOT_ALLOWED:
                raise
        data = self._request("GET", "/warper/domains")
        user_text = data.get("user_text") if isinstance(data, dict) else None
        if isinstance(user_text, str) and user_text:
            return user_text
        domains = data.get("domains", []) if isinstance(data, dict) else []
        return build_user_domains_text_from_items(domains if isinstance(domains, list) else [])

    def save_warper_user_domains_text(self, text: str) -> dict:
        try:
            return self._request("PUT", "/warper/domains/text", json={"text": text})
        except HTTPException as exc:
            if exc.status_code != status.HTTP_405_METHOD_NOT_ALLOWED:
                raise
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Обновите node agent панели на узле — сохранение текстового файла доменов недоступно",
            ) from exc

    def get_warper_ip_ranges(self) -> list:
        data = self._request("GET", "/warper/ip-ranges")
        return data.get("ranges", [])

    def add_warper_ip_range(self, cidr: str) -> dict:
        return self._request("POST", "/warper/ip-ranges", json={"cidr": cidr})

    def remove_warper_ip_range(self, cidr: str) -> dict:
        from urllib.parse import quote

        return self._request("DELETE", f"/warper/ip-ranges/{quote(cidr, safe='')}")

    def get_warper_ip_ranges_text(self) -> str:
        try:
            data = self._request("GET", "/warper/ip-ranges/text")
            return str(data.get("content", ""))
        except HTTPException as exc:
            if exc.status_code != status.HTTP_405_METHOD_NOT_ALLOWED:
                raise
        data = self._request("GET", "/warper/ip-ranges")
        content = data.get("content") if isinstance(data, dict) else None
        if isinstance(content, str) and content:
            return content
        ranges = data.get("ranges", []) if isinstance(data, dict) else []
        return build_ip_ranges_text_from_items(ranges if isinstance(ranges, list) else [])

    def save_warper_ip_ranges_text(self, text: str) -> dict:
        try:
            return self._request("PUT", "/warper/ip-ranges/text", json={"text": text})
        except HTTPException as exc:
            if exc.status_code != status.HTTP_405_METHOD_NOT_ALLOWED:
                raise
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Обновите node agent панели на узле — сохранение текстового файла подсетей недоступно",
            ) from exc

    def set_warper_ip_route_mode(self, mode: str) -> dict:
        return self._request("POST", "/warper/ip-ranges/mode", json={"mode": mode})

    def set_warper_ip_export(self, *, enable: bool) -> dict:
        return self._request("POST", "/warper/ip-ranges/export", json={"enable": enable})

    def get_warper_traffic(self, period: str = "today") -> dict:
        return self._request("GET", "/warper/traffic", params={"period": period})

    def get_warper_logs(self, lines: int = 200) -> list:
        data = self._request("GET", "/warper/logs", params={"lines": lines})
        return data.get("lines", [])

    def get_warper_mode(self) -> dict:
        return self._request("GET", "/warper/settings/mode")

    def get_warper_settings_options(self) -> dict:
        return self._request("GET", "/warper/settings/options")

    def set_warper_mode_warp(self, key_source: str | None = None) -> dict:
        payload: dict[str, str | None] = {"key_source": key_source}
        return self._request("POST", "/warper/settings/mode/warp", json=payload)

    def _warper_agent_request(self, method: str, path: str, *, legacy_statuses: tuple[int, ...] = (), **kwargs) -> Any:
        try:
            return self._request(method, path, **kwargs)
        except HTTPException as exc:
            if exc.status_code not in {
                status.HTTP_404_NOT_FOUND,
                status.HTTP_405_METHOD_NOT_ALLOWED,
                *legacy_statuses,
            }:
                raise
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Обновите node agent панели на узле — функция AZ-WARP 1.5 недоступна",
            ) from exc

    def set_warper_mode_slave(
        self,
        host: str | None = None,
        port: int | None = None,
        key: str | None = None,
        *,
        link: str | None = None,
    ) -> dict:
        if link or key:
            self._require_warper_secret_transport()
        if link:
            return self._warper_agent_request(
                "POST",
                "/warper/settings/mode/slave",
                legacy_statuses=(status.HTTP_422_UNPROCESSABLE_ENTITY,),
                json={"link": link},
                timeout=180.0,
            )
        return self._request(
            "POST",
            "/warper/settings/mode/slave",
            json={"host": host, "port": port, "key": key},
            timeout=180.0,
        )

    def set_warper_mode_wg(self, config_path: str) -> dict:
        return self._request("POST", "/warper/settings/mode/wg", json={"config_path": config_path}, timeout=180.0)

    def set_warper_mode_vless(self, link: str) -> dict:
        self._require_warper_secret_transport()
        return self._warper_agent_request("POST", "/warper/settings/mode/vless", json={"link": link}, timeout=180.0)

    def set_warper_mode_hy2(self, link: str) -> dict:
        self._require_warper_secret_transport()
        return self._warper_agent_request("POST", "/warper/settings/mode/hy2", json={"link": link}, timeout=180.0)

    def set_warper_mode_openvpn(
        self,
        config_path: str,
        username: str | None = None,
        password: str | None = None,
    ) -> dict:
        if username or password:
            self._require_warper_secret_transport()
        return self._warper_agent_request(
            "POST",
            "/warper/settings/mode/openvpn",
            json={"config_path": config_path, "username": username, "password": password},
            timeout=180.0,
        )

    def warper_forget_ovpn_credentials(self, config_path: str) -> dict:
        return self._warper_agent_request("POST", "/warper/settings/ovpn/forget", json={"config_path": config_path})

    def set_warper_fullvpn(self, *, enable: bool) -> dict:
        return self._request("PUT", "/warper/settings/fullvpn", json={"enable": enable})

    def set_warper_autopatch(self, *, enable: bool) -> dict:
        return self._warper_agent_request("PUT", "/warper/settings/autopatch", json={"enable": enable})

    def warper_resync(self) -> dict:
        return self._warper_agent_request("POST", "/warper/resync", timeout=330.0)

    def warper_restart_kresd(self) -> dict:
        return self._warper_agent_request("POST", "/warper/kresd/restart", timeout=150.0)

    def warper_update_lists(self) -> dict:
        return self._warper_agent_request("POST", "/warper/domains/update-lists", timeout=150.0)

    def get_warper_auto_resolve(self) -> dict:
        return self._warper_agent_request("GET", "/warper/resolve")

    def set_warper_auto_resolve(self, *, enable: bool) -> dict:
        return self._warper_agent_request("PUT", "/warper/resolve", json={"enable": enable})

    def warper_resolve_sync(self, *, force: bool = False) -> dict:
        return self._warper_agent_request("POST", "/warper/resolve/sync", params={"force": force}, timeout=330.0)

    def warper_resolve_clean(self, domain: str | None = None) -> dict:
        return self._warper_agent_request("POST", "/warper/resolve/clean", json={"domain": domain}, timeout=150.0)

    def get_warper_ip_routes(self) -> list:
        data = self._warper_agent_request("GET", "/warper/ip-routes")
        return data.get("routes", []) if isinstance(data, dict) else []

    def warper_clear_ip_routes(self) -> dict:
        return self._warper_agent_request("POST", "/warper/ip-routes/clear", timeout=150.0)

    def get_warper_subnets(self) -> dict:
        data = self._warper_agent_request("GET", "/warper/subnets")
        return data.get("subnets", {}) if isinstance(data, dict) else {}

    def get_warper_singbox_status(self) -> dict:
        return self._warper_agent_request("GET", "/warper/singbox/status")

    def set_warper_subnet(self, subnet: str) -> dict:
        return self._request("PUT", "/warper/settings/subnet", json={"subnet": subnet})

    def set_warper_mtu(self, mtu: int) -> dict:
        return self._request("PUT", "/warper/settings/mtu", json={"mtu": mtu})

    def set_warper_log_level(self, level: str) -> dict:
        return self._request("PUT", "/warper/settings/log-level", json={"level": level})

    def warper_singbox_action(self, action: str) -> dict:
        timeout = 330.0 if action == "upgrade" else 180.0
        if action in {"start", "stop", "restart"}:
            return self._request("POST", f"/warper/singbox/{action}", timeout=timeout)
        return self._warper_agent_request(
            "POST",
            f"/warper/singbox/{action}",
            legacy_statuses=(status.HTTP_400_BAD_REQUEST,),
            timeout=timeout,
        )

    def warper_catalog_search(self, query: str = "") -> list:
        data = self._request("GET", "/warper/catalog/search", params={"query": query}, timeout=60.0)
        return data.get("items", []) if isinstance(data, dict) else []

    def warper_catalog_show(self, name: str) -> dict:
        from urllib.parse import quote

        return self._request("GET", f"/warper/catalog/show/{quote(name, safe='')}", timeout=90.0)

    def warper_catalog_add(self, name: str) -> dict:
        return self._request("POST", "/warper/catalog/add", json={"name": name}, timeout=180.0)

    def warper_catalog_remove(self, name: str) -> dict:
        return self._request("POST", "/warper/catalog/remove", json={"name": name}, timeout=90.0)

    def warper_catalog_update(self, name: str = "") -> dict:
        return self._request("POST", "/warper/catalog/update", params={"name": name}, timeout=300.0)

    def warper_catalog_list_installed(self) -> list:
        data = self._request("GET", "/warper/catalog/installed")
        return data.get("items", []) if isinstance(data, dict) else []

    def warper_catalog_refresh_cache(self) -> dict:
        return self._request("POST", "/warper/catalog/refresh", timeout=60.0)

    def warper_check_for_updates(self, *, force: bool = False) -> dict:
        return self._request("GET", "/warper/updates/check", params={"force": force}, timeout=30.0)

    def warper_iter_update_stream(self):
        yield from self._iter_agent_sse("/warper/updates/stream")

    def rotate_api_key(self, new_api_key: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/system/rotate-api-key",
            json={"new_api_key": new_api_key},
            timeout=30.0,
        )

    @staticmethod
    def _is_agent_restart_disconnect(detail: object) -> bool:
        msg = str(detail).lower()
        return (
            "закрыл соединение без ответа" in msg
            or "disconnected without sending a response" in msg
        )

    def _provision_mtls_request(
        self,
        bundle: MtlsProvisionBundle,
        *,
        restart: bool,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/system/provision-mtls",
            json={
                "ca_pem": bundle.ca_pem,
                "agent_cert_pem": bundle.agent_cert_pem,
                "agent_key_pem": bundle.agent_key_pem,
                "restart": restart,
            },
            timeout=120.0,
        )

    def restart_agent_after_mtls(self) -> dict[str, Any]:
        return self._request("POST", "/system/restart-agent", json={}, timeout=30.0)

    def disable_mtls(self, *, restart: bool = True) -> dict[str, Any]:
        return self._request(
            "POST",
            "/system/provision-mtls",
            json={"enabled": False, "restart": restart},
            timeout=120.0,
        )

    def provision_mtls(self, bundle: MtlsProvisionBundle) -> dict[str, Any]:
        """Write mTLS materials on the node, then restart without dropping the HTTP response."""
        result = self._provision_mtls_request(bundle, restart=False)
        if not result.get("success"):
            return result

        restart_result: dict[str, Any] | None = None
        try:
            restart_result = self.restart_agent_after_mtls()
        except HTTPException as exc:
            if exc.status_code == status.HTTP_404_NOT_FOUND:
                try:
                    self._provision_mtls_request(bundle, restart=True)
                    restart_result = {"method": "legacy", "success": True}
                except HTTPException as legacy_exc:
                    if not self._is_agent_restart_disconnect(legacy_exc.detail):
                        raise
                    restart_result = {"method": "legacy", "success": True}
            elif self._is_agent_restart_disconnect(exc.detail):
                restart_result = {"method": "in-request", "success": True}
            else:
                raise

        if restart_result is not None:
            result = {**result, "restart": restart_result}
        return result
