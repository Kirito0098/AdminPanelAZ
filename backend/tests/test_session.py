"""Session heartbeat reports a revoked session with 200 instead of rejecting the token."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.config import get_settings
from app.database import Base, get_db
from app.models import User, UserRole
from app.routers import auth as auth_router
from app.routers import security as security_router
from app.routers import session as session_router

settings = get_settings()


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.setattr(settings, "active_web_session_tracking_enabled", True)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/login",
            "headers": [(b"user-agent", b"pytest")],
            "client": ("10.0.0.5", 50000),
            "query_string": b"",
            "scheme": "http",
            "server": ("testserver", 80),
        }
    )


def _user(db) -> User:
    row = User(
        username="alice",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
        totp_enabled=False,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_heartbeat_reports_revoked_session_instead_of_401(db):
    user = _user(db)
    token = auth_router._issue_token_pair(user, db, Response(), _request())
    security_router.revoke_active_session(token.web_session_id, db=db, _=user)

    app = FastAPI()
    app.include_router(session_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    response = TestClient(app).get(
        "/api/session-heartbeat",
        headers={"Authorization": f"Bearer {token.access_token}"},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"success": False, "revoked": True}
