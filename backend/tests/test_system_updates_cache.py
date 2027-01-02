from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import User, UserRole
from app.routers import system as system_router


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.expire_on_commit = False
    yield session
    session.close()
    engine.dispose()


@pytest.fixture(autouse=True)
def _reset_cache():
    system_router._UPDATE_STATUS_CACHE["payload"] = None
    system_router._UPDATE_STATUS_CACHE["expires"] = 0.0
    yield
    system_router._UPDATE_STATUS_CACHE["payload"] = None
    system_router._UPDATE_STATUS_CACHE["expires"] = 0.0


def test_updates_status_is_cached_and_force_refetches(db, monkeypatch, tmp_path):
    import app.services.node_update as node_update

    calls: list[object] = []

    def fake_check(repo):
        calls.append(repo)
        return {"path": str(repo), "local_hash": "abc", "remote_hash": "abc", "updates_available": False}

    monkeypatch.setattr(node_update, "check_git_updates", fake_check)
    monkeypatch.setattr(system_router, "_repo_root", lambda: tmp_path)
    monkeypatch.setattr(
        system_router, "fetch_remote_changelog_content", lambda repo: ("changelog", "remote")
    )

    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()
    app = FastAPI()
    app.include_router(system_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    client = TestClient(app)

    assert client.get("/api/system/updates").status_code == 200
    assert len(calls) == 1

    assert client.get("/api/system/updates").status_code == 200
    assert len(calls) == 1

    assert client.get("/api/system/updates?force=true").status_code == 200
    assert len(calls) == 2

    calls.clear()
    assert client.get("/api/system/latest-changelog").status_code == 200
    assert len(calls) == 0


def test_archive_install_reports_local_version_when_remote_is_offline(tmp_path, monkeypatch):
    (tmp_path / "CHANGELOG.md").write_text("## [Unreleased]\n## [8.7.6] - 2026-01-01\n", encoding="utf-8")
    monkeypatch.setattr(system_router, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(system_router, "_CHANGELOG_CACHE", {"content": None, "source": None, "expires": 0.0})

    def offline(_root):
        raise OSError("offline")

    monkeypatch.setattr(system_router, "fetch_remote_changelog_content", offline)
    response = system_router.latest_changelog()
    assert not response.success
    assert response.installed_version == "8.7.6"
