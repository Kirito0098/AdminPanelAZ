from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AdminPanelNotification, AdminPanelNotificationState, User, UserRole
from app.services.admin_panel_notifications import (
    SEARCH_WINDOW,
    _notification_counts,
    _states_by_notification,
    list_notifications_for_admin,
    mark_filtered_notifications_read,
)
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
            if row.level in ("warning", "error"):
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


def test_attention_counts_warning_and_error_but_not_info(db):
    session, _engine = db
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(admin)
    for level in ("info", "warning", "error"):
        _notification(session, "services", level)
    session.commit()

    counts = _notification_counts(session, admin, 0, utcnow_naive())

    assert counts["unread"] == 3
    assert counts["attention"] == 2


def test_hidden_only_returns_hidden_older_than_page(db):
    session, _engine = db
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(admin)
    session.flush()
    rows = [_notification(session, "security", "info") for _ in range(60)]
    session.flush()
    for row in rows[:3]:
        session.add(
            AdminPanelNotificationState(
                user_id=admin.id, notification_id=row.id, hidden_at=utcnow_naive()
            )
        )
    session.commit()

    items, _unread, counts = list_notifications_for_admin(
        session, admin, hidden_only=True, limit=50
    )

    assert [item["id"] for item in items] == [rows[2].id, rows[1].id, rows[0].id]
    assert counts["hidden"] == 3


def test_default_feed_skips_hidden_top_before_limit(db):
    session, _engine = db
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(admin)
    session.flush()
    rows = [_notification(session, "security", "info") for _ in range(3)]
    session.flush()
    session.add(
        AdminPanelNotificationState(
            user_id=admin.id, notification_id=rows[2].id, hidden_at=utcnow_naive()
        )
    )
    session.commit()

    items, _unread, _counts = list_notifications_for_admin(session, admin, limit=1)

    assert [item["id"] for item in items] == [rows[1].id]


def test_hidden_only_paginates_before_id(db):
    session, _engine = db
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(admin)
    session.flush()
    rows = [_notification(session, "security", "info") for _ in range(4)]
    session.flush()
    for row in rows:
        session.add(
            AdminPanelNotificationState(
                user_id=admin.id, notification_id=row.id, hidden_at=utcnow_naive()
            )
        )
    session.commit()

    items, _unread, _counts = list_notifications_for_admin(
        session, admin, hidden_only=True, before_id=rows[2].id, limit=50
    )

    assert [item["id"] for item in items] == [rows[1].id, rows[0].id]


def test_search_window_and_state_lookup_are_bounded(db):
    session, engine = db
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(admin)
    session.commit()
    calls: list[int] = []

    def _before(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "notification_id IN" in statement:
            calls.append(len(parameters or ()))

    from sqlalchemy import event

    event.listen(engine, "before_cursor_execute", _before)
    _states_by_notification(session, admin.id, list(range(1, 1201)))

    assert SEARCH_WINDOW <= 1000
    assert len(calls) == 3
    assert max(calls) <= 501


def test_notification_search_finds_match_older_than_scan_window(db):
    session, _engine = db
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(admin)
    old = AdminPanelNotification(
        category="security", level="info", event_type="x", title="СТАРОЕ совпадение"
    )
    session.add(old)
    session.flush()
    old_id = old.id
    for _ in range(SEARCH_WINDOW + 5):
        session.add(
            AdminPanelNotification(
                category="security", level="info", event_type="x", title="Новое событие"
            )
        )
    session.commit()

    items, _unread, _counts = list_notifications_for_admin(
        session, admin, q="старое совпадение"
    )

    assert [item["id"] for item in items] == [old_id]


def test_filtered_mark_read_marks_only_selected_enabled_categories(db):
    session, _engine = db
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    admin.bell_notify_categories = '{"tasks": false}'
    session.add(admin)
    session.flush()
    security = _notification(session, "security", "info")
    _notification(session, "security", "error")
    tasks = _notification(session, "tasks", "info")
    services = _notification(session, "services", "info")
    session.commit()
    security_id = security.id
    tasks_id = tasks.id
    services_id = services.id

    marked = mark_filtered_notifications_read(session, admin, category="security")

    assert marked == 2
    read_ids = {
        state.notification_id
        for state in session.query(AdminPanelNotificationState).filter(
            AdminPanelNotificationState.read_at.isnot(None)
        )
    }
    assert security_id in read_ids
    assert tasks_id not in read_ids
    assert services_id not in read_ids
    session.refresh(admin)
    assert admin.last_read_notification_id is None

    marked_all = mark_filtered_notifications_read(session, admin, all_enabled=True)
    assert marked_all == 1
    read_ids = {
        state.notification_id
        for state in session.query(AdminPanelNotificationState).filter(
            AdminPanelNotificationState.read_at.isnot(None)
        )
    }
    assert services_id in read_ids
    assert tasks_id not in read_ids
