"""Traffic worker runs the per-user traffic limit pass once per tick."""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.services.traffic import worker


@pytest.fixture
def calls(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(worker, "SessionLocal", sessionmaker(bind=engine))
    recorded: list[object] = []

    def fake_reconcile(db):
        recorded.append(db)
        return {"blocked": 0, "unblocked": 0, "reminded": 0}

    monkeypatch.setattr("app.services.user_traffic_limit.reconcile_user_traffic_limits", fake_reconcile)
    return recorded


def _settings(monkeypatch, *, after_sync: bool):
    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: SimpleNamespace(traffic_limit_reconcile_after_sync=after_sync),
    )


def test_collect_runs_user_limit_pass_once(calls, monkeypatch):
    _settings(monkeypatch, after_sync=True)
    worker._collect_all_nodes()
    assert len(calls) == 1


def test_collect_skips_user_limit_pass_when_reconcile_disabled(calls, monkeypatch):
    _settings(monkeypatch, after_sync=False)
    worker._collect_all_nodes()
    assert calls == []


def test_user_limit_failure_does_not_break_collection(monkeypatch):
    def boom(db):
        raise RuntimeError("tg down")

    monkeypatch.setattr("app.services.user_traffic_limit.reconcile_user_traffic_limits", boom)
    worker._reconcile_user_limits(SimpleNamespace(rollback=lambda: None))
