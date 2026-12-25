"""Lightweight AntiZapret proxy agent — runs on RU proxy hosts (port 9101).

Never installs or runs proxy.sh. DESTINATION edits use iptables only.
"""

from __future__ import annotations

import ipaddress
import os
import secrets
import shutil
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from proxy_agent import PROXY_AGENT_VERSION
from proxy_agent.conntrack_maps import parse_conntrack_mappings
from proxy_agent.iptables_dest import (
    IptablesApplyError,
    apply_iptables_plan,
    detect_proxy_destination,
    is_proxy_installed,
    plan_destination_rewrite,
    validate_destination_ip,
)

PROXY_AGENT_API_KEY = os.environ.get("PROXY_AGENT_API_KEY", "change-me-proxy-agent-key")
PROXY_AGENT_PORT = int(os.environ.get("PROXY_AGENT_PORT", "9101"))
PROXY_AGENT_MODE = os.environ.get("PROXY_AGENT_MODE", "prod").strip().lower()
PROXY_AGENT_ALLOWED_IPS = [
    ip.strip() for ip in os.environ.get("PROXY_AGENT_ALLOWED_IPS", "").split(",") if ip.strip()
]
PROXY_AGENT_MTLS_ENABLED = os.environ.get("PROXY_AGENT_MTLS_ENABLED", "false").strip().lower() in {
    "1",
    "true",
    "yes",
}
PROXY_AGENT_MTLS_SERVER_CERT = os.environ.get(
    "PROXY_AGENT_MTLS_SERVER_CERT", "/etc/adminpanelaz/mtls/agent.crt"
)
PROXY_AGENT_MTLS_SERVER_KEY = os.environ.get(
    "PROXY_AGENT_MTLS_SERVER_KEY", "/etc/adminpanelaz/mtls/agent.key"
)
PROXY_AGENT_MTLS_CA_CERT = os.environ.get(
    "PROXY_AGENT_MTLS_CA_CERT", "/etc/adminpanelaz/mtls/ca.crt"
)
_DEFAULT_PROXY_KEY = "change-me-proxy-agent-key"


def _validate_api_key_or_exit() -> None:
    if PROXY_AGENT_MODE != "prod":
        return
    if not PROXY_AGENT_API_KEY or PROXY_AGENT_API_KEY == _DEFAULT_PROXY_KEY or len(PROXY_AGENT_API_KEY) < 24:
        raise SystemExit(
            "В production задайте PROXY_AGENT_API_KEY (минимум 24 случайных символа). "
            "Пример: openssl rand -hex 32"
        )


_validate_api_key_or_exit()

def _agent_sensitive_paths() -> list[Path]:
    from app.services.node_update import resolve_repo_root

    paths = [Path("/etc/adminpanelaz/proxy_agent.env"), Path(PROXY_AGENT_MTLS_SERVER_KEY)]
    root = resolve_repo_root()
    if root is not None:
        paths.insert(0, root / "backend" / "proxy_agent.env")
    return paths


@asynccontextmanager
async def _proxy_agent_lifespan(_: FastAPI):
    app.state.listen_tls = _resolve_listen_tls()
    try:
        from app.services.security_bootstrap import restrict_sensitive_file_permissions

        restrict_sensitive_file_permissions(_agent_sensitive_paths())
    except Exception:  # noqa: BLE001 - permission tightening must not prevent the agent from starting
        pass
    try:
        from app.services.node_update import resolve_repo_root
        from app.services.systemd_refresh import migrate_stale_systemd_units_on_startup

        migrate_stale_systemd_units_on_startup(resolve_repo_root(), panel=False, node=False, proxy=True)
    except Exception:  # noqa: BLE001 - optional unit refresh must not block proxy startup
        pass
    yield


_DESTINATION_LOCK = threading.Lock()

app = FastAPI(
    title="AntiZapret Proxy Agent",
    version=PROXY_AGENT_VERSION,
    lifespan=_proxy_agent_lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


class ProxyAgentIpAllowlistMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not PROXY_AGENT_ALLOWED_IPS:
            return await call_next(request)
        client_ip = request.client.host if request.client else ""
        if client_ip.startswith("::ffff:"):
            client_ip = client_ip[7:]
        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError:
            # BaseHTTPMiddleware turns a raised HTTPException into 500.
            return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": "Доступ запрещён"})
        for entry in PROXY_AGENT_ALLOWED_IPS:
            try:
                if "/" in entry:
                    if addr in ipaddress.ip_network(entry, strict=False):
                        return await call_next(request)
                elif addr == ipaddress.ip_address(entry):
                    return await call_next(request)
            except ValueError:
                continue
        return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": "Доступ запрещён с вашего IP"})


app.add_middleware(ProxyAgentIpAllowlistMiddleware)


def verify_api_key(x_node_key: str = Header(..., alias="X-Node-Key")) -> None:
    """Auth header name matches node_agent; value checked against PROXY_AGENT_API_KEY."""
    if not x_node_key or not secrets.compare_digest(
        x_node_key.encode("utf-8"), PROXY_AGENT_API_KEY.encode("utf-8")
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный API-ключ узла")


class DestinationBody(BaseModel):
    destination_ip: str = Field(..., min_length=7, max_length=64)


def _run_iptables_save_nat() -> str:
    try:
        proc = subprocess.run(
            ["iptables-save", "-t", "nat"],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"iptables-save недоступен: {exc}",
        ) from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"iptables-save ошибка: {err}",
        )
    return proc.stdout or ""


def _apply_iptables_plan(plan: list[list[str]]) -> None:
    try:
        apply_iptables_plan(plan)
    except IptablesApplyError as exc:
        detail = str(exc)
        if exc.rollback_errors:
            detail = f"{detail}; rollback: {'; '.join(exc.rollback_errors)}"
        code = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if "недоступен" in detail
            else status.HTTP_500_INTERNAL_SERVER_ERROR
        )
        raise HTTPException(status_code=code, detail=detail) from exc


def _status_from_rules(rules_text: str) -> dict:
    installed = is_proxy_installed(rules_text)
    dest = detect_proxy_destination(rules_text)
    detail = None
    if not installed:
        detail = "Правила AntiZapret proxy (DNAT на известные порты / SNAT) не найдены"
    elif not dest:
        detail = "Прокси-правила есть, но DESTINATION IP не определён"
    elif shutil.which("conntrack") is None:
        detail = "Не установлен пакет conntrack: адреса клиентов за прокси не видны (apt install conntrack)"
    return {
        "installed": installed,
        "destination_ip": dest,
        "detail": detail,
    }


@app.get("/health")
def health(_: None = Depends(verify_api_key)):
    started = getattr(app.state, "started_at", None)
    if started is None:
        started = datetime.now(timezone.utc)
        app.state.started_at = started
    listen_tls = getattr(app.state, "listen_tls", None)
    if listen_tls is None:
        listen_tls = _resolve_listen_tls()
        app.state.listen_tls = listen_tls
    now = datetime.now(timezone.utc)
    return {
        "ok": True,
        "version": PROXY_AGENT_VERSION,
        "agent_version": PROXY_AGENT_VERSION,
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "uptime_sec": max(0, int((now - started).total_seconds())),
        "listen_tls": listen_tls,
    }


@app.get("/proxy/status")
def proxy_status(_: None = Depends(verify_api_key)):
    rules = _run_iptables_save_nat()
    return _status_from_rules(rules)


def _persist_nat_rules() -> tuple[bool, str | None]:
    """Save live nat rules so DESTINATION survives a reboot.

    The rewrite itself already succeeded; this only reports whether the RU VPS will
    keep it after restart (`persisted=False` + Russian `warn` for the admin card).
    """
    try:
        proc = subprocess.run(
            ["netfilter-persistent", "save"],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except FileNotFoundError:
        return False, (
            "Правила DESTINATION применены, но netfilter-persistent не найден: после перезагрузки "
            "прокси-сервера DESTINATION вернётся к прежнему. Установите iptables-persistent "
            "или сохраните правила вручную."
        )
    except subprocess.TimeoutExpired:
        return False, (
            "Правила DESTINATION применены, но netfilter-persistent save не ответил за 60 с: "
            "после перезагрузки DESTINATION может вернуться к прежнему. Сохраните правила вручную."
        )
    if proc.returncode != 0:
        reason = (proc.stderr or proc.stdout or "").strip()
        suffix = f" ({reason})" if reason else ""
        return False, (
            f"Правила DESTINATION применены, но netfilter-persistent save завершился с ошибкой{suffix}: "
            "после перезагрузки DESTINATION может вернуться к прежнему. Сохраните правила вручную."
        )
    return True, None


@app.put("/proxy/destination")
def proxy_destination(payload: DestinationBody, _: None = Depends(verify_api_key)):
    try:
        new_ip = validate_destination_ip(payload.destination_ip)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    with _DESTINATION_LOCK:
        rules = _run_iptables_save_nat()
        old_ip = detect_proxy_destination(rules)
        if not old_ip:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Текущий DESTINATION не найден в nat-правилах (proxy.sh установлен?)",
            )
        if old_ip == new_ip:
            persisted, warn = _persist_nat_rules()
            return {
                **_status_from_rules(rules),
                "persisted": persisted,
                "warn": warn,
            }

        try:
            plan = plan_destination_rewrite(rules, old_ip, new_ip)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if not plan:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Нет правил для замены DESTINATION",
            )
        _apply_iptables_plan(plan)
        persisted, warn = _persist_nat_rules()
        return {
            **_status_from_rules(_run_iptables_save_nat()),
            "persisted": persisted,
            "warn": warn,
        }


@app.get("/proxy/mappings")
def proxy_mappings(_: None = Depends(verify_api_key)):
    """Conntrack mappings; ``error`` says why the list could not be read."""
    try:
        proc = subprocess.run(
            ["conntrack", "-L"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except FileNotFoundError:
        return {"mappings": [], "error": "на прокси не установлен пакет conntrack"}
    except subprocess.TimeoutExpired:
        return {"mappings": [], "error": "conntrack не ответил за 15 с"}
    if proc.returncode != 0:
        return {"mappings": [], "error": f"conntrack: {(proc.stderr or '').strip()[:200] or proc.returncode}"}
    return {"mappings": parse_conntrack_mappings(proc.stdout or ""), "error": None}


def _resolve_listen_tls() -> bool:
    if any(arg == "--ssl-certfile" or arg.startswith("--ssl-certfile=") for arg in sys.argv):
        return True
    return bool(_uvicorn_ssl_kwargs())


def _uvicorn_ssl_kwargs() -> dict:
    if not PROXY_AGENT_MTLS_ENABLED:
        return {}
    cert = Path(PROXY_AGENT_MTLS_SERVER_CERT)
    key = Path(PROXY_AGENT_MTLS_SERVER_KEY)
    ca = Path(PROXY_AGENT_MTLS_CA_CERT)
    if not all(p.is_file() for p in (cert, key, ca)):
        return {}
    return {
        "ssl_certfile": str(cert),
        "ssl_keyfile": str(key),
        "ssl_ca_certs": str(ca),
        "ssl_cert_reqs": 2,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "proxy_agent.main:app",
        host="0.0.0.0",
        port=PROXY_AGENT_PORT,
        reload=False,
        **_uvicorn_ssl_kwargs(),
    )
