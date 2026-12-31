"""Read-only operator snapshot from panel data, without polling any nodes."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, true
from sqlalchemy.orm import Session

from app.models import Node, NodeStatus, User, UserRole
from app.services.feature_guards import get_feature_service
from app.services.traffic.active_clients import db_online_owner_ids
from app.services.user_access_requests import pending_requests
from app.services.user_messages import unread_total


def _subscriber_counts(db: Session, now: datetime, traffic_sync: bool) -> dict:
    subscribers = (User.role == UserRole.user, User.provision_state != "pending_deletion")
    available = User.suspended_at.is_(None)
    total, expired, expiring, blocked = (
        db.query(
            func.count(User.id),
            func.count(User.id).filter(available, User.access_until < now),
            func.count(User.id).filter(available, User.access_until.between(now, now + timedelta(days=7))),
            func.count(User.id).filter(User.traffic_limit_blocked == true()),
        )
        .filter(*subscribers)
        .one()
    )
    online = len(db_online_owner_ids(db, now, subscribers_only=True)) if traffic_sync else None
    return dict(total=total, expired=expired, expiring=expiring, blocked=blocked, online=online)


def admin_overview(db: Session) -> dict:
    enabled = get_feature_service().is_enabled
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    nodes = None
    if enabled("nodes"):
        rows = db.query(Node.name, Node.status, Node.last_seen_at).order_by(Node.name).all()
        problems = [
            dict(name=row.name, status=row.status, last_seen_at=row.last_seen_at)
            for row in rows
            if row.status != NodeStatus.online
        ]
        nodes = dict(total=len(rows), online=len(rows) - len(problems), problems=problems)
    return {
        "updated_at": now,
        "nodes": nodes,
        "subscribers": _subscriber_counts(db, now, enabled("traffic_sync")) if enabled("user_management") else None,
        "pending": pending_requests(db).count() if enabled("user_provisioning") else None,
        "unread": unread_total(db) if enabled("user_messaging") else None,
    }
