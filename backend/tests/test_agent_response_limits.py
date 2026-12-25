"""SEC-agents-F6: ответы узла и кэш overview ограничены по размеру."""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi import HTTPException

from app.services import node_adapter, node_remote_cache
from app.services.node_adapter import RemoteNodeAdapter, node_agent_request
from app.services.node_sync import vpn_state_sync


def _mock_client(response: httpx.Response) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda _request: response))


def _request_json(client: httpx.Client):
    return node_agent_request(
        "GET",
        "http://10.0.0.5:9100/monitoring/overview",
        client=client,
        headers={"X-Node-Key": "k"},
        timeout=5.0,
        mtls_enabled=False,
    )


class _NoContentLengthStream(httpx.SyncByteStream):
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def __iter__(self):
        mid = len(self._payload) // 2
        yield self._payload[:mid]
        yield self._payload[mid:]


@pytest.mark.parametrize(
    ("payload_size", "streamed"),
    [
        pytest.param(200, False, id="content-length"),
        pytest.param(400, True, id="chunked-without-content-length"),
    ],
)
def test_agent_request_rejects_oversized_json(monkeypatch, payload_size, streamed):
    monkeypatch.setattr(node_adapter, "MAX_AGENT_JSON_RESPONSE_BYTES", 64)
    payload = json.dumps({"data": "x" * payload_size}).encode("utf-8")
    if streamed:
        response = httpx.Response(200, stream=_NoContentLengthStream(payload))
        assert "content-length" not in {key.lower() for key in response.headers}
    else:
        response = httpx.Response(200, content=payload)

    with pytest.raises(HTTPException) as exc:
        _request_json(_mock_client(response))

    assert exc.value.status_code == 502
    assert exc.value.detail["code"] == "node_error"


def test_agent_request_rejects_oversized_raw_binary(monkeypatch):
    monkeypatch.setattr(node_adapter, "MAX_AGENT_BINARY_RESPONSE_BYTES", 64)
    client = _mock_client(httpx.Response(200, content=b"x" * 200))

    with pytest.raises(HTTPException) as exc:
        node_agent_request(
            "GET",
            "http://10.0.0.5:9100/openvpn/easyrsa3/export",
            client=client,
            headers={"X-Node-Key": "k"},
            timeout=5.0,
            mtls_enabled=False,
            raw=True,
        )

    assert exc.value.status_code == 502
    assert exc.value.detail["code"] == "node_error"


def test_agent_request_accepts_body_under_limit():
    client = _mock_client(httpx.Response(200, json={"ok": True}))

    assert _request_json(client) == {"ok": True}


def test_remote_archive_export_is_bounded(monkeypatch):
    monkeypatch.setattr(node_adapter, "MAX_AGENT_BINARY_RESPONSE_BYTES", 64)
    client = _mock_client(httpx.Response(200, content=b"x" * 200))
    monkeypatch.setattr(node_adapter, "shared_http_client", lambda *_a, **_k: client)
    adapter = RemoteNodeAdapter(host="10.0.0.5", port=9100, api_key="k" * 32)

    with pytest.raises(HTTPException) as exc:
        adapter.export_easyrsa3_archive()

    assert exc.value.status_code == 502
    assert exc.value.detail["code"] == "node_error"


def test_monitoring_overview_request_uses_bounded_limit(monkeypatch):
    adapter = RemoteNodeAdapter(host="10.0.0.5", port=9100, api_key="k" * 32)
    captured: dict = {}

    def fake_request(method, path, **kwargs):
        captured["method"] = method
        captured["path"] = path
        captured["kwargs"] = kwargs
        return {"services": []}

    monkeypatch.setattr(adapter, "_request", fake_request)
    with node_remote_cache._lock:
        node_remote_cache._overview_cache.clear()
    try:
        adapter._get_monitoring_overview()
    finally:
        with node_remote_cache._lock:
            node_remote_cache._overview_cache.clear()

    assert captured["path"] == "/monitoring/overview"
    assert captured["kwargs"]["max_response_bytes"] == node_adapter.MAX_MONITORING_OVERVIEW_BYTES


@pytest.fixture(autouse=True)
def _clean_cache():
    with node_remote_cache._lock:
        node_remote_cache._overview_cache.clear()
    yield
    with node_remote_cache._lock:
        node_remote_cache._overview_cache.clear()


def test_overview_cache_evicts_when_entry_limit_exceeded(monkeypatch):
    monkeypatch.setattr(node_remote_cache, "MAX_CACHE_ENTRIES", 2)

    for key in ("a", "b", "c"):
        node_remote_cache.get_cached_monitoring_overview(key, 60, lambda key=key: {"value": key})

    with node_remote_cache._lock:
        keys = set(node_remote_cache._overview_cache)
    assert len(keys) <= 2
    assert "c" in keys


def test_overview_cache_does_not_store_oversized_entry(monkeypatch):
    monkeypatch.setattr(node_remote_cache, "MAX_CACHED_ENTRY_BYTES", 16)
    calls = 0

    def fetch():
        nonlocal calls
        calls += 1
        return {"payload": "x" * 1000}

    for _ in range(2):
        node_remote_cache.get_cached_monitoring_overview("big", 60, fetch)

    assert calls == 2
    with node_remote_cache._lock:
        assert "big" not in node_remote_cache._overview_cache


def test_ha_crypto_archive_size_guard(monkeypatch):
    monkeypatch.setattr(vpn_state_sync, "MAX_HA_CRYPTO_ARCHIVE_BYTES", 4)

    assert vpn_state_sync._ensure_crypto_archive_size(b"1234", source="OpenVPN PKI") == b"1234"
    with pytest.raises(HTTPException) as exc:
        vpn_state_sync._ensure_crypto_archive_size(b"12345", source="OpenVPN PKI")

    assert exc.value.status_code == 502
    assert exc.value.detail


def test_overview_cache_prunes_expired_entries(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(node_remote_cache.time, "monotonic", lambda: now[0])

    node_remote_cache.get_cached_monitoring_overview("old", 10, lambda: {"value": 1})
    now[0] = 200.0
    node_remote_cache.get_cached_monitoring_overview("new", 10, lambda: {"value": 2})

    with node_remote_cache._lock:
        assert "old" not in node_remote_cache._overview_cache
        assert "new" in node_remote_cache._overview_cache


def test_overview_cache_ttl_starts_when_a_slow_build_ends(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(node_remote_cache.time, "monotonic", lambda: now[0])

    def slow_fetch():
        now[0] += 60.0
        return {"value": 1}

    node_remote_cache.get_cached_monitoring_overview("slow", 45, slow_fetch)

    assert node_remote_cache.get_cached_monitoring_overview("slow", 45, slow_fetch) == ({"value": 1}, True)


@pytest.mark.parametrize("fails", [False, True])
def test_concurrent_viewers_share_one_overview_build(fails):
    calls: list[int] = []
    building = threading.Event()
    release = threading.Event()

    def fetch():
        calls.append(1)
        building.set()
        assert release.wait(timeout=5)
        if fails:
            raise RuntimeError("node down")
        return {"value": 1}

    def view():
        try:
            return node_remote_cache.get_cached_monitoring_overview("shared", 45, fetch, share_build=True)[0]
        except RuntimeError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(view)
        assert building.wait(timeout=5)
        others = [pool.submit(view) for _ in range(2)]
        time.sleep(0.1)
        release.set()
        results = [future.result(timeout=5) for future in (first, *others)]

    assert len(calls) == 1
    assert results == ["node down" if fails else {"value": 1}] * 3
    assert node_remote_cache._builds == {}
