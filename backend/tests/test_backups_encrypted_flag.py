"""BackupEntry reports whether the archive is encrypted by name, not by guesswork.

The panel used to sniff a Russian error text on restore and a file extension on
upload; the list response now carries the flag.
"""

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
from app.models import User, UserRole
from app.routers import backups as backups_router
from app.services import backup_operations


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
def client(db, admin):
    app = FastAPI()
    app.include_router(backups_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def _entry(file_name: str) -> dict:
    return {
        "file_name": file_name,
        "size_bytes": 1024,
        "created_at": "2026-12-12T00:00:00Z",
        "components": ["db"],
        "summary": "",
    }


def test_list_marks_encrypted_archives(client, monkeypatch):
    manager = SimpleNamespace(
        list_backups=lambda: [_entry("adminpanelaz_1.tar.gz"), _entry("adminpanelaz_2.tar.gz.enc")]
    )
    monkeypatch.setattr(backup_operations, "_get_backup_manager", lambda: manager)

    response = client.get("/api/backups")

    assert response.status_code == 200, response.text
    rows = {row["file_name"]: row["encrypted"] for row in response.json()}
    assert rows == {"adminpanelaz_1.tar.gz": False, "adminpanelaz_2.tar.gz.enc": True}


def test_create_reports_encrypted_by_name(client, monkeypatch):
    monkeypatch.setattr(
        backups_router,
        "_create_backup_with_optional_telegram",
        lambda *_args, **_kwargs: _entry("adminpanelaz_3.tar.gz.enc"),
    )
    monkeypatch.setattr(backups_router.admin_notify_service, "send_settings_change", lambda *_args, **_kwargs: None)

    response = client.post("/api/backups/create", json={})

    assert response.status_code == 200, response.text
    assert response.json()["encrypted"] is True
