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


def _fetch_calls(calls: list[list[str]]) -> int:
    return len([args for args in calls if args[:2] == ["git", "fetch"]])


def test_updates_status_is_cached_and_force_refetches(db, monkeypatch, tmp_path):
    calls: list[list[str]] = []

    def fake_run(args, **kwargs):
        calls.append(list(args))
        if args[:2] == ["git", "rev-parse"]:
            return SimpleNamespace(returncode=0, stdout="abc1234\n", stderr="")
        if args[:2] == ["git", "rev-list"]:
            return SimpleNamespace(returncode=0, stdout="0\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(system_router, "subprocess", SimpleNamespace(run=fake_run))
    monkeypatch.setattr(system_router, "_repo_root", lambda: tmp_path)
    monkeypatch.setattr(
        system_router, "fetch_remote_changelog_content", lambda repo: ("changelog", "remote")
    )
    import app.services.node_update as node_update

    monkeypatch.setattr(node_update, "resolve_update_ref", lambda repo: ("origin/release/2.27.2", None))

    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()
    app = FastAPI()
    app.include_router(system_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    client = TestClient(app)

    assert client.get("/api/system/updates").status_code == 200
    assert _fetch_calls(calls) == 1

    assert client.get("/api/system/updates").status_code == 200
    assert _fetch_calls(calls) == 1

    assert client.get("/api/system/updates?force=true").status_code == 200
    assert _fetch_calls(calls) == 2

    calls.clear()
    assert client.get("/api/system/latest-changelog").status_code == 200
    assert _fetch_calls(calls) == 0


def test_update_status_sets_timeout_on_every_git_call(monkeypatch, tmp_path):
    calls: list[tuple[list[str], dict]] = []
    rev_parse_results = iter(["aaa1111\n", "bbb2222\n"])

    def fake_run(args, **kwargs):
        calls.append((list(args), dict(kwargs)))
        if args[:2] == ["git", "rev-parse"]:
            return SimpleNamespace(returncode=0, stdout=next(rev_parse_results), stderr="")
        if args[:2] == ["git", "rev-list"]:
            return SimpleNamespace(returncode=0, stdout="0\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(system_router, "subprocess", SimpleNamespace(run=fake_run))
    import app.services.node_update as node_update

    monkeypatch.setattr(node_update, "resolve_update_ref", lambda repo: ("origin/release/2.27.2", None))

    status = system_router._git_update_status(tmp_path)

    assert status["local_hash"] == "aaa1111"
    assert status["remote_hash"] == "bbb2222"
    git_calls = [(args, kwargs) for args, kwargs in calls if args[:1] == ["git"]]
    assert len(git_calls) == 4
    assert all(kwargs.get("timeout") == 30 for _args, kwargs in git_calls), git_calls
