"""Переустановка интерфейса не запускает локальную сборку без запаса RAM/swap.

На VPS с 1 GB RAM «Переустановить и перезапустить» уходило в npm run build:all и падало
JavaScript heap out of memory: панель оставалась со старой сборкой, а задача — с технической
ошибкой. Теперь предупреждение предпроверки (local_build_memory) стало отказом, и есть явный
путь «собрать всё равно» — allow_local_build в теле POST /system/rebuild.
"""

from __future__ import annotations

from pathlib import Path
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
from app.services import system_update

RISKY = {"risky": True, "mem_total_kb": 900000, "swap_total_kb": 0}
ROOMY = {"risky": False, "mem_total_kb": 8192000, "swap_total_kb": 0}


def _frontend_repo(tmp_path: Path) -> Path:
    frontend = tmp_path / "frontend"
    frontend.mkdir(parents=True)
    (frontend / "package.json").write_text("{}", encoding="utf-8")
    return tmp_path


def _commands(monkeypatch) -> list[list[str]]:
    commands: list[list[str]] = []

    def fake_run(args, *, cwd, timeout, label):
        commands.append(list(args))
        return {"success": True, "returncode": 0, "output": "", "error": None}

    monkeypatch.setattr(system_update, "_run_command", fake_run)
    return commands


def _memory(monkeypatch, memory: dict) -> None:
    monkeypatch.setattr(system_update, "local_build_memory", lambda *args, **kwargs: memory)


def _no_restart(monkeypatch) -> list[bool]:
    restarted: list[bool] = []
    monkeypatch.setattr(system_update, "schedule_controller_restart", lambda *_args: restarted.append(True))
    monkeypatch.setattr(system_update, "_restart_local_agents", lambda _root: [])
    return restarted


def _artifact_missing(monkeypatch) -> None:
    monkeypatch.setattr(
        system_update,
        "install_frontend_artifact",
        lambda *_args, **_kwargs: {"success": False, "skipped": False, "error": "готовой сборки нет (код 3)"},
    )


@pytest.mark.parametrize(
    ("memory", "allow_low_memory", "builds"),
    [(RISKY, False, False), (RISKY, True, True), (ROOMY, False, True)],
)
def test_build_frontend_respects_memory_and_consent(tmp_path: Path, monkeypatch, memory, allow_low_memory, builds):
    repo = _frontend_repo(tmp_path)
    commands = _commands(monkeypatch)
    _memory(monkeypatch, memory)

    result = system_update.build_frontend(repo, force=True, allow_low_memory=allow_low_memory)

    assert result["success"] is builds
    assert commands == ([["npm", "run", "build:all"]] if builds else [])


def test_rebuild_refuses_local_build_on_low_memory(tmp_path: Path, monkeypatch):
    repo = _frontend_repo(tmp_path)
    commands = _commands(monkeypatch)
    _memory(monkeypatch, RISKY)
    _artifact_missing(monkeypatch)
    restarted = _no_restart(monkeypatch)

    result = system_update.apply_controller_rebuild(repo_root=repo)

    assert result["success"] is False
    assert result["restarting"] is False
    assert result["errors"]
    assert commands == []
    assert restarted == []


def test_rebuild_builds_on_low_memory_with_explicit_consent(tmp_path: Path, monkeypatch):
    repo = _frontend_repo(tmp_path)
    commands = _commands(monkeypatch)
    _memory(monkeypatch, RISKY)
    _artifact_missing(monkeypatch)
    restarted = _no_restart(monkeypatch)

    result = system_update.apply_controller_rebuild(repo_root=repo, allow_local_build=True)

    assert result["success"] is True
    assert result["restarting"] is True
    assert commands == [["npm", "run", "build:all"]]
    assert restarted == [True]


def test_rebuild_from_github_artifact_needs_no_local_build(tmp_path: Path, monkeypatch):
    repo = _frontend_repo(tmp_path)
    commands = _commands(monkeypatch)
    _memory(monkeypatch, RISKY)
    monkeypatch.setattr(
        system_update,
        "install_frontend_artifact",
        lambda *_args, **_kwargs: {"success": True, "skipped": False, "output": "готовый интерфейс поставлен"},
    )
    restarted = _no_restart(monkeypatch)

    result = system_update.apply_controller_rebuild(repo_root=repo)

    assert result["success"] is True
    assert commands == []
    assert restarted == [True]


def test_web_update_builds_on_low_memory_with_consent(tmp_path: Path, monkeypatch):
    repo = _frontend_repo(tmp_path)
    commands = _commands(monkeypatch)
    _memory(monkeypatch, RISKY)
    monkeypatch.setattr(
        system_update,
        "update_frontend_preflight",
        lambda *_args, **_kwargs: {"blocked": False, "reason": "зеркало без канала"},
    )
    monkeypatch.setattr(system_update, "git_pull", lambda *_args: {"success": True, "output": "pull", "error": None})
    _artifact_missing(monkeypatch)
    monkeypatch.setattr(
        system_update, "refresh_installed_systemd_units", lambda *_args, **_kwargs: {"success": True, "output": ""}
    )
    _no_restart(monkeypatch)

    result = system_update.apply_controller_update(repo_root=repo, allow_local_build=True)

    assert result["success"] is True
    assert commands == [["npm", "ci"], ["npm", "run", "build:all"]]


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.expire_on_commit = False
    yield session
    session.close()
    engine.dispose()


def test_incomplete_update_blocks_restart_and_rebuild_but_allows_resume(db, tmp_path, monkeypatch):
    marker = system_update.pending_update_path(tmp_path)
    marker.parent.mkdir()
    marker.touch()
    queued = []

    def enqueue(kind, *_args, **_kwargs):
        queued.append(kind)
        return SimpleNamespace(id=1)

    monkeypatch.setattr(system_router, "_repo_root", lambda: tmp_path)
    monkeypatch.setattr(system_router, "_busy_conflict", lambda: None)
    monkeypatch.setattr(system_router, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _: True))
    monkeypatch.setattr(system_router.background_task_service, "enqueue_background_task", enqueue)
    monkeypatch.setattr(system_router.background_task_service, "build_accepted_payload", lambda task, _: {"id": task.id})
    monkeypatch.setattr(system_router, "schedule_controller_restart", lambda _: pytest.fail("unexpected restart"))
    monkeypatch.setattr(system_update, "install_frontend_artifact", lambda *a, **kw: pytest.fail("unexpected build"))
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()
    app = FastAPI()
    app.include_router(system_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    client = TestClient(app)

    assert client.post("/api/system/restart").status_code == 409
    assert client.post("/api/system/rebuild", json={"allow_local_build": True}).status_code == 409
    assert system_update.apply_controller_rebuild(repo_root=tmp_path)["success"] is False
    assert client.post("/api/system/update").status_code == 202
    assert queued == ["update_system"]
    assert marker.exists()


def test_rebuild_preflight_reports_ram_and_swap(db, monkeypatch):
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()
    _memory(monkeypatch, RISKY)

    app = FastAPI()
    app.include_router(system_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    client = TestClient(app)

    response = client.get("/api/system/rebuild/preflight")

    assert response.status_code == 200
    assert response.json() == {
        "local_build_risky": True,
        "mem_total_kb": 900000,
        "swap_total_kb": 0,
    }


def test_rebuild_endpoint_forwards_local_build_consent(db, monkeypatch):
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()

    seen: dict[str, bool] = {}
    captured: dict[str, object] = {}

    class FakeTasks:
        def task_rebuild_frontend(self, progress_updater=None, *, allow_local_build=False):
            seen["allow_local_build"] = allow_local_build
            return {"message": "ok", "output": ""}

        def enqueue_background_task(self, kind, callable_, *, created_by_username, queued_message):
            captured["fn"] = callable_
            return SimpleNamespace(id=7)

        def build_accepted_payload(self, task, message):
            return {"task_id": task.id, "message": message, "status_url": f"/api/tasks/{task.id}"}

    monkeypatch.setattr(system_router, "background_task_service", FakeTasks())
    monkeypatch.setattr(system_router, "_busy_conflict", lambda: None)
    monkeypatch.setattr(
        system_router, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _key: True)
    )

    app = FastAPI()
    app.include_router(system_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    client = TestClient(app)

    assert client.post("/api/system/rebuild").status_code == 202
    captured["fn"]()  # type: ignore[operator]
    assert seen["allow_local_build"] is False

    assert client.post("/api/system/rebuild", json={"allow_local_build": True}).status_code == 202
    captured["fn"]()  # type: ignore[operator]
    assert seen["allow_local_build"] is True
