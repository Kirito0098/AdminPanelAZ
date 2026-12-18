"""One-time tickets for SSE/WebSocket streams, where browsers cannot send an Authorization header."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import ActiveWebSession, User, UserRole
from app.services.shared_state import pop_state, put_state

StreamName = Literal[
    "monitoring", "warper_update", "awg2_install", "server_monitor", "notifications"
]
STREAM_TICKET_TTL = timedelta(seconds=30)
_NAMESPACE = "stream_ticket"


def _key(ticket: str) -> str:
    return hashlib.sha256(ticket.encode("utf-8")).hexdigest()


def _session_revoked(db: Session, session_id: str | None) -> bool:
    if not isinstance(session_id, str) or not session_id:
        return False
    return (
        db.query(ActiveWebSession.id)
        .filter(ActiveWebSession.session_id == session_id, ActiveWebSession.revoked_at.isnot(None))
        .first()
        is not None
    )


def issue_stream_ticket(user: User, stream: StreamName, *, session_id: str | None = None) -> str:
    ticket = secrets.token_urlsafe(32)
    data: dict = {"user_id": user.id, "stream": stream, "tv": user.token_version or 0}
    if session_id:
        data["sid"] = session_id
    put_state(_NAMESPACE, _key(ticket), data, ttl=STREAM_TICKET_TTL)
    return ticket


def redeem_stream_ticket_context(db: Session, ticket: str, stream: StreamName) -> tuple[User, dict] | None:
    if not ticket:
        return None
    data = pop_state(_NAMESPACE, _key(ticket))
    if not data or data.get("stream") != stream:
        return None
    try:
        user_id = int(data.get("user_id"))
    except (TypeError, ValueError):
        return None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return None
    try:
        token_version = int(data.get("tv") or 0)
    except (TypeError, ValueError):
        return None
    if token_version != (user.token_version or 0):
        return None
    sid = data.get("sid")
    if isinstance(sid, str) and sid and _session_revoked(db, sid):
        return None
    context = {"user_id": user_id, "tv": token_version, "sid": sid if isinstance(sid, str) and sid else None}
    setattr(user, "_stream_ticket_context", context)
    return user, context


def redeem_stream_ticket(db: Session, ticket: str, stream: StreamName) -> User | None:
    resolved = redeem_stream_ticket_context(db, ticket, stream)
    return resolved[0] if resolved else None


def stream_ticket_context(user: User | None) -> dict | None:
    context = getattr(user, "_stream_ticket_context", None)
    return context if isinstance(context, dict) else None


def stream_access_allowed(db: Session, context: dict | None, *, require_admin: bool = True) -> bool:
    if not isinstance(context, dict):
        return False
    try:
        user = db.get(User, int(context.get("user_id")))
    except (TypeError, ValueError):
        return False
    if user is None or not user.is_active:
        return False
    try:
        token_version = int(context.get("tv") or 0)
    except (TypeError, ValueError):
        return False
    if token_version != (user.token_version or 0):
        return False
    if require_admin and user.role != UserRole.admin:
        return False
    if getattr(user, "panel_login_enabled", True) is False:
        return False
    if getattr(user, "must_change_password", False):
        return False
    if _session_revoked(db, context.get("sid")):
        return False
    return True


def admin_from_stream_ticket(db: Session, ticket: str, stream: StreamName) -> User:
    user = redeem_stream_ticket(db, ticket, stream)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    if user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin only")
    return user
