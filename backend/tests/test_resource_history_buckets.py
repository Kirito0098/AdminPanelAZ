from __future__ import annotations

from datetime import timedelta, timezone

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    PANEL_SAMPLE_SOURCE_FULL,
    PANEL_SAMPLE_SOURCE_HOST,
    Node,
    NodeResourceSample,
    PanelResourceSample,
)
from app.services.panel_resource_metrics import BUCKET_SECONDS as PANEL_BUCKETS
from app.services.panel_resource_metrics import persist_host_snapshot, persist_sample
from app.services.panel_resource_metrics import query_history as panel_history
from app.services.resource_metrics import BUCKET_SECONDS, query_history
from app.services.shared_helpers import utcnow_naive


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


def _history_selects(db, table: str):
    calls: list[str] = []

    def _before(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and table in statement:
            calls.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", _before)
    return calls


def _bucket(samples, bucket_seconds):
    groups: dict[int, list] = {}
    for sample in samples:
        epoch = int(sample.created_at.replace(tzinfo=timezone.utc).timestamp())
        groups.setdefault(epoch - (epoch % bucket_seconds), []).append(sample)
    return groups


def _avg(samples, attr):
    return round(sum(getattr(s, attr) or 0 for s in samples) / len(samples), 1)


def _reference_node_point(samples):
    latest = max(samples, key=lambda s: s.created_at)
    loads = [s.load_1 for s in samples if s.load_1 is not None]
    load_5 = [s.load_5 for s in samples if s.load_5 is not None]
    load_15 = [s.load_15 for s in samples if s.load_15 is not None]
    return {
        "timestamp": latest.created_at,
        "cpu_percent": _avg(samples, "cpu_percent"),
        "memory_percent": _avg(samples, "memory_percent"),
        "memory_used_mb": int(sum(s.memory_used_mb for s in samples) / len(samples)),
        "memory_total_mb": latest.memory_total_mb,
        "disk_percent": _avg(samples, "disk_percent"),
        "load_1": round(sum(loads) / len(loads), 2) if loads else None,
        "load_5": round(sum(load_5) / len(load_5), 2) if load_5 else None,
        "load_15": round(sum(load_15) / len(load_15), 2) if load_15 else None,
    }


def _reference_panel_point(samples):
    latest = max(samples, key=lambda s: s.created_at)
    nginx = [s.nginx_memory_mb for s in samples if s.nginx_memory_mb is not None]
    watchdog = [s.watchdog_memory_mb for s in samples if s.watchdog_memory_mb is not None]
    frontend = [s.frontend_dev_memory_mb for s in samples if s.frontend_dev_memory_mb is not None]
    loads = [s.host_load_1 for s in samples if s.host_load_1 is not None]
    count = len(samples)
    return {
        "timestamp": latest.created_at,
        "backend_cpu_percent": _avg(samples, "backend_cpu_percent"),
        "backend_memory_mb": int(sum(s.backend_memory_mb for s in samples) / count),
        "backend_workers": int(sum(s.backend_workers for s in samples) / count),
        "nginx_memory_mb": int(sum(nginx) / len(nginx)) if nginx else None,
        "watchdog_memory_mb": int(sum(watchdog) / len(watchdog)) if watchdog else None,
        "frontend_dev_memory_mb": int(sum(frontend) / len(frontend)) if frontend else None,
        "total_panel_memory_mb": int(sum(s.total_panel_memory_mb for s in samples) / count),
        "local_node_memory_mb": int(sum(s.local_node_memory_mb for s in samples) / count),
        "node_agent_memory_mb": int(sum(s.node_agent_memory_mb for s in samples) / count),
        "managed_vpn_memory_mb": int(sum(s.managed_vpn_memory_mb for s in samples) / count),
        "local_vpn_core_memory_mb": int(sum(s.managed_vpn_memory_mb for s in samples) / count),
        "legacy_antizapret_memory_mb": int(sum(s.legacy_antizapret_memory_mb for s in samples) / count),
        "total_stack_memory_mb": int(sum(s.total_stack_memory_mb for s in samples) / count),
        "host_cpu_percent": _avg(samples, "host_cpu_percent"),
        "host_memory_percent": _avg(samples, "host_memory_percent"),
        "host_memory_used_mb": int(sum(s.host_memory_used_mb for s in samples) / count),
        "host_memory_total_mb": latest.host_memory_total_mb,
        "host_disk_percent": _avg(samples, "host_disk_percent"),
        "host_load_1": round(sum(loads) / len(loads), 2) if loads else None,
    }


def test_node_history_matches_python_aggregation(db):
    node = Node(id=1, name="n", host="h", is_local=True)
    db.add(node)
    base = utcnow_naive() - timedelta(hours=2)
    rows = [
        NodeResourceSample(
            node_id=1,
            created_at=base + timedelta(seconds=index * 30),
            cpu_percent=10 + index,
            memory_percent=20 + index,
            memory_used_mb=100 + index,
            memory_total_mb=1000,
            disk_percent=30 + index,
            load_1=0.5 + index,
            load_5=None,
            load_15=1.5,
        )
        for index in range(5)
    ]
    db.add_all(rows)
    db.commit()

    groups = _bucket(rows, BUCKET_SECONDS["1d"])
    expected = [_reference_node_point(groups[key]) for key in sorted(groups)]

    points, sample_count = query_history(db, 1, "1d")

    assert sample_count == 5
    assert points == expected


def test_node_history_returns_buckets_not_raw_rows(db):
    node = Node(id=1, name="n", host="h", is_local=True)
    db.add(node)
    base = utcnow_naive() - timedelta(hours=20)
    rows = [
        NodeResourceSample(
            node_id=1,
            created_at=base + timedelta(seconds=index * 120),
            cpu_percent=index % 50,
            memory_percent=index % 60,
            memory_used_mb=index,
            memory_total_mb=1000,
            disk_percent=index % 70,
        )
        for index in range(200)
    ]
    db.add_all(rows)
    db.commit()

    selects = _history_selects(db, "node_resource_sample")
    points, sample_count = query_history(db, 1, "1d")
    expected_buckets = len(_bucket(rows, BUCKET_SECONDS["1d"]))
    assert sample_count == 200
    assert len(points) == expected_buckets
    assert len(points) < len(rows)
    assert any("GROUP BY" in statement.upper() for statement in selects)


def test_panel_history_matches_python_aggregation(db):
    base = utcnow_naive() - timedelta(hours=2)
    rows = [
        PanelResourceSample(
            created_at=base + timedelta(seconds=index * 30),
            backend_cpu_percent=10 + index,
            backend_memory_mb=200 + index,
            backend_workers=2,
            nginx_memory_mb=None if index == 0 else 50 + index,
            watchdog_memory_mb=10,
            frontend_dev_memory_mb=None,
            total_panel_memory_mb=500,
            local_node_memory_mb=100,
            node_agent_memory_mb=20,
            managed_vpn_memory_mb=80,
            legacy_antizapret_memory_mb=5,
            total_stack_memory_mb=700,
            host_cpu_percent=3,
            host_memory_percent=40,
            host_memory_used_mb=1000,
            host_memory_total_mb=4000,
            host_disk_percent=25,
            host_load_1=0.25,
        )
        for index in range(4)
    ]
    db.add_all(rows)
    db.commit()

    groups = _bucket(rows, PANEL_BUCKETS["1d"])
    expected = [_reference_panel_point(groups[key]) for key in sorted(groups)]

    selects = _history_selects(db, "panel_resource_sample")
    points, sample_count = panel_history(db, "1d")

    assert sample_count == 4
    assert points == expected
    assert any("GROUP BY" in statement.upper() for statement in selects)


def test_panel_history_ignores_host_snapshot_rows(db):
    # Все строки — внутри одного 5-минутного бакета, иначе тест зависит от текущей минуты.
    now = utcnow_naive()
    bucket_start = now.replace(second=0, microsecond=0) - timedelta(minutes=now.minute % 5)
    base = bucket_start - timedelta(minutes=10)
    rows = [
        PanelResourceSample(
            created_at=base,
            source=PANEL_SAMPLE_SOURCE_FULL,
            backend_cpu_percent=40,
            backend_memory_mb=100,
            backend_workers=2,
            total_panel_memory_mb=400,
            host_cpu_percent=20,
            host_memory_percent=30,
            host_memory_used_mb=1000,
            host_memory_total_mb=4000,
            host_disk_percent=10,
            host_load_1=0.5,
        ),
        PanelResourceSample(
            created_at=base + timedelta(seconds=30),
            source=PANEL_SAMPLE_SOURCE_FULL,
            backend_cpu_percent=60,
            backend_memory_mb=200,
            backend_workers=4,
            total_panel_memory_mb=600,
            host_cpu_percent=30,
            host_memory_percent=40,
            host_memory_used_mb=2000,
            host_memory_total_mb=4000,
            host_disk_percent=20,
            host_load_1=1.0,
        ),
        PanelResourceSample(
            created_at=base + timedelta(seconds=15),
            source=PANEL_SAMPLE_SOURCE_HOST,
            host_cpu_percent=99,
            host_memory_percent=99,
        ),
        PanelResourceSample(
            created_at=base + timedelta(seconds=45),
            source=PANEL_SAMPLE_SOURCE_HOST,
            host_cpu_percent=99,
            host_memory_percent=99,
        ),
    ]
    db.add_all(rows)
    db.commit()

    points, sample_count = panel_history(db, "1d")

    assert sample_count == 2
    assert len(points) == 1
    point = points[0]
    assert point["backend_cpu_percent"] == 50.0
    assert point["backend_memory_mb"] == 150
    assert point["backend_workers"] == 3
    assert point["total_panel_memory_mb"] == 500
    assert point["host_cpu_percent"] == 25.0
    assert point["host_memory_percent"] == 35.0
    assert point["host_memory_used_mb"] == 1500
    assert point["host_memory_total_mb"] == 4000
    assert point["host_disk_percent"] == 15.0
    assert point["host_load_1"] == 0.75


def test_persist_writers_tag_their_source(db):
    full = persist_sample(db, {})
    host = persist_host_snapshot(db, cpu_percent=5, memory_percent=6)

    assert full.source == PANEL_SAMPLE_SOURCE_FULL
    assert host.source == PANEL_SAMPLE_SOURCE_HOST
