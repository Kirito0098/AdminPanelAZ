from __future__ import annotations

import asyncio

import httpx
import pytest

from app.services import telegram_api, telegram_relay, telegram_transport


def test_relay_file_download_goes_through_node(monkeypatch):
    calls: list[tuple[str, str]] = []

    class _Adapter:
        node_name = "RU"

        def telegram_bot_api_file(self, token: str, file_path: str) -> bytes:
            calls.append((token, file_path))
            return b"receipt-bytes"

        def close(self) -> None:
            pass

    monkeypatch.setattr(telegram_transport, "relay_node_ids", lambda: [7])
    monkeypatch.setattr(telegram_transport, "_relay_adapter_for", lambda node_id: _Adapter())

    data = asyncio.run(telegram_api.download_file_bytes("123:token", "photos/file.jpg"))

    assert data == b"receipt-bytes"
    assert calls == [("123:token", "photos/file.jpg")]


def test_relay_file_download_reports_old_agent(monkeypatch):
    import fastapi

    class _OldAdapter:
        node_name = "RU"

        def telegram_bot_api_file(self, token: str, file_path: str) -> bytes:
            raise fastapi.HTTPException(status_code=404, detail="Not Found")

        def close(self) -> None:
            pass

    monkeypatch.setattr(telegram_transport, "_relay_adapter_for", lambda node_id: _OldAdapter())

    with pytest.raises(telegram_transport.TelegramRelayError) as exc:
        telegram_transport.download_bot_file_via_relay([7], "123:token", "photos/file.jpg")

    assert "обновите агент" in str(exc.value).lower()


def test_agent_relay_file_validates_and_returns_bytes(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"jpeg", headers={"content-type": "image/jpeg"})

    monkeypatch.setattr(telegram_relay, "_transport", httpx.MockTransport(handler))

    result = telegram_relay.relay_bot_api_file("123456:abcdefghijklmnopqrstuvwxyz", "photos/file.jpg")

    assert result["status"] == 200
    assert result["body"] == b"jpeg"
    assert str(seen[0].url) == "https://api.telegram.org/file/bot123456:abcdefghijklmnopqrstuvwxyz/photos/file.jpg"

    with pytest.raises(telegram_relay.TelegramRelayInputError):
        telegram_relay.relay_bot_api_file("123:token", "../secret")


def test_direct_download_error_has_no_bot_token(monkeypatch):
    class _FailingClient:
        def stream(self, *_args, **_kwargs):
            raise httpx.ConnectError("failed https://api.telegram.org/file/bot123:secret/file.jpg")

    monkeypatch.setattr(telegram_transport, "relay_node_ids", lambda: [])
    monkeypatch.setattr(telegram_api, "_get_bot_api_client", lambda: _FailingClient())

    with pytest.raises(RuntimeError) as exc:
        asyncio.run(telegram_api.download_file_bytes("123:secret", "photos/file.jpg"))

    assert "secret" not in str(exc.value)
    assert "bot<redacted>" in str(exc.value)
