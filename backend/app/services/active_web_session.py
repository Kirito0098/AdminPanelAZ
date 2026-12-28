"""Active browser session tracking for nightly idle restart (ported from AdminAntizapret)."""

from __future__ import annotations

import secrets
import time
from datetime import datetime, timedelta, timezone
from threading import Lock

from fastapi import Request
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.auth import web_session_revoked
from app.config import get_settings
from app.models import ActiveWebSession, RefreshToken, User
from app.services.ip_restriction import ip_restriction_service
from app.services.refresh_token import invalidate_user_sessions, revoke_token_family

_touch_cache: dict[str, int] = {}
_touch_cache_lock = Lock()


class ActiveWebSessionService:
    def is_enabled(self) -> bool:
        return get_settings().active_web_session_tracking_enabled

    def get_ttl_and_touch_interval(self) -> tuple[int, int]:
        settings = get_settings()
        ttl = max(30, int(settings.active_web_session_ttl_seconds))
        touch = max(1, int(settings.active_web_session_touch_interval_seconds))
        return ttl, touch

    def generate_session_id(self) -> str:
        return secrets.token_hex(16)

    @staticmethod
    def _stale(cutoff: datetime, now: datetime):
        """A revoked row is what rejects the session's access tokens, so it must outlive them."""
        access_ttl = get_settings().access_token_expire_minutes
        tokens_expired = now - timedelta(minutes=access_ttl)
        unrevoked_cutoff = min(cutoff, tokens_expired)
        live_refresh = (
            select(RefreshToken.id)
            .where(
                RefreshToken.family_id == ActiveWebSession.session_id,
                RefreshToken.revoked.is_(False),
                RefreshToken.expires_at > now,
            )
            .exists()
        )
        return or_(
            and_(
                ActiveWebSession.revoked_at.is_(None),
                ActiveWebSession.last_seen_at < unrevoked_cutoff,
                ~live_refresh,
            ),
            and_(
                ActiveWebSession.revoked_at.isnot(None),
                ActiveWebSession.revoked_at < tokens_expired,
                ActiveWebSession.last_seen_at < cutoff,
            ),
        )

    def cleanup_stale_active_web_sessions(
        self,
        db: Session,
        now: datetime | None = None,
        *,
        exclude_session_id: str | None = None,
    ) -> None:
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        ttl_seconds, _ = self.get_ttl_and_touch_interval()
        cutoff = now - timedelta(seconds=max(int(ttl_seconds) * 2, 300))
        query = db.query(ActiveWebSession).filter(self._stale(cutoff, now))
        if exclude_session_id:
            query = query.filter(ActiveWebSession.session_id != exclude_session_id)
        query.delete(synchronize_session=False)

    def touch_active_web_session(
        self,
        db: Session,
        username: str,
        *,
        request: Request,
        session_id: str,
        force: bool = False,
    ) -> None:
        if not self.is_enabled():
            return

        username = (username or "").strip()
        session_id = (session_id or "").strip()
        if not username or not session_id:
            return

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        now_ts = int(time.time())
        _, touch_interval_seconds = self.get_ttl_and_touch_interval()

        if not force and int(touch_interval_seconds) > 0:
            with _touch_cache_lock:
                last_touch_ts = int(_touch_cache.get(session_id) or 0)
                if last_touch_ts and (now_ts - last_touch_ts) < int(touch_interval_seconds):
                    return

        remote_addr = ip_restriction_service.get_client_ip(request)
        user_agent = (request.headers.get("User-Agent") or "")[:255]

        row = db.query(ActiveWebSession).filter(ActiveWebSession.session_id == session_id).first()
        if row is not None and row.revoked_at is not None:
            return

        if row is None:
            db.add(
                ActiveWebSession(
                    session_id=session_id,
                    username=username,
                    remote_addr=remote_addr,
                    user_agent=user_agent,
                    created_at=now,
                    last_seen_at=now,
                )
            )
        else:
            row.username = username
            row.remote_addr = remote_addr
            row.user_agent = user_agent
            row.last_seen_at = now

        db.flush()
        self.cleanup_stale_active_web_sessions(db, now=now, exclude_session_id=session_id)
        db.commit()

        with _touch_cache_lock:
            _touch_cache[session_id] = now_ts

    def is_session_revoked(self, db: Session, session_id: str) -> bool:
        return web_session_revoked(db, (session_id or "").strip())

    def list_active_sessions(self, db: Session) -> list[ActiveWebSession]:
        if not self.is_enabled():
            return []
        ttl_seconds, _ = self.get_ttl_and_touch_interval()
        cutoff = datetime.utcnow() - timedelta(seconds=ttl_seconds)
        return (
            db.query(ActiveWebSession)
            .filter(
                ActiveWebSession.last_seen_at >= cutoff,
                ActiveWebSession.revoked_at.is_(None),
            )
            .order_by(ActiveWebSession.last_seen_at.desc())
            .all()
        )

    def revoke_session(
        self,
        db: Session,
        session_id: str,
        *,
        create_if_missing: bool = False,
        username: str = "",
        commit: bool = True,
    ) -> bool:
        """Also revokes the session's refresh tokens: the web session id is their family id."""
        session_id = (session_id or "").strip()
        if not session_id:
            return False
        now = datetime.utcnow()
        row = db.query(ActiveWebSession).filter(ActiveWebSession.session_id == session_id).first()
        if row is None:
            if not create_if_missing:
                return False
            row = ActiveWebSession(
                session_id=session_id,
                username=username or "",
                created_at=now,
                last_seen_at=now,
                revoked_at=now,
            )
            db.add(row)
        else:
            row.revoked_at = now
        revoke_token_family(db, session_id, reason="session", commit=False)
        if commit:
            db.commit()
        with _touch_cache_lock:
            _touch_cache.pop(session_id, None)
        return True

    def revoke_user_sessions(self, db: Session, username: str, *, commit: bool = True) -> int:
        """Mark every web session of ``username`` revoked; the caller revokes the refresh tokens."""
        rows = (
            db.query(ActiveWebSession)
            .filter(ActiveWebSession.username == username, ActiveWebSession.revoked_at.is_(None))
            .all()
        )
        now = datetime.utcnow()
        for row in rows:
            row.revoked_at = now
        if commit:
            db.commit()
        with _touch_cache_lock:
            for row in rows:
                _touch_cache.pop(row.session_id, None)
        return len(rows)

    def end_sessions_after_telegram_change(
        self, db: Session, user: User, *, old_telegram_id: str | None, keep_session_id: str | None = None
    ) -> None:
        """The previous Telegram may have opened panel sessions. ``keep_session_id``: the user's own current one.

        The caller commits, together with the new Telegram: saved apart, a failure in between leaves the
        sessions open, and saving the same Telegram again does not end them.
        """
        old = (old_telegram_id or "").strip()
        if not old or old == (user.telegram_id or "").strip():
            return
        if not keep_session_id:
            invalidate_user_sessions(db, user, reason="telegram_changed", commit=False)
            self.revoke_user_sessions(db, user.username, commit=False)
            return
        families = db.query(RefreshToken.family_id).filter(
            RefreshToken.user_id == user.id, RefreshToken.revoked.is_(False)
        )
        tracked = db.query(ActiveWebSession.session_id).filter(
            ActiveWebSession.username == user.username, ActiveWebSession.revoked_at.is_(None)
        )
        for session_id in {row[0] for row in [*families, *tracked]} - {None, keep_session_id}:
            self.revoke_session(db, session_id, create_if_missing=True, username=user.username, commit=False)

    def count_active_sessions(self, db: Session) -> int:
        if not self.is_enabled():
            return 0
        ttl_seconds, _ = self.get_ttl_and_touch_interval()
        cutoff = datetime.utcnow() - timedelta(seconds=ttl_seconds)
        return (
            db.query(ActiveWebSession)
            .filter(
                ActiveWebSession.last_seen_at >= cutoff,
                ActiveWebSession.revoked_at.is_(None),
            )
            .count()
        )

    def cleanup_stale_for_nightly(self, db: Session) -> None:
        ttl_seconds, _ = self.get_ttl_and_touch_interval()
        stale_seconds = max(ttl_seconds * 8, 86400)
        now = datetime.utcnow()
        cutoff = now - timedelta(seconds=stale_seconds)
        db.query(ActiveWebSession).filter(self._stale(cutoff, now)).delete(synchronize_session=False)
        db.commit()


active_web_session_service = ActiveWebSessionService()
