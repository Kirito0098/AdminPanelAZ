"""Notify admins when a node stays offline longer than the configured grace period."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, literal, or_
from sqlalchemy.orm import Session

from app.models import AppSetting, Node, NodeStatus
from app.services.action_log import log_action
from app.services.admin_notify import admin_notify_service

logger = logging.getLogger(__name__)

GRACE_SETTING_KEY = "node_offline_notify_grace_seconds"
DEFAULT_GRACE_SECONDS = 180
MIN_GRACE_SECONDS = 60
MAX_GRACE_SECONDS = 86400
ALERT_SENT_META_KEY = "tg_offline_alert_sent"
OFFLINE_SINCE_META_KEY = "offline_since"
ALERT_INFLIGHT_META_KEY = "tg_offline_alert_inflight_at"
LAST_RECOVERY_META_KEY = "tg_offline_last_recovery_at"
FLAP_COUNT_META_KEY = "tg_offline_flap_count"
INFLIGHT_LEASE_SECONDS = 300
REALERT_COOLDOWN_SECONDS = 600
FLAP_WINDOW_SECONDS = 3600
ERROR_MAX_LEN = 300
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def clamp_grace_seconds(value: int | float | str | None) -> int:
    try:
        seconds = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_GRACE_SECONDS
    return max(MIN_GRACE_SECONDS, min(MAX_GRACE_SECONDS, seconds))


def get_node_offline_grace_seconds(db: Session) -> int:
    row = db.query(AppSetting).filter(AppSetting.key == GRACE_SETTING_KEY).first()
    if not row or row.value is None or str(row.value).strip() == "":
        return DEFAULT_GRACE_SECONDS
    return clamp_grace_seconds(row.value)


def set_node_offline_grace_seconds(db: Session, seconds: int) -> int:
    value = str(clamp_grace_seconds(seconds))
    row = db.query(AppSetting).filter(AppSetting.key == GRACE_SETTING_KEY).first()
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=GRACE_SETTING_KEY, value=value))
    return int(value)


def _host_label(node: Node) -> str:
    host = node.host.strip() or "—"
    port = node.port
    if port:
        return f"{host}:{port}"
    return host


def _parse_meta(raw: str | None) -> dict:
    try:
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def _meta(node: Node) -> dict:
    return _parse_meta(node.node_metadata)


def _meta_contract():
    raw = Node.node_metadata
    return case(
        (or_(raw.is_(None), raw == "", func.json_valid(raw) == 0), literal("{}")),
        else_=raw,
    )


def _meta_extract(path: str):
    return func.json_extract(_meta_contract(), path)


def _json_arg(value):
    if isinstance(value, (bool, dict, list)):
        return func.json(json.dumps(value, ensure_ascii=False))
    return value


def _update_meta(
    db: Session,
    node: Node,
    *,
    updates: dict | None = None,
    deletes: tuple[str, ...] | list[str] = (),
    conditions: tuple | list = (),
) -> bool:
    expression = _meta_contract()
    for key, value in (updates or {}).items():
        expression = func.json_set(expression, f"$.{key}", _json_arg(value))
    for key in deletes:
        expression = func.json_remove(expression, f"$.{key}")
    query = db.query(Node).filter(Node.id == node.id)
    for condition in conditions:
        query = query.filter(condition)
    updated = query.update({Node.node_metadata: expression}, synchronize_session=False)
    db.commit()
    try:
        if node in db:
            db.expire(node, ["node_metadata"])
    except Exception:  # noqa: BLE001 - detached node keeps its stale copy; caller refreshes
        pass
    return bool(updated)


def _fresh_meta(db: Session, node_id: int) -> dict:
    raw = db.query(Node.node_metadata).filter(Node.id == node_id).scalar()
    return _parse_meta(raw)


def _missing_meta_key(key: str):
    return or_(_meta_extract(f"$.{key}").is_(None), _meta_extract(f"$.{key}") == "")


def _parse_iso(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _format_duration(seconds: float) -> str:
    secs = max(0, int(seconds))
    if secs < 60:
        return f"{secs} с"
    mins, rem = divmod(secs, 60)
    if rem:
        return f"{mins} мин {rem} с"
    return f"{mins} мин"


def _sanitize_error(error: str | None) -> str | None:
    if error is None:
        return None
    text = _CONTROL_CHARS_RE.sub(" ", str(error))
    text = " ".join(text.split())
    if len(text) > ERROR_MAX_LEN:
        text = text[: ERROR_MAX_LEN - 1].rstrip() + "…"
    return text or None


def _ensure_offline_since(db: Session, node: Node, *, now: datetime) -> dict:
    meta = _fresh_meta(db, node.id)
    if meta.get(OFFLINE_SINCE_META_KEY):
        return meta
    last_seen = _aware(node.last_seen_at)
    anchor = (last_seen or now).isoformat()
    _update_meta(
        db,
        node,
        updates={OFFLINE_SINCE_META_KEY: anchor},
        conditions=[_missing_meta_key(OFFLINE_SINCE_META_KEY)],
    )
    return _fresh_meta(db, node.id)


def _offline_seconds(node: Node, now: datetime, *, meta: dict | None = None) -> float:
    if meta is None:
        meta = _meta(node)
    raw_since = meta.get(OFFLINE_SINCE_META_KEY)
    anchor = _parse_iso(raw_since if isinstance(raw_since, str) else None)
    if anchor is None:
        anchor = _aware(node.last_seen_at)
    if anchor is None:
        return 0.0
    return float(max(0, int((now - anchor).total_seconds())))


def _transition_details(
    node: Node,
    *,
    error: str | None = None,
    offline_seconds: float | None = None,
    grace_seconds: int | None = None,
) -> str:
    parts = [
        f"node_id={node.id}",
        f"name={node.name}",
        f"host={_host_label(node)}",
    ]
    if offline_seconds is not None:
        parts.append(f"offline_for={_format_duration(offline_seconds)}")
    if grace_seconds is not None:
        parts.append(f"grace={_format_duration(grace_seconds)}")
    clean_error = _sanitize_error(error)
    if clean_error:
        parts.append(f"error={clean_error}")
    return "\n".join(parts)


def _notify_details(
    *,
    error: str | None,
    offline_seconds: float,
    grace_seconds: int,
    host: str,
    flap_count: int = 0,
) -> str:
    lines = [
        f"Офлайн {_format_duration(offline_seconds)} (порог {_format_duration(grace_seconds)})",
        f"Хост: {host}",
    ]
    if flap_count >= 2:
        lines.append(f"Повторные обрывы: {flap_count} (флаппинг)")
    clean_error = _sanitize_error(error)
    if clean_error:
        lines.append(clean_error)
    return "\n".join(lines)


def _handle_online(db: Session, node: Node) -> None:
    now = datetime.now(timezone.utc)
    meta = _fresh_meta(db, node.id)
    db.commit()
    was_sent = bool(meta.get(ALERT_SENT_META_KEY))
    if not was_sent:
        present = tuple(
            key
            for key in (ALERT_SENT_META_KEY, OFFLINE_SINCE_META_KEY, ALERT_INFLIGHT_META_KEY)
            if key in meta
        )
        if present:
            _update_meta(db, node, deletes=present)
        return
    details = _transition_details(node)
    admin_notify_service.send_node_online(
        db,
        node_id=node.id,
        node_name=node.name,
        details=f"Хост: {_host_label(node)}",
    )
    previous_recovery = _parse_iso(meta.get(LAST_RECOVERY_META_KEY))
    flap_count = int(meta.get(FLAP_COUNT_META_KEY) or 0)
    if previous_recovery is not None and (now - previous_recovery).total_seconds() < FLAP_WINDOW_SECONDS:
        flap_count += 1
    else:
        flap_count = 1
    _update_meta(
        db,
        node,
        updates={
            LAST_RECOVERY_META_KEY: now.isoformat(),
            FLAP_COUNT_META_KEY: flap_count,
        },
        deletes=(ALERT_SENT_META_KEY, OFFLINE_SINCE_META_KEY, ALERT_INFLIGHT_META_KEY),
    )
    log_action(db, action="node_online", username="system", details=details)


def _handle_offline(db: Session, node: Node, *, error: str | None = None) -> None:
    now = datetime.now(timezone.utc)
    meta = _ensure_offline_since(db, node, now=now)
    if meta.get(ALERT_SENT_META_KEY):
        db.commit()
        return
    grace = get_node_offline_grace_seconds(db)
    db.commit()
    offline_sec = _offline_seconds(node, now, meta=meta)
    if offline_sec < grace:
        return
    last_recovery = _parse_iso(meta.get(LAST_RECOVERY_META_KEY))
    if last_recovery is not None and (now - last_recovery).total_seconds() < REALERT_COOLDOWN_SECONDS:
        return

    stale_iso = (now - timedelta(seconds=INFLIGHT_LEASE_SECONDS)).isoformat()
    inflight = _meta_extract(f"$.{ALERT_INFLIGHT_META_KEY}")
    claimed = _update_meta(
        db,
        node,
        updates={ALERT_INFLIGHT_META_KEY: now.isoformat()},
        conditions=[
            func.coalesce(_meta_extract(f"$.{ALERT_SENT_META_KEY}"), 0) != 1,
            or_(inflight.is_(None), inflight == "", inflight < stale_iso),
        ],
    )
    if not claimed:
        return
    try:
        admin_notify_service.send_node_offline(
            db,
            node_id=node.id,
            node_name=node.name,
            details=_notify_details(
                error=error,
                offline_seconds=offline_sec,
                grace_seconds=grace,
                host=_host_label(node),
                flap_count=int(meta.get(FLAP_COUNT_META_KEY) or 0),
            ),
        )
    except Exception:
        db.rollback()
        _update_meta(db, node, deletes=(ALERT_INFLIGHT_META_KEY,))
        raise
    _update_meta(
        db,
        node,
        updates={ALERT_SENT_META_KEY: True},
        deletes=(ALERT_INFLIGHT_META_KEY,),
    )
    details = _transition_details(
        node,
        error=error,
        offline_seconds=offline_sec,
        grace_seconds=grace,
    )
    log_action(db, action="node_offline", username="system", details=details)


def evaluate_node_offline_notify(
    db: Session,
    node: Node,
    *,
    prev_status: NodeStatus | None = None,
    new_status: NodeStatus | None = None,
    error: str | None = None,
) -> None:
    """Evaluate sustained offline / recovery alerts after each health update.

    ``prev_status`` is accepted for call-site compatibility; grace uses duration, not the edge alone.
    """
    del prev_status
    status = new_status if new_status is not None else node.status
    try:
        if status == NodeStatus.online:
            _handle_online(db, node)
            return
        if status == NodeStatus.offline:
            _handle_offline(db, node, error=error)
    except Exception as exc:
        db.rollback()
        logger.warning(
            "Node status notify failed for node_id=%s: %s",
            node.id,
            exc,
        )
