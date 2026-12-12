"""IPv6 node hosts: stored without brackets, bracketed exactly where a URL is built."""

from __future__ import annotations

import httpx
import pytest
from fastapi import HTTPException

from app.services import node_adapter
from app.services.node_adapter import RemoteNodeAdapter, node_agent_request, url_host
from app.services.proxy_node_adapter import ProxyNodeAdapter

IPV6_HOST = "2a01:4f8::1"


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_url_host_brackets_only_ipv6_literals():
    assert url_host(IPV6_HOST) == f"[{IPV6_HOST}]"
    assert url_host("8.8.8.8") == "8.8.8.8"
    assert url_host("node.example.com") == "node.example.com"


def test_remote_adapter_base_url_brackets_ipv6_host():
    adapter = RemoteNodeAdapter(host=IPV6_HOST, port=9100, api_key="k" * 32)

    assert adapter.base_url == f"http://[{IPV6_HOST}]:9100"


def test_proxy_adapter_base_url_brackets_ipv6_host():
    adapter = ProxyNodeAdapter(host=IPV6_HOST, port=9101, api_key="k" * 32)

    assert adapter.base_url == f"http://[{IPV6_HOST}]:9101"


def test_remote_adapter_ipv6_request_fails_as_link_error(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network unreachable", request=request)

    client = _mock_client(handler)
    monkeypatch.setattr(node_adapter, "shared_http_client", lambda *_a, **_k: client)
    adapter = RemoteNodeAdapter(host=IPV6_HOST, port=9100, api_key="k" * 32)

    with pytest.raises(HTTPException) as exc:
        adapter.health_check()

    assert exc.value.status_code == 502
    assert exc.value.detail["code"] == "node_unreachable"


def test_invalid_agent_url_raises_link_error_not_500():
    client = _mock_client(lambda _request: httpx.Response(200, json={}))

    with pytest.raises(HTTPException) as exc:
        node_agent_request(
            "GET",
            "http://2a01:4f8::1:9100/health",
            client=client,
            headers={"X-Node-Key": "k"},
            timeout=5.0,
            mtls_enabled=False,
        )

    assert exc.value.status_code == 502
    assert exc.value.detail["code"] == "node_error"
    assert "Некорректный адрес узла" in exc.value.detail["message"]
