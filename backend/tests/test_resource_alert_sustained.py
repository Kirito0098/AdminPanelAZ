"""Sustained resource alerts: source isolation, real window and sample-source migration."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database
from app.database import Base, apply_sqlite_connection_pragmas
from app.models import (
    PANEL_SAMPLE_SOURCE_FULL,
    PANEL_SAMPLE_SOURCE_HOST,
    PanelResourceSample,
)
from app.services import resource_alert_sustained
from app.services.resource_alert_sustained import SustainedMetricSource, is_sustained_high
from app.services.shared_helpers import utcnow_naive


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


def _panel(
    db,
    *,
    created_at,
    source: str,
    backend: float = 0.0,
    host_cpu: float = 0.0,
    host_ram: float = 0.0,
) -> PanelResourceSample:
    row = PanelResourceSample(
        source=source,
        created_at=created_at,
        backend_cpu_percent=backend,
        backend_memory_mb=256 if source == PANEL_SAMPLE_SOURCE_FULL else 0,
        backend_workers=1 if source == PANEL_SAMPLE_SOURCE_FULL else 0,
        total_panel_memory_mb=256 if source == PANEL_SAMPLE_SOURCE_FULL else 0,
        host_cpu_percent=host_cpu,
        host_memory_percent=host_ram,
    )
    db.add(row)
    return row


def test_backend_cpu_ignores_host_snapshot_zero_rows(db):
    now = utcnow_naive()
    _panel(db, created_at=now - timedelta(seconds=200), source=PANEL_SAMPLE_SOURCE_FULL, backend=95)
    _panel(db, created_at=now - timedelta(seconds=100), source=PANEL_SAMPLE_SOURCE_FULL, backend=96)
    # The host monitor writes rows with default backend_cpu_percent=0 every minute.
    _panel(db, created_at=now - timedelta(seconds=30), source=PANEL_SAMPLE_SOURCE_HOST, host_cpu=10)
    db.commit()

    ok, detail = is_sustained_high(
        db,
        source=SustainedMetricSource.panel_backend_cpu,
        node_id=None,
        threshold=90,
        current_value=95,
        sustained_seconds=180,
        sample_interval_seconds=60,
    )

    assert ok is True
    assert detail is not None


def test_host_cpu_ignores_full_panel_samples(db):
    now = utcnow_naive()
    _panel(db, created_at=now - timedelta(seconds=200), source=PANEL_SAMPLE_SOURCE_HOST, host_cpu=95)
    _panel(db, created_at=now - timedelta(seconds=60), source=PANEL_SAMPLE_SOURCE_HOST, host_cpu=97)
    _panel(db, created_at=now - timedelta(seconds=20), source=PANEL_SAMPLE_SOURCE_FULL, host_cpu=0)
    db.commit()

    ok, _detail = is_sustained_high(
        db,
        source=SustainedMetricSource.panel_host_cpu,
        node_id=None,
        threshold=90,
        current_value=97,
        sustained_seconds=180,
        sample_interval_seconds=60,
    )

    assert ok is True


def test_window_requires_sample_at_or_before_cutoff(db):
    now = utcnow_naive()
    for offset in (120, 60, 0):
        _panel(
            db,
            created_at=now - timedelta(seconds=offset),
            source=PANEL_SAMPLE_SOURCE_FULL,
            backend=95,
        )
    db.commit()

    ok, _detail = is_sustained_high(
        db,
        source=SustainedMetricSource.panel_backend_cpu,
        node_id=None,
        threshold=90,
        current_value=95,
        sustained_seconds=180,
        sample_interval_seconds=60,
    )

    assert ok is False


def test_low_sample_inside_window_cancels_sustained(db):
    now = utcnow_naive()
    _panel(db, created_at=now - timedelta(seconds=240), source=PANEL_SAMPLE_SOURCE_FULL, backend=95)
    _panel(db, created_at=now - timedelta(seconds=90), source=PANEL_SAMPLE_SOURCE_FULL, backend=40)
    _panel(db, created_at=now - timedelta(seconds=10), source=PANEL_SAMPLE_SOURCE_FULL, backend=96)
    db.commit()

    ok, _detail = is_sustained_high(
        db,
        source=SustainedMetricSource.panel_backend_cpu,
        node_id=None,
        threshold=90,
        current_value=96,
        sustained_seconds=180,
        sample_interval_seconds=60,
    )

    assert ok is False


def test_effective_window_is_at_least_poll_interval(db, monkeypatch):
    now = utcnow_naive()
    monkeypatch.setattr(resource_alert_sustained, "_utcnow", lambda: now)
    _panel(
        db,
        created_at=now - timedelta(seconds=301),
        source=PANEL_SAMPLE_SOURCE_FULL,
        backend=95,
    )
    _panel(
        db,
        created_at=now - timedelta(seconds=2),
        source=PANEL_SAMPLE_SOURCE_FULL,
        backend=96,
    )
    db.commit()

    ok, detail = is_sustained_high(
        db,
        source=SustainedMetricSource.panel_backend_cpu,
        node_id=None,
        threshold=90,
        current_value=96,
        sustained_seconds=60,
        sample_interval_seconds=300,
    )

    assert ok is True
    assert detail is not None


def test_samples_spanning_less_than_poll_interval_do_not_sustain(db, monkeypatch):
    now = utcnow_naive()
    monkeypatch.setattr(resource_alert_sustained, "_utcnow", lambda: now)
    _panel(
        db,
        created_at=now - timedelta(seconds=100),
        source=PANEL_SAMPLE_SOURCE_FULL,
        backend=95,
    )
    _panel(
        db,
        created_at=now - timedelta(seconds=2),
        source=PANEL_SAMPLE_SOURCE_FULL,
        backend=96,
    )
    db.commit()

    ok, _detail = is_sustained_high(
        db,
        source=SustainedMetricSource.panel_backend_cpu,
        node_id=None,
        threshold=90,
        current_value=96,
        sustained_seconds=60,
        sample_interval_seconds=300,
    )

    assert ok is False


def test_migration_adds_and_backfills_sample_source(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'panel.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):
        apply_sqlite_connection_pragmas(dbapi_connection.cursor())

    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE panel_resource_sample ("
                "id INTEGER NOT NULL PRIMARY KEY, "
                "backend_cpu_percent FLOAT DEFAULT 0, "
                "backend_memory_mb INTEGER DEFAULT 0, "
                "backend_workers INTEGER DEFAULT 0, "
                "total_panel_memory_mb INTEGER DEFAULT 0, "
                "host_cpu_percent FLOAT DEFAULT 0, "
                "host_memory_percent FLOAT DEFAULT 0, "
                "created_at DATETIME)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO panel_resource_sample "
                "(id, backend_cpu_percent, backend_memory_mb, backend_workers, "
                " total_panel_memory_mb, host_cpu_percent, host_memory_percent) VALUES "
                "(1, 0, 0, 0, 0, 44, 52), "
                "(2, 91, 250, 2, 300, 30, 40)"
            )
        )
    monkeypatch.setattr(database, "engine", engine)

    database._migrate_panel_resource_sample_source()
    database._migrate_panel_resource_sample_source()

    assert "source" in {
        col["name"] for col in inspect(engine).get_columns("panel_resource_sample")
    }
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT id, source FROM panel_resource_sample ORDER BY id")
        ).all()
    assert [(row[0], row[1]) for row in rows] == [
        (1, PANEL_SAMPLE_SOURCE_HOST),
        (2, PANEL_SAMPLE_SOURCE_FULL),
    ]
    engine.dispose()


def test_panel_cpu_is_measured_once_per_process(monkeypatch):
    """A second reading in the same sample covers microseconds and shows 0%."""
    from types import SimpleNamespace

    from app.services import panel_resource_collector as collector

    readings = iter([40.0])
    process = SimpleNamespace(
        cpu_percent=lambda interval=None: next(readings, 0.0),
        memory_info=lambda: SimpleNamespace(rss=200 * 1024 * 1024),
        cmdline=lambda: ["uvicorn", "app.main:app"],
    )
    monkeypatch.setattr(
        collector, "_scan_stack_processes", lambda: {"panel": [process], "node_agent": [], "managed_vpn": []}
    )

    metrics = collector.collect_panel_metrics()

    assert metrics["backend_cpu_percent"] == 40.0
    assert metrics["total_panel_memory_mb"] == 200


def test_panel_snapshot_without_git_counts_only_own_backend(monkeypatch):
    from app.services import node_update, panel_resource_collector as collector

    monkeypatch.setattr(node_update, "resolve_repo_root", lambda: None)
    monkeypatch.setattr(collector, "__file__", "/srv/relay/backend/app/services/panel_resource_collector.py")
    cmd = "uvicorn app.main:app"
    assert collector._classify_stack_process("uvicorn", cmd, "/srv/relay/backend") == "panel"
    assert collector._classify_stack_process("uvicorn", cmd, "/srv/other/backend") is None
