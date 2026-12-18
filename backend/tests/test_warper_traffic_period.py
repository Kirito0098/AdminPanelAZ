from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.services.warper as warper_mod
from app.auth import require_admin
from app.database import get_db
from app.routers import warper as warper_router
from app.services.warper import WarperService, enrich_warper_traffic_payload


def _fixed_now(monkeypatch):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = cls(2026, 9, 7, 1, 30, tzinfo=timezone.utc)
            return base if tz is None else base.astimezone(tz)

    monkeypatch.setattr(warper_mod, "datetime", FixedDateTime)


def _service_with_payload(monkeypatch, payload):
    service = WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: SimpleNamespace(get_traffic=lambda period: payload))
    return service


def test_node_service_returns_raw_hourly_points_for_panel_timezone(monkeypatch):
    monkeypatch.setattr(
        warper_mod,
        "_read_traffic_hourly_map",
        lambda: {
            "2026-09-06T20": {"rx": 2, "tx": 1},
            "2026-09-06T22": {"rx": 3, "tx": 4},
            "2026-09-07T01": {"rx": 5, "tx": 6},
        },
    )
    service = _service_with_payload(monkeypatch, {"period_rx": 5, "period_tx": 6})

    payload = service.get_traffic("today")

    assert [point["ts"] for point in payload["hourly_points"]] == [
        "2026-09-06T20",
        "2026-09-06T22",
        "2026-09-07T01",
    ]


def test_enrich_aligns_period_totals_with_chart_in_user_timezone(monkeypatch):
    _fixed_now(monkeypatch)
    payload = {
        "period_rx": 5,
        "period_tx": 6,
        "hourly_points": [
            {"ts": "2026-09-06T20", "rx": 2, "tx": 1},
            {"ts": "2026-09-06T22", "rx": 3, "tx": 4},
            {"ts": "2026-09-07T01", "rx": 5, "tx": 6},
        ],
    }

    enriched = enrich_warper_traffic_payload(payload, "today", tz_name="Europe/Moscow")

    assert enriched["period_rx"] == 8
    assert enriched["period_tx"] == 10
    assert [point["ts"] for point in enriched["chart"]] == ["2026-09-06T22", "2026-09-07T01"]
    assert sum(point["rx"] for point in enriched["chart"]) == enriched["period_rx"]
    assert sum(point["tx"] for point in enriched["chart"]) == enriched["period_tx"]
    assert [point["ts"] for point in enriched["hourly_points"]] == [
        "2026-09-06T22",
        "2026-09-07T01",
    ]


def test_enrich_week_totals_and_chart_share_local_day_cutoff(monkeypatch):
    _fixed_now(monkeypatch)
    payload = {
        "period_rx": 999,
        "period_tx": 999,
        "hourly_points": [
            {"ts": "2026-08-30T20", "rx": 100, "tx": 100},
            {"ts": "2026-08-30T21", "rx": 2, "tx": 3},
            {"ts": "2026-09-06T22", "rx": 4, "tx": 5},
        ],
    }

    enriched = enrich_warper_traffic_payload(payload, "week", tz_name="Europe/Moscow")

    assert enriched["period_rx"] == 6
    assert enriched["period_tx"] == 8
    assert [point["ts"] for point in enriched["chart"]] == [
        "2026-08-30T21:00:00Z",
        "2026-09-06T21:00:00Z",
    ]
    assert [point["rx"] for point in enriched["chart"]] == [2, 4]
    assert sum(point["rx"] for point in enriched["chart"]) == enriched["period_rx"]
    assert sum(point["tx"] for point in enriched["chart"]) == enriched["period_tx"]


def test_enrich_prefers_payload_history_over_panel_local_file(monkeypatch):
    _fixed_now(monkeypatch)
    monkeypatch.setattr(
        warper_mod,
        "_read_traffic_hourly_map",
        lambda: {"2026-09-07T01": {"rx": 999, "tx": 999}},
    )
    payload = {
        "hourly_points": [
            {"ts": "2026-09-06T22", "rx": 3, "tx": 4},
            {"ts": "2026-09-07T01", "rx": 5, "tx": 6},
        ],
    }

    enriched = enrich_warper_traffic_payload(payload, "today", tz_name="Europe/Moscow")

    assert enriched["period_rx"] == 8
    assert enriched["period_tx"] == 10
    assert all(point["rx"] != 999 for point in enriched["chart"])


def test_enrich_falls_back_to_local_map_when_payload_lacks_hourly_points(monkeypatch):
    _fixed_now(monkeypatch)
    monkeypatch.setattr(
        warper_mod,
        "_read_traffic_hourly_map",
        lambda: {
            "2026-09-06T20": {"rx": 9, "tx": 1},
            "2026-09-06T22": {"rx": 2, "tx": 1},
            "2026-09-07T01": {"rx": 4, "tx": 3},
        },
    )

    enriched = enrich_warper_traffic_payload({}, "today", tz_name="Europe/Moscow")

    assert [point["ts"] for point in enriched["chart"]] == [
        "2026-09-06T22",
        "2026-09-07T01",
    ]
    assert enriched["period_rx"] == 6
    assert enriched["period_tx"] == 4


def test_enrich_preserves_payload_when_no_hourly_source(monkeypatch):
    _fixed_now(monkeypatch)
    monkeypatch.setattr(warper_mod, "_read_traffic_hourly_map", lambda: {})
    chart = [{"label": "Сегодня", "rx": 7, "tx": 8}]
    payload = {"period_rx": 7, "period_tx": 8, "chart": chart}

    enriched = enrich_warper_traffic_payload(payload, "today", tz_name="Europe/Moscow")

    assert enriched["period_rx"] == 7
    assert enriched["period_tx"] == 8
    assert enriched["chart"] == chart


def test_traffic_route_returns_local_period_totals_and_chart(monkeypatch):
    _fixed_now(monkeypatch)
    adapter = SimpleNamespace(
        get_warper_traffic=lambda period: {
            "period_rx": 5,
            "period_tx": 6,
            "hourly_points": [
                {"ts": "2026-09-06T20", "rx": 2, "tx": 1},
                {"ts": "2026-09-06T22", "rx": 3, "tx": 4},
                {"ts": "2026-09-07T01", "rx": 5, "tx": 6},
            ],
        }
    )
    monkeypatch.setattr(warper_router, "get_active_adapter", lambda db: adapter)
    monkeypatch.setattr(
        warper_router,
        "get_active_node",
        lambda db: SimpleNamespace(id=1, name="node", host="10.0.0.1"),
    )
    monkeypatch.setattr(warper_router, "resolve_chart_timezone", lambda **kw: "Europe/Moscow")
    app = FastAPI()
    app.include_router(warper_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(id=1, username="admin")

    response = TestClient(app).get("/api/warper/traffic?period=today")

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["period_rx"] == 8
    assert data["period_tx"] == 10
    assert [point["ts"] for point in data["chart"]] == ["2026-09-06T22", "2026-09-07T01"]
