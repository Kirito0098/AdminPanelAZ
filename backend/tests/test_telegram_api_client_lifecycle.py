"""Регрессии жизненного цикла async-клиента Telegram Bot API (аудит Telegram, high #4).

Один ``httpx.AsyncClient`` нельзя делить между разными event loop и сбрасывать
из чужих потоков: временный цикл превью чека или синхронной обёртки не должен
закрывать/подменять клиент bot-loop и оставлять клиент от закрытого цикла.
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import httpx
import pytest

from app.services import request_receipt_preview, telegram_api, telegram_transport
from app.services.user_access_requests import _run_async


def _mock_transport(delay: float = 0.0) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if delay:
            time.sleep(delay)
        path = request.url.path
        if path.endswith("/getMe"):
            return httpx.Response(200, json={"ok": True, "result": {"id": 1}})
        if path.endswith("/getFile"):
            return httpx.Response(
                200,
                json={"ok": True, "result": {"file_path": "photos/receipt.jpg"}},
            )
        if "/file/bot" in path:
            return httpx.Response(200, content=b"receipt-bytes")
        return httpx.Response(200, json={"ok": True, "result": {}})

    return httpx.MockTransport(handler)


def _patch_clients(monkeypatch, *, delay: float = 0.0) -> list[httpx.AsyncClient]:
    created: list[httpx.AsyncClient] = []
    lock = threading.Lock()
    transport = _mock_transport(delay)
    real_async_client = httpx.AsyncClient

    class _MockedAsyncClient(real_async_client):
        def __init__(self, *args, **kwargs):
            if kwargs.get("transport") is None:
                kwargs["transport"] = transport
            super().__init__(*args, **kwargs)

    def build() -> httpx.AsyncClient:
        client = real_async_client(transport=transport, timeout=telegram_api._TIMEOUT)
        with lock:
            created.append(client)
        return client

    monkeypatch.setattr(telegram_api.httpx, "AsyncClient", _MockedAsyncClient)
    monkeypatch.setattr(telegram_api, "_build_bot_api_client", build)
    monkeypatch.setattr(telegram_transport, "relay_node_ids", lambda: [])
    return created


@pytest.fixture(autouse=True)
def _clean_bot_api_clients():
    telegram_api.reset_bot_api_client_for_tests()
    try:
        yield
    finally:
        telegram_api.reset_bot_api_client_for_tests()


def test_receipt_preview_leaves_bot_loop_client_unchanged(monkeypatch):
    created = _patch_clients(monkeypatch)
    ready = threading.Event()
    preview_done = threading.Event()
    box: dict[str, Any] = {}

    def bot_thread() -> None:
        async def main() -> None:
            client_before = telegram_api._get_bot_api_client()
            box["client_before"] = client_before
            res_before = await telegram_api.call_bot_api_result("tok", "getMe")
            box["before_ok"] = res_before.ok
            ready.set()
            assert preview_done.wait(10), "receipt preview timed out"
            client_after = telegram_api._get_bot_api_client()
            box["client_after"] = client_after
            box["after_closed"] = client_after.is_closed
            res_after = await telegram_api.call_bot_api_result("tok", "getMe")
            box["after_ok"] = res_after.ok
            box["after_error"] = res_after.error

        try:
            asyncio.run(main())
        except BaseException as exc:  # noqa: BLE001 — тест должен показать ошибку потока bot-loop
            box["thread_error"] = exc

    thread = threading.Thread(target=bot_thread, daemon=True)
    thread.start()
    assert ready.wait(10), "bot loop did not start"
    data = request_receipt_preview.download_telegram_file("file-1", "tok")
    preview_done.set()
    thread.join(timeout=10)

    assert data == b"receipt-bytes"
    assert "thread_error" not in box, box.get("thread_error")
    assert box["before_ok"] is True
    assert box["client_after"] is box["client_before"]
    assert box["after_closed"] is False
    assert box["after_ok"] is True, box.get("after_error")
    preview_clients = [client for client in created if client is not box["client_before"]]
    assert preview_clients, "превью должно создавать локальный клиент для временного цикла"
    assert all(client.is_closed for client in preview_clients)


def test_async_calls_in_different_temp_loops_get_fresh_clients(monkeypatch):
    created = _patch_clients(monkeypatch)

    async def call() -> dict[str, Any] | None:
        return await telegram_api.call_bot_api("tok", "getMe")

    first = asyncio.run(call())
    second = asyncio.run(call())

    assert first == {"id": 1}
    assert second == {"id": 1}
    assert len(created) == 2


def test_concurrent_preview_and_bot_loop_calls_do_not_race(monkeypatch):
    created = _patch_clients(monkeypatch, delay=0.002)
    started = threading.Event()
    stop = threading.Event()
    box: dict[str, Any] = {"errors": []}

    def bot_thread() -> None:
        async def main() -> None:
            client = telegram_api._get_bot_api_client()
            box["bot_client"] = client
            started.set()
            while not stop.is_set():
                res = await telegram_api.call_bot_api_result("tok", "getMe")
                if not res.ok:
                    box["errors"].append(res.error)
                    break
                await asyncio.sleep(0.001)
            box["client_after_workers"] = telegram_api._get_bot_api_client()
            final = await telegram_api.call_bot_api_result("tok", "getMe")
            box["final_ok"] = final.ok
            box["final_error"] = final.error

        try:
            asyncio.run(main())
        except BaseException as exc:  # noqa: BLE001 — тест должен показать ошибку потока bot-loop
            box["errors"].append(repr(exc))

    thread = threading.Thread(target=bot_thread, daemon=True)
    thread.start()
    assert started.wait(10), "bot loop did not start"

    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def preview_worker(worker_id: int) -> None:
        try:
            barrier.wait(timeout=10)
            for _ in range(5):
                data = request_receipt_preview.download_telegram_file(f"file-{worker_id}", "tok")
                assert data == b"receipt-bytes"
        except BaseException as exc:  # noqa: BLE001 — собираем ошибки фоновых потоков для assert
            errors.append(exc)

    workers = [threading.Thread(target=preview_worker, args=(i,), daemon=True) for i in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=20)
    stop.set()
    thread.join(timeout=10)

    assert not errors, errors
    assert box["errors"] == []
    assert box["client_after_workers"] is box["bot_client"]
    assert box["bot_client"].is_closed is False
    assert box["final_ok"] is True, box.get("final_error")
    preview_clients = [client for client in created if client is not box["bot_client"]]
    assert preview_clients
    assert all(client.is_closed for client in preview_clients)


def test_concurrent_run_async_calls_do_not_reset_bot_loop_client(monkeypatch):
    _patch_clients(monkeypatch, delay=0.002)
    started = threading.Event()
    stop = threading.Event()
    box: dict[str, Any] = {"errors": []}

    def bot_thread() -> None:
        async def main() -> None:
            client = telegram_api._get_bot_api_client()
            box["bot_client"] = client
            started.set()
            while not stop.is_set():
                res = await telegram_api.call_bot_api_result("tok", "getMe")
                if not res.ok:
                    box["errors"].append(res.error)
                    break
                await asyncio.sleep(0.001)
            box["client_after_workers"] = telegram_api._get_bot_api_client()
            final = await telegram_api.call_bot_api_result("tok", "getMe")
            box["final_ok"] = final.ok
            box["final_error"] = final.error

        try:
            asyncio.run(main())
        except BaseException as exc:  # noqa: BLE001 — тест должен показать ошибку потока bot-loop
            box["errors"].append(repr(exc))

    thread = threading.Thread(target=bot_thread, daemon=True)
    thread.start()
    assert started.wait(10), "bot loop did not start"

    results: list[Any] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def sync_worker() -> None:
        try:
            barrier.wait(timeout=10)
            for _ in range(3):
                results.append(
                    _run_async(telegram_api.call_bot_api("tok", "getMe"))
                )
        except BaseException as exc:  # noqa: BLE001 — собираем ошибки фоновых потоков для assert
            errors.append(exc)

    workers = [threading.Thread(target=sync_worker, daemon=True) for _ in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=20)
    stop.set()
    thread.join(timeout=10)

    assert not errors, errors
    assert results == [{"id": 1}] * 12
    assert box["errors"] == []
    assert box["client_after_workers"] is box["bot_client"]
    assert box["bot_client"].is_closed is False
    assert box["final_ok"] is True, box.get("final_error")
