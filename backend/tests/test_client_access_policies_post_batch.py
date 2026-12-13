"""Access policies can be read in one POST batch instead of a kilometre-long URL.

`GET /client-access/policies?clients=...` silently loses members when the URL
outgrows what nginx/uvicorn accept; the POST variant carries the same names in
the JSON body.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_current_user
from app.database import Base, get_db
from app.models import User, UserRole
from app.routers import client_access as client_access_router


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def admin(db):
    user = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def client(db, admin, monkeypatch):
    seen: list[list[str]] = []
    monkeypatch.setattr(
        client_access_router,
        "_service",
        lambda _db: SimpleNamespace(
            get_all_policies=lambda names, traffic_display_days=None: (
                seen.append(list(names)) or {name: {"blocked": False} for name in names}
            )
        ),
    )
    app = FastAPI()
    app.include_router(client_access_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: admin
    return TestClient(app), seen


def test_post_batch_returns_every_name(client):
    api, seen = client
    names = [f"client-{index}" for index in range(300)]

    response = api.post("/api/client-access/policies", json={"clients": names, "traffic_period": "30"})

    assert response.status_code == 200, response.text
    assert len(response.json()) == 300
    assert seen == [names]


def test_post_accepts_comma_separated_string_too(client):
    api, _seen = client

    response = api.post("/api/client-access/policies", json={"clients": "a, b"})

    assert response.status_code == 200, response.text
    assert set(response.json()) == {"a", "b"}


def test_post_rejects_bad_traffic_period(client):
    api, _seen = client

    response = api.post("/api/client-access/policies", json={"clients": ["a"], "traffic_period": "42"})

    assert response.status_code == 400
