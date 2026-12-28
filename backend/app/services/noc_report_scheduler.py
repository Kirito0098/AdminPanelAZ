"""Scheduled daily/weekly NOC summary reports to admin Telegram (per-user)."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.noc_report import send_noc_report, send_weekly_image_report
from app.services.noc_schedule import due_daily_slot, due_weekly_slot
from app.services.background_gate import run_background_step

logger = logging.getLogger(__name__)

RETRY_PAUSE = timedelta(minutes=10)
_last_attempts: dict[str, datetime] = {}


def _is_telegram_enabled() -> bool:
    """Runtime gate — telegram module can flip without restart."""
    from app.services.feature_guards import get_feature_service

    return get_feature_service().is_enabled("telegram")


def _last_run_key(period: str, user_id: int) -> str:
    return f"noc_report_{period}_last_run:{user_id}"


def _already_sent(db: Session, key: str, slot: datetime) -> bool:
    last_raw = _get_setting(db, key, "")
    if not last_raw:
        return False
    try:
        last = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return last >= slot


def _should_attempt(db: Session, key: str, slot: datetime | None, now: datetime) -> bool:
    """True once per slot; a failed delivery is retried after a pause."""
    if slot is None or _already_sent(db, key, slot):
        return False
    previous = _last_attempts.get(key)
    if previous is not None and previous >= slot and now - previous < RETRY_PAUSE:
        return False
    _last_attempts[key] = now
    return True


def _actually_delivered(result: dict | None) -> bool:
    """True only when at least one Telegram delivery succeeded."""
    if not result:
        return False
    try:
        return int(result.get("sent") or 0) > 0
    except (TypeError, ValueError):
        return False


def process_user_noc_tick(
    db: Session,
    user: Any,
    *,
    now: datetime,
    settings: Any,
) -> list[dict]:
    results: list[dict] = []

    key = _last_run_key("daily", user.id)
    slot = due_daily_slot(user, now_utc=now, env_daily_cron=settings.noc_report_daily_cron)
    if _should_attempt(db, key, slot, now):
        result = send_noc_report(db, period="daily", recipients=[user])
        # Only stamp dedup on real delivery — skipped/zero-sent remain retryable.
        if _actually_delivered(result):
            _set_setting(db, key, now.isoformat(), commit=True)
        results.append({"user_id": user.id, "period": "daily", **result})

    # Text and image are stamped separately: the part that failed is retried alone.
    slot = due_weekly_slot(user, now_utc=now, env_weekly_cron=settings.noc_report_weekly_cron)
    result = {}
    key = _last_run_key("weekly", user.id)
    if _should_attempt(db, key, slot, now):
        result = send_noc_report(db, period="weekly", recipients=[user])
        if _actually_delivered(result):
            _set_setting(db, key, now.isoformat(), commit=True)
    image_key = _last_run_key("weekly_image", user.id)
    if settings.noc_report_weekly_image_enabled and _should_attempt(db, image_key, slot, now):
        result["image"] = send_weekly_image_report(db, recipients=[user])
        if _actually_delivered(result["image"]):
            _set_setting(db, image_key, now.isoformat(), commit=True)
    if result:
        results.append({"user_id": user.id, "period": "weekly", **result})

    return results


def run_noc_report_scheduler_tick(now: datetime | None = None) -> list[dict]:
    settings = get_settings()
    if not settings.noc_report_enabled:
        return [{"status": "disabled"}]

    now = now or datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        from app.services.noc_report import _notify_recipients

        results: list[dict] = []
        for user in _notify_recipients(db):
            try:
                results.extend(process_user_noc_tick(db, user, now=now, settings=settings))
            except Exception as exc:  # noqa: BLE001 - isolate individual recipient failures
                # Let the outer handler end this tick if the session cannot be recovered.
                db.rollback()
                user_id = user.id
                logger.exception(
                    "NOC report scheduler tick failed for user %s: %s",
                    user_id,
                    exc,
                )
                results.append({"status": "error", "user_id": user_id, "error": str(exc)})
        return results
    except Exception as exc:  # noqa: BLE001 - report the failed tick and let the next tick start fresh
        logger.exception("NOC report scheduler tick failed: %s", exc)
        return [{"status": "error", "error": str(exc)}]
    finally:
        db.close()


async def run_noc_report_scheduler_loop() -> None:
    """NOC report loop — re-checks noc_report + telegram each tick."""
    while True:
        try:
            settings = get_settings()
            interval = max(30, int(settings.noc_report_check_interval_seconds or 60))
            await asyncio.sleep(interval)
            settings = get_settings()
            if not settings.noc_report_enabled:
                logger.debug("noc_report_scheduler skipped — NOC_REPORT_ENABLED disabled")
                continue
            if not _is_telegram_enabled():
                logger.debug("noc_report_scheduler skipped — telegram module disabled")
                continue
            results = await run_background_step(run_noc_report_scheduler_tick) or []
            for result in results:
                if result.get("status") == "sent":
                    logger.debug("NOC report scheduler: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("NOC report scheduler error: %s", exc)
