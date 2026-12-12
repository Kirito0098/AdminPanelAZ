from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AdminPanelNotification, AdminPanelNotificationState, User, UserRole
from app.services.admin_panel_notifications import _notification_counts
from app.services.shared_helpers import utcnow_naive


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.expire_on_commit = False
    yield session, engine
    session.close()
    engine.dispose()


def _selects(engine):
    calls: list[str] = []

    def _before(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            calls.append(statement)

    event.listen(engine, "before_cursor_execute", _before)
    return calls


def _notification(session, category, level):
    row = AdminPanelNotification(category=category, level=level, event_type="x", title="t")
    session.add(row)
    session.flush()
    return row


def _reference_counts(rows, states, last_read, now):
    by_category: dict[str, dict[str, int]] = {}
    unread = attention = snoozed = hidden = 0
    for row in rows:
        state = states.get(row.id)
        bucket = by_category.setdefault(row.category, {"total": 0, "unread": 0})
        bucket["total"] += 1
        if state is not None and state.hidden_at is not None:
            hidden += 1
        if state is not None and state.snoozed_until and state.snoozed_until > now:
            snoozed += 1
        is_unread = row.id > last_read and (
            state is None
            or (state.read_at is None and state.hidden_at is None and (
                state.snoozed_until is None or state.snoozed_until <= now
            ))
        )
        if is_unread:
            unread += 1
            bucket["unread"] += 1
            if row.level == "error":
                attention += 1
    return {
        "unread": unread,
        "attention": attention,
        "snoozed": snoozed,
        "hidden": hidden,
        "by_category": by_category,
    }


def test_counts_match_python_reference_and_use_group_by(db):
    session, engine = db
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(admin)
    now = utcnow_naive()
    rows = [
        _notification(session, "security", "info"),
        _notification(session, "security", "error"),
        _notification(session, "security", "info"),
        _notification(session, "tasks", "info"),
        _notification(session, "tasks", "error"),
        _notification(session, "security", "info"),
    ]
    states = {
        rows[0].id: AdminPanelNotificationState(user_id=admin.id, notification_id=rows[0].id, read_at=now),
        rows[1].id: AdminPanelNotificationState(user_id=admin.id, notification_id=rows[1].id, hidden_at=now),
        rows[2].id: AdminPanelNotificationState(
            user_id=admin.id, notification_id=rows[2].id, snoozed_until=now + timedelta(hours=1)
        ),
        rows[3].id: AdminPanelNotificationState(
            user_id=admin.id, notification_id=rows[3].id, snoozed_until=now - timedelta(hours=1)
        ),
    }
    session.add_all(states.values())
    session.commit()

    expected = _reference_counts(rows, states, 0, now)
    selects = _selects(engine)
    counts = _notification_counts(session, admin, 0, now)

    assert counts == expected
    assert len(selects) == 3
    assert all(("count(" in statement.lower() or "sum(" in statement.lower()) for statement in selects)

    expected_watermark = _reference_counts(rows, states, 4, now)
    assert _notification_counts(session, admin, 4, now) == expected_watermark
