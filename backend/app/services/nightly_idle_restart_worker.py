"""Nightly panel restart when no active web sessions (ported from AdminAntizapret)."""

from __future__ import annotations

import asyncio
import logging
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.active_web_session import active_web_session_service
from app.services.background_gate import run_background_step
from app.services.cron_schedule import cron_matches_now
from app.services.db_compaction import has_active_tasks
from app.services.node_update import resolve_repo_root
from app.services.system_update import update_incomplete

logger = logging.getLogger(__name__)


def _already_ran_this_minute(db: Session, now: datetime) -> bool:
    last_raw = _get_setting(db, "nightly_idle_restart_last_run", "")
    if not last_raw:
        return False
    try:
        last = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        return last.astimezone(timezone.utc).replace(second=0, microsecond=0) == now.astimezone(
            timezone.utc
        ).replace(second=0, microsecond=0)
    except ValueError:
        return False


def _is_nightly_idle_restart_enabled() -> bool:
    """Runtime gate — settings + nightly_idle_restart toggle can flip without restart."""
    settings = get_settings()
    if not settings.nightly_idle_restart_enabled:
        return False
    from app.services.feature_guards import get_feature_service

    return get_feature_service().is_enabled("nightly_idle_restart")


def run_nightly_idle_restart_once() -> dict:
    if not _is_nightly_idle_restart_enabled():
        return {"status": "disabled"}

    settings = get_settings()
    # Server clock: "night" is where the server is, not in UTC.
    now = datetime.now().astimezone()
    if not cron_matches_now(settings.nightly_idle_restart_cron, now):
        return {"status": "skipped", "reason": "cron_mismatch"}

    db = SessionLocal()
    try:
        if _already_ran_this_minute(db, now):
            return {"status": "skipped", "reason": "already_ran"}

        if update_incomplete(resolve_repo_root() or Path()):
            logger.warning("Nightly idle restart skipped: the last panel update is not finished")
            return {"status": "skipped", "reason": "update_incomplete"}

        if has_active_tasks():
            logger.info("Nightly idle restart skipped: a background task is running")
            return {"status": "skipped", "reason": "active_tasks"}

        active_web_session_service.cleanup_stale_for_nightly(db)
        active_count = active_web_session_service.count_active_sessions(db)
        if active_count > 0:
            logger.info("Nightly idle restart skipped: active sessions=%s", active_count)
            _set_setting(db, "nightly_idle_restart_last_run", now.isoformat(), commit=True)
            return {"status": "skipped", "reason": "active_sessions", "active_count": active_count}

        service_name = settings.admin_panel_az_service_name.strip() or "adminpanelaz.service"
        # --no-block: a waiting systemctl dies with this very service and reports a false failure.
        _set_setting(db, "nightly_idle_restart_last_run", now.isoformat(), commit=True)
        subprocess.run(
            ["systemctl", "--no-block", "restart", service_name],
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        logger.info("Nightly idle restart: service restarted (%s)", service_name)
        return {"status": "restarted", "service": service_name}
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or exc.stdout or str(exc)).strip()
        logger.error("Nightly idle restart failed: %s", err)
        return {"status": "error", "error": err}
    except Exception as exc:
        logger.exception("Nightly idle restart failed: %s", exc)
        return {"status": "error", "error": str(exc)}
    finally:
        db.close()


async def run_nightly_idle_restart_loop() -> None:
    """Nightly idle restart — re-checks enable flags each minute (no startup-only exit)."""
    while True:
        try:
            await asyncio.sleep(60)
            if not _is_nightly_idle_restart_enabled():
                logger.debug("nightly_idle_restart skipped — disabled")
                continue
            result = await run_background_step(run_nightly_idle_restart_once) or {}
            if result.get("status") == "restarted":
                logger.info("Nightly idle restart worker: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Nightly idle restart worker error: %s", exc)
