"""Relay-цепочка Telegram: порядок обхода узлов, кулдаун и ошибки (telegram-03-F9).

Транспорт — единственный путь к Bot API: при включённом relay он обязан идти через
узлы по порядку, откладывать упавший узел на ``FAILED_NODE_COOLDOWN_SECONDS`` и
снимать кулдаун после успеха. Регресс тихо выключает Telegram у всех установок с
relay, поэтому порядок, кулдаун и тексты ошибок пинятся здесь.
"""

from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.services import telegram_api, telegram_transport as transport
from app.services.telegram_transport import TelegramRelayError


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def relay(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(transport, "time", SimpleNamespace(monotonic=clock.monotonic))
    transport._failed_until.clear()
    transport._last_node_name = ""
    try:
        yield clock
    finally:
        transport._failed_until.clear()
        transport._last_node_name = ""


class _Adapter:
    def __init__(self, envelope: dict, name: str = "edge") -> None:
        self.envelope = envelope
        self.node_name = name
        self.closed = False
        self.calls: list[tuple] = []

    def telegram_bot_api(self, token, method, content, content_type, *, timeout):
        self.calls.append((token, method, content, content_type, timeout))
        return self.envelope

    def close(self) -> None:
        self.closed = True


def _relay_nodes(responses: dict[int, dict | Exception], names: dict[int, str] | None = None):
    names = names or {}
    order: list[int] = []

    def fake_call_via_node(node_id, call):
        order.append(node_id)
        outcome = responses[node_id]
        if isinstance(outcome, Exception):
            raise outcome
        adapter = _Adapter(outcome, names.get(node_id, f"edge-{node_id}"))
        envelope = call(adapter)
        adapter.close()
        return envelope, adapter.node_name

    return fake_call_via_node, order


def test_first_relay_error_hands_the_request_to_the_next_node(monkeypatch, relay):
    responses = {1: TelegramRelayError("Узел «a»: нет связи"), 2: {"status": 200, "body": {"ok": True}}}
    fake, order = _relay_nodes(responses, names={2: "edge-b"})
    monkeypatch.setattr(transport, "call_via_node", fake)

    envelope = transport._call_relay_chain(
        [1, 2], lambda adapter: adapter.telegram_bot_api("t", "m", b"", "json", timeout=None)
    )

    assert envelope == {"status": 200, "body": {"ok": True}}
    assert order == [1, 2]
    assert transport.last_relay_node_name() == "edge-b"
    assert transport._failed_until[1] == relay.now + transport.FAILED_NODE_COOLDOWN_SECONDS
    assert 2 not in transport._failed_until


def test_mark_relay_node_failed_cools_the_node_for_the_constant(relay):
    transport.mark_relay_node_failed(5)

    assert transport._failed_until[5] == relay.now + transport.FAILED_NODE_COOLDOWN_SECONDS


def test_failed_node_is_attempted_last(relay):
    transport.mark_relay_node_failed(1)

    assert transport._attempt_order([1, 2, 3]) == [2, 3, 1]


def test_cooldown_expires_after_the_constant(relay):
    transport.mark_relay_node_failed(1)
    assert transport._attempt_order([1, 2]) == [2, 1]

    relay.now += transport.FAILED_NODE_COOLDOWN_SECONDS + 1

    assert transport._attempt_order([1, 2]) == [1, 2]


def test_success_clears_a_previous_cooldown(monkeypatch, relay):
    transport.mark_relay_node_failed(1)
    responses = {1: {"status": 200, "body": {"ok": True}}}
    fake, order = _relay_nodes(responses)
    monkeypatch.setattr(transport, "call_via_node", fake)

    transport._call_relay_chain([1], lambda adapter: adapter.telegram_bot_api("t", "m", b"", "json", timeout=None))

    assert order == [1]
    assert 1 not in transport._failed_until


def test_all_nodes_failing_reports_every_error_and_cools_each(monkeypatch, relay):
    responses = {
        1: TelegramRelayError("Узел «a»: нет связи"),
        2: TelegramRelayError("Узел «b»: таймаут"),
    }
    fake, order = _relay_nodes(responses)
    monkeypatch.setattr(transport, "call_via_node", fake)

    with pytest.raises(TelegramRelayError) as excinfo:
        transport._call_relay_chain(
            [1, 2], lambda adapter: adapter.telegram_bot_api("t", "m", b"", "json", timeout=None)
        )

    message = str(excinfo.value)
    assert "Узел «a»: нет связи" in message
    assert "Узел «b»: таймаут" in message
    assert order == [1, 2]
    assert set(transport._failed_until) == {1, 2}
    assert transport.last_relay_node_name() == ""


def test_relay_node_error_keeps_the_node_name_and_closes_the_adapter():
    adapter = _Adapter({"status": 200, "body": {}}, name="edge")

    def call(_adapter):
        raise HTTPException(status_code=500, detail={"message": "boom"})

    with pytest.raises(TelegramRelayError) as excinfo:
        transport._relay_envelope(adapter, call)

    message = str(excinfo.value)
    assert "edge" in message
    assert "boom" in message
    assert adapter.closed is True


@pytest.mark.parametrize(
    ("status_code", "detail"),
    [
        (403, "forbidden"),
        (500, "plain detail"),
    ],
)
def test_http_errors_are_reported_with_the_node_name(status_code, detail):
    adapter = _Adapter({"status": 200, "body": {}}, name="edge")

    def call(_adapter):
        raise HTTPException(status_code=status_code, detail=detail)

    with pytest.raises(TelegramRelayError) as excinfo:
        transport._relay_envelope(adapter, call)

    message = str(excinfo.value)
    assert "edge" in message
    assert detail in message
    assert adapter.closed is True


def test_old_agent_404_tells_the_admin_to_upgrade():
    adapter = _Adapter({"status": 200, "body": {}}, name="edge")

    def call(_adapter):
        raise HTTPException(status_code=404, detail="Not Found")

    with pytest.raises(TelegramRelayError) as excinfo:
        transport._relay_envelope(adapter, call)

    assert "1.13.0" in str(excinfo.value)
    assert "edge" in str(excinfo.value)
    assert adapter.closed is True


def test_relay_timeout_adds_the_hop_budget_to_the_read_timeout():
    request = transport._encode("123:" + "a" * 35, "sendMessage", json={"chat_id": 1})

    timeout = transport._relay_timeout(request)

    assert timeout.read == telegram_api._TIMEOUT.read + transport.RELAY_OVERHEAD_SECONDS
    assert timeout.connect == transport.RELAY_CONNECT_TIMEOUT


def test_single_attempt_can_switch_before_dispatch_but_not_after_lost_reply(monkeypatch):
    seen = []

    def via(node_id, call):
        seen.append(node_id)
        if len(seen) == 1:
            raise transport.TelegramRelayError("not connected")
        return call(None), "relay"

    def send(_adapter):
        raise transport.TelegramRelayError("lost response")

    monkeypatch.setattr(transport, "call_via_node", via)
    monkeypatch.setattr(transport, "_failed_until", {})
    with pytest.raises(transport.TelegramRelayError):
        transport._call_relay_chain([1, 2, 3], send, single_attempt=True)
    assert seen == [1, 2]


def test_bot_api_post_sync_goes_through_the_chain(monkeypatch):
    adapter = _Adapter({"status": 200, "body": {"ok": True, "result": {"message_id": 7}}}, name="edge")
    seen: dict[str, object] = {}

    def fake_call_via_node(node_id, call):
        seen["node_id"] = node_id
        envelope = call(adapter)
        adapter.close()
        return envelope, adapter.node_name

    monkeypatch.setattr(transport, "call_via_node", fake_call_via_node)

    result = transport.bot_api_post_sync("123:" + "a" * 35, "sendMessage", json={"chat_id": 1}, node_ids=[1])

    assert result == {"ok": True, "result": {"message_id": 7}}
    assert seen["node_id"] == 1
    token, method, content, content_type, timeout = adapter.calls[0]
    assert method == "sendMessage"
    assert content == b'{"chat_id":1}'
    assert content_type == "application/json"
    assert timeout.read == telegram_api._TIMEOUT.read + transport.RELAY_OVERHEAD_SECONDS


def test_bot_api_post_sync_stays_direct_without_relay_nodes(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("relay must not be used when no nodes are configured")

    monkeypatch.setattr(transport, "call_via_node", forbidden)
    client = SimpleNamespace(send=lambda _request: httpx.Response(200, json={"ok": True, "result": {}}))
    monkeypatch.setattr(telegram_api, "_get_bot_api_sync_client", lambda: client)

    result = transport.bot_api_post_sync("123:" + "a" * 35, "sendMessage", json={"chat_id": 1}, node_ids=[])

    assert result == {"ok": True, "result": {}}


def test_bot_api_post_async_uses_the_chain(monkeypatch):
    def fake_call_via_node(node_id, call):
        adapter = _Adapter({"status": 200, "body": {"ok": True}}, name="edge")
        return call(adapter), adapter.node_name

    monkeypatch.setattr(transport, "relay_node_ids", lambda: [3])
    monkeypatch.setattr(transport, "call_via_node", fake_call_via_node)

    result = asyncio.run(transport.bot_api_post("123:" + "a" * 35, "sendMessage", json={"chat_id": 1}))

    assert result == {"ok": True}


def test_oidc_token_exchange_goes_through_the_relay(monkeypatch):
    seen: dict[str, object] = {}

    class _OidcAdapter:
        def telegram_oidc_token(self, body, authorization):
            seen["body"] = body
            seen["authorization"] = authorization
            return {"status": 200, "body": {"id_token": "idt"}}

    def fake_chain(node_ids, call):
        seen["node_ids"] = node_ids
        return call(_OidcAdapter())

    monkeypatch.setattr(transport, "relay_node_ids", lambda: [3])
    monkeypatch.setattr(transport, "_call_relay_chain", fake_chain)

    status_code, body = transport.oidc_token_exchange_sync(
        {"grant_type": "authorization_code", "code": "c1"},
        client_id="bot",
        client_secret="secret",
    )

    assert (status_code, body) == (200, {"id_token": "idt"})
    assert seen["node_ids"] == [3]
    assert seen["body"] == b"grant_type=authorization_code&code=c1"
    assert seen["authorization"] == "Basic " + base64.b64encode(b"bot:secret").decode()


def test_oidc_jwks_reports_a_relay_http_error(monkeypatch):
    monkeypatch.setattr(transport, "relay_node_ids", lambda: [4])
    monkeypatch.setattr(transport, "_call_relay_chain", lambda _ids, _call: {"status": 502, "body": {}})

    with pytest.raises(TelegramRelayError) as excinfo:
        transport.oidc_jwks_sync()

    assert "502" in str(excinfo.value)
