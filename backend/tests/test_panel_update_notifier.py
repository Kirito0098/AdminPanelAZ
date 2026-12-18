"""Panel update bell notifier: feature gate, bell-before-marker and background gate."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.services import panel_update_notifier as notifier
from app.services.app_setting_store import _get_setting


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


def _enable(monkeypatch, enabled: bool = True) -> None:
    monkeypatch.setattr(
        notifier,
        "get_feature_service",
        lambda: type("_Service", (), {"is_enabled": lambda self, _key: enabled})(),
    )


def _git_stubs(monkeypatch, sha: str = "a" * 40) -> None:
    monkeypatch.setattr(notifier, "resolve_repo_root", lambda: notifier.Path("/tmp/repo"))
    monkeypatch.setattr(notifier, "fetch_remote", lambda _root: True)
    monkeypatch.setattr(notifier, "resolve_update_ref", lambda _root: ("origin/main", None))
    monkeypatch.setattr(notifier, "ahead_count", lambda _root, _ref: 2)
    monkeypatch.setattr(notifier, "rev_parse", lambda _root, _ref: sha)


def test_system_updates_disabled_skips_fetch(db, monkeypatch):
    _enable(monkeypatch, False)
    fetched: list[object] = []
    monkeypatch.setattr(notifier, "fetch_remote", lambda root: fetched.append(root))

    result = notifier.check_panel_update(db, repo_root=notifier.Path("/tmp/repo"))

    assert result is None
    assert fetched == []


def test_bell_write_failure_does_not_mark_sha_and_retries(db, monkeypatch):
    _enable(monkeypatch, True)
    _git_stubs(monkeypatch)
    monkeypatch.setattr(notifier, "write_admin_panel_notification", lambda *_a, **_k: None)

    assert notifier.check_panel_update(db) is None
    assert _get_setting(db, notifier.NOTIFIED_REF_SETTING, "") == ""

    monkeypatch.setattr(
        notifier,
        "write_admin_panel_notification",
        lambda *_a, **_k: type("_Row", (), {"id": 1})(),
    )
    result = notifier.check_panel_update(db)

    assert result is not None
    assert result["sha"] == "a" * 40
    assert _get_setting(db, notifier.NOTIFIED_REF_SETTING, "") == "a" * 40


def test_loop_runs_check_through_background_gate(monkeypatch):
    _enable(monkeypatch, True)
    calls: list[str] = []

    async def fake_step(fn):
        calls.append(getattr(fn, "__name__", str(fn)))
        return None

    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(notifier, "run_long_background_step", fake_step)
    monkeypatch.setattr(notifier.asyncio, "sleep", fake_sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(notifier.run_panel_update_check_loop())

    assert calls == ["_check_once"]
