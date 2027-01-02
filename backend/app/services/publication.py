"""Panel side of two-phase publication. The independent watcher owns restarts and recovery."""

from __future__ import annotations

import math
import os
import time
import uuid
from contextlib import contextmanager
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from app.config import get_settings
from app.database import SessionLocal, resolve_main_db_path
from app.models import AppSetting
from app.schemas import validate_publish_domain
from app.services import publication_watchdog as watch
from app.services.client_portal import set_portal_domain
from app.services.ip_restriction import request_scheme
from app.services.panel_paths import access_path, api_prefix
from app.services.process_identity import current_process_owner


def _arm() -> dict:
    from app.services import background_gate
    from app.services.node_update import update_lock
    from app.services.task_conflicts import exclude_publication

    invocation = os.environ.get("INVOCATION_ID")
    if not invocation or not watch.JOURNAL.is_file():
        raise RuntimeError("Безопасная публикация недоступна: проверьте установку службы и журнала")
    watch.systemctl("is-enabled", watch.UNIT)
    watch.systemctl("is-active")
    state = {
        "operation_id": uuid.uuid4().hex,
        "previous": invocation,
        "owner": current_process_owner(),
        "boot": watch.boot_id(),
        "deadline": watch.now() + 240,
    }
    with SessionLocal() as db, exclude_publication(db), update_lock(watch.ROOT), watch.locked():
        if background_gate.background_pause_requested():
            raise RuntimeError("Дождитесь перезапуска панели после восстановления")
        if watch.load():
            raise RuntimeError("Другая публикация ещё не завершена")
        # Refresh the idle helper after an upgrade. It cannot claim an operation until we release the lock.
        watch.systemctl("restart", watch.UNIT)
        watch.journal_dir(state).mkdir(mode=0o700)
        watch.save(state, "arming")
    try:
        limit = watch.now() + 10
        while watch.now() < limit:
            current = watch.load()
            if current and current["operation_id"] == state["operation_id"] and current["phase"] == "armed":
                watch.journal(state, "prepare")
                with watch.locked():
                    current = watch.load()
                    if not current or current != {**state, "phase": "armed"} or watch.expired(current):
                        break
                    watch.save(state, "applying", deadline=watch.now() + 1300)
                return state
            time.sleep(0.1)
        raise RuntimeError("Служба автоматического возврата не подтвердила готовность")
    except BaseException:
        # No setup command or DB write has run. Do not leave an unavailable unit blocking repairs.
        with watch.locked():
            current = watch.load()
            if current and current["operation_id"] == state["operation_id"] and current["phase"] in {"arming", "armed"}:
                watch.discard(current)
        raise


def _update(state: dict, phase: str, **fields) -> None:
    with watch.locked():
        if watch.load() != state or watch.expired(state):
            raise RuntimeError("Истекло время применения настроек")
        watch.save(state, phase, **fields)


@contextmanager
def applying(payload: dict):
    state = _arm()
    try:
        if payload.get("configure_portal"):
            portal = payload["portal_domain"]
            with SessionLocal() as db:
                old = db.query(AppSetting).filter_by(key="portal_domain").one_or_none()
                _update(state, "applying", database=str(resolve_main_db_path()), portal=portal,
                        old_portal=old.value if old else None)
                set_portal_domain(db, portal, panel_domain=payload.get("domain"))
                db.commit()
        yield state
        if state["phase"] != "restart":
            raise RuntimeError("Публикация не подготовлена к перезапуску")
    except BaseException:
        with watch.locked():
            current = watch.load()
            if current and current["operation_id"] == state["operation_id"] and current["phase"] == "applying":
                watch.save(current, "rollback")
        raise


def schedule_restart(state: dict, payload: dict, reported_url: str) -> str:
    mode = payload["mode"]
    proxy = mode.startswith("nginx_")
    scheme = "http" if mode == "http_direct" else "https"
    host = payload.get("direct_host") or payload.get("domain") or urlsplit(reported_url).hostname
    if not host or ":" in host or not validate_publish_domain(host):
        raise RuntimeError("Невозможно определить адрес для подтверждения публикации")
    port = (payload.get("https_public_port") or 443) if proxy else (payload.get("backend_port") or 8000)
    suffix = "" if port == (443 if scheme == "https" else 80) else f":{port}"
    url = f"{scheme}://{host.lower()}{suffix}{payload.get('access_path') or ''}/"
    # Allow the task to persist its result before systemd stops the whole panel cgroup.
    _update(state, "restart", access_url=url, proxy=proxy, restart_at=watch.now() + 2, deadline=watch.now() + 30)
    return url


def _matches(request: Request, state: dict, action: str) -> bool:
    target = urlsplit(state["access_url"])
    origin = f"{target.scheme}://{target.netloc}"
    origins = request.headers.getlist("origin")
    # Browsers may omit Origin on same-origin GET. Never infer the POST origin from a forwarded header.
    if (action == "confirm" or origins) and origins != [origin]:
        return False
    hosts = request.headers.getlist("host")
    if len(hosts) != 1 or request_scheme(request) != target.scheme:
        return False
    host = hosts[0].lower()
    settings = get_settings()
    if host != target.netloc:
        # Our nginx sends $host (port stripped), not $http_host.
        if not (state["proxy"] and settings.behind_nginx and host == target.hostname
                and settings.https_public_port == (target.port or 443)):
            return False
    expected = f"{api_prefix(settings)}/settings/vpn-network/publication/{action}"
    return access_path(settings) == target.path.rstrip("/") and request.scope["path"] == expected


def pending(request: Request) -> dict | None:
    state = watch.load()
    if not state or state["phase"] != "pending" or watch.expired(state):
        return None
    return {
        "operation_id": state["operation_id"],
        "remaining_seconds": max(0, math.ceil(state["deadline"] - watch.now())),
        "access_url": state["access_url"],
        "can_confirm": _matches(request, state, "pending"),
    }


def decide(request: Request, operation_id: str, *, confirm: bool) -> str:
    if not watch.load():
        raise HTTPException(409, "Нет публикации для подтверждения")
    with watch.locked():
        state = watch.load()
        if not state or state["operation_id"] != operation_id or state["phase"] != "pending" or watch.expired(state):
            raise HTTPException(409, "Публикация уже завершена или время подтверждения истекло")
        if confirm and not _matches(request, state, "confirm"):
            raise HTTPException(403, "Подтвердите доступ по новому адресу панели")
        watch.save(state, "confirmed" if confirm else "rollback")
    return "Доступ подтверждён" if confirm else "Запущено восстановление прежнего доступа"
