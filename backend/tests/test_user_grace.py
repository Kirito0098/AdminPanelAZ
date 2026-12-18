from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.services.shared_helpers import utcnow_naive
from app.services.user_grace import scan_grace_period_alerts, set_grace_months


class _FeatureService:
    def is_enabled(self, key: str) -> bool:
        return False


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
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


def _user(db, username: str, access_until) -> User:
    row = User(
        username=username,
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        access_until=access_until,
    )
    db.add(row)
    return row


def test_grace_scan_filters_in_sql_and_dedups_once(db, monkeypatch):
    session, engine = db
    monkeypatch.setattr("app.services.admin_notify.get_feature_service", lambda: _FeatureService())
    set_grace_months(session, 1)
    now = utcnow_naive()
    due = now - timedelta(days=400)
    for index in range(50):
        _user(session, f"due{index}", due)
    for index in range(5):
        _user(session, f"fresh{index}", now + timedelta(days=10))
    session.commit()

    selects = _selects(engine)
    alerted = scan_grace_period_alerts(session)
    reminder_selects = [item for item in selects if "user_reminder_logs" in item]

    assert alerted == {"alerted": 50}
    assert len(reminder_selects) == 1

    selects.clear()
    assert scan_grace_period_alerts(session) == {"alerted": 0}
    assert len([item for item in selects if "user_reminder_logs" in item]) == 1


def test_grace_scan_same_deadline_for_two_users_alerts_both(db, monkeypatch):
    session, engine = db
    monkeypatch.setattr("app.services.admin_notify.get_feature_service", lambda: _FeatureService())
    set_grace_months(session, 1)
    due = utcnow_naive() - timedelta(days=400)
    _user(session, "a", due)
    _user(session, "b", due)
    session.commit()

    assert scan_grace_period_alerts(session) == {"alerted": 2}
