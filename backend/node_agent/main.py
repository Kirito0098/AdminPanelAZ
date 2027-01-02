"""Lightweight AntiZapret node agent — runs on each VPN server node."""

import asyncio
import fcntl
import functools
import io
import ipaddress
import json
import logging
import os
import secrets
import signal
import subprocess
import tempfile
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import DEFAULT_NODE_AGENT_KEY
from app.models import VpnType
from app.paths import get_cidr_list_dir
from app.services import awg2 as awg2_lib
from app.services import awg2_routes, node_update
from app.services.antizapret import AntiZapretService
from app.services.antizapret_backup import resolve_backup_archive
from app.services.antizapret_settings import (
    build_schema,
    filter_known_keys,
    read_antizapret_settings,
    update_antizapret_settings,
)
from app.services.async_iter import iterate_in_thread
from app.services.atomic_file import atomic_write_text
from app.services.awg2 import (
    Awg2ClientNotFoundError,
    Awg2NotInstalledError,
    Awg2Service,
    is_awg2_installed,
    is_awg2_profile_path,
)
from app.services.awg2_runtime import block_client_runtime as awg2_block_client_runtime
from app.services.awg2_runtime import block_clients_runtime as awg2_block_clients_runtime
from app.services.awg2_runtime import unblock_client_runtime as awg2_unblock_client_runtime
from app.services.cidr.service import CidrRoutingService
from app.services.file_editor import KRESD_CUSTOM_UNITS
from app.services.kresd_dns_choice import ResolverChoice
from app.services.node_agent_env import node_agent_env_lock, resolve_node_agent_env_file
from app.services.node_agent_provision import disable_mtls_provision, provision_mtls
from app.services.node_health import NODE_AGENT_VERSION, build_health_payload
from app.services.node_update import (
    apply_node_update,
    check_agent_updates,
    remember_running_commit,
    resolve_repo_root,
    schedule_agent_restart,
)
from app.services.openvpn_ban_hook import ensure_openvpn_ban_check
from app.services.openvpn_buffer_guard import fetch_unit_journal, normalize_watch_unit
from app.services.openvpn_management import KILL_CLIENT_NAME_PATTERN, openvpn_management_service
from app.services.profile_files import profile_files_batch_key
from app.services.runtime_peer_batch import CLIENTS_PER_REQUEST
from app.services.server_monitor import ServerMonitorService
from app.services.warper import WarperService, is_update_pending, run_warper_action
from app.services.warper_requests import check_exit_request
from app.services.wg_runtime import block_client_runtime, unblock_client_runtime
from app.services.wg_runtime import block_clients_runtime as wg_block_clients_runtime
from node_agent import archive_import as archive_import_lib

NODE_AGENT_API_KEY = os.environ.get("NODE_AGENT_API_KEY", DEFAULT_NODE_AGENT_KEY)
ANTIZAPRET_PATH = Path(os.environ.get("ANTIZAPRET_PATH", "/root/antizapret"))
NODE_AGENT_PORT = int(os.environ.get("NODE_AGENT_PORT", "9100"))
NODE_AGENT_MODE = os.environ.get("NODE_AGENT_MODE", "prod").strip().lower()

MAX_ARCHIVE_UPLOAD_BYTES = 512 * 1024 * 1024
_UPLOAD_CHUNK_SIZE = 1024 * 1024
SSE_STREAM_DEADLINE_SECONDS = 600.0
SSE_POLL_INTERVAL_SECONDS = 1.0
logger = logging.getLogger("node_agent")

_MUTATION_LOCK = threading.RLock()
_mutation_lock_depth = 0
_mutation_lock_handle = None
# The panel drops a client block after 30 s; a command started later would run behind its back.
MUTATION_LOCK_WAIT_SECONDS = 20.0
# A hung operation must not forbid the restart forever.
RESTART_LOCK_WAIT_SECONDS = 30 * 60.0
_WARPER_UPDATE_LOCK = threading.Lock()


def _mutation_lock_path() -> Path | None:
    raw = os.environ.get("NODE_AGENT_STATE_DIR", "").strip()
    if not raw:
        return None
    return Path(raw) / "agent-mutations.lock"


def _node_busy_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Узел занят другой операцией, команда не выполнена — повторите через минуту",
    )


def _flock_until(handle, deadline: float) -> None:
    while True:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                handle.close()
                raise _node_busy_error() from None
            time.sleep(0.1)


@contextmanager
def _agent_mutation_lock(wait_seconds: float | None = None):
    global _mutation_lock_depth, _mutation_lock_handle
    wait_seconds = MUTATION_LOCK_WAIT_SECONDS if wait_seconds is None else wait_seconds
    deadline = time.monotonic() + wait_seconds
    if not _MUTATION_LOCK.acquire(timeout=wait_seconds):
        raise _node_busy_error()
    try:
        if _mutation_lock_depth == 0:
            lock_path = _mutation_lock_path()
            if lock_path is not None:
                handle = None
                try:
                    lock_path.parent.mkdir(parents=True, exist_ok=True)
                    handle = lock_path.open("a+", encoding="utf-8")
                    _flock_until(handle, deadline)
                    _mutation_lock_handle = handle
                except OSError:
                    if handle is not None:
                        handle.close()
                    logger.warning("node agent: cannot lock %s", lock_path, exc_info=True)
                    _mutation_lock_handle = None
        _mutation_lock_depth += 1
        try:
            yield
        finally:
            _mutation_lock_depth -= 1
            if _mutation_lock_depth == 0 and _mutation_lock_handle is not None:
                handle = _mutation_lock_handle
                _mutation_lock_handle = None
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                finally:
                    handle.close()
    finally:
        _MUTATION_LOCK.release()


@contextmanager
def _restart_guard():
    """Hold the operation lock until systemd stops the agent."""
    lock = _agent_mutation_lock(RESTART_LOCK_WAIT_SECONDS)
    try:
        lock.__enter__()
    except HTTPException:
        logger.warning("node agent: restarting although an operation still holds the lock")
        yield
        return
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


node_update.agent_restart_guard = _restart_guard


def _run_mutation(fn, *args, **kwargs):
    with _agent_mutation_lock():
        return fn(*args, **kwargs)


def _serialized_mutation(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return _run_mutation(fn, *args, **kwargs)

    return wrapper


def _terminate_process_group(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            pass
    stdout = getattr(proc, "stdout", None)
    if stdout is not None:
        try:
            stdout.close()
        except OSError:
            pass


def _start_stdout_pump(proc: subprocess.Popen, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue) -> None:
    def pump() -> None:
        stdout = proc.stdout
        if stdout is None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, None)
            except RuntimeError:
                pass
            return
        try:
            for line in iter(stdout.readline, ""):
                try:
                    loop.call_soon_threadsafe(queue.put_nowait, line)
                except RuntimeError:
                    return
        except (OSError, ValueError):
            pass
        finally:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, None)
            except RuntimeError:
                pass

    threading.Thread(target=pump, name="node-agent-sse-reader", daemon=True).start()


async def _iter_process_sse_events(
    request: Request,
    proc: subprocess.Popen,
    *,
    timeout_detail: str,
    done_extra=None,
):
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str | None] = asyncio.Queue()
    _start_stdout_pump(proc, loop, queue)
    deadline = loop.time() + float(SSE_STREAM_DEADLINE_SECONDS)
    while True:
        if await request.is_disconnected():
            return
        remaining = deadline - loop.time()
        if remaining <= 0:
            yield {"event": "error", "detail": timeout_detail}
            return
        try:
            item = await asyncio.wait_for(
                queue.get(), timeout=min(remaining, SSE_POLL_INTERVAL_SECONDS)
            )
        except asyncio.TimeoutError:
            continue
        if item is None:
            break
        yield {"event": "log", "line": item.rstrip("\n")}
    remaining = deadline - loop.time()
    if remaining <= 0:
        yield {"event": "error", "detail": timeout_detail}
        return
    try:
        return_code = await asyncio.to_thread(proc.wait, remaining)
    except subprocess.TimeoutExpired:
        yield {"event": "error", "detail": timeout_detail}
        return
    done: dict[str, object] = {
        "event": "done",
        "return_code": return_code,
        "success": return_code == 0,
    }
    if done_extra is not None:
        try:
            extra = await asyncio.to_thread(done_extra, return_code)
        except Exception as exc:  # noqa: BLE001 - stream must report finish errors instead of dropping the SSE connection
            yield {"event": "error", "detail": f"Ошибка завершения операции: {exc}"}
            return
        if extra:
            done.update(extra)
    yield done


def _upload_too_large_error() -> HTTPException:
    limit_mb = MAX_ARCHIVE_UPLOAD_BYTES // (1024 * 1024)
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"Архив больше {limit_mb} МБ — загрузка отклонена",
    )


async def _spool_request_body_to_temp(request: Request, suffix: str) -> str:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_ARCHIVE_UPLOAD_BYTES:
        raise _upload_too_large_error()
    path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            path = Path(tmp.name)
            written = 0
            async for chunk in request.stream():
                written += len(chunk)
                if written > MAX_ARCHIVE_UPLOAD_BYTES:
                    raise _upload_too_large_error()
                await asyncio.to_thread(tmp.write, chunk)
        return str(path)
    except BaseException:
        if path is not None:
            path.unlink(missing_ok=True)
        raise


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
    remember_running_commit(resolve_repo_root())
    try:
        from app.services.systemd_refresh import migrate_stale_systemd_units_on_startup

        migrate_stale_systemd_units_on_startup(resolve_repo_root(), panel=False, node=True, proxy=True)
    except Exception:  # noqa: BLE001 - optional unit refresh must not block agent startup
        logger.warning("Node agent started without refreshing systemd units")
    yield


app = FastAPI(
    title="AntiZapret Node Agent",
    version=NODE_AGENT_VERSION,
    lifespan=_node_agent_lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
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
    if x_node_key and secrets.compare_digest(
        x_node_key.encode("utf-8"), NODE_AGENT_API_KEY.encode("utf-8")
    ):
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


class DnsServersPayload(ResolverChoice):
    expected_revision: str | None = None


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


class OpenVpnSupersededCertsRequest(BaseModel):
    client_name: str = Field(min_length=1, max_length=32)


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


class Awg2RoutesRefreshRequest(BaseModel):
    dry_run: bool = False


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
    enabled: Literal[True] = True
    ca_pem: str = Field(min_length=64)
    agent_cert_pem: str = Field(min_length=64)
    agent_key_pem: str = Field(min_length=64)
    restart: bool = True


class ProvisionMtlsDisableRequest(BaseModel):
    enabled: Literal[False]
    restart: bool = True


ProvisionMtlsPayload = ProvisionMtlsRequest | ProvisionMtlsDisableRequest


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


@app.get("/telegram/file")
async def telegram_file_relay(
    file_path: str = Query(..., min_length=1, max_length=256),
    x_telegram_bot_token: str = Header(..., alias="X-Telegram-Bot-Token"),
    _: None = Depends(verify_api_key),
):
    from app.services.telegram_relay import (
        MAX_RELAY_FILE_BYTES,
        TelegramRelayInputError,
        TelegramUnreachableError,
        relay_bot_api_file,
    )

    try:
        result = await asyncio.to_thread(
            relay_bot_api_file, x_telegram_bot_token, file_path, max_bytes=MAX_RELAY_FILE_BYTES
        )
    except TelegramRelayInputError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except TelegramUnreachableError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    if result["status"] >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Telegram вернул HTTP {result['status']} на скачивание файла",
        )
    return Response(
        content=result["body"],
        media_type=result.get("content_type") or "application/octet-stream",
    )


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
@_serialized_mutation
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
@_serialized_mutation
def add_openvpn(payload: OpenVpnClientRequest, _: None = Depends(verify_api_key)):
    output = service.add_openvpn_client(payload.client_name, payload.cert_expire_days)
    return {"message": "OpenVPN клиент создан", "detail": output}


@app.delete("/clients/openvpn/{client_name}")
@_serialized_mutation
def delete_openvpn(client_name: str, _: None = Depends(verify_api_key)):
    output = service.delete_openvpn_client(client_name)
    return {"message": f"Клиент '{client_name}' удалён", "detail": output}


@app.get("/clients/wireguard")
def list_wireguard(_: None = Depends(verify_api_key)):
    return {"clients": service.list_wireguard_clients()}


@app.post("/clients/wireguard")
@_serialized_mutation
def add_wireguard(payload: WireGuardClientRequest, _: None = Depends(verify_api_key)):
    output = service.add_wireguard_client(payload.client_name)
    return {"message": "WG/AWG 1.5 клиент создан", "detail": output}


@app.delete("/clients/wireguard/{client_name}")
@_serialized_mutation
def delete_wireguard(client_name: str, _: None = Depends(verify_api_key)):
    output = service.delete_wireguard_client(client_name)
    return {"message": f"Клиент '{client_name}' удалён", "detail": output}


def _awg2_http_error(exc: Exception) -> HTTPException | None:
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, Awg2NotInstalledError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, subprocess.TimeoutExpired):
        return HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Таймаут операции AZ-AWG2",
        )
    if isinstance(exc, RuntimeError):
        return HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Ошибка AZ-AWG2: {exc}",
        )
    if isinstance(exc, OSError):
        return HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Ошибка файловой системы AZ-AWG2: {exc}",
        )
    return None


def _runtime_block_batch_response(client_names: list[str], batch_fn, tool_label: str) -> dict:
    try:
        return {"results": batch_fn(client_names)}
    except subprocess.TimeoutExpired as exc:
        timeout = int(exc.timeout) if exc.timeout else 0
        detail = f"Таймаут выполнения {tool_label} ({timeout} с)"
        return {
            "results": {
                name: {
                    "success": False,
                    "removed_count": 0,
                    "blocked": 0,
                    "error_count": 1,
                    "errors": [{"interface": None, "stderr": detail}],
                }
                for name in client_names
            }
        }


def _runtime_action(fn, *args, tool_label: str):
    try:
        return fn(*args)
    except subprocess.TimeoutExpired as exc:
        timeout = int(exc.timeout) if exc.timeout else 0
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"Таймаут выполнения {tool_label} ({timeout} с)",
        ) from exc


@app.get("/clients/amneziawg2")
def list_awg2_clients(
    tunnel: str = Query("antizapret"),
    _: None = Depends(verify_api_key),
):
    try:
        return {"clients": Awg2Service().list_clients(tunnel)}
    except Exception as exc:  # noqa: BLE001 - map domain errors to HTTP codes below
        mapped = _awg2_http_error(exc)
        if mapped is not None:
            raise mapped from exc
        raise


@app.post("/clients/amneziawg2")
@_serialized_mutation
def add_awg2_client(payload: Awg2ClientRequest, _: None = Depends(verify_api_key)):
    try:
        output = Awg2Service().add_client(payload.client_name, ttl=payload.ttl)
        return {"message": "AWG 2.0 клиент создан", "detail": output}
    except Exception as exc:  # noqa: BLE001 - map domain errors to HTTP codes below
        mapped = _awg2_http_error(exc)
        if mapped is not None:
            raise mapped from exc
        raise


@app.delete("/clients/amneziawg2/{client_name}")
@_serialized_mutation
def delete_awg2_client(client_name: str, _: None = Depends(verify_api_key)):
    try:
        output = Awg2Service().delete_client(client_name)
        return {"message": f"Клиент '{client_name}' удалён", "detail": output}
    except Exception as exc:  # noqa: BLE001 - map domain errors to HTTP codes below
        mapped = _awg2_http_error(exc)
        if mapped is not None:
            raise mapped from exc
        raise


@app.post("/clients/wireguard/runtime/block-batch")
@_serialized_mutation
def block_wireguard_batch(payload: ClientNamesRequest, _: None = Depends(verify_api_key)):
    return _runtime_block_batch_response(payload.client_names, wg_block_clients_runtime, "WireGuard")


@app.post("/clients/amneziawg2/runtime/block-batch")
@_serialized_mutation
def block_awg2_batch(payload: ClientNamesRequest, _: None = Depends(verify_api_key)):
    return _runtime_block_batch_response(payload.client_names, awg2_block_clients_runtime, "AWG2")


@app.post("/clients/wireguard/{client_name}/block")
@_serialized_mutation
def block_wireguard(client_name: str, _: None = Depends(verify_api_key)):
    return _runtime_action(block_client_runtime, client_name, tool_label="WireGuard")


@app.post("/clients/wireguard/{client_name}/unblock")
@_serialized_mutation
def unblock_wireguard(client_name: str, _: None = Depends(verify_api_key)):
    return _runtime_action(unblock_client_runtime, client_name, tool_label="WireGuard")


@app.post("/clients/amneziawg2/{client_name}/block")
@_serialized_mutation
def block_awg2(client_name: str, _: None = Depends(verify_api_key)):
    return _runtime_action(awg2_block_client_runtime, client_name, tool_label="AWG2")


@app.post("/clients/amneziawg2/{client_name}/unblock")
@_serialized_mutation
def unblock_awg2(client_name: str, _: None = Depends(verify_api_key)):
    return _runtime_action(awg2_unblock_client_runtime, client_name, tool_label="AWG2")


@app.get("/wireguard/server-config/{interface}")
def read_wireguard_server_config(interface: str, _: None = Depends(verify_api_key)):
    return {"content": service.read_wireguard_server_config(interface)}


@app.put("/wireguard/server-config/{interface}")
@_serialized_mutation
def write_wireguard_server_config(
    interface: str,
    payload: ConfigContent,
    _: None = Depends(verify_api_key),
):
    service.write_wireguard_server_config(interface, payload.content)
    return {"message": f"WireGuard config {interface} сохранён"}


@app.post("/wireguard/apply-runtime")
@_serialized_mutation
def apply_wireguard_runtime(_: None = Depends(verify_api_key)):
    return service.apply_wireguard_runtime()


@app.get("/wireguard/server-config-files")
def list_wireguard_server_config_files(_: None = Depends(verify_api_key)):
    return {"files": service.list_wireguard_server_config_files()}


@app.delete("/wireguard/server-config-file/{filename}")
@_serialized_mutation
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
    tmp_path = await asyncio.to_thread(_spool_upload_to_temp, archive, ".tar.gz")
    try:
        await asyncio.to_thread(_run_mutation, archive_import_lib.import_easyrsa3_from_path, tmp_path)
    finally:
        Path(tmp_path).unlink(missing_ok=True)
    return {"message": "easyrsa3 импортирован"}


@app.get("/configs/files/{filename}")
def read_config(filename: str, _: None = Depends(verify_api_key)):
    return {"content": service.read_config_file(filename)}


@app.put("/configs/files/{filename}")
@_serialized_mutation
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
@_serialized_mutation
def apply_config(payload: ApplyConfigPayload | None = None, _: None = Depends(verify_api_key)):
    # Body is optional: an older panel sends no payload and gets the full doall.sh.
    ips_only = bool(payload.ips_only) if payload is not None else False
    output = service.apply_config_changes(ips_only=ips_only)
    return {"message": "Настройки применены", "detail": output}


@app.get("/configs/dns-servers")
def get_dns_servers(_: None = Depends(verify_api_key)):
    return service.get_dns_servers()


@app.put("/configs/dns-servers")
@_serialized_mutation
def apply_dns_servers(payload: DnsServersPayload, _: None = Depends(verify_api_key)):
    return service.apply_dns_servers(**payload.model_dump(exclude_none=True))


@app.put("/configs/client-subnets")
@_serialized_mutation
def apply_client_subnets(payload: ClientSubnetsPayload, _: None = Depends(verify_api_key)):
    return service.apply_client_subnets(
        alternative_client_ip=payload.alternative_client_ip,
        alternative_fake_ip=payload.alternative_fake_ip,
    )


@app.get("/openvpn/tuning")
def get_openvpn_tuning(_: None = Depends(verify_api_key)):
    return service.get_openvpn_tuning()


@app.put("/openvpn/tuning")
@_serialized_mutation
def apply_openvpn_tuning(payload: OpenVpnTuningPayload, _: None = Depends(verify_api_key)):
    return service.apply_openvpn_tuning(duplicate=payload.duplicate, logs=payload.logs)


@app.put("/openvpn/mtu")
@_serialized_mutation
def apply_openvpn_mtu(payload: OpenVpnMtuPayload, _: None = Depends(verify_api_key)):
    return service.apply_mtu(openvpn_mtu=payload.openvpn, wireguard_mtu=payload.wireguard)


@app.put("/openvpn/dco")
@_serialized_mutation
def apply_openvpn_dco(payload: OpenVpnDcoPayload, _: None = Depends(verify_api_key)):
    return service.apply_dco(payload.enabled)


@app.put("/openvpn/protocols")
@_serialized_mutation
def apply_openvpn_protocols(payload: OpenVpnProtocolsPayload, _: None = Depends(verify_api_key)):
    return service.apply_protocols(payload.units)


@app.post("/openvpn/patch")
@_serialized_mutation
def apply_openvpn_patch(payload: OpenVpnPatchPayload, _: None = Depends(verify_api_key)):
    return service.apply_openvpn_patch(payload.algorithm)


@app.post("/configs/recreate-profiles")
@_serialized_mutation
def recreate_profiles(_: None = Depends(verify_api_key)):
    output = service.recreate_profiles()
    return {"message": "Профили пересозданы", "detail": output}


@app.post("/backups/antizapret")
@_serialized_mutation
def create_antizapret_backup(_: None = Depends(verify_api_key)):
    try:
        result = service.create_antizapret_backup()
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Таймаут резервного копирования AntiZapret",
        ) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Ошибка резервного копирования AntiZapret: {exc}",
        ) from exc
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
            result = await asyncio.to_thread(
                _run_mutation, service.restore_antizapret_backup_for_ha_replica, tmp_path
            )
        else:
            result = await asyncio.to_thread(_run_mutation, service.restore_antizapret_backup, tmp_path)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Таймаут восстановления AntiZapret из бэкапа",
        ) from exc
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
@_serialized_mutation
def restart_service(payload: ServiceRestartRequest, _: None = Depends(verify_api_key)):
    output = service.restart_service(payload.service_name)
    return {"message": f"Служба {payload.service_name} перезапущена", "detail": output}


@app.post("/reboot")
@_serialized_mutation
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
    clients = [(item.client_name, _parse_vpn_type(item.vpn_type)) for item in payload.clients]
    files_by_client: dict[str, list] = service.get_profile_files_batch(
        [client for client in clients if client[1] != VpnType.amneziawg2]
    )
    for client_name, vt in clients:
        if vt == VpnType.amneziawg2:
            files_by_client[profile_files_batch_key(client_name, vt)] = Awg2Service().get_profile_files(client_name)
    return {"files_by_client": files_by_client}


@app.get("/profiles/download")
def profile_download(path: str, _: None = Depends(verify_api_key)):
    if is_awg2_profile_path(path):
        return {"content": Awg2Service().read_profile_file(path)}
    return {"content": service.read_profile_file(path)}


@app.put("/profiles/upload")
@_serialized_mutation
def profile_upload(payload: ProfileUploadRequest, _: None = Depends(verify_api_key)):
    if is_awg2_profile_path(payload.path):
        Awg2Service().write_profile_file(payload.path, payload.content)
    else:
        service.write_profile_file(payload.path, payload.content)
    return {"message": "Профиль сохранён"}


@app.post("/profiles/openvpn/patch-remote-hosts")
@_serialized_mutation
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
    tmp_path = await asyncio.to_thread(_spool_upload_to_temp, archive, ".tar.gz")
    try:
        await asyncio.to_thread(
            _run_mutation, archive_import_lib.import_wireguard_profiles_from_path, service, tmp_path
        )
    finally:
        Path(tmp_path).unlink(missing_ok=True)
    return {"message": "Профили WG/AWG 1.5 импортированы"}


@app.get("/openvpn/easyrsa3/index")
def read_easyrsa_index(_: None = Depends(verify_api_key)):
    return {"content": service.read_easyrsa_index()}


@app.get("/openvpn/certs/expiry")
def openvpn_cert_expiry(_: None = Depends(verify_api_key)):
    """Batch CN → notAfter map from EasyRSA index.txt (one round-trip for the panel)."""
    return {"expires_by_cn": service.get_openvpn_cert_expiry_map()}


@app.post("/openvpn/certs/revoke-superseded")
@_serialized_mutation
def openvpn_revoke_superseded_certs(payload: OpenVpnSupersededCertsRequest, _: None = Depends(verify_api_key)):
    """Revoke the client's certificates a renewal replaced and refresh the CRL (agent >= 1.18.1)."""
    return {"revoked": service.revoke_superseded_openvpn_certs(payload.client_name)}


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
    tmp_path = await asyncio.to_thread(_spool_upload_to_temp, archive, ".tar.gz")
    try:
        await asyncio.to_thread(
            _run_mutation, archive_import_lib.import_openvpn_profiles_from_path, service, tmp_path
        )
    finally:
        Path(tmp_path).unlink(missing_ok=True)
    return {"message": "Профили OpenVPN импортированы"}


@app.get("/routing/overview")
def routing_overview(_: None = Depends(verify_api_key)):
    return cidr_service.get_overview()


@app.get("/routing/providers/{filename}")
def routing_provider_get(filename: str, _: None = Depends(verify_api_key)):
    return cidr_service.get_provider_content(filename)


@app.put("/routing/providers/{filename}")
@_serialized_mutation
def routing_provider_put(filename: str, payload: ConfigContent, _: None = Depends(verify_api_key)):
    return cidr_service.save_provider_content(filename, payload.content)


@app.post("/routing/providers/{filename}/enabled")
@_serialized_mutation
def routing_provider_enabled(filename: str, payload: dict, _: None = Depends(verify_api_key)):
    return cidr_service.set_provider_enabled(filename, bool(payload.get("enabled", False)))


@app.post("/routing/sync")
@_serialized_mutation
def routing_sync(_: None = Depends(verify_api_key)):
    return cidr_service.sync_providers()


@app.get("/routing/files/{file_key}")
def routing_file_get(file_key: str, _: None = Depends(verify_api_key)):
    return cidr_service.read_route_file(file_key)


@app.put("/routing/files/{file_key}")
@_serialized_mutation
def routing_file_put(file_key: str, payload: ConfigContent, _: None = Depends(verify_api_key)):
    return cidr_service.write_route_file(file_key, payload.content)


@app.get("/routing/results")
def routing_results(_: None = Depends(verify_api_key)):
    return cidr_service.get_result_files()


@app.get("/routing/results/{key}")
def routing_result_content(key: str, _: None = Depends(verify_api_key)):
    return cidr_service.get_result_content(key)


@app.get("/routing/antizapret-settings/updates")
def antizapret_timer_status(_: None = Depends(verify_api_key)):
    from app.services.antizapret_updates import timer_status

    return timer_status()


@app.get("/routing/antizapret-settings")
def routing_antizapret_settings_get(_: None = Depends(verify_api_key)):
    settings_data = read_antizapret_settings(ANTIZAPRET_PATH / "setup")
    return {"settings": settings_data, "schema": build_schema()}


@app.put("/routing/antizapret-settings")
@_serialized_mutation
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


def _restore_awg2_backup_from_path(archive_path: str) -> dict:
    archive_import_lib.import_awg2_narrow_backup_from_path(archive_path)
    awg2 = Awg2Service()
    return awg2.apply_runtime()


@app.post("/awg2/restore")
async def awg2_restore(archive: UploadFile = File(...), _: None = Depends(verify_api_key)):
    tmp_path = await asyncio.to_thread(_spool_upload_to_temp, archive, ".tar.gz")
    try:
        return await asyncio.to_thread(_run_mutation, _restore_awg2_backup_from_path, tmp_path)
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Таймаут операции AZ-AWG2",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
    finally:
        Path(tmp_path).unlink(missing_ok=True)


@app.get("/awg2/state/archive")
def awg2_export_archive(_: None = Depends(verify_api_key)):
    try:
        return Response(content=Awg2Service().export_state_archive(), media_type="application/gzip")
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@app.post("/awg2/state/archive")
async def awg2_import_archive(request: Request, _: None = Depends(verify_api_key)):
    tmp_path = await _spool_request_body_to_temp(request, ".tar.gz")
    try:
        await asyncio.to_thread(
            _run_mutation, archive_import_lib.import_awg2_state_archive_from_path, tmp_path
        )
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Таймаут операции AZ-AWG2",
        ) from exc
    finally:
        Path(tmp_path).unlink(missing_ok=True)
    return {"success": True}


@app.post("/awg2/runtime/apply")
@_serialized_mutation
def awg2_apply_runtime(_: None = Depends(verify_api_key)):
    try:
        return Awg2Service().apply_runtime()
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Таймаут операции AZ-AWG2",
        ) from exc


@app.post("/awg2/expire-check")
@_serialized_mutation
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
@_serialized_mutation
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
@_serialized_mutation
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


@app.post("/awg2/clients/routes/refresh")
@_serialized_mutation
def awg2_refresh_client_routes(
    payload: Awg2RoutesRefreshRequest, _: None = Depends(verify_api_key)
):
    try:
        return awg2_routes.refresh_client_routes(dry_run=payload.dry_run)
    except Exception as exc:  # noqa: BLE001 - map domain errors to HTTP codes below
        mapped = _awg2_http_error(exc)
        if mapped is not None:
            raise mapped from exc
        raise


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
async def awg2_install_stream(
    request: Request,
    mode: str = Query(..., pattern="^(install|update)$"),
    preset: str | None = Query(None),
    template: str | None = Query(None),
    mtu: int | None = Query(None),
    _: None = Depends(verify_api_key),
    az_port: int | None = None,
    vpn_port: int | None = None,
):
    timeout_detail = (
        f"Операция AZ-AWG2 превысила лимит {int(SSE_STREAM_DEADLINE_SECONDS)} с — процесс остановлен"
    )

    async def event_generator():
        events = iterate_in_thread(
            awg2_lib.iter_install_stream_events(
                mode,
                az_port=az_port,
                vpn_port=vpn_port,
                preset=preset,
                template=template,
                mtu=mtu,
                timeout=SSE_STREAM_DEADLINE_SECONDS,
                timeout_detail=timeout_detail,
            )
        )
        try:
            async for event in events:
                yield f"data: {json.dumps(event, default=str)}\n\n"
        finally:
            await events.aclose()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/warper/exits/{action}")
@_serialized_mutation
def warper_exits(action: str, payload: dict, _: None = Depends(verify_api_key)):
    check_exit_request(action, payload)
    return run_warper_action("exits_action", action=action, payload=payload)


@app.get("/warper/status")
def warper_status(_: None = Depends(verify_api_key)):
    return run_warper_action("status")


@app.get("/warper/doctor")
def warper_doctor(_: None = Depends(verify_api_key)):
    return {"items": run_warper_action("doctor")}


@app.post("/warper/toggle")
@_serialized_mutation
def warper_toggle(_: None = Depends(verify_api_key)):
    return run_warper_action("toggle")


@app.get("/warper/domains")
def warper_domains_list(_: None = Depends(verify_api_key)):
    return run_warper_action("domains_bundle")


@app.get("/warper/domains/text")
def warper_domains_text_get(_: None = Depends(verify_api_key)):
    return {"content": run_warper_action("get_user_domains_text")}


@app.put("/warper/domains/text")
@_serialized_mutation
def warper_domains_text_save(payload: WarperTextSaveRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("save_user_domains_text", text=payload.text)


@app.post("/warper/domains")
@_serialized_mutation
def warper_domains_add(payload: WarperDomainRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("add_domain", domain=payload.domain)


@app.delete("/warper/domains/{domain:path}")
@_serialized_mutation
def warper_domains_remove(domain: str, _: None = Depends(verify_api_key)):
    return run_warper_action("remove_domain", domain=domain)


@app.post("/warper/domains/sync")
@_serialized_mutation
def warper_domains_sync(_: None = Depends(verify_api_key)):
    return run_warper_action("sync_domains")


@app.post("/warper/domains/bulk")
@_serialized_mutation
def warper_domains_bulk(payload: WarperDomainsBulkRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("add_domains_bulk", domains=payload.domains)


@app.post("/warper/domains/lists/{name}")
@_serialized_mutation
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
@_serialized_mutation
def warper_ip_ranges_text_save(payload: WarperTextSaveRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("save_ip_ranges_text", text=payload.text)


@app.post("/warper/ip-ranges")
@_serialized_mutation
def warper_ip_ranges_add(payload: WarperIpRangeRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("add_ip_range", cidr=payload.cidr)


@app.delete("/warper/ip-ranges/{cidr:path}")
@_serialized_mutation
def warper_ip_ranges_remove(cidr: str, _: None = Depends(verify_api_key)):
    return run_warper_action("remove_ip_range", cidr=cidr)


@app.post("/warper/ip-ranges/sync")
@_serialized_mutation
def warper_ip_ranges_sync(_: None = Depends(verify_api_key)):
    return run_warper_action("sync_ip_ranges")


@app.post("/warper/ip-ranges/mode")
@_serialized_mutation
def warper_ip_ranges_mode(payload: WarperIpRangeModeRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_ip_route_mode", mode=payload.mode)


@app.post("/warper/ip-ranges/export")
@_serialized_mutation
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
@_serialized_mutation
def warper_settings_mode_warp(payload: WarperModeWarpRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_mode_warp", key_source=payload.key_source)


@app.post("/warper/settings/mode/slave")
@_serialized_mutation
def warper_settings_mode_slave(payload: WarperModeSlaveRequest, _: None = Depends(verify_api_key)):
    return run_warper_action(
        "set_mode_slave",
        host=payload.host,
        port=payload.port,
        key=payload.key,
        link=payload.link,
    )


@app.post("/warper/settings/mode/wg")
@_serialized_mutation
def warper_settings_mode_wg(payload: WarperModeWgRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_mode_wg", config_path=payload.config_path)


@app.post("/warper/settings/mode/vless")
@_serialized_mutation
def warper_settings_mode_vless(payload: WarperModeLinkRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_mode_vless", link=payload.link)


@app.post("/warper/settings/mode/hy2")
@_serialized_mutation
def warper_settings_mode_hy2(payload: WarperModeLinkRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_mode_hy2", link=payload.link)


@app.post("/warper/settings/mode/openvpn")
@_serialized_mutation
def warper_settings_mode_openvpn(payload: WarperModeOpenVpnRequest, _: None = Depends(verify_api_key)):
    return run_warper_action(
        "set_mode_openvpn",
        config_path=payload.config_path,
        username=payload.username,
        password=payload.password,
    )


@app.post("/warper/settings/ovpn/forget")
@_serialized_mutation
def warper_settings_ovpn_forget(payload: WarperOvpnForgetRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("forget_ovpn_credentials", config_path=payload.config_path)


@app.put("/warper/settings/fullvpn")
@_serialized_mutation
def warper_settings_fullvpn(payload: WarperFullVpnRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_fullvpn", enable=payload.enable)


@app.put("/warper/settings/autopatch")
@_serialized_mutation
def warper_settings_autopatch(payload: WarperFullVpnRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_autopatch", enable=payload.enable)


@app.post("/warper/resync")
@_serialized_mutation
def warper_resync(_: None = Depends(verify_api_key)):
    return run_warper_action("resync")


@app.post("/warper/kresd/restart")
@_serialized_mutation
def warper_kresd_restart(_: None = Depends(verify_api_key)):
    return run_warper_action("restart_kresd")


@app.post("/warper/domains/update-lists")
@_serialized_mutation
def warper_domains_update_lists(_: None = Depends(verify_api_key)):
    return run_warper_action("update_lists")


@app.get("/warper/resolve")
def warper_resolve_get(_: None = Depends(verify_api_key)):
    return run_warper_action("get_auto_resolve")


@app.put("/warper/resolve")
@_serialized_mutation
def warper_resolve_set(payload: WarperFullVpnRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_auto_resolve", enable=payload.enable)


@app.post("/warper/resolve/sync")
@_serialized_mutation
def warper_resolve_sync(force: bool = False, _: None = Depends(verify_api_key)):
    return run_warper_action("resolve_sync", force=force)


@app.post("/warper/resolve/clean")
@_serialized_mutation
def warper_resolve_clean(payload: WarperResolveCleanRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("resolve_clean", domain=payload.domain)


@app.get("/warper/ip-routes")
def warper_ip_routes(_: None = Depends(verify_api_key)):
    return {"routes": run_warper_action("list_ip_routes")}


@app.post("/warper/ip-routes/clear")
@_serialized_mutation
def warper_ip_routes_clear(_: None = Depends(verify_api_key)):
    return run_warper_action("clear_ip_routes")


@app.get("/warper/subnets")
def warper_subnets(_: None = Depends(verify_api_key)):
    return {"subnets": run_warper_action("get_subnets")}


@app.get("/warper/singbox/status")
def warper_singbox_status(_: None = Depends(verify_api_key)):
    return run_warper_action("singbox_status")


@app.put("/warper/settings/subnet")
@_serialized_mutation
def warper_settings_subnet(payload: WarperSubnetRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_subnet", subnet=payload.subnet)


@app.put("/warper/settings/mtu")
@_serialized_mutation
def warper_settings_mtu(payload: WarperMtuRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_mtu", mtu=payload.mtu)


@app.put("/warper/settings/log-level")
@_serialized_mutation
def warper_settings_log_level(payload: WarperLogLevelRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("set_log_level", level=payload.level)


@app.post("/warper/singbox/{action}")
@_serialized_mutation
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
@_serialized_mutation
def warper_catalog_add(payload: WarperCatalogNameRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("catalog_add", name=payload.name)


@app.post("/warper/catalog/remove")
@_serialized_mutation
def warper_catalog_remove(payload: WarperCatalogNameRequest, _: None = Depends(verify_api_key)):
    return run_warper_action("catalog_remove", name=payload.name)


@app.post("/warper/catalog/update")
@_serialized_mutation
def warper_catalog_update(name: str = "", _: None = Depends(verify_api_key)):
    return run_warper_action("catalog_update", name=name)


@app.post("/warper/catalog/refresh")
@_serialized_mutation
def warper_catalog_refresh(_: None = Depends(verify_api_key)):
    return run_warper_action("catalog_refresh_cache")


@app.get("/warper/updates/check")
def warper_updates_check(force: bool = False, _: None = Depends(verify_api_key)):
    return run_warper_action("check_for_updates", force=force)


@app.post("/warper/updates/apply")
@_serialized_mutation
def warper_updates_apply(timeout: int = Query(600, ge=60, le=900), _: None = Depends(verify_api_key)):
    if not _WARPER_UPDATE_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Обновление AZ-WARP уже выполняется",
        )
    try:
        return run_warper_action("apply_update", timeout=timeout)
    finally:
        _WARPER_UPDATE_LOCK.release()


@app.get("/warper/updates/stream")
async def warper_updates_stream(request: Request, _: None = Depends(verify_api_key)):
    async def event_generator():
        if not _WARPER_UPDATE_LOCK.acquire(blocking=False):
            yield "data: " + json.dumps(
                {"event": "error", "detail": "Обновление AZ-WARP уже выполняется"},
                default=str,
            ) + "\n\n"
            return
        proc = None
        try:
            service = WarperService()

            def start_process():
                try:
                    stream_fn = service._updates_method("update_stream")
                except HTTPException as exc:
                    return None, str(exc.detail)
                except Exception as exc:  # noqa: BLE001 - stream reports start failures to the panel
                    return None, f"Не удалось запустить обновление: {exc}"
                return stream_fn()

            proc, err = await asyncio.to_thread(start_process)
            if err:
                yield "data: " + json.dumps({"event": "error", "detail": err}, default=str) + "\n\n"
                return
            if proc is None:
                yield "data: " + json.dumps(
                    {"event": "error", "detail": "Не удалось запустить обновление"},
                    default=str,
                ) + "\n\n"
                return

            def done_extra(return_code: int) -> dict[str, object]:
                service._after_update()
                extra: dict[str, object] = {}
                if return_code == 0 and is_update_pending():
                    extra["update_pending"] = True
                return extra

            timeout_detail = (
                f"Обновление AZ-WARP превысило лимит {int(SSE_STREAM_DEADLINE_SECONDS)} с — процесс остановлен"
            )
            async for event in _iter_process_sse_events(
                request, proc, timeout_detail=timeout_detail, done_extra=done_extra
            ):
                yield f"data: {json.dumps(event, default=str)}\n\n"
        finally:
            _terminate_process_group(proc)
            _WARPER_UPDATE_LOCK.release()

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
@_serialized_mutation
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
@_serialized_mutation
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
@_serialized_mutation
def system_provision_mtls(payload: ProvisionMtlsPayload, _: None = Depends(verify_api_key)):
    disabling = isinstance(payload, ProvisionMtlsDisableRequest)
    try:
        if disabling:
            result = disable_mtls_provision(
                restart=payload.restart,
                repo_root=resolve_repo_root(),
            )
        else:
            result = provision_mtls(
                ca_pem=payload.ca_pem,
                agent_cert_pem=payload.agent_cert_pem,
                agent_key_pem=payload.agent_key_pem,
                restart=payload.restart,
                repo_root=resolve_repo_root(),
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except OSError as exc:
        detail = (
            f"Не удалось отключить mTLS: {exc}"
            if disabling
            else f"Не удалось записать mTLS-файлы: {exc}"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detail,
        ) from exc

    if not result["success"]:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=result.get("message", "Ошибка provision mTLS"),
        )
    return result


@app.post("/system/update")
@_serialized_mutation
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
