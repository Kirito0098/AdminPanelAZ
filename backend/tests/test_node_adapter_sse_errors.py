"""Agent SSE streams report link errors in Russian, not raw httpx text (nodes-01-F8).

``/awg2/install/stream`` and ``/warper/updates/stream`` used to run their own copy of the
SSE read loop with no error classification: a ``ConnectError`` escaped the generator and the
router sent ``{"detail": "All connection attempts failed"}`` to the browser.
"""

from __future__ import annotations

import httpx
import pytest

import app.services.node_adapter as node_adapter


class _FailingStream:
    def __init__(self, exc: httpx.RequestError) -> None:
        self._exc = exc

    def __enter__(self):
        raise self._exc

    def __exit__(self, *_args) -> bool:  # pragma: no cover - never entered
        return False


class _FakeResponse:
    def __init__(self, *, status_code: int = 200, lines: list[str] | None = None, body: bytes = b"") -> None:
        self.status_code = status_code
        self._lines = lines or []
        self._body = body

    def iter_lines(self):
        yield from self._lines

    def read(self) -> bytes:
        return self._body


class _FakeStream:
    def __init__(self, response: _FakeResponse) -> None:
        self._response = response

    def __enter__(self) -> _FakeResponse:
        return self._response

    def __exit__(self, *_args) -> bool:
        return False


@pytest.fixture
def adapter() -> node_adapter.RemoteNodeAdapter:
    return node_adapter.RemoteNodeAdapter(host="10.0.0.5", port=9100, api_key="k" * 32)


def _streams():
    return [
        pytest.param(lambda a: a.awg2_iter_install_stream("antizapret"), id="awg2_install"),
        pytest.param(lambda a: a.warper_iter_update_stream(), id="warper_updates"),
    ]


@pytest.mark.parametrize("open_stream", _streams())
def test_sse_transport_error_becomes_russian_event(monkeypatch, adapter, open_stream):
    def failing_stream(*_args, **_kwargs):
        return _FailingStream(httpx.ConnectError("All connection attempts failed"))

    monkeypatch.setattr(node_adapter.httpx, "stream", failing_stream)

    events = list(open_stream(adapter))

    assert len(events) == 1
    assert events[0]["event"] == "error"
    assert events[0]["code"] == "node_unreachable"


@pytest.mark.parametrize("open_stream", _streams())
def test_sse_timeout_is_classified_as_node_timeout(monkeypatch, adapter, open_stream):
    def failing_stream(*_args, **_kwargs):
        return _FailingStream(httpx.ConnectTimeout("timed out"))

    monkeypatch.setattr(node_adapter.httpx, "stream", failing_stream)

    events = list(open_stream(adapter))

    assert [event["code"] for event in events] == ["node_timeout"]


@pytest.mark.parametrize("open_stream", _streams())
def test_sse_success_events_are_parsed_and_noise_skipped(monkeypatch, adapter, open_stream):
    response = _FakeResponse(
        lines=['data: {"event": "progress", "percent": 40}', "", "no-data-prefix", "data: {broken}"]
    )
    monkeypatch.setattr(node_adapter.httpx, "stream", lambda *_a, **_k: _FakeStream(response))

    assert list(open_stream(adapter)) == [{"event": "progress", "percent": 40}]


def test_awg2_stream_passes_install_params(monkeypatch, adapter):
    captured: dict[str, object] = {}

    def fake_stream(method, url, **kwargs):
        captured.update(method=method, url=url, params=kwargs.get("params"))
        return _FakeStream(_FakeResponse())

    monkeypatch.setattr(node_adapter.httpx, "stream", fake_stream)

    assert list(adapter.awg2_iter_install_stream("vpn", preset="small", template="t", mtu=1420)) == []

    assert captured["url"] == f"{adapter.base_url}/awg2/install/stream"
    assert captured["params"] == {"mode": "vpn", "preset": "small", "template": "t", "mtu": "1420"}


@pytest.mark.parametrize("supported", [True, False])
def test_awg2_manual_ports_require_capability(monkeypatch, adapter, supported):
    calls = []
    monkeypatch.setattr(adapter, "get_awg2_health", lambda: {"install_ports_supported": True} if supported else {})
    monkeypatch.setattr(adapter, "_iter_agent_sse", lambda path, params: calls.append(params) or iter(()))
    events = adapter.awg2_iter_install_stream("install", az_port=20101, vpn_port=20102)
    if supported:
        list(events)
        assert calls == [{"mode": "install", "az_port": "20101", "vpn_port": "20102"}]
    else:
        with pytest.raises(ValueError):
            list(events)
        assert calls == []
        list(adapter.awg2_iter_install_stream("install"))
        assert calls == [{"mode": "install"}]


def test_sse_http_error_returns_agent_detail(monkeypatch, adapter):
    monkeypatch.setattr(
        node_adapter.httpx,
        "stream",
        lambda *_a, **_k: _FakeStream(_FakeResponse(status_code=409, body=b"AWG2 not installed")),
    )

    assert list(adapter.warper_iter_update_stream()) == [
        {"event": "error", "detail": "AWG2 not installed"}
    ]
