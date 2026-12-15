"""Lightweight AntiZapret node agent — runs on each VPN server node."""

import asyncio
import ipaddress
import io
import json
import logging
import os
import secrets
import tempfile
import threading
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Annotated

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from app.models import VpnType
from app.paths import get_cidr_list_dir
from app.services.antizapret import AntiZapretService
from app.services.atomic_file import atomic_write_text
from app.services.antizapret_backup import resolve_backup_archive
from app.services.antizapret_settings import build_schema, filter_known_keys, read_antizapret_settings, update_antizapret_settings
from app.services.cidr.service import CidrRoutingService
from app.services.file_editor import KRESD_CUSTOM_UNITS
from app.services.node_health import NODE_AGENT_VERSION, build_health_payload
from app.services.node_agent_provision import provision_mtls
from app.services.node_agent_env import node_agent_env_lock, resolve_node_agent_env_file
from app.services.node_update import (
    apply_node_update,
    check_agent_updates,
    resolve_repo_root,
    schedule_agent_restart,
)
from app.services.openvpn_management import KILL_CLIENT_NAME_PATTERN, openvpn_management_service
from app.services.openvpn_ban_hook import ensure_openvpn_ban_check
from app.services.profile_files import profile_files_batch_key
from app.services.runtime_peer_batch import CLIENTS_PER_REQUEST
from app.services.server_monitor import ServerMonitorService
from app.services.wg_runtime import block_client_runtime, unblock_client_runtime
from app.services.wg_runtime import block_clients_runtime as wg_block_clients_runtime
from app.services.awg2_runtime import (
    block_client_runtime as awg2_block_client_runtime,
    block_clients_runtime as awg2_block_clients_runtime,
    unblock_client_runtime as awg2_unblock_client_runtime,
)
from app.services.warper import WarperService, run_warper_action
from app.services.awg2 import (
    Awg2ClientNotFoundError,
    Awg2NotInstalledError,
    Awg2Service,
    is_awg2_installed,
    is_awg2_profile_path,
)
from app.config import DEFAULT_NODE_AGENT_KEY
from app.services.openvpn_buffer_guard import fetch_unit_journal, normalize_watch_unit

NODE_AGENT_API_KEY = os.environ.get("NODE_AGENT_API_KEY", DEFAULT_NODE_AGENT_KEY)
ANTIZAPRET_PATH = Path(os.environ.get("ANTIZAPRET_PATH", "/root/antizapret"))
NODE_AGENT_PORT = int(os.environ.get("NODE_AGENT_PORT", "9100"))
NODE_AGENT_MODE = os.environ.get("NODE_AGENT_MODE", "prod").strip().lower()

MAX_ARCHIVE_UPLOAD_BYTES = 512 * 1024 * 1024
_UPLOAD_CHUNK_SIZE = 1024 * 1024
logger = logging.getLogger("node_agent")


def _upload_too_large_error() -> HTTPException:
    limit_mb = MAX_ARCHIVE_UPLOAD_BYTES // (1024 * 1024)
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"Архив больше {limit_mb} МБ — загрузка отклонена",
    )


def _read_upload_bytes(archive: UploadFile) -> bytes:
    """Read an uploaded archive into memory with a cap instead of buffering it without limit."""
    archive.file.seek(0)
    data = archive.file.read(MAX_ARCHIVE_UPLOAD_BYTES + 1)
    if len(data) > MAX_ARCHIVE_UPLOAD_BYTES:
        raise _upload_too_large_error()
    return data


async def _read_request_body_limited(request: Request) -> bytes:
    """Stream a raw request body into memory with the archive cap, even without Content-Length."""
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_ARCHIVE_UPLOAD_BYTES:
        raise _upload_too_large_error()
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_ARCHIVE_UPLOAD_BYTES:
            raise _upload_too_large_error()
        data.extend(chunk)
    return bytes(data)


def _spool_upload_to_temp(archive: UploadFile, suffix: str) -> str:
    """Stream an uploaded archive to a temp file: the body never lands in agent memory whole."""
    path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            path = Path(tmp.name)
            written = 0
            archive.file.seek(0)
            while chunk := archive.file.read(_UPLOAD_CHUNK_SIZE):
                written += len(chunk)
                if written > MAX_ARCHIVE_UPLOAD_BYTES:
                    raise _upload_too_large_error()
                tmp.write(chunk)
        return str(path)
    except BaseException:
        if path is not None:
            path.unlink(missing_ok=True)
        raise


NODE_AGENT_ALLOWED_IPS = [
    ip.strip() for ip in os.environ.get("NODE_AGENT_ALLOWED_IPS", "").split(",") if ip.strip()
]
NODE_AGENT_MTLS_ENABLED = os.environ.get("NODE_AGENT_MTLS_ENABLED", "false").strip().lower() in {
    "1",
    "true",
    "yes",
}
NODE_AGENT_MTLS_SERVER_CERT = os.environ.get("NODE_AGENT_MTLS_SERVER_CERT", "/etc/adminpanelaz/mtls/agent.crt")
NODE_AGENT_MTLS_SERVER_KEY = os.environ.get("NODE_AGENT_MTLS_SERVER_KEY", "/etc/adminpanelaz/mtls/agent.key")
NODE_AGENT_MTLS_CA_CERT = os.environ.get("NODE_AGENT_MTLS_CA_CERT", "/etc/adminpanelaz/mtls/ca.crt")
NODE_AGENT_ENV_FILE = resolve_node_agent_env_file()

from app.services.security_bootstrap import api_key_strength_error, validate_node_agent_key

validate_node_agent_key(NODE_AGENT_API_KEY, production=NODE_AGENT_MODE == "prod")

service = AntiZapretService(base_path=ANTIZAPRET_PATH)
cidr_service = CidrRoutingService(ANTIZAPRET_PATH, get_cidr_list_dir())
monitor = ServerMonitorService()


@asynccontextmanager
async def _node_agent_lifespan(_: FastAPI):
    try:
        from app.services.node_agent_env import node_agent_env_targets
        from app.services.security_bootstrap import restrict_sensitive_file_permissions

        restrict_sensitive_file_permissions(
            [NODE_AGENT_ENV_FILE, *node_agent_env_targets(), Path(NODE_AGENT_MTLS_SERVER_KEY)]
        )
    except Exception:  # noqa: BLE001 - permission tightening must not prevent the agent from starting
        pass
    try:
        from app.services.systemd_refresh import migrate_stale_systemd_units_on_startup

        migrate_stale_systemd_units_on_startup(resolve_repo_root(), panel=False, node=True, proxy=True)
    except Exception:
        pass
    yield


app = FastAPI(
    title="AntiZapret Node Agent",
    version=NODE_AGENT_VERSION,
    lifespan=_node_agent_lifespan,
)


class NodeAgentIpAllowlistMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not NODE_AGENT_ALLOWED_IPS:
            return await call_next(request)
        client_ip = request.client.host if request.client else ""
        if client_ip.startswith("::ffff:"):
            client_ip = client_ip[7:]
        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError:
            # BaseHTTPMiddleware turns a raised HTTPException into 500.
            return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": "Доступ запрещён"})
        for entry in NODE_AGENT_ALLOWED_IPS:
            try:
                if "/" in entry:
                    if addr in ipaddress.ip_network(entry, strict=False):
                        return await call_next(request)
                elif addr == ipaddress.ip_address(entry):
                    return await call_next(request)
            except ValueError:
                continue
        return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": "Доступ запрещён с вашего IP"})


app.add_middleware(NodeAgentIpAllowlistMiddleware)


class NodeUpdateRequest(BaseModel):
    pass


AUTH_FAILURE_LIMIT = 10
AUTH_FAILURE_WINDOW_SECONDS = 300.0
_AUTH_FAILURES: dict[str, list[float]] = {}
_AUTH_LOCK = threading.Lock()


def _auth_failures_for(ip: str, now: float) -> list[float]:
    cutoff = now - AUTH_FAILURE_WINDOW_SECONDS
    entries = [stamp for stamp in _AUTH_FAILURES.get(ip, []) if stamp > cutoff]
    if entries:
        _AUTH_FAILURES[ip] = entries
    else:
        _AUTH_FAILURES.pop(ip, None)
    return entries


def verify_api_key(
    request: Request,
    x_node_key: str = Header(..., alias="X-Node-Key"),
) -> None:
    source_ip = request.client.host if request.client else "unknown"
    now = monotonic()
    with _AUTH_LOCK:
        failures = _auth_failures_for(source_ip, now)
        if len(failures) >= AUTH_FAILURE_LIMIT:
            retry_after = max(1, int(AUTH_FAILURE_WINDOW_SECONDS - (now - failures[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Слишком много неверных попыток API-ключа узла",
                headers={"Retry-After": str(retry_after)},
            )
    if x_node_key and secrets.compare_digest(x_node_key, NODE_AGENT_API_KEY):
        with _AUTH_LOCK:
            _AUTH_FAILURES.pop(source_ip, None)
        return
    with _AUTH_LOCK:
        failures = _auth_failures_for(source_ip, now)
        failures.append(now)
        _AUTH_FAILURES[source_ip] = failures[-AUTH_FAILURE_LIMIT:]
        locked = len(failures) >= AUTH_FAILURE_LIMIT
    if locked:
        logger.warning("Node agent API key lockout for %s after %d failures", source_ip, AUTH_FAILURE_LIMIT)
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный API-ключ узла")


class ConfigContent(BaseModel):
    content: str = ""


class DnsServersPayload(BaseModel):
    antizapret: int = Field(ge=1, le=7)
    vpn: int = Field(ge=1, le=2)


class ClientSubnetsPayload(BaseModel):
    alternative_client_ip: bool
    alternative_fake_ip: bool


class ApplyConfigPayload(BaseModel):
    # CIDR-only doall: hosts lists are not needed for routing-only changes and cost ~100 MB.
    ips_only: bool = False


class OpenVpnTuningPayload(BaseModel):
    duplicate: bool
    logs: bool


class OpenVpnMtuPayload(BaseModel):
    openvpn: int | None = Field(default=None, ge=1280, le=1420)
    wireguard: int | None = Field(default=None, ge=1280, le=1420)


class OpenVpnDcoPayload(BaseModel):
    enabled: bool


class OpenVpnProtocolsPayload(BaseModel):
    units: dict[str, bool]


class OpenVpnPatchPayload(BaseModel):
    algorithm: int = Field(ge=1, le=4)


class OpenVpnClientRequest(BaseModel):
    client_name: str = Field(min_length=1, max_length=32)
    cert_expire_days: int = Field(default=3650, ge=1, le=3650)


class WireGuardClientRequest(BaseModel):
    client_name: str = Field(min_length=1, max_length=32)


class ClientNamesRequest(BaseModel):
    client_names: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(max_length=CLIENTS_PER_REQUEST)


class Awg2ClientRequest(BaseModel):
    client_name: str = Field(min_length=1, max_length=32)
    ttl: str | None = None


class Awg2ObfuscationApplyRequest(BaseModel):
    preset: str = Field(min_length=1, max_length=32)
    template: str = Field(min_length=1, max_length=32)
    mtu: int | None = None
    host: str | None = None
    fp: str | None = None


class ProfileFilesClientRequest(BaseModel):
    client_name: str = Field(min_length=1, max_length=32)
    vpn_type: str


class ProfileFilesBatchRequest(BaseModel):
    clients: list[ProfileFilesClientRequest] = Field(default_factory=list)


class OpenVpnCertStatusRequest(BaseModel):
    # None = every OpenVPN client on this node; an empty list means «no clients».
    clients: list[str] | None = None


class PatchRemoteHostsRequest(BaseModel):
    hosts: list[str] = Field(default_factory=list)
    paths: list[str] = Field(default_factory=list)


class ProfileUploadRequest(BaseModel):
    path: str
    content: str = ""


class ServiceRestartRequest(BaseModel):
    service_name: str


class OpenVpnMultihomeRequest(BaseModel):
    enabled: bool = False
    restart_if_unchanged: bool = True


class OpenVpnJournalSampleRequest(BaseModel):
    unit: str = Field(min_length=1, max_length=128)
    window_seconds: int = Field(default=60, ge=5, le=600)


class OpenVpnKillClientRequest(BaseModel):
    unit: str = Field(min_length=1, max_length=128)
    client_name: str = Field(min_length=1, max_length=32, pattern=KILL_CLIENT_NAME_PATTERN)


class OpenVpnClientKillByIdRequest(BaseModel):
    """Disconnect one session (device) by its OpenVPN Client ID."""

    unit: str = Field(min_length=1, max_length=128)
    client_id: int = Field(ge=0, le=2_147_483_647)


class RotateApiKeyRequest(BaseModel):
    new_api_key: str = Field(min_length=24)


class ProvisionMtlsRequest(BaseModel):
    ca_pem: str = Field(min_length=64)
    agent_cert_pem: str = Field(min_length=64)
    agent_key_pem: str = Field(min_length=64)
    restart: bool = True


def _persist_api_key(new_key: str) -> None:
    global NODE_AGENT_API_KEY
    # The unit no longer carries the key: switching before the file is written could lose it on restart.
    with node_agent_env_lock(NODE_AGENT_ENV_FILE):
        existing = NODE_AGENT_ENV_FILE.read_text(encoding="utf-8") if NODE_AGENT_ENV_FILE.is_file() else ""
        lines: list[str] = []
        replaced = False
        for line in existing.splitlines():
            if line.startswith("NODE_AGENT_API_KEY="):
                lines.append(f"NODE_AGENT_API_KEY={new_key}")
                replaced = True
            else:
                lines.append(line)
        if not replaced:
            lines.append(f"NODE_AGENT_API_KEY={new_key}")
        atomic_write_text(NODE_AGENT_ENV_FILE, "\n".join(lines) + "\n")
        NODE_AGENT_API_KEY = new_key


@app.get("/health")
def health(_: None = Depends(verify_api_key)):
    payload = build_health_payload(
        service,
        agent_version=app.version,
        listen_tls=NODE_AGENT_MTLS_ENABLED,
        awg2_installed=is_awg2_installed(),
    )
    payload["status"] = "online"
    payload["timestamp"] = datetime.utcnow().isoformat()
    return payload


@app.post("/telegram/bot-api/{method}")
async def telegram_bot_api_relay(
    method: str,
    request: Request,
    x_telegram_bot_token: str = Header(..., alias="X-Telegram-Bot-Token"),
    _: None = Depends(verify_api_key),
):
    from app.services.telegram_relay import (
        TelegramRelayInputError,
        TelegramUnreachableError,
        relay_bot_api_call,
    )

    body = await request.body()
    content_type = request.headers.get("content-type", "application/json")
    try:
        return await asyncio.to_thread(relay_bot_api_call, x_telegram_bot_token, method, body, content_type)
    except TelegramRelayInputError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except TelegramUnreachableError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@app.post("/telegram/oidc/token")
async def telegram_oidc_token_relay(
    request: Request,
    x_telegram_oidc_authorization: str = Header(..., alias="X-Telegram-Oidc-Authorization"),
    _: None = Depends(verify_api_key),
):
    from app.services.telegram_relay import TelegramRelayInputError, TelegramUnreachableError, relay_oidc_token

    body = await request.body()
    try:
        return await asyncio.to_thread(relay_oidc_token, body, x_telegram_oidc_authorization)
    except TelegramRelayInputError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except TelegramUnreachableError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@app.get("/telegram/oidc/jwks")
async def telegram_oidc_jwks_relay(_: None = Depends(verify_api_key)):
    from app.services.telegram_relay import TelegramUnreachableError, relay_oidc_jwks

    try:
        return await asyncio.to_thread(relay_oidc_jwks)
    except TelegramUnreachableError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@app.get("/server-monitor/metrics")
def server_metrics(accurate: bool = False, _: None = Depends(verify_api_key)):
    return monitor.get_metrics(accurate_cpu=accurate)


@app.get("/server-monitor/bandwidth")
def server_bandwidth(
    iface: str = "eth0",
    range_key: str = "1d",
    _: None = Depends(verify_api_key),
):
    return monitor.get_bandwidth(iface, range_key)


@app.get("/server-monitor/interfaces")
def server_interfaces(_: None = Depends(verify_api_key)):
    return monitor.list_interfaces()


@app.get("/server-monitor/live-throughput")
def server_live_throughput(
    interval: float = 0.8,
    max_interfaces: int = 6,
    iface: str | None = None,
    _: None = Depends(verify_api_key),
):
    names = [iface.strip()] if iface and iface.strip() else None
    return monitor.get_live_throughput(
        interval=interval,
        max_interfaces=max_interfaces,
        interface_names=names,
    )


@app.get("/monitoring/overview")
def monitoring_overview(_: None = Depends(verify_api_key)):
    ovpn_clients, openvpn_data_source = service.parse_openvpn_status()
    return {
        "services": [s.model_dump() for s in service.get_service_status()],
        "openvpn_clients": [c.model_dump() for c in ovpn_clients],
        "wireguard_peers": [p.model_dump() for p in service.parse_wireguard_status()],
        "server_ip": service.get_server_ip(),
        "timestamp": datetime.utcnow().isoformat(),
        "openvpn_data_source": openvpn_data_source,
    }


@app.get("/openvpn/management/events")
def openvpn_management_events(_: None = Depends(verify_api_key)):
    return {
        "profiles": openvpn_management_service.collect_events(),
        "timestamp": datetime.utcnow().isoformat(),
    }


@app.get("/openvpn/management/sockets")
def openvpn_management_sockets(_: None = Depends(verify_api_key)):
    return {
        "sockets": openvpn_management_service.get_socket_status(),
        "timestamp": datetime.utcnow().isoformat(),
    }


@app.get("/server/ip")
def server_ip(_: None = Depends(verify_api_key)):
    return {"server_ip": service.get_server_ip()}


@app.post("/openvpn/management/disconnect")
def openvpn_disconnect(payload: WireGuardClientRequest, _: None = Depends(verify_api_key)):
    return openvpn_management_service.disconnect_client(payload.client_name)


@app.post("/openvpn/management/kill")
def openvpn_kill(payload: OpenVpnKillClientRequest, _: None = Depends(verify_api_key)):
    unit = normalize_watch_unit(payload.unit)
    if not unit:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Недопустимый OpenVPN unit")
    return openvpn_management_service.kill_client(unit, payload.client_name)


@app.post("/openvpn/management/client-kill")
def openvpn_client_kill(payload: OpenVpnClientKillByIdRequest, _: None = Depends(verify_api_key)):
    unit = normalize_watch_unit(payload.unit)
    if not unit:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Недопустимый OpenVPN unit")
    return openvpn_management_service.kill_client_by_id(unit, payload.client_id)


@app.get("/openvpn/management/global-stats")
def openvpn_global_stats(_: None = Depends(verify_api_key)):
    return openvpn_management_service.collect_global_stats()


@app.get("/openvpn/multihome")
def openvpn_multihome_status(_: None = Depends(verify_api_key)):
    return service.get_openvpn_multihome_status()


@app.post("/openvpn/multihome")
def openvpn_multihome_ensure(payload: OpenVpnMultihomeRequest, _: None = Depends(verify_api_key)):
    return service.ensure_openvpn_multihome(
        bool(payload.enabled), restart_if_unchanged=bool(payload.restart_if_unchanged)
    )


@app.post("/openvpn/buffer-guard/journal-sample")
def openvpn_buffer_guard_journal_sample(
    payload: OpenVpnJournalSampleRequest,
    _: None = Depends(verify_api_key),
):
    return fetch_unit_journal(payload.unit, payload.window_seconds)


@app.get("/clients/openvpn")
def list_openvpn(_: None = Depends(verify_api_key)):
    return {"clients": service.list_openvpn_clients()}


@app.post("/clients/openvpn")
def add_openvpn(payload: OpenVpnClientRequest, _: None = Depends(verify_api_key)):
    output = service.add_openvpn_client(payload.client_name, payload.cert_expire_days)
    return {"message": "OpenVPN клиент создан", "detail": output}


@app.delete("/clients/openvpn/{client_name}")
def delete_openvpn(client_name: str, _: None = Depends(verify_api_key)):
    output = service.delete_openvpn_client(client_name)
    return {"message": f"Клиент '{client_name}' удалён", "detail": output}


@app.get("/clients/wireguard")
def list_wireguard(_: None = Depends(verify_api_key)):
    return {"clients": service.list_wireguard_clients()}


@app.post("/clients/wireguard")
def add_wireguard(payload: WireGuardClientRequest, _: None = Depends(verify_api_key)):
    output = service.add_wireguard_client(payload.client_name)
    return {"message": "WG/AWG 1.5 клиент создан", "detail": output}


@app.delete("/clients/wireguard/{client_name}")
def delete_wireguard(client_name: str, _: None = Depends(verify_api_key)):
    output = service.delete_wireguard_client(client_name)
    return {"message": f"Клиент '{client_name}' удалён", "detail": output}


@app.get("/clients/amneziawg2")
def list_awg2_clients(
    tunnel: str = Query("antizapret"),
    _: None = Depends(verify_api_key),
):
    return {"clients": Awg2Service().list_clients(tunnel)}


@app.post("/clients/amneziawg2")
def add_awg2_client(payload: Awg2ClientRequest, _: None = Depends(verify_api_key)):
    try:
        output = Awg2Service().add_client(payload.client_name, ttl=payload.ttl)
        return {"message": "AWG 2.0 клиент создан", "detail": output}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@app.delete("/clients/amneziawg2/{client_name}")
def delete_awg2_client(client_name: str, _: None = Depends(verify_api_key)):
    output = Awg2Service().delete_client(client_name)
    return {"message": f"Клиент '{client_name}' удалён", "detail": output}


@app.post("/clients/wireguard/runtime/block-batch")
def block_wireguard_batch(payload: ClientNamesRequest, _: None = Depends(verify_api_key)):
    return {"results": wg_block_clients_runtime(payload.client_names)}


@app.post("/clients/amneziawg2/runtime/block-batch")
def block_awg2_batch(payload: ClientNamesRequest, _: None = Depends(verify_api_key)):
    return {"results": awg2_block_clients_runtime(payload.client_names)}


@app.post("/clients/wireguard/{client_name}/block")
def block_wireguard(client_name: str, _: None = Depends(verify_api_key)):
    return block_client_runtime(client_name)


@app.post("/clients/wireguard/{client_name}/unblock")
def unblock_wireguard(client_name: str, _: None = Depends(verify_api_key)):
    return unblock_client_runtime(client_name)


@app.post("/clients/amneziawg2/{client_name}/block")
def block_awg2(client_name: str, _: None = Depends(verify_api_key)):
    return awg2_block_client_runtime(client_name)


@app.post("/clients/amneziawg2/{client_name}/unblock")
def unblock_awg2(client_name: str, _: None = Depends(verify_api_key)):
    return awg2_unblock_client_runtime(client_name)


@app.get("/wireguard/server-config/{interface}")
def read_wireguard_server_config(interface: str, _: None = Depends(verify_api_key)):
    return {"content": service.read_wireguard_server_config(interface)}


@app.put("/wireguard/server-config/{interface}")
def write_wireguard_server_config(
    interface: str,
    payload: ConfigContent,
    _: None = Depends(verify_api_key),
):
    service.write_wireguard_server_config(interface, payload.content)
    return {"message": f"WireGuard config {interface} сохранён"}


@app.post("/wireguard/apply-runtime")
def apply_wireguard_runtime(_: None = Depends(verify_api_key)):
    return service.apply_wireguard_runtime()


@app.get("/wireguard/server-config-files")
def list_wireguard_server_config_files(_: None = Depends(verify_api_key)):
    return {"files": service.list_wireguard_server_config_files()}


@app.delete("/wireguard/server-config-file/{filename}")
def delete_wireguard_server_config_file(filename: str, _: None = Depends(verify_api_key)):
    service.delete_wireguard_server_config_file(filename)
    return {"message": f"WireGuard config {filename} удалён"}


@app.get("/openvpn/easyrsa3/export")
def export_easyrsa3(_: None = Depends(verify_api_key)):
    data = service.export_easyrsa3_archive()
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/gzip",
        headers={"Content-Disposition": 'attachment; filename="easyrsa3.tar.gz"'},
    )


@app.post("/openvpn/easyrsa3/import")
async def import_easyrsa3(
    archive: UploadFile = File(...),
    _: None = Depends(verify_api_key),
):
    content = await asyncio.to_thread(_read_upload_bytes, archive)
    await asyncio.to_thread(service.import_easyrsa3_archive, content)
    return {"message": "easyrsa3 импортирован"}


@app.get("/configs/files/{filename}")
def read_config(filename: str, _: None = Depends(verify_api_key)):
    return {"content": service.read_config_file(filename)}


@app.put("/configs/files/{filename}")
def write_config(filename: str, payload: ConfigContent, _: None = Depends(verify_api_key)):
    try:
        service.write_config_file(filename, payload.content)
    except HTTPException as exc:
        # A file this agent supports that still failed to apply is not an unknown name: 400 stays
        # for names an older allowlist rejects, 409 carries the kresd rollback text to the panel.
        if exc.status_code == status.HTTP_400_BAD_REQUEST and filename in KRESD_CUSTOM_UNITS:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc.detail)) from exc
        raise
    return {"message": f"Файл {filename} сохранён"}


@app.post("/configs/apply")
def apply_config(payload: ApplyConfigPayload | None = None, _: None = Depends(verify_api_key)):
    # Body is optional: an older panel sends no payload and gets the full doall.sh.
    ips_only = bool(payload.ips_only) if payload is not None else False
    output = service.apply_config_changes(ips_only=ips_only)
    return {"message": "Настройки применены", "detail": output}


@app.get("/configs/dns-servers")
def get_dns_servers(_: None = Depends(verify_api_key)):
    return service.get_dns_servers()


@app.put("/configs/dns-servers")
def apply_dns_servers(payload: DnsServersPayload, _: None = Depends(verify_api_key)):
    return service.apply_dns_servers(antizapret=payload.antizapret, vpn=payload.vpn)


@app.put("/configs/client-subnets")
def apply_client_subnets(payload: ClientSubnetsPayload, _: None = Depends(verify_api_key)):
    return service.apply_client_subnets(
        alternative_client_ip=payload.alternative_client_ip,
        alternative_fake_ip=payload.alternative_fake_ip,
    )


@app.get("/openvpn/tuning")
def get_openvpn_tuning(_: None = Depends(verify_api_key)):
    return service.get_openvpn_tuning()


@app.put("/openvpn/tuning")
def apply_openvpn_tuning(payload: OpenVpnTuningPayload, _: None = Depends(verify_api_key)):
    return service.apply_openvpn_tuning(duplicate=payload.duplicate, logs=payload.logs)


@app.put("/openvpn/mtu")
def apply_openvpn_mtu(payload: OpenVpnMtuPayload, _: None = Depends(verify_api_key)):
    return service.apply_mtu(openvpn_mtu=payload.openvpn, wireguard_mtu=payload.wireguard)


@app.put("/openvpn/dco")
def apply_openvpn_dco(payload: OpenVpnDcoPayload, _: None = Depends(verify_api_key)):
    return service.apply_dco(payload.enabled)


@app.put("/openvpn/protocols")
def apply_openvpn_protocols(payload: OpenVpnProtocolsPayload, _: None = Depends(verify_api_key)):
    return service.apply_protocols(payload.units)


@app.post("/openvpn/patch")
def apply_openvpn_patch(payload: OpenVpnPatchPayload, _: None = Depends(verify_api_key)):
    return service.apply_openvpn_patch(payload.algorithm)


@app.post("/configs/recreate-profiles")
def recreate_profiles(_: None = Depends(verify_api_key)):
    output = service.recreate_profiles()
    return {"message": "Профили пересозданы", "detail": output}


@app.post("/backups/antizapret")
def create_antizapret_backup(_: None = Depends(verify_api_key)):
    result = service.create_antizapret_backup()
    return {
        "message": "Бэкап AntiZapret создан",
        **result,
    }


@app.get("/backups/antizapret/download")
def download_antizapret_backup(
    name: str = Query(..., min_length=1),
    _: None = Depends(verify_api_key),
):
    candidate = resolve_backup_archive(name, [ANTIZAPRET_PATH, Path("/root")])
    if candidate is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Архив не найден")
    return FileResponse(candidate, filename=candidate.name, media_type="application/gzip")


@app.post("/backups/antizapret/restore")
async def restore_antizapret_backup(
    archive: UploadFile = File(...),
    ha_replica: bool = Query(False),
    _: None = Depends(verify_api_key),
):
    # Push full sends tens-hundreds of MB: stream to disk, never buffer the archive in RAM.
    tmp_path = await asyncio.to_thread(_spool_upload_to_temp, archive, ".tar.gz")
    try:
        if ha_replica:
            result = await asyncio.to_thread(service.restore_antizapret_backup_for_ha_replica, tmp_path)
        else:
            result = await asyncio.to_thread(service.restore_antizapret_backup, tmp_path)
    finally:
        Path(tmp_path).unlink(missing_ok=True)
    return {
        "message": "AntiZapret восстановлен из бэкапа",
        **result,
    }


@app.get("/backups/antizapret/fingerprints")
def antizapret_fingerprints(_: None = Depends(verify_api_key)):
    return {"fingerprints": service.get_antizapret_fingerprints()}


@app.get("/backups/antizapret/config-file-fingerprints")
def antizapret_config_file_fingerprints(_: None = Depends(verify_api_key)):
    from app.services.node_sync.fingerprints import CONFIG_FINGERPRINT_EXCLUDE, collect_config_file_fingerprints

    files = collect_config_file_fingerprints(
        ANTIZAPRET_PATH / "config",
        exclude_names=CONFIG_FINGERPRINT_EXCLUDE,
    )
    return {"files": files}


@app.post("/services/restart")
def restart_service(payload: ServiceRestartRequest, _: None = Depends(verify_api_key)):
    output = service.restart_service(payload.service_name)
    return {"message": f"Служба {payload.service_name} перезапущена", "detail": output}


@app.post("/reboot")
def reboot_host(_: None = Depends(verify_api_key)):
    output = service.reboot()
    return {"message": "Узел перезагружается", "detail": output}


def _parse_vpn_type(value: str) -> VpnType:
    try:
        return VpnType(value)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Неизвестный тип VPN: {value}") from None


@app.get("/profiles/files")
def profile_files(client_name: str, vpn_type: str, _: None = Depends(verify_api_key)):
    vt = _parse_vpn_type(vpn_type)
    if vt == VpnType.amneziawg2:
        return {"files": Awg2Service().get_profile_files(client_name)}
    return {"files": service.get_profile_files(client_name, vt)}


@app.post("/profiles/files/batch")
def profile_files_batch(payload: ProfileFilesBatchRequest, _: None = Depends(verify_api_key)):
    files_by_client: dict[str, list] = {}
    for item in payload.clients:
        key = profile_files_batch_key(item.client_name, item.vpn_type)
        vt = _parse_vpn_type(item.vpn_type)
        if vt == VpnType.amneziawg2:
            files_by_client[key] = Awg2Service().get_profile_files(item.client_name)
        else:
            files_by_client[key] = service.get_profile_files(item.client_name, vt)
    return {"files_by_client": files_by_client}


@app.get("/profiles/download")
def profile_download(path: str, _: None = Depends(verify_api_key)):
    if is_awg2_profile_path(path):
        return {"content": Awg2Service().read_profile_file(path)}
    return {"content": service.read_profile_file(path)}


@app.put("/profiles/upload")
def profile_upload(payload: ProfileUploadRequest, _: None = Depends(verify_api_key)):
    if is_awg2_profile_path(payload.path):
        Awg2Service().write_profile_file(payload.path, payload.content)
    else:
        service.write_profile_file(payload.path, payload.content)
    return {"message": "Профиль сохранён"}


@app.post("/profiles/openvpn/patch-remote-hosts")
def patch_openvpn_remote_hosts(payload: PatchRemoteHostsRequest, _: None = Depends(verify_api_key)):
    """Rewrite remote lines here: one request instead of read+write per profile over the link."""
    from app.services.profile_delivery import patch_remote_hosts_in_files

    return patch_remote_hosts_in_files(service, payload.hosts, payload.paths)


@app.get("/profiles/wireguard/export")
def export_wireguard_profiles(_: None = Depends(verify_api_key)):
    data = service.export_wireguard_client_profiles_archive()
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/gzip",
        headers={"Content-Disposition": 'attachment; filename="wireguard-profiles.tar.gz"'},
    )


@app.post("/profiles/wireguard/import")
async def import_wireguard_profiles(
    archive: UploadFile = File(...),
    _: None = Depends(verify_api_key),
):
    content = await asyncio.to_thread(_read_upload_bytes, archive)
    await asyncio.to_thread(service.import_wireguard_client_profiles_archive, content)
    return {"message": "Профили WG/AWG 1.5 импортированы"}


@app.get("/openvpn/easyrsa3/index")
def read_easyrsa_index(_: None = Depends(verify_api_key)):
    return {"content": service.read_easyrsa_index()}


@app.get("/openvpn/certs/expiry")
def openvpn_cert_expiry(_: None = Depends(verify_api_key)):
    """Batch CN → notAfter map from EasyRSA index.txt (one round-trip for the panel)."""
    return {"expires_by_cn": service.get_openvpn_cert_expiry_map()}


@app.post("/openvpn/certs/status")
def openvpn_cert_status(payload: OpenVpnCertStatusRequest | None = None, _: None = Depends(verify_api_key)):
    """Serial and notAfter of every profile, extracted on this node.

    The panel validates the certificate of each .ovpn without downloading it: one request
    per node instead of one per client plus one per profile file.
    """
    from app.services.openvpn_pki import collect_profile_cert_statuses, profile_cert_status_payload

    clients = payload.clients if payload is not None else None
    return {"profiles": profile_cert_status_payload(collect_profile_cert_statuses(service, clients))}


@app.get("/profiles/openvpn/export")
def export_openvpn_profiles(_: None = Depends(verify_api_key)):
    data = service.export_openvpn_client_profiles_archive()
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/gzip",
        headers={"Content-Disposition": 'attachment; filename="openvpn-profiles.tar.gz"'},
    )


@app.post("/profiles/openvpn/import")
async def import_openvpn_profiles(
    archive: UploadFile = File(...),
    _: None = Depends(verify_api_key),
):
    content = await asyncio.to_thread(_read_upload_bytes, archive)
    await asyncio.to_thread(service.import_openvpn_client_profiles_archive, content)
    return {"message": "Профили OpenVPN импортированы"}


@app.get("/routing/overview")
def routing_overview(_: None = Depends(verify_api_key)):
    return cidr_service.get_overview()


@app.get("/routing/providers/{filename}")
def routing_provider_get(filename: str, _: None = Depends(verify_api_key)):
    return cidr_service.get_provider_content(filename)


@app.put("/routing/providers/{filename}")
def routing_provider_put(filename: str, payload: ConfigContent, _: None = Depends(verify_api_key)):
    return cidr_service.save_provider_content(filename, payload.content)


@app.post("/routing/providers/{filename}/enabled")
def routing_provider_enabled(filename: str, payload: dict, _: None = Depends(verify_api_key)):
    return cidr_service.set_provider_enabled(filename, bool(payload.get("enabled", False)))


@app.post("/routing/sync")
def routing_sync(_: None = Depends(verify_api_key)):
    return cidr_service.sync_providers()


@app.get("/routing/files/{file_key}")
def routing_file_get(file_key: str, _: None = Depends(verify_api_key)):
    return cidr_service.read_route_file(file_key)


@app.put("/routing/files/{file_key}")
def routing_file_put(file_key: str, payload: ConfigContent, _: None = Depends(verify_api_key)):
    return cidr_service.write_route_file(file_key, payload.content)


@app.get("/routing/results")
def routing_results(_: None = Depends(verify_api_key)):
    return cidr_service.get_result_files()


@app.get("/routing/results/{key}")
def routing_result_content(key: str, _: None = Depends(verify_api_key)):
    return cidr_service.get_result_content(key)


@app.get("/routing/antizapret-settings")
def routing_antizapret_settings_get(_: None = Depends(verify_api_key)):
    settings_data = read_antizapret_settings(ANTIZAPRET_PATH / "setup")
    return {"settings": settings_data, "schema": build_schema()}


@app.put("/routing/antizapret-settings")
def routing_antizapret_settings_put(payload: dict, _: None = Depends(verify_api_key)):
    try:
        return update_antizapret_settings(ANTIZAPRET_PATH / "setup", filter_known_keys(payload))
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Нет прав на запись") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


class WarperDomainRequest(BaseModel):
    domain: str = Field(..., min_length=1)


class WarperDomainsBulkRequest(BaseModel):
    domains: list[str] = Field(default_factory=list)


class WarperDomainListRequest(BaseModel):
    enable: bool


class WarperIpRangeRequest(BaseModel):
    cidr: str = Field(..., min_length=1)


class WarperIpRangeModeRequest(BaseModel):
    mode: str = Field(..., min_length=1)


class WarperIpExportRequest(BaseModel):
    enable: bool


class WarperMtuRequest(BaseModel):
    mtu: int = Field(..., ge=1280, le=1500)


class WarperLogLevelRequest(BaseModel):
    level: str = Field(..., min_length=1)


class WarperTextSaveRequest(BaseModel):
    text: str = ""


class WarperModeWarpRequest(BaseModel):
    key_source: str | None = None


class WarperModeSlaveRequest(BaseModel):
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    key: str | None = None
    link: str | None = None


class WarperModeWgRequest(BaseModel):
    config_path: str = Field(..., min_length=1)


class WarperModeLinkRequest(BaseModel):
    link: str = Field(..., min_length=1)


class WarperModeOpenVpnRequest(BaseModel):
    config_path: str = Field(..., min_length=1)
    username: str | None = None
    password: str | None = None


class WarperOvpnForgetRequest(BaseModel):
    config_path: str = Field(..., min_length=1)


class WarperResolveCleanRequest(BaseModel):
    domain: str | None = None


class WarperFullVpnRequest(BaseModel):
    enable: bool


class WarperSubnetRequest(BaseModel):
    subnet: str = Field(..., min_length=1)


class WarperCatalogNameRequest(BaseModel):
    name: str = Field(..., min_length=1)


@app.get("/warper/health")
def warper_health(_: None = Depends(verify_api_key)):
    return run_warper_action("health")


@app.get("/awg2/health")
def awg2_health(_: None = Depends(verify_api_key)):
    return Awg2Service().get_health()


@app.get("/awg2/status")
def awg2_status(_: None = Depends(verify_api_key)):
    try:
        return Awg2Service().get_status()
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@app.post("/awg2/backup")
def awg2_backup(_: None = Depends(verify_api_key)):
    try:
        return Response(
            content=Awg2Service().export_narrow_backup(),
            media_type="application/gzip",
            headers={"Content-Disposition": 'attachment; filename="az-awg2-backup.tar.gz"'},
        )
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


def _restore_awg2_backup(data: bytes) -> dict:
    awg2 = Awg2Service()
    awg2.import_narrow_backup(data)
    return awg2.apply_runtime()


@app.post("/awg2/restore")
async def awg2_restore(archive: UploadFile = File(...), _: None = Depends(verify_api_key)):
    data = await asyncio.to_thread(_read_upload_bytes, archive)
    try:
        return await asyncio.to_thread(_restore_awg2_backup, data)
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@app.get("/awg2/state/archive")
def awg2_export_archive(_: None = Depends(verify_api_key)):
    try:
        return Response(content=Awg2Service().export_state_archive(), media_type="application/gzip")
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@app.post("/awg2/state/archive")
async def awg2_import_archive(request: Request, _: None = Depends(verify_api_key)):
    try:
        data = await _read_request_body_limited(request)
        await asyncio.to_thread(Awg2Service().import_state_archive, data)
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"success": True}


@app.post("/awg2/runtime/apply")
def awg2_apply_runtime(_: None = Depends(verify_api_key)):
    try:
        return Awg2Service().apply_runtime()
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@app.post("/awg2/expire-check")
def awg2_expire_check(_: None = Depends(verify_api_key)):
    try:
        output = Awg2Service().expire_check()
        return {"message": "AWG2 expiry check completed", "detail": output}
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@app.get("/awg2/expiry")
def awg2_expiry(_: None = Depends(verify_api_key)):
    expiry = Awg2Service().read_expiry_map()
    return {"expiry": {name: value.isoformat() for name, value in expiry.items()}}


@app.get("/awg2/obfuscation")
def awg2_get_obfuscation(_: None = Depends(verify_api_key)):
    try:
        return Awg2Service().get_obfuscation()
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@app.post("/awg2/obfuscation/regenerate")
def awg2_regenerate_obfuscation(_: None = Depends(verify_api_key)):
    try:
        return Awg2Service().regenerate_obfuscation()
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@app.post("/awg2/obfuscation/apply")
def awg2_apply_obfuscation(payload: Awg2ObfuscationApplyRequest, _: None = Depends(verify_api_key)):
    try:
        return Awg2Service().apply_obfuscation(
            preset=payload.preset,
            template=payload.template,
            mtu=payload.mtu,
            host=payload.host,
            fp=payload.fp,
        )
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@app.get("/awg2/monitoring")
def awg2_get_monitoring(_: None = Depends(verify_api_key)):
    try:
        return Awg2Service().get_monitoring()
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@app.get("/awg2/clients/{client_name}/stats")
def awg2_get_client_stats(client_name: str, _: None = Depends(verify_api_key)):
    try:
        return Awg2Service().get_client_stats(client_name)
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Awg2ClientNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@app.get("/awg2/install/stream")
def awg2_install_stream(
    mode: str = Query(..., pattern="^(install|update)$"),
    preset: str | None = Query(None),
    template: str | None = Query(None),
    mtu: int | None = Query(None),
    _: None = Depends(verify_api_key),
):
    def event_generator():
        service = Awg2Service()
        for event in service.iter_install_stream_events(
            mode,
            preset=preset,
            template=template,
            mtu=mtu,
        ):
            yield f"data: {json.dumps(event, default=str)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/warper/status")
def warper_status(_: None = Depends(verify_api_key)):
    return run_warper_action("status")


@app.get("/warper/doctor")
def warper_doctor(_: None = Depends(verify_api_key)):
    return {"items": run_warper_action("doctor")}


@app.post("/warper/toggle")
def warper_toggle(_: None = Depends(verify_api_key)):
    return run_warper_action("toggle")


@app.get("/warper/domains")
def warper_domains_list(_: None = Depends(verify_api_key)):
    return run_warper_action("domains_bundle")


@app.get("/warper/domains/text")
def warper_domains_text_get(_: None = Depends(verify_api_key)):
    return {"content": run_warper_action("get_user_domains_text")}


@app.put("/warper/domains/text")
def warper_domains_text_save(payload: WarperTextSaveRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("save_user_domains_text", text=payload.text)


@app.post("/warper/domains")
def warper_domains_add(payload: WarperDomainRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("add_domain", domain=payload.domain)


@app.delete("/warper/domains/{domain:path}")
def warper_domains_remove(domain: str, _: None = Depends(verify_api_key)):
    return run_warper_action("remove_domain", domain=domain)


@app.post("/warper/domains/sync")
def warper_domains_sync(_: None = Depends(verify_api_key)):
    return run_warper_action("sync_domains")


@app.post("/warper/domains/bulk")
def warper_domains_bulk(payload: WarperDomainsBulkRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("add_domains_bulk", domains=payload.domains)


@app.post("/warper/domains/lists/{name}")
def warper_domains_list_toggle(name: str, payload: WarperDomainListRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_domain_list", name=name, enable=payload.enable)


@app.get("/warper/ip-ranges")
def warper_ip_ranges_list(_: None = Depends(verify_api_key)):
    return {
        "ranges": run_warper_action("list_ip_ranges"),
        "content": run_warper_action("get_ip_ranges_text"),
    }


@app.get("/warper/ip-ranges/text")
def warper_ip_ranges_text_get(_: None = Depends(verify_api_key)):
    return {"content": run_warper_action("get_ip_ranges_text")}


@app.put("/warper/ip-ranges/text")
def warper_ip_ranges_text_save(payload: WarperTextSaveRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("save_ip_ranges_text", text=payload.text)


@app.post("/warper/ip-ranges")
def warper_ip_ranges_add(payload: WarperIpRangeRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("add_ip_range", cidr=payload.cidr)


@app.delete("/warper/ip-ranges/{cidr:path}")
def warper_ip_ranges_remove(cidr: str, _: None = Depends(verify_api_key)):
    return run_warper_action("remove_ip_range", cidr=cidr)


@app.post("/warper/ip-ranges/sync")
def warper_ip_ranges_sync(_: None = Depends(verify_api_key)):
    return run_warper_action("sync_ip_ranges")


@app.post("/warper/ip-ranges/mode")
def warper_ip_ranges_mode(payload: WarperIpRangeModeRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_ip_route_mode", mode=payload.mode)


@app.post("/warper/ip-ranges/export")
def warper_ip_ranges_export(payload: WarperIpExportRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_ip_export", enable=payload.enable)


@app.get("/warper/traffic")
def warper_traffic(period: str = "today", _: None = Depends(verify_api_key)):
    return run_warper_action("get_traffic", period=period)


@app.get("/warper/logs")
def warper_logs(lines: int = 200, _: None = Depends(verify_api_key)):
    return {"lines": run_warper_action("get_logs", lines=lines)}


@app.get("/warper/settings/mode")
def warper_settings_mode(_: None = Depends(verify_api_key)):
    return run_warper_action("get_mode")


@app.get("/warper/settings/options")
def warper_settings_options(_: None = Depends(verify_api_key)):
    return {
        "warp_keys": run_warper_action("list_warp_keys"),
        "warp_key_items": run_warper_action("list_warp_key_items"),
        "wg_configs": run_warper_action("list_wg_configs"),
        "ovpn_configs": run_warper_action("list_ovpn_configs"),
    }


@app.post("/warper/settings/mode/warp")
def warper_settings_mode_warp(payload: WarperModeWarpRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_mode_warp", key_source=payload.key_source)


@app.post("/warper/settings/mode/slave")
def warper_settings_mode_slave(payload: WarperModeSlaveRequest, _: None = Depends(verify_api_key)):
    return run_warper_action(
        "set_mode_slave",
        host=payload.host,
        port=payload.port,
        key=payload.key,
        link=payload.link,
    )


@app.post("/warper/settings/mode/wg")
def warper_settings_mode_wg(payload: WarperModeWgRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_mode_wg", config_path=payload.config_path)


@app.post("/warper/settings/mode/vless")
def warper_settings_mode_vless(payload: WarperModeLinkRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_mode_vless", link=payload.link)


@app.post("/warper/settings/mode/hy2")
def warper_settings_mode_hy2(payload: WarperModeLinkRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_mode_hy2", link=payload.link)


@app.post("/warper/settings/mode/openvpn")
def warper_settings_mode_openvpn(payload: WarperModeOpenVpnRequest, _: None = Depends(verify_api_key)):
    return run_warper_action(
        "set_mode_openvpn",
        config_path=payload.config_path,
        username=payload.username,
        password=payload.password,
    )


@app.post("/warper/settings/ovpn/forget")
def warper_settings_ovpn_forget(payload: WarperOvpnForgetRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("forget_ovpn_credentials", config_path=payload.config_path)


@app.put("/warper/settings/fullvpn")
def warper_settings_fullvpn(payload: WarperFullVpnRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_fullvpn", enable=payload.enable)


@app.put("/warper/settings/autopatch")
def warper_settings_autopatch(payload: WarperFullVpnRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_autopatch", enable=payload.enable)


@app.post("/warper/resync")
def warper_resync(_: None = Depends(verify_api_key)):
    return run_warper_action("resync")


@app.post("/warper/kresd/restart")
def warper_kresd_restart(_: None = Depends(verify_api_key)):
    return run_warper_action("restart_kresd")


@app.post("/warper/domains/update-lists")
def warper_domains_update_lists(_: None = Depends(verify_api_key)):
    return run_warper_action("update_lists")


@app.get("/warper/resolve")
def warper_resolve_get(_: None = Depends(verify_api_key)):
    return run_warper_action("get_auto_resolve")


@app.put("/warper/resolve")
def warper_resolve_set(payload: WarperFullVpnRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_auto_resolve", enable=payload.enable)


@app.post("/warper/resolve/sync")
def warper_resolve_sync(force: bool = False, _: None = Depends(verify_api_key)):
    return run_warper_action("resolve_sync", force=force)


@app.post("/warper/resolve/clean")
def warper_resolve_clean(payload: WarperResolveCleanRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("resolve_clean", domain=payload.domain)


@app.get("/warper/ip-routes")
def warper_ip_routes(_: None = Depends(verify_api_key)):
    return {"routes": run_warper_action("list_ip_routes")}


@app.post("/warper/ip-routes/clear")
def warper_ip_routes_clear(_: None = Depends(verify_api_key)):
    return run_warper_action("clear_ip_routes")


@app.get("/warper/subnets")
def warper_subnets(_: None = Depends(verify_api_key)):
    return {"subnets": run_warper_action("get_subnets")}


@app.get("/warper/singbox/status")
def warper_singbox_status(_: None = Depends(verify_api_key)):
    return run_warper_action("singbox_status")


@app.put("/warper/settings/subnet")
def warper_settings_subnet(payload: WarperSubnetRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_subnet", subnet=payload.subnet)


@app.put("/warper/settings/mtu")
def warper_settings_mtu(payload: WarperMtuRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_mtu", mtu=payload.mtu)


@app.put("/warper/settings/log-level")
def warper_settings_log_level(payload: WarperLogLevelRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_log_level", level=payload.level)


@app.post("/warper/singbox/{action}")
def warper_singbox_action(action: str, _: None = Depends(verify_api_key)):
    return run_warper_action("singbox_action", action=action)


@app.get("/warper/catalog/search")
def warper_catalog_search(query: str = "", _: None = Depends(verify_api_key)):
    return {"items": run_warper_action("catalog_search", query=query)}


@app.get("/warper/catalog/installed")
def warper_catalog_installed(_: None = Depends(verify_api_key)):
    return {"items": run_warper_action("catalog_list_installed")}


@app.get("/warper/catalog/show/{name}")
def warper_catalog_show(name: str, _: None = Depends(verify_api_key)):
    return run_warper_action("catalog_show", name=name)


@app.post("/warper/catalog/add")
def warper_catalog_add(payload: WarperCatalogNameRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("catalog_add", name=payload.name)


@app.post("/warper/catalog/remove")
def warper_catalog_remove(payload: WarperCatalogNameRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("catalog_remove", name=payload.name)


@app.post("/warper/catalog/update")
def warper_catalog_update(name: str = "", _: None = Depends(verify_api_key)):
    return run_warper_action("catalog_update", name=name)


@app.post("/warper/catalog/refresh")
def warper_catalog_refresh(_: None = Depends(verify_api_key)):
    return run_warper_action("catalog_refresh_cache")


@app.get("/warper/updates/check")
def warper_updates_check(force: bool = False, _: None = Depends(verify_api_key)):
    return run_warper_action("check_for_updates", force=force)


@app.post("/warper/updates/apply")
def warper_updates_apply(timeout: int = Query(600, ge=60, le=900), _: None = Depends(verify_api_key)):
    return run_warper_action("apply_update", timeout=timeout)


@app.get("/warper/updates/stream")
def warper_updates_stream(_: None = Depends(verify_api_key)):
    def event_generator():
        service = WarperService()
        for event in service.iter_update_stream_events():
            yield f"data: {json.dumps(event, default=str)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/system/updates")
def system_updates(_: None = Depends(verify_api_key)):
    return check_agent_updates(repo_root=resolve_repo_root())


@app.post("/system/ensure-openvpn-ban-check")
def system_ensure_openvpn_ban_check(_: None = Depends(verify_api_key)):
    return ensure_openvpn_ban_check(ANTIZAPRET_PATH)


@app.post("/system/rotate-api-key")
def rotate_api_key(
    payload: RotateApiKeyRequest,
    request: Request,
    _: None = Depends(verify_api_key),
):
    if NODE_AGENT_MODE == "prod":
        problem = api_key_strength_error(payload.new_api_key)
        if problem:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Недопустимый новый API-ключ узла: {problem}",
            )
    try:
        _persist_api_key(payload.new_api_key)
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Не удалось записать новый API-ключ в {NODE_AGENT_ENV_FILE}: {exc}. Ключ не изменён.",
        ) from exc
    source_ip = request.client.host if request.client else "unknown"
    logger.info("API-ключ узла изменён через /system/rotate-api-key (источник %s)", source_ip)
    return {"message": "API-ключ обновлён", "success": True}


@app.post("/system/restart-agent")
def system_restart_agent(_: None = Depends(verify_api_key)):
    repo_root = resolve_repo_root()
    if repo_root is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Репозиторий node agent не найден для перезапуска",
        )
    schedule_agent_restart(repo_root)
    return {
        "success": True,
        "message": "Перезапуск node agent запланирован",
        "restarting": True,
    }


@app.post("/system/provision-mtls")
def system_provision_mtls(payload: ProvisionMtlsRequest, _: None = Depends(verify_api_key)):
    try:
        result = provision_mtls(
            ca_pem=payload.ca_pem,
            agent_cert_pem=payload.agent_cert_pem,
            agent_key_pem=payload.agent_key_pem,
            restart=payload.restart,
            repo_root=resolve_repo_root(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not result["success"]:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=result.get("message", "Ошибка provision mTLS"),
        )
    return result


@app.post("/system/update")
def system_update(_payload: NodeUpdateRequest, _: None = Depends(verify_api_key)):
    result = apply_node_update(
        agent_version=app.version,
        repo_root=resolve_repo_root(),
    )
    if not result["success"]:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="; ".join(result.get("errors") or [result.get("message", "Ошибка обновления")]),
        )
    return result


def _uvicorn_ssl_kwargs() -> dict:
    if not NODE_AGENT_MTLS_ENABLED:
        return {}
    cert = Path(NODE_AGENT_MTLS_SERVER_CERT)
    key = Path(NODE_AGENT_MTLS_SERVER_KEY)
    ca = Path(NODE_AGENT_MTLS_CA_CERT)
    missing = [str(p) for p in (cert, key, ca) if not p.is_file()]
    if missing:
        # Falling back to plain HTTP would expose the API key and agent API without TLS.
        raise SystemExit(
            "node agent: mTLS включён (NODE_AGENT_MTLS_ENABLED=true), сертификатов нет: "
            + ", ".join(missing)
            + ". Агент не запущен: верните файлы в /etc/adminpanelaz/mtls "
            "или выключите mTLS в backend/node_agent.env."
        )
    return {
        "ssl_certfile": str(cert),
        "ssl_keyfile": str(key),
        "ssl_ca_certs": str(ca),
        "ssl_cert_reqs": 2,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=NODE_AGENT_PORT,
        reload=False,
        **_uvicorn_ssl_kwargs(),
    )
