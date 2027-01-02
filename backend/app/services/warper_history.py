"""История ручной диагностики AZ-WARP, без содержимого ответов узла."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import Node, WarperDoctorRun
from app.schemas import WarperDoctorResponse
from app.services.node_manager import get_adapter_for_node
from app.services.shared_helpers import utcnow_naive
from app.services.warper import WarperNotInstalledError

logger = logging.getLogger(__name__)
MAX_RUNS = 30
MAX_AGE = timedelta(days=30)


def _runs(db: Session, node_id: int, created: datetime):
    return db.query(WarperDoctorRun).filter_by(node_id=node_id, node_created_at=created)


def history(db: Session, node: Node) -> list[WarperDoctorRun]:
    return (
        _runs(db, node.id, node.created_at)
        .filter(WarperDoctorRun.created_at >= utcnow_naive() - MAX_AGE)
        .order_by(WarperDoctorRun.created_at.desc(), WarperDoctorRun.id.desc())
        .limit(MAX_RUNS)
        .all()
    )


def run_doctor(db: Session, node: Node) -> WarperDoctorResponse:
    node_id, created, name = node.id, node.created_at, node.name
    adapter = get_adapter_for_node(node)
    db.rollback()
    items = adapter.get_warper_doctor()
    counts = dict(ok=0, warn=0, error=0, info=0)
    for item in items:
        status = str(item.get("status", "info")).lower()
        counts[status if status in counts else "info"] += 1
    result = WarperDoctorResponse(
        items=items, passed=not counts["error"] if items else None, summary=counts if items else None,
        node_id=node_id, node_name=name,
    )
    try:
        raw = str(adapter.get_warper_health().get("version") or "")
    except (HTTPException, OSError, RuntimeError, ValueError, WarperNotInstalledError):
        raw = ""
    version = raw if len(raw) <= 32 and re.fullmatch(r"v?[0-9]+(?:\.[0-9]+){1,3}", raw) else None
    now = utcnow_naive()
    try:
        # A deleted node's SQLite ID can be reused while the agent is busy.
        if db.scalar(select(Node.created_at).where(Node.id == node_id)) != created:
            return result
        db.add(WarperDoctorRun(node_id=node_id, node_created_at=created, created_at=now,
                               source="manual", version=version, **counts))
        db.flush()
        runs = _runs(db, node_id, created)
        recent = runs.order_by(WarperDoctorRun.id.desc()).with_entities(WarperDoctorRun.id).limit(MAX_RUNS)
        runs.filter((WarperDoctorRun.created_at < now - MAX_AGE) | WarperDoctorRun.id.not_in(recent.statement)).delete(
            synchronize_session=False
        )
        db.commit()
        result.history_saved = True
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Не удалось сохранить сводку AZ-WARP для узла %s", node_id)
    return result
