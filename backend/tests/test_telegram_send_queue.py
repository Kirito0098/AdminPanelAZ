"""Очередь исходящих Telegram: ограниченный пул потоков и одно чтение relay-настройки.

Раньше ``send_tg_message(..., run_async=True)`` поднимал поток на каждое сообщение
и внутри потока заново читал настройку relay из БД. Рассылка на 500-1000 абонентов
давала сотни потоков и столько же SELECT'ов.
"""

from __future__ import annotations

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
