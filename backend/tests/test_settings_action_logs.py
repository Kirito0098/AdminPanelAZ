"""Admin action-log entries written by settings/maintenance endpoints."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import User, UserActionLog, UserMessage, UserRole
from app.routers import maintenance as maintenance_router
from app.routers import security as security_router
from app.services import security_operations

ADMIN = SimpleNamespace(id=42, username="audit-admin", role=UserRole.admin)


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _client(db, router):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: ADMIN
    return TestClient(app)


def test_clear_scanner_bans_logs_count_and_actor(db, monkeypatch):
    monkeypatch.setattr(
        security_operations.ip_restriction_service,
        "clear_all_bans",
        lambda: 2,
    )
    client = _client(db, security_router.router)

    response = client.post("/api/security/scanner-bans/clear")

    assert response.status_code == 200, response.text
    rows = (
        db.query(UserActionLog)
        .filter(UserActionLog.action == "settings_security_clear_bans")
        .all()
    )
    assert len(rows) == 1, [row.action for row in db.query(UserActionLog).all()]
    assert rows[0].user_id == ADMIN.id
    assert rows[0].username == ADMIN.username
    assert "cleared=2" in (rows[0].details or "")


def test_purge_chat_attachments_logs_cleared_messages(db):
    user = User(username="client", password_hash="x", role=UserRole.user)
    db.add(user)
    db.commit()
    db.refresh(user)
    db.add_all(
        [
            UserMessage(
                user_id=user.id,
                direction="in",
                text="чек",
                attachment_file_id="file-1",
            ),
            UserMessage(
                user_id=user.id,
                direction="out",
                text="ответ",
                attachment_file_id="file-2",
            ),
            UserMessage(user_id=user.id, direction="in", text="без фото"),
        ]
    )
    db.commit()
    client = _client(db, maintenance_router.router)

    response = client.post("/api/maintenance/chat-attachments/purge")

    assert response.status_code == 200, response.text
    db.expire_all()
    assert (
        db.query(UserMessage).filter(UserMessage.attachment_file_id.isnot(None)).count() == 0
    )
    rows = (
        db.query(UserActionLog)
        .filter(UserActionLog.action == "settings_chat_attachments_purge")
        .all()
    )
    assert len(rows) == 1, [row.action for row in db.query(UserActionLog).all()]
    assert rows[0].username == ADMIN.username
    assert "messages=2" in (rows[0].details or "")
