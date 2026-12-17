"""Traffic period windows: custom/preset validation, retention normalization, chart steps.

Pins the contract of ``GET /traffic/overview`` and ``GET /traffic/chart``: a preset
deeper than the stored window is rejected with the same Russian text as a custom
range, and ``TRAFFIC_SAMPLE_RETENTION_DAYS=0``/empty means the default 90 days
(same normalization as the purge job and traffic limits).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_current_user
from app.database import Base, get_db
from app.models import Node, UserRole
from app.routers import traffic as traffic_router
from app.services.traffic import chart
from app.services.traffic.period import (
    TrafficPeriodError,
    chart_bucket_for_range,
    chart_bucket_for_window,
    normalize_chart_range,
    normalize_retention_days,
    resolve_traffic_period,
    validate_chart_range,
)

RETENTION_MESSAGE = "Данные трафика хранятся только {days} дн. (Настройки → Обслуживание)."
NOW = datetime(2026, 4, 10, 12)


def _resolve(**overrides):
    params = {
        "period": None,
        "from_s": None,
        "to_s": None,
        "retention_days": 90,
        "tz_name": "UTC",
        "now": NOW,
    }
    params.update(overrides)
    return resolve_traffic_period(**params)


def _empty_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_custom_window_rejects_reversed_dates():
    with pytest.raises(TrafficPeriodError) as exc:
        _resolve(from_s="2026-04-09", to_s="2026-04-08")

    assert str(exc.value) == "Дата «от» не может быть позже даты «до»."


def test_custom_window_rejects_future_dates():
    with pytest.raises(TrafficPeriodError) as exc:
        _resolve(from_s="2026-04-09", to_s="2026-04-11")

    assert str(exc.value) == "Нельзя выбрать дату в будущем."


def test_custom_window_requires_both_dates():
    with pytest.raises(TrafficPeriodError) as exc:
        _resolve(from_s="2026-04-09")

    assert str(exc.value) == "Укажите обе даты периода (от и до)."


def test_custom_window_deeper_than_retention_is_rejected():
    with pytest.raises(TrafficPeriodError) as exc:
        _resolve(from_s="2026-04-01", to_s="2026-04-10", retention_days=7)

    assert str(exc.value) == RETENTION_MESSAGE.format(days=7)
    assert exc.value.retention_days == 7


@pytest.mark.parametrize(
    ("retention_days", "preset"),
    [(7, "30d"), (1, "7d"), (1, "30d"), (29, "30d")],
)
def test_preset_deeper_than_retention_is_rejected(retention_days, preset):
    with pytest.raises(TrafficPeriodError) as exc:
        _resolve(period=preset, retention_days=retention_days)

    assert str(exc.value) == RETENTION_MESSAGE.format(days=retention_days)
    assert exc.value.retention_days == retention_days


@pytest.mark.parametrize(
    ("preset", "retention_days", "days"),
    [("1d", 1, 1), ("7d", 7, 7), ("30d", 30, 30), ("30d", 90, 30), ("1d", 90, 1)],
)
def test_preset_within_retention_keeps_the_window(preset, retention_days, days):
    window = _resolve(period=preset, retention_days=retention_days)

    assert window.mode == "preset"
    assert window.period == preset
    assert window.retention_days == retention_days
    assert window.until_utc - window.since_utc == timedelta(days=days)
    assert window.until_utc == NOW


@pytest.mark.parametrize(("raw", "expected"), [(0, 90), (None, 90), (-5, 1), (7, 7)])
def test_retention_is_normalized_like_the_purge_job(raw, expected):
    assert normalize_retention_days(raw) == expected

    window = _resolve(period="1d", retention_days=raw)
    assert window.retention_days == expected


def test_retention_zero_default_keeps_the_default_tab_preset():
    window = _resolve(period="30d", retention_days=0)

    assert window.retention_days == 90
    assert window.until_utc - window.since_utc == timedelta(days=30)


def test_berlin_dst_window_uses_local_midnights():
    """28→29 March 2026 crosses the Berlin DST switch: 47-hour local window."""
    window = _resolve(
        from_s="2026-03-28",
        to_s="2026-03-29",
        retention_days=90,
        tz_name="Europe/Berlin",
        now=datetime(2026, 4, 1, 12),
    )

    assert window.since_utc == datetime(2026, 3, 27, 23)
    assert window.until_utc == datetime(2026, 3, 29, 22)


def test_custom_window_to_today_ends_at_next_local_midnight():
    window = _resolve(
        from_s="2026-04-08",
        to_s="2026-04-10",
        tz_name="Europe/Berlin",
    )

    assert window.since_utc == datetime(2026, 4, 7, 22)
    assert window.until_utc == datetime(2026, 4, 10, 22)


@pytest.mark.parametrize(
    ("raw", "normalized", "bucket"),
    [
        ("1h", "1h", "minute5"),
        ("24h", "1d", "hour"),
        ("1d", "1d", "hour"),
        ("7d", "7d", "day"),
        ("30d", "30d", "day"),
        ("ALL", "all", "month"),
        ("bogus", "7d", "day"),
        (None, "7d", "day"),
    ],
)
def test_chart_range_keeps_its_bucket(raw, normalized, bucket):
    assert normalize_chart_range(raw) == normalized
    assert chart_bucket_for_range(normalized) == bucket


def test_custom_chart_window_bucket_by_span():
    two_days = _resolve(from_s="2026-04-09", to_s="2026-04-10")
    three_days = _resolve(from_s="2026-04-08", to_s="2026-04-10")

    assert chart_bucket_for_window(two_days) == "hour"
    assert chart_bucket_for_window(three_days) == "day"


@pytest.mark.parametrize(
    ("range_key", "retention_days"),
    [("30d", 7), ("7d", 1)],
)
def test_chart_range_deeper_than_retention_is_rejected(range_key, retention_days):
    with pytest.raises(TrafficPeriodError) as exc:
        validate_chart_range(range_key, retention_days)

    assert str(exc.value) == RETENTION_MESSAGE.format(days=retention_days)


def test_chart_range_retention_zero_keeps_default_windows():
    validate_chart_range("30d", 0)


def test_chart_all_range_is_always_allowed():
    validate_chart_range("all", 1)


def test_chart_preset_beyond_retention_returns_russian_error(monkeypatch):
    monkeypatch.setattr(
        chart, "get_settings", lambda: SimpleNamespace(traffic_sample_retention_days=7)
    )

    result = chart.fetch_traffic_chart(None, [1], "Alice", "30d", tz_name="UTC")

    assert result == {"error": RETENTION_MESSAGE.format(days=7)}


def test_chart_reports_normalized_retention(monkeypatch):
    monkeypatch.setattr(
        chart, "get_settings", lambda: SimpleNamespace(traffic_sample_retention_days=0)
    )
    session = _empty_session()

    result = chart.fetch_traffic_chart(session, [1], "Alice", "1h", tz_name="UTC")

    assert result["retention_days"] == 90


def _router_client(monkeypatch, retention_days: int, db=None) -> TestClient:
    monkeypatch.setattr(
        traffic_router.settings, "traffic_sample_retention_days", retention_days, raising=False
    )
    admin = SimpleNamespace(
        id=1, role=UserRole.admin, timezone=None, last_client_timezone=None
    )
    app = FastAPI()
    app.include_router(traffic_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db if db is not None else SimpleNamespace()
    app.dependency_overrides[get_current_user] = lambda: admin
    return TestClient(app)


def test_overview_preset_beyond_retention_is_http_400(monkeypatch):
    client = _router_client(monkeypatch, retention_days=7)

    response = client.get("/api/traffic/overview", params={"period": "30d"})

    assert response.status_code == 400
    assert response.json()["detail"] == RETENTION_MESSAGE.format(days=7)


def test_chart_preset_beyond_retention_is_http_400(monkeypatch):
    client = _router_client(monkeypatch, retention_days=7)
    monkeypatch.setattr(
        chart, "get_settings", lambda: SimpleNamespace(traffic_sample_retention_days=7)
    )
    monkeypatch.setattr(
        traffic_router, "get_active_node", lambda db: SimpleNamespace(id=1, name="n1")
    )
    monkeypatch.setattr(
        traffic_router,
        "resolve_traffic_scope",
        lambda db, node_id: SimpleNamespace(node_ids=[1], node_names={1: "n1"}),
    )

    response = client.get("/api/traffic/chart", params={"client": "Alice", "range": "30d"})

    assert response.status_code == 400
    assert response.json()["detail"] == RETENTION_MESSAGE.format(days=7)


def test_overview_preset_at_retention_is_served(monkeypatch):
    session = _empty_session()
    session.add(
        Node(
            name="n1",
            host="10.0.0.1",
            port=9100,
            api_key_hash="",
            api_key_encrypted="",
            is_local=False,
            node_metadata="{}",
        )
    )
    session.commit()
    client = _router_client(monkeypatch, retention_days=7, db=session)

    response = client.get("/api/traffic/overview", params={"period": "7d", "live": "false"})

    assert response.status_code == 200
    assert response.json()["retention_days"] == 7


def test_summary_splits_period_traffic_into_rx_and_tx(monkeypatch):
    from app.models import UserTrafficSample, UserTrafficStatProtocol
    from app.services.traffic import collector
    from app.services.traffic.collector import TrafficCollectorService

    monkeypatch.setattr(collector, "_recent_usage_cache", {})
    session = _empty_session()
    now = datetime.utcnow()
    session.add(
        UserTrafficStatProtocol(
            node_id=1, common_name="Alice", protocol_type="openvpn", total_received=900, total_sent=800
        )
    )
    session.add_all(
        [
            UserTrafficSample(
                node_id=1, common_name="Alice", protocol_type="openvpn",
                delta_received=100, delta_sent=40, created_at=now - timedelta(days=1),
            ),
            UserTrafficSample(
                node_id=1, common_name="alice", protocol_type="openvpn",
                delta_received=7, delta_sent=3, created_at=now - timedelta(hours=1),
            ),
            UserTrafficSample(
                node_id=1, common_name="Alice", protocol_type="openvpn",
                delta_received=5000, delta_sent=6000, created_at=now - timedelta(days=60),
            ),
        ]
    )
    session.commit()

    rows, summary = TrafficCollectorService(session, 1).get_summary(set(), 600, node_ids=[1])

    assert rows[0].period_received == 107
    assert rows[0].period_sent == 43
    assert rows[0].traffic_period == 150
    assert (summary.period_received, summary.period_sent) == (107, 43)
    assert (summary.total_received, summary.total_sent) == (900, 800)
