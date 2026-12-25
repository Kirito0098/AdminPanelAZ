"""HTTP client for panel ↔ proxy_agent (port 9101 by default).

Uses the shared ``node_agent_request`` transport from ``node_adapter``; does not
implement NodeAdapter (VPN ops). Use ``get_proxy_adapter(node)`` from node_manager.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.services.node_mtls import (
    NodeMtlsMaterialsError,
    build_node_agent_ssl_context,
    node_agent_base_scheme,
)
from app.services.node_mtls_certs import agent_cert_path_for_node

# Agent budgets: iptables-save 30s; rewrite plan commands 30s each; netfilter-persistent 60s;
# final iptables-save 30s. The panel must outlive the sum with a network margin.
PROXY_STATUS_TIMEOUT = 60.0
PROXY_DESTINATION_TIMEOUT = 210.0
HTTP_TIMEOUT = 60.0


class ProxyNodeAdapter:
    """Thin client for proxy_agent health / status / destination / mappings."""

    def __init__(
        self,
        host: str,
        port: int,
        api_key: str,
        *,
        mtls_enabled: bool = False,
        node_id: int | None = None,
    ):
        self._mtls_enabled = mtls_enabled
        self.node_id = node_id
        scheme = node_agent_base_scheme(mtls_enabled=mtls_enabled)
        from app.services.node_adapter import url_host

        self.base_url = f"{scheme}://{url_host(host)}:{port}"
        self.api_key = api_key
        from app.services.node_http_gate import node_http_gate_key

        self._http_gate_key = node_http_gate_key(host, port)
        # Proxy mTLS is flag-only: the agent certificate is installed manually on the proxy
        # host, so the panel pins node_id only when its agent.crt was also provisioned here.
        # Without that file proxy connections trust the shared CA (documented threat-model limit).
        pinned_node_id = None
        if node_id is not None and agent_cert_path_for_node(node_id).is_file():
            pinned_node_id = node_id
        try:
            self._verify = build_node_agent_ssl_context(
                mtls_enabled=mtls_enabled,
                node_id=pinned_node_id,
            )
        except NodeMtlsMaterialsError as exc:
            from app.services.node_link_errors import CODE_TLS_MISMATCH, raise_link_error

            raise_link_error(CODE_TLS_MISMATCH, str(exc))

    def _get_http_client(self) -> httpx.Client:
        from app.services.node_adapter import shared_http_client

        return shared_http_client(
            self.base_url,
            self._mtls_enabled,
            self._verify,
            timeout=HTTP_TIMEOUT,
        )

    def close(self) -> None:
        """The client is shared per endpoint and closed at process shutdown."""

    def _headers(self) -> dict[str, str]:
        return {"X-Node-Key": self.api_key}

    def _request(self, method: str, path: str, **kwargs) -> Any:
        from app.services.node_adapter import _effective_timeout, node_agent_request

        timeout = _effective_timeout(kwargs.pop("timeout", HTTP_TIMEOUT))
        return node_agent_request(
            method,
            f"{self.base_url}{path}",
            client=self._get_http_client(),
            headers=self._headers(),
            timeout=timeout,
            mtls_enabled=self._mtls_enabled,
            gate_key=self._http_gate_key,
            force_slot=True,
            agent_label="proxy_agent",
            **kwargs,
        )

    def health(self) -> dict[str, Any]:
        """GET /health → { ok, version }."""
        return self._request("GET", "/health", timeout=10.0)

    def proxy_status(self) -> dict[str, Any]:
        """GET /proxy/status → { installed, destination_ip, detail }."""
        return self._request("GET", "/proxy/status", timeout=PROXY_STATUS_TIMEOUT)

    def set_destination(self, ip: str) -> dict[str, Any]:
        """PUT /proxy/destination → updated status."""
        return self._request(
            "PUT",
            "/proxy/destination",
            json={"destination_ip": ip},
            timeout=PROXY_DESTINATION_TIMEOUT,
        )

    def mappings(self) -> dict[str, Any]:
        """GET /proxy/mappings → { mappings: [...] }."""
        return self._request("GET", "/proxy/mappings")
