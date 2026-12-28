"""``GET /api/logs/action-logs/export`` streams the audit log instead of loading it (core-03-F10).

The export built every ORM row with ``.all()`` before the first CSV byte, so a 365-day retention
log (tens of thousands of rows) spiked RSS on a 1 GB VPS. It now iterates the query in batches;
the CSV header is emitted before the database is touched at all.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, insert
from sqlalchemy.orm import Query, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import User, UserActionLog, UserRole
from app.routers import logs as logs_router

ROW_COUNT = 250


@pytest.fixture()
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def db(engine):
    session = sessionmaker(bind=engine)()
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(admin)
    session.commit()
    base = datetime(2026, 1, 1)
    session.execute(
        insert(UserActionLog),
        [
            {
                "username": "admin",
                "action": "config_create",
                "details": f"client{index}",
                "remote_addr": "10.0.0.1",
                "created_at": base + timedelta(seconds=index),
            }
            for index in range(ROW_COUNT)
        ],
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db):
    app = FastAPI()
    app.include_router(logs_router.router, prefix="/api")

    def _get_db():
        yield db

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[require_admin] = lambda: User(
        username="admin", password_hash="x", role=UserRole.admin, is_active=True
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_export_never_calls_all(client, db, monkeypatch):
    def _forbidden(self):
        raise AssertionError("action log export must not materialize rows with .all()")

    monkeypatch.setattr(Query, "all", _forbidden)

    response = client.get("/api/logs/action-logs/export")

    assert response.status_code == 200, response.text
    lines = response.text.strip().splitlines()
    assert lines[0] == ",".join(logs_router.ACTION_LOG_CSV_HEADERS)
    assert len(lines) == ROW_COUNT + 1
    assert "client249" in response.text
    assert "client0" in response.text


def test_export_streams_in_batches_and_writes_header_first(db, engine):
    statements: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        stream = logs_router._iter_action_log_csv(logs_router._action_log_query(db))
        header = next(stream)
        header_statements = list(statements)
        first_row = next(stream)
    finally:
        event.remove(engine, "before_cursor_execute", _capture)

    assert ",".join(logs_router.ACTION_LOG_CSV_HEADERS) in header
    assert header_statements == [], header_statements
    assert statements, "rows must come from a lazily executed query"
    assert "client249" in first_row


@pytest.mark.parametrize(
    ("typed", "exported"),
    [
        ('=HYPERLINK("http://evil")', "'=HYPERLINK(\"http://evil\")"),
        ("x;=1+1", "x;'=1+1"),
        ("\t@SUM(1)", "\t'@SUM(1)"),
        ("ivan-2", "ivan-2"),
    ],
)
def test_export_neutralizes_formulas_typed_as_login(client, db, typed, exported):
    db.add(UserActionLog(username=typed, action="login_failed", created_at=datetime(2027, 1, 1)))
    db.commit()

    response = client.get("/api/logs/action-logs/export")

    assert next(csv.DictReader(io.StringIO(response.text)))["username"] == exported
