"""CIDR route-count cache: failures are logged and remembered only briefly."""

from __future__ import annotations

import logging

import pytest

import app.services.node_compare_metrics as metrics


@pytest.fixture(autouse=True)
def _clear_cache():
    with metrics._cidr_routes_lock:
        metrics._cidr_routes_cache.clear()
    yield
    with metrics._cidr_routes_lock:
        metrics._cidr_routes_cache.clear()


class _FlakyAdapter:
    def __init__(self) -> None:
        self.calls = 0

    def get_routing_overview(self):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("agent busy")
        return {"route_stats": {"result_route_ips_count": 42}}


def test_failure_is_not_cached_for_the_full_ttl(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=metrics.logger.name)
    clock = [1000.0]
    monkeypatch.setattr(metrics.time, "monotonic", lambda: clock[0])
    adapter = _FlakyAdapter()

    assert metrics.extract_cidr_routes_count(adapter, node_id=7) is None
    assert metrics.extract_cidr_routes_count(adapter, node_id=7) is None
    assert adapter.calls == 1
    assert "cidr routes probe failed for node 7" in caplog.text

    clock[0] += metrics._CIDR_ROUTES_NEGATIVE_TTL_SECONDS + 1

    assert metrics.extract_cidr_routes_count(adapter, node_id=7) == 42
    assert adapter.calls == 2

    clock[0] += 60

    assert metrics.extract_cidr_routes_count(adapter, node_id=7) == 42
    assert adapter.calls == 2
