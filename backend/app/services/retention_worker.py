"""Background retention purge loop."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.config import get_settings
from app.database import SessionLocal
from app.services.action_log import log_action
from app.services.admin_panel_notifications import write_admin_panel_notification
from app.services.app_setting_store import _set_setting
from app.services.env_file import RETENTION_ENV_PREFIXES, adopt_env_file_settings
from app.services.retention import _STORAGE, run_retention_purge, storage_lock
from app.services.shared_helpers import utcnow_naive
from app.services.storage_metrics import collect_daily, disk_sample, schedule_state, SCHEDULE_KEY
from app.services.traffic.rollup import rollup_old_samples
from app.services.background_gate import run_long_background_step

logger = logging.getLogger(__name__)


async def run_retention_loop() -> None:
    """Purge loop — re-checks RETENTION_ENABLED each tick (settings API can flip it)."""
    while True:
        try:
            await run_long_background_step(_tick)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - keep the scheduler alive after transient DB errors
            logger.exception("Retention tick failed")
        await asyncio.sleep(60)


def _first_run(now: datetime, clock: str, zone: str) -> datetime:
    if not clock:
        return now
    local = now.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone))
    hour, minute = map(int, clock.split(":"))
    first = local.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
    if first < local.replace(second=0, microsecond=0):
        first += timedelta(days=1)
    return first.astimezone(timezone.utc).replace(tzinfo=None)


def _tick() -> None:
    adopt_env_file_settings(RETENTION_ENV_PREFIXES)
    cfg = get_settings()
    now = utcnow_naive()
    with SessionLocal() as db:
        sample = disk_sample(db, now)
        collect_daily(db, now, sample, _STORAGE)
        previous = schedule_state(db)
        spec = [cfg.retention_enabled, cfg.retention_first_run, cfg.retention_timezone, cfg.retention_interval_hours]
        if not cfg.retention_enabled:
            if previous.get("spec") != spec:
                _set_setting(db, SCHEDULE_KEY, json.dumps({"spec": spec}), commit=True)
            return
        if previous.get("spec") == spec:
            due = datetime.fromisoformat(previous["next_run"])
        else:
            due = _first_run(now, cfg.retention_first_run, cfg.retention_timezone)
        total, free = sample["disk_total"], sample["disk_free"]
        above = (100 * (total - free) >= cfg.retention_threshold * total) if total else previous.get("high")
        high = bool(cfg.retention_pressure and above)
        pressure = high and not previous.get("high")
        state = {"spec": spec, "next_run": due.isoformat(), "high": high}
        if not pressure and due > now:
            if state != previous:
                _set_setting(db, SCHEDULE_KEY, json.dumps(state), commit=True)
            return
        try:
            with storage_lock(db):
                if due <= now:
                    interval = timedelta(hours=max(1, cfg.retention_interval_hours))
                    state["next_run"] = (due + ((now - due) // interval + 1) * interval).isoformat()
                # Claim this slot before the batched commits; a restart or failure
                # must not trigger the same cleanup or send repeated notifications.
                _set_setting(db, SCHEDULE_KEY, json.dumps(state), commit=True)
                try:
                    _purge_once(pressure=pressure)
                except Exception:  # noqa: BLE001 - batches already committed cannot be rolled back
                    logger.exception("Retention purge failed")
                    message = "Автоочистка прервана. Часть записей могла быть удалена. Проверьте журнал панели."
                    log_action(db, action="storage_auto_failed", details=message)
                    if cfg.retention_notify:
                        write_admin_panel_notification(
                            db, event_type="storage_auto_failed", level="error",
                            title="Ошибка автоочистки", message=message,
                        )
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            # A manual cleanup holds the lock. Leave the slot pending for the next tick.


def _purge_once(*, pressure: bool = False) -> None:
    db = SessionLocal()
    try:
        counts = run_retention_purge(db)
        rollup_old_samples(db)
        logger.info("Retention purge counts: %s", counts)
        trigger = "Порог заполнения" if pressure else "По расписанию"
        log_action(db, action="storage_auto", details=f"{trigger}. Обработано записей · {counts['total']}")
    finally:
        db.close()
