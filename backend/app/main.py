import asyncio
import fcntl
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.config import get_settings
from app.services.access_log_privacy import install_uvicorn_access_log_filter

logger = logging.getLogger(__name__)
install_uvicorn_access_log_filter()
from app.middleware.api_rate_limit import ApiRateLimitMiddleware
from app.middleware.http_security import (
    HttpSecurityMiddleware,
    build_robots_txt,
    build_security_txt,
    get_panel_branding,
    is_scanner_probe_path,
)
from app.middleware.active_session import ActiveSessionMiddleware
from app.services.expected_node import EXPECTED_NODE_HEADER, WORK_NODE_HEADER, ExpectedNodeMiddleware
from app.services.security_bootstrap import (
    restrict_backup_dir_permissions,
    restrict_sensitive_file_permissions,
    validate_panel_settings,
)
from app.database import (
    Base,
    SessionLocal,
    engine,
    migrations_lock,
    resolve_main_db_path,
    run_db_migrations,
)
from app.cidr_database import run_cidr_db_migrations
from app.models import User, UserRole, VpnConfig, VpnType
from app.routers import (
    alert_rules,
    auth,
    awg2,
    backups,
    cidr_db,
    client_access,
    client_portal,
    config_tags,
    configs,
    configs_bulk,
    dns_aaaa,
    dns_servers,
    edit_files,
    ip_blocked,
    logs,
    maintenance,
    messages,
    monitoring,
    notifications,
    nodes,
    node_sync,
    openvpn_buffer_guard,
    openvpn_tuning,
    legacy_gone,
    public_download,
    public_portal,
    routing,
    warper,
    security,
    server_monitor,
    settings_cloudflare,
    settings_reboot,
    settings_telegram,
    settings_vpn_network,
    site_diagnostics,
    system,
    feature_toggles,
    tasks,
    tg_mini,
    traffic,
    telegram_webhook,
    session,
    unlock_codes,
)
from app.routers import settings as settings_router
from app.routers import users
from app.routers import me
from app.services.admin_bootstrap import upsert_bootstrap_admin
from app.services.node_manager import (
    get_active_adapter,
    get_active_node,
    repair_stale_active_node,
    sync_local_node,
)
from app.services.ip_restriction import ip_restriction_service
from app.services.lifespan_workers import (
    leader_lock_path,
    spawn_background_tasks,
    start_leader_workers,
    stop_leader_workers,
)
from app.services.background_gate import configure_background_gate
from app.services.node_http_gate import configure_node_http_gate
from app.services.shared_state import configure_shared_state
from app.services.sqlite_tx_watchdog import install as install_sqlite_tx_watchdog
from app.services.worker_leader import WorkerLeaderLock

from app.services.panel_paths import (
    access_path,
    api_prefix,
    is_api_path,
    strip_access_path,
    with_access_path,
)

settings = get_settings()
validate_panel_settings(settings)

_API_PREFIX = api_prefix(settings)
_ACCESS_PREFIX = access_path(settings)


def _portal_root_conflict() -> bool:
    """An old install may keep the panel itself under /p: those pages are not the portal."""
    return _ACCESS_PREFIX == "/p" or _ACCESS_PREFIX.startswith("/p/")




_SEED_LOCAL_LOCK = threading.Lock()
_active_seed_claim_fds: list[int] = []


def _seed_lock_path() -> Path | None:
    try:
        if engine.dialect.name != "sqlite":
            return None
        db_file = engine.url.database
    except Exception:  # noqa: BLE001 - a mocked engine in tests has no sqlite file path
        return None
    if not db_file or db_file == ":memory:" or str(db_file).startswith("file:"):
        return None
    return Path(f"{db_file}.seed.lock")


@contextmanager
def _local_seed_lock():
    path = _seed_lock_path()
    if path is None:
        with _SEED_LOCAL_LOCK:
            yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _claim_active_seed_once() -> bool:
    """One worker per panel start imports clients from the active node."""
    path = _seed_lock_path()
    if path is None:
        return True
    lock_path = path.with_name(f"{path.name[:-len('.seed.lock')]}.active-seed.lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(fd)
            raise
    except BlockingIOError:
        return False
    except OSError:
        logger.warning("Could not claim active-node client seed lock", exc_info=True)
        return True
    # Keep the fd open for the process lifetime: the claim is released on process exit.
    _active_seed_claim_fds.append(fd)
    return True


def _seed_vpn_clients_from_active_node() -> None:
    try:
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.role == UserRole.admin).first()
            if not admin:
                raise ValueError("admin user not found")
            admin_id = admin.id
            node_id = get_active_node(db).id
            adapter = get_active_adapter(db)
        finally:
            db.close()
        clients_by_type = (
            (VpnType.openvpn, adapter.list_openvpn_clients()),
            (VpnType.wireguard, adapter.list_wireguard_clients()),
        )
    except Exception:
        logger.exception("Failed to seed VPN clients from local adapter")
        return

    db = SessionLocal()
    try:
        existing = {
            (row.vpn_type, row.client_name)
            for row in db.query(VpnConfig.vpn_type, VpnConfig.client_name)
            .filter(VpnConfig.node_id == node_id)
            .all()
        }
        rows = []
        for vpn_type, names in clients_by_type:
            for name in names:
                key = (vpn_type, name)
                if key in existing:
                    continue
                existing.add(key)
                rows.append(
                    {
                        "node_id": node_id,
                        "client_name": name,
                        "vpn_type": vpn_type,
                        "owner_id": admin_id,
                    }
                )
        for start in range(0, len(rows), 200):
            stmt = (
                sqlite_insert(VpnConfig)
                .values(rows[start : start + 200])
                .on_conflict_do_nothing(index_elements=["node_id", "client_name", "vpn_type"])
            )
            db.execute(stmt)
        if rows:
            db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to seed VPN clients from local adapter")
    finally:
        db.close()


def seed_database():
    with migrations_lock():
        Base.metadata.create_all(bind=engine)
        run_db_migrations()
        run_cidr_db_migrations()
    _seed_database()


def _seed_database():
    with _local_seed_lock():
        db = SessionLocal()
        try:
            try:
                upsert_bootstrap_admin(db, force=False, settings=settings)
            except ValueError as exc:
                logger.warning("bootstrap admin skipped: %s", exc)

            sync_local_node(db)
            repair_stale_active_node(db)
        finally:
            db.close()
    if _claim_active_seed_once():
        # A hung node must not hold the start of the panel.
        threading.Thread(target=_seed_vpn_clients_from_active_node, name="seed-vpn-clients", daemon=True).start()


def run_leader_startup_actions() -> None:
    try:
        from app.services.background_tasks import background_task_service

        recovered = background_task_service.recover_stale_running_tasks()
        if recovered:
            logger.info("Recovered %d stale background task(s) after restart", recovered)
    except Exception:
        logger.exception("Failed to recover stale background tasks on startup")
    try:
        from app.services.node_sync.group_status import recover_stuck_pending_groups_once

        stuck = recover_stuck_pending_groups_once()
        if stuck:
            logger.info("Marked %d HA group(s) left pending by an ended sync task as failed", stuck)
    except Exception:
        logger.exception("Failed to recover pending HA groups on startup")
    try:
        from app.services.server_reboot import interrupt_abandoned_reboots

        interrupted = interrupt_abandoned_reboots()
        if interrupted:
            logger.info("Marked %d scheduled reboot(s) of stopped workers as interrupted", interrupted)
    except Exception:
        logger.exception("Failed to clear scheduled reboots on startup")
    try:
        from app.services.cidr.pipeline.list_migration import migrate_legacy_cidr_list_dir

        migrated = migrate_legacy_cidr_list_dir()
        if migrated:
            logger.info("Migrated %d legacy CIDR list file(s) on startup", migrated)
    except Exception:
        logger.debug("Legacy CIDR list migration skipped", exc_info=True)
    try:
        from app.services.node_update import resolve_repo_root
        from app.services.systemd_refresh import migrate_stale_systemd_units_on_startup

        migrate_stale_systemd_units_on_startup(resolve_repo_root(), panel=True, node=True, proxy=True)
    except Exception:
        logger.debug("Systemd unit migration skipped", exc_info=True)
    try:
        from app.services.feature_guards import get_feature_service

        # Stage 5 (§8.2): RESOURCE_PROFILE → SCENARIO_PRESET, label only.
        if get_feature_service().migrate_resource_profile_label_only():
            logger.info("Migrated RESOURCE_PROFILE label to SCENARIO_PRESET in .env (toggles untouched)")
    except Exception:
        logger.exception("Failed to migrate RESOURCE_PROFILE label to SCENARIO_PRESET on startup")
    try:
        from app.database import SessionLocal
        from app.services.feature_guards import get_feature_service

        # Update from 2.26.5 migrates RESOURCE_PROFILE -> SCENARIO_PRESET on startup; the
        # install/update pip step runs before that and cannot create the grace AppSetting.
        # Do it after the label migration so the UI shows the chosen scenario, not "custom".
        startup_db = SessionLocal()
        try:
            if get_feature_service().ensure_scenario_grace_setting(startup_db):
                logger.info("Scenario grace setting created on startup")
        finally:
            startup_db.close()
    except Exception:
        logger.exception("Failed to sync scenario grace setting on startup")
    try:
        ip_restriction_service.sync_firewall()
    except Exception:
        logger.exception("Failed to sync IP restriction firewall on startup")
    try:
        from app.database import SessionLocal

        startup_db = SessionLocal()
        try:
            ip_restriction_service.sync_whitelist_port_firewall(startup_db)
        finally:
            startup_db.close()
    except Exception:
        logger.exception("Failed to sync whitelist port firewall on startup")
    try:
        from app.database import SessionLocal
        from app.services.privacy_upgrade import run_privacy_upgrade

        privacy_db = SessionLocal()
        try:
            result = run_privacy_upgrade(privacy_db)
            if result.get("grants_changed") or result.get("pin_migrated"):
                logger.info(
                    "Privacy upgrade: grants=%s pin=%s webhook=%s nginx=%s",
                    result.get("grants_changed"),
                    result.get("pin_migrated"),
                    result.get("webhook"),
                    result.get("nginx"),
                )
        finally:
            privacy_db.close()
    except Exception:
        logger.exception("Failed to run privacy upgrade on startup")


def _startup_sensitive_paths(
    app_root: Path, env_path: Path, db_path: Path, cidr_db_path: Path
) -> list[Path]:
    from app.services.ddns_settings import ddns_config_path
    from app.services.node_agent_env import node_agent_env_targets

    paths = [
        env_path,
        db_path,
        cidr_db_path,
        *node_agent_env_targets(),
        app_root / "backend" / "proxy_agent.env",
        Path("/etc/adminpanelaz/proxy_agent.env"),
        ddns_config_path(),
    ]
    mtls_dir = getattr(settings, "node_agent_mtls_dir", None)
    if mtls_dir is not None:
        paths.append(Path(mtls_dir) / "agent.key")
    client_key = getattr(settings, "node_agent_mtls_client_key", None)
    if client_key:
        paths.append(Path(client_key))
    return paths


@asynccontextmanager
async def lifespan(_: FastAPI):
    from app.services.health_checks import mark_app_started

    mark_app_started()
    # The default is CPUs + 4: on a one-core VPS a few hung nodes would hold every shared thread.
    asyncio.get_running_loop().set_default_executor(
        ThreadPoolExecutor(max_workers=32, thread_name_prefix="shared")
    )
    seed_database()
    app_root = Path(__file__).resolve().parents[1]
    db_path = resolve_main_db_path()
    env_path = app_root / ".env"
    from app.cidr_database import resolve_cidr_db_path

    restrict_sensitive_file_permissions(
        _startup_sensitive_paths(app_root, env_path, db_path, resolve_cidr_db_path())
    )
    restrict_backup_dir_permissions(Path(settings.backup_root))

    def _start_workers() -> dict:
        return spawn_background_tasks(app_root=app_root, db_path=db_path, env_path=env_path)

    configure_background_gate(db_path)
    configure_node_http_gate(db_path)
    configure_shared_state(SessionLocal)
    install_sqlite_tx_watchdog(engine)
    leader_lock = WorkerLeaderLock(leader_lock_path(db_path))
    background_tasks = start_leader_workers(
        leader_lock, start=_start_workers, on_startup=run_leader_startup_actions
    )
    from app.services.publication_watchdog import panel_started

    panel_started()
    yield
    await stop_leader_workers(leader_lock, background_tasks, db_path=db_path)
    configure_background_gate(None)
    configure_node_http_gate(None)
    configure_shared_state(None)


app = FastAPI(
    title=settings.app_name,
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(ExpectedNodeMiddleware)
app.add_middleware(ActiveSessionMiddleware)
app.add_middleware(HttpSecurityMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Captcha-Id",
        "X-Web-Session-Id",
        EXPECTED_NODE_HEADER,
        WORK_NODE_HEADER,
        "Accept",
    ],
    expose_headers=["Content-Disposition"],
)

app.include_router(auth.router, prefix=_API_PREFIX)
app.include_router(session.router, prefix=_API_PREFIX)
app.include_router(users.router, prefix=_API_PREFIX)
app.include_router(me.router, prefix=_API_PREFIX)
app.include_router(configs.router, prefix=_API_PREFIX)
app.include_router(configs_bulk.router, prefix=_API_PREFIX)
app.include_router(config_tags.router, prefix=_API_PREFIX)
app.include_router(monitoring.router, prefix=_API_PREFIX)
app.include_router(notifications.router, prefix=_API_PREFIX)
app.include_router(messages.router, prefix=_API_PREFIX)
app.include_router(alert_rules.router, prefix=_API_PREFIX)
app.include_router(openvpn_buffer_guard.router, prefix=_API_PREFIX)
app.include_router(dns_aaaa.router, prefix=_API_PREFIX)
app.include_router(dns_servers.router, prefix=_API_PREFIX)
app.include_router(openvpn_tuning.router, prefix=_API_PREFIX)
app.include_router(settings_router.router, prefix=_API_PREFIX)
app.include_router(maintenance.router, prefix=_API_PREFIX)
app.include_router(settings_reboot.router, prefix=_API_PREFIX)
app.include_router(settings_telegram.router, prefix=_API_PREFIX)
app.include_router(settings_vpn_network.router, prefix=_API_PREFIX)
app.include_router(settings_cloudflare.router, prefix=_API_PREFIX)
app.include_router(backups.router, prefix=_API_PREFIX)
app.include_router(node_sync.router, prefix=_API_PREFIX)
app.include_router(nodes.router, prefix=_API_PREFIX)
app.include_router(routing.router, prefix=_API_PREFIX)
app.include_router(warper.router, prefix=_API_PREFIX)
app.include_router(awg2.router, prefix=_API_PREFIX)
app.include_router(cidr_db.router, prefix=_API_PREFIX)
app.include_router(traffic.router, prefix=_API_PREFIX)
app.include_router(client_access.router, prefix=_API_PREFIX)
app.include_router(unlock_codes.router, prefix=_API_PREFIX)
app.include_router(edit_files.router, prefix=_API_PREFIX)
app.include_router(security.router, prefix=_API_PREFIX)
app.include_router(public_download.router, prefix=_API_PREFIX)
app.include_router(legacy_gone.configs_router, prefix=_API_PREFIX)
app.include_router(legacy_gone.public_router, prefix=_API_PREFIX)
if _ACCESS_PREFIX:
    app.include_router(legacy_gone.public_router, prefix="/api")
app.include_router(public_portal.router, prefix=_API_PREFIX)
# Portal subdomain links are always https://portal…/api/… and /p/… (no ACCESS_PATH).
# When the panel itself lives under ACCESS_PATH, also expose public portal API at root /api.
if _ACCESS_PREFIX:
    app.include_router(public_portal.router, prefix="/api")
app.include_router(client_portal.router, prefix=_API_PREFIX)
app.include_router(server_monitor.router, prefix=_API_PREFIX)
app.include_router(logs.router, prefix=_API_PREFIX)
app.include_router(system.router, prefix=_API_PREFIX)
app.include_router(tg_mini.router, prefix=_API_PREFIX)
app.include_router(telegram_webhook.router, prefix=_API_PREFIX)
app.include_router(site_diagnostics.router, prefix=_API_PREFIX)
app.include_router(tasks.router, prefix=_API_PREFIX)
app.include_router(feature_toggles.router, prefix=_API_PREFIX)
app.include_router(feature_toggles.feature_modules_router, prefix=_API_PREFIX)
app.include_router(ip_blocked.router)


@app.middleware("http")
async def portal_host_path_gate_middleware(request, call_next):
    """On portal_domain Host, only /p/, /api/public/, /assets are reachable (else 404)."""
    from fastapi.responses import PlainTextResponse

    from app.services.portal_host_gate import (
        get_cached_portal_domain,
        is_portal_path_allowed,
        normalize_request_host,
    )

    from starlette.concurrency import run_in_threadpool

    host = normalize_request_host(request.headers.get("host"))
    if not host:
        return await call_next(request)
    path = request.url.path or "/"
    if is_portal_path_allowed(path):
        return await call_next(request)

    portal = await run_in_threadpool(get_cached_portal_domain)
    if portal and host == portal:
        return PlainTextResponse("Not Found", status_code=404)
    return await call_next(request)


@app.middleware("http")
async def feature_guard_middleware(request, call_next):
    path = request.url.path
    normalized = None
    if is_api_path(path, settings):
        normalized = strip_access_path(path, settings)
    elif _ACCESS_PREFIX and (path == "/api" or path.startswith("/api/")):
        normalized = path
    if normalized is not None:
        from app.services.feature_guards import blocked_json_response, check_path_access, get_feature_service

        blocked = check_path_access(normalized, service=get_feature_service())
        if blocked is not None:
            module_key, _ = blocked
            return blocked_json_response(module_key)
    return await call_next(request)


@app.middleware("http")
async def ip_restriction_middleware(request, call_next):
    path = request.url.path
    api = _API_PREFIX
    # Mini App is opened from mobile networks, so the panel allowlist must not
    # apply to it. Banned/scanner IPs are still refused; hashed assets are the
    # only exception, otherwise every JS chunk would cost a DB round-trip.
    tg_mini_hard_deny_only = path.startswith(f"{api}/tg-mini") and not path.startswith(
        f"{api}/tg-mini/assets/"
    )
    exempt = (
        path.startswith(f"{api}/public/")
        or path.startswith("/api/public/")
        or path.startswith(f"{api}/tg-mini")
        or path.startswith(f"{api}/telegram/webhook/")
        or path.startswith(f"{api}/ip-blocked")
        or (not _portal_root_conflict() and (path == "/p" or path.startswith("/p/")))
        or (_ACCESS_PREFIX and (path.startswith(f"{_ACCESS_PREFIX}/p/") or path == f"{_ACCESS_PREFIX}/p"))
        or path.startswith("/assets/")
        or path == "/assets"
        or (_ACCESS_PREFIX and path.startswith(f"{_ACCESS_PREFIX}/assets"))
        or path
        in (
            f"{api}/health",
            with_access_path(settings, "/ip-blocked"),
        )
    )
    if exempt and not tg_mini_hard_deny_only:
        return await call_next(request)

    from fastapi.responses import JSONResponse, RedirectResponse
    from starlette.concurrency import run_in_threadpool

    client_ip = ip_restriction_service.get_client_ip(request)
    if path == f"{api}/health/deep" and _is_loopback_ip(client_ip):
        return await call_next(request)
    # Runs on every non-exempt request: SQLite must not block the event loop.
    verdict = await run_in_threadpool(
        _ip_restriction_verdict, client_ip, path, hard_deny_only=tg_mini_hard_deny_only
    )
    if verdict == "hard_deny":
        return JSONResponse(status_code=403, content={"detail": "Адрес временно заблокирован"})
    if verdict == "deny":
        accept = request.headers.get("accept", "")
        if is_api_path(path, settings) or "application/json" in accept:
            return JSONResponse(status_code=403, content={"detail": "Доступ запрещён с вашего IP"})
        return RedirectResponse(url=with_access_path(settings, "/ip-blocked"), status_code=302)
    return await call_next(request)


def _is_loopback_ip(value: str) -> bool:
    import ipaddress

    raw = (value or "").strip()
    if raw.startswith("::ffff:"):
        raw = raw[7:]
    try:
        return ipaddress.ip_address(raw).is_loopback
    except ValueError:
        return False


def _ip_restriction_verdict(client_ip: str, path: str, *, hard_deny_only: bool = False) -> str | None:
    """``hard_deny``, ``deny`` (attempt recorded) or ``None`` when the IP may pass.

    ``hard_deny_only`` is used by exempt surfaces (Mini App): a banned IP is
    refused, but the panel allowlist and denied-access bookkeeping are skipped.
    """
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        # One settings snapshot per request: the allowed/scanner checks reuse it,
        # otherwise each one re-reads app_settings (core-01-F1).
        ip_settings = ip_restriction_service.get_settings(db)
        if ip_restriction_service.should_hard_deny(db, client_ip, settings=ip_settings):
            return "hard_deny"
        if hard_deny_only:
            return None
        if ip_settings.get("ip_restriction_enabled") and not ip_restriction_service.is_ip_allowed(
            db, client_ip, settings=ip_settings
        ):
            if ip_restriction_service.should_count_denied_access(path):
                ip_restriction_service.record_denied_access(db, client_ip)
            return "deny"
        return None
    finally:
        db.close()


app.add_middleware(ApiRateLimitMiddleware)


def _register_openapi_docs_routes() -> None:
    from fastapi import Request
    from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
    from fastapi.responses import JSONResponse

    from app.services.openapi_docs_gate import assert_openapi_docs_access

    @app.get(f"{with_access_path(settings, '/openapi.json')}", include_in_schema=False)
    async def protected_openapi_schema(request: Request):
        assert_openapi_docs_access(request)
        return JSONResponse(app.openapi())

    @app.get(f"{with_access_path(settings, '/docs')}", include_in_schema=False)
    async def protected_swagger_ui(request: Request):
        assert_openapi_docs_access(request)
        openapi_url = with_access_path(settings, "/openapi.json")
        return get_swagger_ui_html(openapi_url=openapi_url, title=f"{settings.app_name} — Swagger UI")

    @app.get(f"{with_access_path(settings, '/redoc')}", include_in_schema=False)
    async def protected_redoc(request: Request):
        assert_openapi_docs_access(request)
        openapi_url = with_access_path(settings, "/openapi.json")
        return get_redoc_html(openapi_url=openapi_url, title=f"{settings.app_name} — ReDoc")


_register_openapi_docs_routes()


@app.get(f"{_API_PREFIX}/health")
def health(request: Request):
    from app.services.health_checks import app_started_at, build_light_health
    from app.services.openapi_docs_gate import has_admin_bearer

    payload = build_light_health()
    # Public callers see only the status; the settings UI needs the process start time
    # to dismiss its "restart the panel" banner.
    if has_admin_bearer(request):
        payload["started_at"] = app_started_at()
    return payload


@app.get(f"{_API_PREFIX}/health/deep")
def health_deep(request: Request):

    from app.database import SessionLocal
    from app.services.health_checks import assert_health_deep_access, build_deep_health

    assert_health_deep_access(request)
    db = SessionLocal()
    try:
        return build_deep_health(db)
    finally:
        db.close()


@app.get(f"{with_access_path(settings, '/robots.txt')}", include_in_schema=False)
def robots_txt():
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(build_robots_txt(), media_type="text/plain")


@app.get(f"{with_access_path(settings, '/.well-known/security.txt')}", include_in_schema=False)
def security_txt():
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(build_security_txt(get_panel_branding()), media_type="text/plain")


def _mount_frontend(app: FastAPI) -> None:
    from pathlib import Path

    from fastapi.responses import RedirectResponse

    from app.services.frontend_assets import FrontendAssets

    dist = settings.frontend_dist_path
    if not dist.is_absolute():
        dist = Path(__file__).resolve().parents[1] / dist
    if not dist.is_dir():
        return

    assets_dir = dist / "assets"
    assets_mount = f"{_ACCESS_PREFIX}/assets" if _ACCESS_PREFIX else "/assets"
    if assets_dir.is_dir():
        app.mount(assets_mount, FrontendAssets(dist=dist), name="frontend-assets")
        # Portal host serves /p/… at domain root and must load /assets without ACCESS_PATH.
        if _ACCESS_PREFIX:
            app.mount("/assets", FrontendAssets(dist=dist), name="frontend-assets-portal-root")

    dist_root = dist.resolve()
    index_file = dist / "index.html"
    spa_prefix = _ACCESS_PREFIX or ""

    if _ACCESS_PREFIX:
        @app.get(_ACCESS_PREFIX, include_in_schema=False)
        async def redirect_access_path_trailing_slash():
            return RedirectResponse(url=f"{_ACCESS_PREFIX}/", status_code=301)

        # The portal lives at the domain root as /p/…; when the panel itself was put
        # under /p, registering the portal first would shadow every panel page.
        if not _portal_root_conflict():

            @app.get("/p", include_in_schema=False)
            @app.get("/p/{full_path:path}", include_in_schema=False)
            async def serve_portal_spa_root(request: Request, full_path: str = ""):
                """Client portal pages on the portal host (ignore panel ACCESS_PATH)."""
                from app.services.html_csp import serve_html_with_nonce

                return serve_html_with_nonce(request, index_file, portal_root=True)

    @app.api_route(
        f"{_API_PREFIX}/{{rest:path}}",
        methods=["POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        include_in_schema=False,
    )
    async def api_route_not_found(rest: str):
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="Not found")

    spa_route = f"{spa_prefix}/{{full_path:path}}" if spa_prefix else "/{full_path:path}"

    @app.get(spa_route, include_in_schema=False)
    async def serve_spa(full_path: str, request: Request):
        api_segment = _API_PREFIX[len(spa_prefix) :].strip("/")
        if full_path.startswith(f"{api_segment}/") or full_path == api_segment or is_scanner_probe_path(full_path):
            from fastapi import HTTPException

            raise HTTPException(status_code=404)
        # When ACCESS_PATH is set (unless it is /p itself), /p/… is handled by serve_portal_spa_root.
        # Without ACCESS_PATH, portal pages share this catch-all at domain root.
        portal_root = (not spa_prefix) and (full_path == "p" or full_path.startswith("p/"))
        return _spa_file_response(
            request,
            full_path,
            dist_root=dist_root,
            index_file=index_file,
            portal_root=portal_root,
        )


def _spa_file_response(request, full_path: str, *, dist_root, index_file, portal_root: bool = False):
    from fastapi.responses import FileResponse

    from app.services.html_csp import serve_html_with_nonce

    if full_path and "\x00" not in full_path:
        candidate = (dist_root / full_path).resolve()
        if candidate.is_relative_to(dist_root) and candidate.is_file():
            if candidate == index_file.resolve() or candidate.suffix.lower() == ".html":
                return serve_html_with_nonce(request, index_file, portal_root=portal_root)
            return FileResponse(candidate)
    return serve_html_with_nonce(request, index_file, portal_root=portal_root)


if settings.serve_frontend:
    _mount_frontend(app)
