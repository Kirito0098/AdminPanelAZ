from __future__ import annotations

from types import SimpleNamespace

from app.services import node_transport_preflight as pf


def test_probe_direct_proxy_passes_node_id(monkeypatch):
    captured: dict = {}
    calls: list[str] = []

    class _FakeProxyAdapter:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def health(self):
            calls.append("health")
            return {"ok": True}

        def close(self):
            calls.append("close")

    node = SimpleNamespace(id=17, host="10.0.0.9", port=9101, node_kind="proxy")
    monkeypatch.setattr(pf, "ProxyNodeAdapter", _FakeProxyAdapter)

    result = pf._probe_direct(node, api_key="key", mtls=True)

    assert result == (True, "online", None)
    assert captured["node_id"] == 17
    assert captured["host"] == "10.0.0.9"
    assert captured["port"] == 9101
    assert captured["mtls_enabled"] is True
    assert calls == ["health", "close"]
