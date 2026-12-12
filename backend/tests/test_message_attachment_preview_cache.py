from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.services.request_receipt_preview as rrp
from app.auth import require_admin
from app.database import Base, get_db
from app.models import User, UserMessage, UserRole
from app.routers.messages import router as messages_router


class _Db:
    pass


def test_file_preview_cached_by_file_id(monkeypatch):
    rrp.clear_preview_cache()
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(rrp, "_get_setting", lambda db, key, default="": "token")
    monkeypatch.setattr(
        rrp,
        "build_receipt_preview_jpeg",
        lambda file_id, token: calls.append((file_id, token)) or f"jpeg-{file_id}".encode(),
    )
    db = _Db()

    assert rrp.get_cached_or_build_preview_for_file(db, "file-1") == b"jpeg-file-1"
    assert rrp.get_cached_or_build_preview_for_file(db, "file-1") == b"jpeg-file-1"
    assert calls == [("file-1", "token")]


def test_preview_cache_is_bounded(monkeypatch):
    rrp.clear_preview_cache()
    monkeypatch.setattr(rrp, "_get_setting", lambda db, key, default="": "token")
    monkeypatch.setattr(rrp, "build_receipt_preview_jpeg", lambda file_id, token: b"x")
    db = _Db()

    for index in range(rrp._CACHE_MAX_ENTRIES + 5):
        rrp.get_cached_or_build_preview_for_file(db, f"file-{index}")

    assert len(rrp._PREVIEW_CACHE) <= rrp._CACHE_MAX_ENTRIES


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db):
    admin = User(
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)

    app = FastAPI()
    app.include_router(messages_router, prefix="/api")

    def _get_db():
        yield db

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def test_attachment_endpoint_uses_file_cache_and_keeps_no_store(client, db, monkeypatch):
    rrp.clear_preview_cache()
    user = User(
        username="ivan",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        panel_login_enabled=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    row = UserMessage(user_id=user.id, direction="in", text="чек", attachment_file_id="file-9")
    db.add(row)
    db.commit()
    db.refresh(row)

    calls: list[str] = []
    monkeypatch.setattr(rrp, "_get_setting", lambda db, key, default="": "token")
    monkeypatch.setattr(
        rrp, "build_receipt_preview_jpeg", lambda file_id, token: calls.append(file_id) or b"jpeg"
    )

    first = client.get(f"/api/messages/{user.id}/{row.id}/attachment")
    second = client.get(f"/api/messages/{user.id}/{row.id}/attachment")

    assert first.status_code == second.status_code == 200
    assert first.content == second.content == b"jpeg"
    assert first.headers["cache-control"] == "private, no-store"
    assert calls == ["file-9"]
