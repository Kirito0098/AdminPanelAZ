"""Очередь исходящих Telegram: ограниченный пул потоков и одно чтение relay-настройки.

Раньше ``send_tg_message(..., run_async=True)`` поднимал поток на каждое сообщение
и внутри потока заново читал настройку relay из БД. Рассылка на 500-1000 абонентов
давала сотни потоков и столько же SELECT'ов.
"""

from __future__ import annotations

import queue
import threading
import time

from app.services import telegram, telegram_transport


def _wait_until(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _worker_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name.startswith(telegram.OUTBOUND_WORKER_NAME)]


def test_bulk_send_uses_bounded_workers_and_one_relay_sample(monkeypatch):
    monkeypatch.setattr(telegram, "_outbound_enabled", lambda: True)
    sent: list[str] = []
    sent_lock = threading.Lock()

    def fake_send(bot_token, chat_id, text, **kwargs):
        with sent_lock:
            sent.append(str(chat_id))
        return True, None

    monkeypatch.setattr(telegram, "_send_message_sync", fake_send)
    samples: list[int] = []

    def fake_relay_node_ids() -> list[int]:
        samples.append(1)
        return []

    monkeypatch.setattr(telegram_transport, "relay_node_ids", fake_relay_node_ids)
    telegram.reset_relay_sample_cache_for_tests()

    for index in range(100):
        assert telegram.send_tg_message("bot", str(index), "ping") is None

    assert _wait_until(lambda: len(sent) >= 100), sent
    assert len(_worker_threads()) <= 2
    # Все 100 сообщений ушли одним батчем — настройка relay прочитана один раз.
    assert len(samples) == 1

    # Повторная пачка переиспользует те же воркеры, новых потоков нет.
    for index in range(100, 150):
        telegram.send_tg_message("bot", str(index), "ping")
    assert _wait_until(lambda: len(sent) >= 150), sent
    assert len(_worker_threads()) <= 2


def test_async_message_reports_no_delivery_result(monkeypatch):
    """Фоновая отправка не врёт про доставку: возвращает None, а не True."""
    monkeypatch.setattr(telegram, "_outbound_enabled", lambda: True)
    monkeypatch.setattr(telegram, "_send_message_sync", lambda *_a, **_k: (True, None))

    assert telegram.send_tg_message("bot", "42", "ping") is None
    assert telegram.send_tg_message("bot", "42", "ping", run_async=False) is True


def test_queue_does_not_block_the_caller(monkeypatch):
    """Постановка в очередь не ждёт сетевого вызова."""
    monkeypatch.setattr(telegram, "_outbound_enabled", lambda: True)
    release = threading.Event()
    done: list[str] = []
    done_lock = threading.Lock()

    def slow_send(bot_token, chat_id, text, **kwargs):
        release.wait(timeout=5)
        with done_lock:
            done.append(str(chat_id))
        return True, None

    monkeypatch.setattr(telegram, "_send_message_sync", slow_send)
    started = time.monotonic()
    for index in range(20):
        telegram.send_tg_message("bot", str(index), "ping")
    assert time.monotonic() - started < 2.0
    release.set()
    assert _wait_until(lambda: len(done) >= 20), done


def test_429_retry_after_is_retried(monkeypatch):
    calls: list[dict] = []

    def fake_post(_token, _method, *, json, **_kwargs):
        calls.append(json)
        if len(calls) == 1:
            return {"ok": False, "error_code": 429, "parameters": {"retry_after": 7}}
        return {"ok": True, "result": {"message_id": 55}}

    monkeypatch.setattr(telegram_transport, "bot_api_post_sync", fake_post)
    sleeps: list[float] = []
    monkeypatch.setattr(telegram, "_sleep", lambda seconds: sleeps.append(seconds))

    ok = telegram._deliver_with_retries(("message", "bot", "42", "ping"), None)

    assert ok is True
    assert len(calls) == 2
    assert sleeps == [7.0]


def test_403_is_not_retried(monkeypatch):
    calls: list[dict] = []

    def fake_post(_token, _method, *, json, **_kwargs):
        calls.append(json)
        return {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"}

    monkeypatch.setattr(telegram_transport, "bot_api_post_sync", fake_post)
    sleeps: list[float] = []
    monkeypatch.setattr(telegram, "_sleep", lambda seconds: sleeps.append(seconds))

    ok = telegram._deliver_with_retries(("message", "bot", "42", "ping"), None)

    assert ok is False
    assert len(calls) == 1
    assert sleeps == []


def test_queue_overflow_returns_false_and_counts_drop(monkeypatch):
    small_queue: queue.Queue = queue.Queue(maxsize=1)
    small_queue.put_nowait(("message", "bot", "1", "occupies the slot"))
    monkeypatch.setattr(telegram, "_outbound_queue", small_queue)
    monkeypatch.setattr(telegram, "_ensure_workers", lambda: None)
    monkeypatch.setattr(telegram, "_outbound_enabled", lambda: True)
    monkeypatch.setattr(telegram, "_overflow_drops", 0)

    assert telegram.send_tg_message("bot", "2", "lost") is False
    assert telegram.outbound_queue_stats()["overflow_drops"] == 1


def test_overlong_html_message_is_truncated_with_closed_tag(monkeypatch):
    payloads: list[dict] = []

    def fake_post(_token, _method, *, json, **_kwargs):
        payloads.append(json)
        return {"ok": True, "result": {"message_id": 1}}

    monkeypatch.setattr(telegram_transport, "bot_api_post_sync", fake_post)
    text = "<b>" + ("x" * 5000) + "</b>"

    ok, _code = telegram._send_message_sync("bot", "42", text)

    assert ok is True
    sent = payloads[0]["text"]
    assert len(sent) <= telegram._TELEGRAM_MESSAGE_MAX
    assert sent.startswith("<b>")
    assert sent.endswith("</b>")


def test_flush_outbound_queue_waits_for_unfinished_jobs(monkeypatch):
    fresh: queue.Queue = queue.Queue()
    monkeypatch.setattr(telegram, "_outbound_queue", fresh)
    fresh.put_nowait(("message", "bot", "1", "x"))
    assert telegram.flush_outbound_queue(0.05) is False
    fresh.task_done()
    assert telegram.flush_outbound_queue(0.05) is True
