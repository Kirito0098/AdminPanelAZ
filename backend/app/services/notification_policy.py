"""Opt-in operational notification rules, persisted with the panel settings.

The journal stores only event keys, timestamps and affected nodes, never message bodies.
Each update reserves the setting's write lock before reading current runtime counters.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.models import AppSetting, Node, NodeStatus, User, UserRole
from app.services.admin_panel_notifications import bell_title, write_admin_panel_notification

KEY = "ops_notification_policy_v1"
RECOVERIES = {"node_online", "alert_rule_resolved", "high_cpu_resolved", "high_ram_resolved"}
EVENTS = RECOVERIES | {
    "node_offline",
    "alert_rule",
    "node_sync_drift",
    "high_cpu",
    "high_ram",
    "cidr_deploy_failed",
    "cidr_rollback_failed",
    "cidr_ingest_partial",
}
CRITICAL = {"node_offline", "cidr_rollback_failed", "cidr_deploy_failed"}


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    quiet: bool = False
    clock: Literal[
        "UTC", "Europe/Moscow", "Asia/Yekaterinburg", "Asia/Novosibirsk", "Asia/Vladivostok", "Europe/Berlin"
    ] = "Europe/Moscow"
    days: Literal["all", "week", "weekend"] = "all"
    start: str = Field(default="23:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: str = Field(default="08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    urgent: bool = True
    digest: bool = True
    merge: bool = False
    group: bool = False
    recovery: bool = True
    limit: int = Field(default=100, ge=1, le=500)
    escalate: bool = False
    primary: int | None = Field(default=None, gt=0)
    repeat: int = Field(default=15, ge=1, le=1439)
    everyone: int = Field(default=60, ge=2, le=1440)

    @model_validator(mode="after")
    def check(self):
        if self.start == self.end or self.repeat >= self.everyone:
            raise ValueError("Проверьте интервал времени и порядок напоминаний")
        return self


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    policy: Policy


class Work(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    node_id: int = Field(gt=0)
    minutes: int = Field(ge=1, le=1440)
    reason: str = Field(min_length=1, max_length=100)


def quiet(p: Policy, now: int) -> bool:
    if not p.enabled or not p.quiet:
        return False
    local = datetime.fromtimestamp(now, timezone.utc).astimezone(ZoneInfo(p.clock))
    hour = local.strftime("%H:%M")
    day = local.weekday()
    if p.start > p.end:
        if hour < p.end:
            day = (day - 1) % 7
        elif hour < p.start:
            return False
    elif not p.start <= hour < p.end:
        return False
    return p.days == "all" or (p.days == "week") == (day < 5)


def stamp() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def read(db: Session, *, lock=False) -> dict:
    if lock:
        db.execute(insert(AppSetting).values(key=KEY, value="{}").on_conflict_do_nothing(index_elements=["key"]))
        db.execute(update(AppSetting).where(AppSetting.key == KEY).values(value=AppSetting.value))
    raw = db.query(AppSetting.value).filter_by(key=KEY).scalar()
    return json.loads(raw) if raw else {}


def save(db: Session, data: dict):
    db.execute(update(AppSetting).where(AppSetting.key == KEY).values(value=json.dumps(data, ensure_ascii=False)))


def eligible_admins(db: Session) -> list[dict]:
    admins = (
        db.query(User)
        .filter(User.role == UserRole.admin, User.is_active.is_(True), User.telegram_id.isnot(None))
        .order_by(User.id)
    )
    return [
        {"id": u.id, "name": u.username}
        for u in admins
        if (u.telegram_id or "").strip() and u.has_tg_notify_event("node_offline")
    ]


def status(db: Session) -> dict:
    data = read(db)
    p = Policy(**data.get("policy", {}))
    return dict(
        policy=p,
        recipients=eligible_admins(db),
        revision=data.get("revision", 0),
        quiet=quiet(p, stamp()),
        work=data.get("work", []),
        history=data.get("history", []),
        pending=list(data.get("pending", {}).values()),
    )


def change(db: Session, body: Change):
    data = read(db, lock=True)
    if body.revision != data.get("revision", 0):
        raise HTTPException(409, "Настройки уже изменились. Обновите страницу.")
    if body.policy.primary and body.policy.primary not in {u["id"] for u in eligible_admins(db)}:
        raise HTTPException(409, "Выберите действующего подписчика Telegram или автоматический выбор")
    data.update(policy=body.policy.model_dump(), revision=body.revision + 1)
    if not body.policy.enabled or not body.policy.escalate:
        data.pop("pending", None)
    if not body.policy.enabled or not body.policy.digest:
        data.pop("digest", None)
    if not body.policy.enabled:
        data.pop("sent", None)
    save(db, data)
    db.commit()


def start_work(db: Session, body: Work):
    data = read(db, lock=True)
    node = db.get(Node, body.node_id)
    if not node:
        raise HTTPException(404, "Узел не найден")
    windows = data.setdefault("work", [])
    if any(w["node_id"] == node.id for w in windows):
        raise HTTPException(409, "Для узла уже идут работы")
    data["serial"] = data.get("serial", 0) + 1
    windows.append(
        dict(
            id=data["serial"],
            node_id=node.id,
            name=node.name,
            reason=body.reason,
            end=stamp() + body.minutes * 60,
            count=0,
        )
    )
    save(db, data)
    db.commit()


def finish_work(db: Session, work_id: int):
    data = read(db, lock=True)
    work = next((w for w in data.get("work", []) if w["id"] == work_id), None)
    if not work:
        raise HTTPException(404, "Работы уже завершены")
    data["work"].remove(work)
    save(db, data)
    write_admin_panel_notification(
        db,
        event_type="maintenance_report",
        title="Технические работы завершены",
        message=f"Узел: {work['name']} · {work['reason']} · Пропущено событий: {work['count']}",
    )
    db.commit()


def evaluate(data: dict, event: str, node_id: int | None, target: str | None, now: int, reminder=False) -> bool:
    p = Policy(**data.get("policy", {}))
    jobs = data.setdefault("pending", {})
    key = str(node_id)
    if event == "node_online" and not reminder:
        jobs.pop(key, None)
    elif event == "node_offline" and node_id and p.enabled and p.escalate and not reminder:
        jobs.setdefault(key, dict(node_id=node_id, repeat=now + p.repeat * 60, everyone=now + p.everyone * 60, stage=0))
    reason = ""
    recovery = event in RECOVERIES
    work = next((w for w in data.get("work", []) if w["node_id"] == node_id and w["end"] > now), None)
    sent = [s for s in data.get("sent", []) if s["at"] > now - 3600]
    entry = dict(at=now, event=event, node_id=node_id, target=(target or "")[:128])
    if work:
        reason = "work"
        if not reminder:
            work["count"] += 1
    elif p.enabled:
        recent = [s for s in sent if s["at"] > now - 300 and s["node_id"] == node_id]
        if recovery and not p.recovery:
            reason = "recovery"
        elif quiet(p, now) and not (event in CRITICAL and p.urgent):
            reason = "quiet"
            if p.digest and not reminder:
                data["digest"] = data.get("digest", 0) + 1
        elif len(sent) >= p.limit:
            reason = "limit"
        elif not recovery and not reminder:
            if p.merge and any(s["event"] == event and s["target"] == entry["target"] for s in recent):
                reason = "merge"
            elif p.group and node_id and event not in CRITICAL and any(s["event"] not in RECOVERIES for s in recent):
                reason = "group"
        if not reason:
            sent.append(entry)
        data["sent"] = sent
    if reason and not reminder:
        data["history"] = [
            dict(at=now, title=bell_title(event), node_id=node_id, reason=reason),
            *data.get("history", [])[:99],
        ]
    return not reason


def preview(
    db: Session, event: Literal["high_cpu", "high_ram", "alert_rule"], rule_id: int | None,
    *, node_id: int | None = None, backend_cpu: bool = False,
) -> dict:
    """Evaluate an isolated copy: no quota reservation, delivery, reminders or history writes."""
    from app.models import AlertRule
    from app.services.admin_notify import resource_cooldown_active
    from app.services.app_setting_store import _get_setting
    from app.services.node_manager import is_vpn_node
    from app.services.telegram_recipients import filter_notify_recipients

    target = None
    if backend_cpu and (event != "high_cpu" or node_id is not None):
        raise HTTPException(422, "Для процесса панели доступен только CPU")
    if event == "alert_rule":
        rule = db.get(AlertRule, rule_id) if rule_id is not None else None
        if rule is None:
            raise HTTPException(404, "Правило удалено или недоступно")
        node_id, target = rule.node_id, rule.name
    else:
        if node_id is not None:
            node = db.get(Node, node_id)
            if not node or not is_vpn_node(node):
                raise HTTPException(404, "VPN-узел недоступен")
        source = "node" if node_id is not None else "panel_host"
        metric_source = "panel_backend_cpu" if backend_cpu else f"{source}_{event.removeprefix('high_')}"
        if resource_cooldown_active(db, event, node_id, metric_source):
            return {"reason": "cooldown", "recipients": 0}
    data = read(db)
    allowed = evaluate(data, event, node_id, target, stamp())
    users = db.query(User).filter(User.role == UserRole.admin, User.is_active.is_(True), User.telegram_id.isnot(None))
    recipients = filter_notify_recipients(
        [user for user in users if (user.telegram_id or "").strip() and user.has_tg_notify_event(event)],
        lambda key, default="": _get_setting(db, key, default),
    )
    return {"reason": None if allowed else data["history"][0]["reason"], "recipients": len(recipients)}


def retry_allowed(db: Session, event: str, node_id: int | None, target: str | None) -> bool:
    """The caller owns the transaction and verifies eligibility before reserving a retry."""
    if event not in EVENTS:
        return True
    data = read(db, lock=True)
    if not evaluate(data, event, node_id, target, stamp(), reminder=True):
        return False
    save(db, data)
    return True


def admit(db: Session, event: str, node_id: int | None, target: str | None, *, own: bool) -> bool:
    if event not in EVENTS:
        return True
    data = read(db)
    if not data.get("policy", {}).get("enabled") and not data.get("work"):
        return True
    data = read(db, lock=True)
    allowed = evaluate(data, event, node_id, target, stamp())
    save(db, data)
    if not allowed:
        from app.services.notification_delivery import suppressed

        suppressed(db, event, node_id, data["history"][0]["reason"])
    if own:
        db.commit()
    return allowed


def tick(db: Session):
    from app.services.admin_notify import admin_notify_service

    now = stamp()
    data = read(db)
    for w in data.get("work", []):
        if w["end"] <= now:
            try:
                finish_work(db, w["id"])
            except HTTPException as error:
                db.rollback()
                if error.status_code != 404:
                    raise
    if not data.get("pending") and not data.get("digest"):
        return
    data = read(db, lock=True)
    p = Policy(**data.get("policy", {}))
    if data.get("digest") and not quiet(p, now):
        count = data.pop("digest")
        write_admin_panel_notification(
            db,
            event_type="quiet_summary",
            title="Сводка за тихие часы",
            message=f"Отложено событий: {count}. Подробности в расписании уведомлений.",
        )
    notices = []
    for key, job in list(data.get("pending", {}).items()):
        stage = job["stage"]
        if now < job["everyone" if stage else "repeat"]:
            continue
        node = db.get(Node, job["node_id"])
        if not node or node.status == NodeStatus.online:
            del data["pending"][key]
            continue
        if node.status != NodeStatus.offline or not evaluate(data, "node_offline", node.id, None, now, True):
            continue
        final = now >= job["everyone"]
        notices.append((node.id, node.name, final))
        if final:
            del data["pending"][key]
        else:
            job["stage"] = 1
    save(db, data)
    db.commit()
    for node_id, name, final in notices:
        admin_notify_service.send(
            db,
            "node_offline",
            node_id=node_id,
            node_name=name,
            details="Узел всё ещё недоступен. Эскалация." if final else "Напоминание о недоступности узла.",
            escalation="all" if final else "first",
            recipient_user_id=None if final else p.primary,
        )


def run_tick():
    from app.database import SessionLocal

    with SessionLocal() as db:
        tick(db)


async def run_policy_loop():
    from app.services.background_gate import run_background_step

    while True:
        await asyncio.sleep(30)
        await run_background_step(run_tick)
