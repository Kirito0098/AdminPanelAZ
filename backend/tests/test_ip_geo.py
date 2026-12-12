from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import ip_geo


class _Response:
    def __init__(self, items: list[dict]):
        self._items = items

    def raise_for_status(self) -> None:
        return None

    def json(self) -> list[dict]:
        return self._items


class _FakeClient:
    calls: list[tuple[str, list[dict]]] = []

    def __init__(self, timeout: float | None = None) -> None:
        self.timeout = timeout

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def post(self, url: str, json: list[dict]) -> _Response:
        type(self).calls.append((url, json))
        return _Response(
            [
                {
                    "query": item["query"],
                    "status": "success",
                    "city": "Москва",
                    "country": "RU",
                    "isp": "Net",
                }
                for item in json
            ]
        )


@pytest.fixture(autouse=True)
def _fake_http(monkeypatch):
    _FakeClient.calls = []
    monkeypatch.setattr(ip_geo, "httpx", SimpleNamespace(Client=_FakeClient))
    monkeypatch.setattr(ip_geo, "is_local_geoip_loaded", lambda: False)
    with ip_geo._geo_cache_lock:
        ip_geo._geo_cache.clear()
    yield
    with ip_geo._geo_cache_lock:
        ip_geo._geo_cache.clear()


def _ips(count: int) -> list[str]:
    return [f"9.9.{index // 256}.{index % 256}" for index in range(count)]


def test_lookup_ips_geo_chunks_by_100():
    ips = _ips(150)
    results = ip_geo.lookup_ips_geo(ips)

    assert all(results[ip]["country"] == "RU" for ip in ips)
    assert len(_FakeClient.calls) == 2
    assert [len(payload) for _url, payload in _FakeClient.calls] == [100, 50]


def test_lookup_ips_geo_three_chunks_for_250():
    ips = _ips(250)
    results = ip_geo.lookup_ips_geo(ips)

    assert all(results[ip]["city"] == "Москва" for ip in ips)
    assert len(_FakeClient.calls) == 3
    assert [len(payload) for _url, payload in _FakeClient.calls] == [100, 100, 50]


def test_lookup_ips_geo_uses_cache_on_second_run():
    ips = _ips(150)
    ip_geo.lookup_ips_geo(ips)
    assert len(_FakeClient.calls) == 2

    ip_geo.lookup_ips_geo(ips)
    assert len(_FakeClient.calls) == 2
