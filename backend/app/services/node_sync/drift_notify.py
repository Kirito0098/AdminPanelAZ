"""Persisted HA drift notification state: transition alerts, cooldown and recovery."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.services.app_setting_store import _get_setting, _set_setting

logger = logging.getLogger(__name__)

DRIFT_NOTIFY_STATE_KEY = "node_sync_drift_notify_state"


def _load_state(db: Session) -> dict[str, dict[str, Any]]:
    try:
        raw = _get_setting(db, DRIFT_NOTIFY_STATE_KEY, "{}")
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(key): value
        for key, value in data.items()
        if isinstance(value, dict) and value.get("active")
    }


def _save_state(db: Session, state: dict[str, dict[str, Any]]) -> None:
    _set_setting(
        db,
        DRIFT_NOTIFY_STATE_KEY,
        json.dumps(state, ensure_ascii=False, sort_keys=True),
        commit=True,
    )


def _state_lock(db: Session):
    from app.services.admin_notify import _notify_state_lock

    return _notify_state_lock(db)


def _dispatch(db: Session, sends: list[dict[str, Any]]) -> None:
    if not sends:
        return
    try:
        from app.services.admin_notify import admin_notify_service
    except Exception as exc:  # noqa: BLE001 - notification failure must not undo reconcile
        logger.warning("HA drift notify import failed: %s", exc)
        return
    for payload in sends:
        try:
            admin_notify_service.send(
                db,
                "node_sync_drift",
                details=json.dumps(payload, ensure_ascii=False),
            )
        except Exception as exc:  # noqa: BLE001 - one failed send must not stop the rest
            logger.warning("HA drift notify send failed group=%s: %s", payload.get("group_id"), exc)


def _claim_transitions(
    state: dict[str, dict[str, Any]],
    drift_items: list[dict[str, Any]],
    *,
    now: datetime,
) -> tuple[list[dict[str, Any]], bool]:
    sends: list[dict[str, Any]] = []
    changed = False
    for item in drift_items:
        if item.get("notify") is False:
            continue
        group_id = item.get("group_id")
        if group_id is None:
            continue
        key = str(group_id)
        previous = state.get(key) or {}
        suspended = bool(item.get("auto_heal_suspended"))
        is_new = not previous.get("active")
        newly_suspended = previous.get("active") and suspended and not previous.get("suspended")
        if is_new or newly_suspended:
            sends.append(dict(item))
        if is_new or suspended != bool(previous.get("suspended")) or previous.get("summary") != item.get("summary"):
            state[key] = {
                "active": True,
                "suspended": suspended,
                "name": item.get("name"),
                "shared_domain": item.get("shared_domain"),
                "summary": item.get("summary"),
                "at": now.isoformat(),
            }
            changed = True
    return sends, changed


def _claim_recoveries(
    state: dict[str, dict[str, Any]],
    healthy_groups: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    sends: list[dict[str, Any]] = []
    changed = False
    for group in healthy_groups:
        group_id = group.get("group_id")
        if group_id is None:
            continue
        key = str(group_id)
        previous = state.pop(key, None)
        if not previous or not previous.get("active"):
            continue
        changed = True
        sends.append(
            {
                "group_id": group_id,
                "name": group.get("name") or previous.get("name") or "",
                "shared_domain": group.get("shared_domain") or previous.get("shared_domain") or "",
                "summary": "Расхождение устранено: группа снова синхронизирована",
                "hint": "Проверка паритета пройдена",
                "resolved": True,
            }
        )
    return sends, changed


def notify_drift_items(db: Session, drift_items: list[dict[str, Any]]) -> None:
    if not drift_items:
        return
    now = datetime.now(timezone.utc)
    with _state_lock(db):
        state = _load_state(db)
        sends, changed = _claim_transitions(state, drift_items, now=now)
        if changed:
            _save_state(db, state)
    _dispatch(db, sends)


def notify_reconcile_outcome(
    db: Session,
    *,
    drift_items: list[dict[str, Any]],
    healthy_groups: list[dict[str, Any]],
) -> None:
    if not drift_items and not healthy_groups:
        return
    now = datetime.now(timezone.utc)
    with _state_lock(db):
        state = _load_state(db)
        drift_sends, drift_changed = _claim_transitions(state, drift_items, now=now)
        recovery_sends, recovery_changed = _claim_recoveries(state, healthy_groups)
        if drift_changed or recovery_changed:
            _save_state(db, state)
    _dispatch(db, drift_sends + recovery_sends)
