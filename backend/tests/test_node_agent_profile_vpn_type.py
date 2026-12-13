"""Node agent validates vpn_type at the boundary for single and batch profile lookups."""

from __future__ import annotations

import os

import pytest


@pytest.fixture()
def agent_client(monkeypatch):
    monkeypatch.setenv("NODE_AGENT_MODE", "dev")
    monkeypatch.setenv("NODE_AGENT_API_KEY", "n" * 32)
    monkeypatch.delenv("NODE_AGENT_ALLOWED_IPS", raising=False)
    os.environ.pop("NODE_AGENT_ALLOWED_IPS", None)

    from fastapi.testclient import TestClient

    import node_agent.main as agent_main

    client = TestClient(agent_main.app, raise_server_exceptions=False)
    headers = {"X-Node-Key": agent_main.NODE_AGENT_API_KEY}
    return client, headers


def test_single_profile_lookup_rejects_unknown_vpn_type(agent_client):
    client, headers = agent_client

    response = client.get(
        "/profiles/files",
        params={"client_name": "ivan", "vpn_type": "bogus"},
        headers=headers,
    )

    assert response.status_code == 400
    assert "Неизвестный тип VPN" in response.json()["detail"]


def test_batch_profile_lookup_rejects_unknown_vpn_type_with_the_same_code(agent_client):
    client, headers = agent_client

    response = client.post(
        "/profiles/files/batch",
        json={"clients": [{"client_name": "ivan", "vpn_type": "bogus"}]},
        headers=headers,
    )

    assert response.status_code == 400
    assert "Неизвестный тип VPN" in response.json()["detail"]
