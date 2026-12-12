from __future__ import annotations

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import UserActionLog
from app.services.audit_stream import audit_stream_service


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


def test_disabled_stream_costs_one_select(db):
    session, engine = db
    row = UserActionLog(action="settings_change", username="admin")
    session.add(row)
    session.commit()

    selects = _selects(engine)
    audit_stream_service.dispatch_after_log(row, db=session)

    assert len(selects) == 1
