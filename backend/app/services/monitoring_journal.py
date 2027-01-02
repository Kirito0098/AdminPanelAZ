"""Incidents are episodes. Resolving a ticket never suppresses a live signal."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median
from typing import Literal
from urllib.parse import urlencode

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ForeignKey, String, Text, func, or_, Integer, cast
from sqlalchemy.orm import Mapped, Session, mapped_column
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.exc import IntegrityError

from app.database import Base
from app.models import Node, TrafficSessionState, User, UserRole, UserTrafficSample
from app.schemas import NocIncidentItem, NocIncidentsResponse
from app.services.ip_geo import parse_client_endpoint
from app.services.protocols import protocol_from_profile, protocol_label
from app.services.shared_helpers import utcnow_naive


class Incident(Base):
    __tablename__ = "monitoring_incidents"

    id: Mapped[int] = mapped_column(primary_key=True)
    signal: Mapped[str] = mapped_column(String(256), index=True)
    active_key: Mapped[str | None] = mapped_column(String(256), unique=True)
    kind: Mapped[str]
    title: Mapped[str]
    detail: Mapped[str | None] = mapped_column(Text)
    href: Mapped[str | None]
    opened_at: Mapped[datetime]
    resolved_at: Mapped[datetime | None]
    assignee: Mapped[str | None]
    reviewed: Mapped[bool] = mapped_column(default=False)
    version: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": version}


class IncidentEvent(Base):
    __tablename__ = "monitoring_incident_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("monitoring_incidents.id"), index=True)
    actor: Mapped[str | None]
    message: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(default=utcnow_naive)


class Ticket(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    detail: str | None
    href: str | None
    kind: str
    opened_at: datetime
    resolved_at: datetime | None
    assignee: str | None
    reviewed: bool
    version: int


class Feed(NocIncidentsResponse):
    tickets: dict[str, Ticket]


class TicketPage(BaseModel):
    items: list[Ticket]
    total: int


class Event(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    actor: str | None
    at: datetime
    message: str


class TicketDetails(Ticket):
    history: list[Event]
    admins: list[str]


class TicketChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    action: Literal["assign", "claim", "resolve", "reopen", "comment", "review", "unreview"]
    text: str = Field(default="", max_length=1000)


def _event(db: Session, row: Incident, message: str, actor: str | None = None) -> None:
    db.add(IncidentEvent(incident_id=row.id, actor=actor, message=message))


def reconcile(db: Session, items: list[NocIncidentItem], recovered: set[str], now: datetime, limit: int) -> Feed:
    """Only explicit healthy observations end an episode. A truncated feed is never evidence."""
    active = {item.id: item for item in items if not item.resolved}
    for attempt in range(2):
        try:
            rows = {r.active_key: r for r in db.query(Incident).filter(Incident.active_key.isnot(None))}
            for key, row in rows.items():
                if key not in active and key in recovered:
                    row.active_key = None
                    if not row.resolved_at:
                        row.resolved_at = now
                    _event(db, row, "Сигнал исчез после контрольной проверки")
            for key, item in active.items():
                if key in rows:
                    continue
                row = Incident(
                    signal=key,
                    active_key=key,
                    title=item.title,
                    detail=item.detail,
                    kind=item.kind,
                    href=item.href,
                    opened_at=item.at or now,
                )
                db.add(row)
                db.flush()
                _event(db, row, "Обнаружен сигнал")
                rows[key] = row
            db.flush()
            feed = Feed(
                items=items[:limit],
                generated_at=now,
                tickets={i.id: Ticket.model_validate(rows[i.id]) for i in items[:limit] if i.id in active},
            )
            db.commit()
            return feed
        except (IntegrityError, StaleDataError):
            db.rollback()
            if attempt:
                raise
    raise RuntimeError("unreachable")


def journal(db: Session, query: str, state: str, offset: int) -> TicketPage:
    rows = db.query(Incident)
    if state == "resolved":
        rows = rows.filter(Incident.resolved_at.isnot(None))
    elif state == "open":
        rows = rows.filter(Incident.resolved_at.is_(None))
    elif state == "new":
        rows = rows.filter(Incident.resolved_at.is_(None), Incident.assignee.is_(None))
    elif state == "assigned":
        rows = rows.filter(Incident.resolved_at.is_(None), Incident.assignee.isnot(None))
    term = query.strip().lstrip("#№").casefold()
    if term:
        # SQLite lower() does not fold Cyrillic.
        ids = [
            i
            for i, title, detail, name in rows.with_entities(
                Incident.id, Incident.title, Incident.detail, Incident.assignee
            )
            if term in f"{i} {title} {detail or ''} {name or ''}".casefold()
        ]
        rows = rows.filter(Incident.id.in_(ids))
    total = rows.count()
    return TicketPage(
        items=[Ticket.model_validate(r) for r in rows.order_by(Incident.id.desc()).offset(offset).limit(30)],
        total=total,
    )


def _lookup(db: Session, number: int) -> Incident:
    row = db.get(Incident, number)
    if not row:
        raise HTTPException(404, "Инцидент не найден")
    return row


def ticket_details(db: Session, number: int) -> TicketDetails:
    row = _lookup(db, number)
    users = db.query(User.username).filter(User.role == UserRole.admin, User.is_active.is_(True))
    events = db.query(IncidentEvent).filter_by(incident_id=number).order_by(IncidentEvent.id.desc())
    return TicketDetails(
        **Ticket.model_validate(row).model_dump(),
        admins=[name for (name,) in users.order_by(User.username)],
        history=[Event.model_validate(e) for e in events],
    )


def change_ticket(db: Session, number: int, change: TicketChange, user: User) -> TicketDetails:
    row = _lookup(db, number)
    conflict = "Инцидент изменился. Обновите карточку."
    if row.version != change.version:
        raise HTTPException(409, conflict)
    text = change.text.strip()
    if change.action in {"assign", "claim"}:
        name = user.username if change.action == "claim" else text
        if name and not db.query(User.id).filter_by(username=name, is_active=True, role=UserRole.admin).first():
            raise HTTPException(422, "Выберите действующего администратора")
        row.assignee = name or None
        message = f"Ответственный — {name}" if name else "Ответственный снят"
    elif change.action == "comment":
        if not text:
            raise HTTPException(422, "Введите комментарий")
        message = f"Комментарий · {text}"
    elif change.action in {"review", "unreview"}:
        if not row.kind.startswith("client_"):
            raise HTTPException(422, "Отметка доступна только для аномалий")
        row.reviewed = change.action == "review"
        message = "Проверено" if row.reviewed else "Возвращено в очередь"
    elif change.action == "resolve":
        row.resolved_at = utcnow_naive()
        message = "Решено"
    else:
        row.resolved_at = None
        message = "Открыто повторно"
    row.version += 1
    _event(db, row, message, user.username)
    try:
        db.commit()
    except StaleDataError as exc:
        db.rollback()
        raise HTTPException(409, conflict) from exc
    return ticket_details(db, number)


def client_signals(db: Session, now: datetime, nodes: list[Node]) -> tuple[list[NocIncidentItem], set[str]]:
    """Read existing samples only. No additional calls to VPN nodes."""
    names = {node.id: node.name for node in nodes}
    items: list[NocIncidentItem] = []
    observed: set[str] = set()

    def signal(kind: str, key: tuple[int, str, str], label: str, detail: str) -> None:
        node, client, protocol = key
        query = urlencode({"node": node, "client": client, "protocol": protocol, "period": "1d"})
        items.append(
            NocIncidentItem(
                id=f"{kind}:{node}:{protocol}:{client}",
                kind=kind,
                title=f"{label} · {client}",
                severity="warning",
                detail=f"{names.get(node, node)} · {protocol_label(protocol)} · {detail}",
                href=f"/monitoring?tab=traffic&{query}",
            )
        )

    states = TrafficSessionState
    ips: dict[tuple[int, str, str], set[str]] = defaultdict(set)
    ended: dict[tuple[int, str, str], int] = defaultdict(int)
    cutoff = now - timedelta(minutes=15)
    for row in db.query(states).filter(or_(states.is_active.is_(True), states.ended_at >= cutoff)):
        key = (row.node_id, row.common_name, protocol_from_profile(row.profile))
        if row.is_active and row.last_seen_at and row.last_seen_at >= now - timedelta(minutes=5):
            ip = parse_client_endpoint(row.real_address)["lookup_ip"]
            if ip:
                ips[key].add(ip)
        elif not row.is_active and row.ended_at and row.ended_at >= cutoff:
            ended[key] += 1
    for key, addresses in ips.items():
        if len(addresses) >= 3:
            signal(
                "client_ips",
                key,
                "Несколько IP одновременно",
                f"{len(addresses)} IP · " + ", ".join(sorted(addresses)[:8]),
            )
        else:
            observed.add(f"client_ips:{key[0]}:{key[2]}:{key[1]}")
        observed.add(f"client_sessions:{key[0]}:{key[2]}:{key[1]}")
    for key, count in ended.items():
        if count >= 5:
            signal(
                "client_sessions",
                key,
                "Частая смена сессий",
                f"Завершено за 15 минут — {count}. Причина завершений неизвестна.",
            )

    sample = UserTrafficSample
    buckets: dict[tuple[int, str, str], list[int]] = defaultdict(lambda: [0] * 8)
    hour = cast((func.julianday(now) - func.julianday(sample.created_at)) * 24, Integer)
    fields = sample.node_id, sample.common_name, sample.protocol_type, hour
    totals = (
        db.query(*fields, func.sum(sample.delta_sent + sample.delta_received))
        .filter(
            sample.created_at > now - timedelta(hours=8),
            sample.created_at <= now,
        )
        .group_by(*fields)
    )
    for node, client, protocol, index, amount in totals:
        if index is not None and 0 <= index < 8:
            buckets[(node, client, protocol)][int(index)] = amount
    for key, volumes in buckets.items():
        current = volumes[0]
        if current >= 512 * 1024**2 and current >= 5 * median(volumes[1:]):
            signal(
                "client_volume",
                key,
                "Всплеск трафика",
                f"За час — {current // 1024**2} МиБ. Проверьте динамику за сутки.",
            )
        elif current > 0:
            observed.add(f"client_volume:{key[0]}:{key[2]}:{key[1]}")
    return items, observed
