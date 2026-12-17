"""Dedicated event loop thread for Telegram bot updates.

Bot handlers mix awaits with blocking calls (DB, node agents, backup restore).
Running them here keeps the panel's event loop responsive; bot updates wait for
each other instead of every panel request waiting for the bot.

Because a single hung handler blocks every later update, a watchdog logs a stack
trace when a handler runs longer than ``TELEGRAM_BOT_STALL_SECONDS``. It never
interrupts the handler: the stack is the evidence, the admin sees it in Logs.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import os
import sys
import threading
import time
import traceback
from collections.abc import Coroutine
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

BOT_THREAD_NAME = "telegram-bot"

STALL_CHECK_SECONDS = float(os.environ.get("TELEGRAM_BOT_STALL_CHECK_SECONDS", "10"))
STALL_REPORT_SECONDS = float(os.environ.get("TELEGRAM_BOT_STALL_SECONDS", "60"))

_lock = threading.Lock()
_loop: asyncio.AbstractEventLoop | None = None
_thread: threading.Thread | None = None

_active_calls: dict[int, tuple[str, float, bool]] = {}
_call_ids = itertools.count(1)
_serial_lock: asyncio.Lock | None = None
_serial_lock_loop: asyncio.AbstractEventLoop | None = None
_watchdog_started = False


def _bot_loop() -> asyncio.AbstractEventLoop:
    global _loop, _thread
    with _lock:
        if _loop is None or _thread is None or not _thread.is_alive():
            loop = asyncio.new_event_loop()
            thread = threading.Thread(target=loop.run_forever, name=BOT_THREAD_NAME, daemon=True)
            thread.start()
            _loop, _thread = loop, thread
        return _loop


def _register_call(label: str) -> int:
    call_id = next(_call_ids)
    with _lock:
        _active_calls[call_id] = (label, time.monotonic(), False)
    return call_id


def _finish_call(call_id: int) -> None:
    with _lock:
        _active_calls.pop(call_id, None)


def _bot_thread_stack() -> str:
    """Stack of the bot loop thread right now — traceback of a stuck handler."""
    thread = _thread
    frame = sys._current_frames().get(thread.ident) if thread and thread.ident else None
    if frame is None:
        return ""
    return "".join(traceback.format_stack(frame))


def check_stall(now: float | None = None) -> str | None:
    """Formatted report for every active call running too long; once per call."""
    current = now if now is not None else time.monotonic()
    overdue: list[tuple[str, float]] = []
    with _lock:
        for call_id, (label, started, reported) in list(_active_calls.items()):
            if reported:
                continue
            elapsed = current - started
            if elapsed < STALL_REPORT_SECONDS:
                continue
            _active_calls[call_id] = (label, started, True)
            overdue.append((label, elapsed))
    if not overdue:
        return None
    summary = "; ".join(
        f"handler '{label}' runs {elapsed:g}s (threshold {STALL_REPORT_SECONDS:g}s)"
        for label, elapsed in overdue
    )
    return f"{summary}; later updates queue behind it\n{_bot_thread_stack()}"


def _watchdog() -> None:
    while True:
        time.sleep(STALL_CHECK_SECONDS)
        try:
            report = check_stall()
        except Exception:  # noqa: BLE001 — the watchdog must never die on its own error
            logger.exception("telegram bot stall check failed")
            continue
        if report:
            logger.error("TELEGRAM BOT STALL: %s", report)


def _start_watchdog() -> None:
    global _watchdog_started
    with _lock:
        if _watchdog_started:
            return
        _watchdog_started = True
    threading.Thread(target=_watchdog, name="telegram-bot-watchdog", daemon=True).start()


async def _run_serialized(coro: Coroutine[Any, Any, T], label: str) -> T:
    global _serial_lock, _serial_lock_loop
    loop = asyncio.get_running_loop()
    if _serial_lock is None or _serial_lock_loop is not loop:
        _serial_lock = asyncio.Lock()
        _serial_lock_loop = loop
    async with _serial_lock:
        call_id = _register_call(label)
        try:
            return await coro
        finally:
            _finish_call(call_id)


async def run_on_bot_loop(coro: Coroutine[Any, Any, T]) -> T:
    _start_watchdog()
    label = getattr(coro, "__qualname__", type(coro).__name__)
    future = asyncio.run_coroutine_threadsafe(_run_serialized(coro, label), _bot_loop())
    # Telegram may drop a slow webhook request; a started restore or reboot must still finish.
    return await asyncio.shield(asyncio.wrap_future(future))


def submit_on_bot_loop(coro: Coroutine[Any, Any, Any], *, label: str = "") -> None:
    """Fire-and-forget на bot-loop: ошибки логируются, вызывающий не ждёт.

    Нужен синхронным endpoint'ам: Bot API остаётся на одном цикле и не трогает
    общий ``httpx.AsyncClient`` через ``asyncio.run``; задания становятся в ту же
    очередь, что и обновления бота.
    """
    call_label = label or getattr(coro, "__qualname__", "task")

    async def _guarded() -> None:
        try:
            await coro
        except Exception:  # noqa: BLE001 — фоновая задача не должна терять traceback
            logger.exception("bot-loop task %s failed", call_label)

    try:
        asyncio.run_coroutine_threadsafe(_run_serialized(_guarded(), call_label), _bot_loop())
    except Exception:  # noqa: BLE001 — не ломаем основной запрос
        coro.close()
        logger.exception("cannot schedule bot-loop task %s", call_label)


def stop_bot_loop(timeout: float = 5.0) -> None:
    """Drain queued bot work (within timeout), stop the loop thread and close the loop."""
    global _loop, _thread, _serial_lock, _serial_lock_loop
    with _lock:
        loop, thread = _loop, _thread
        _loop = None
        _thread = None
    if loop is None:
        return

    async def _drain() -> None:
        lock = _serial_lock
        if lock is None:
            return
        async with lock:
            pass

    try:
        if loop.is_running():
            asyncio.run_coroutine_threadsafe(_drain(), loop).result(timeout=timeout)
    except Exception:  # noqa: BLE001 — shutdown не должен зависать из-за застрявшего хендлера
        logger.warning("telegram bot loop drain timed out after %ss", timeout, exc_info=True)
    try:
        if loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        if not loop.is_running():
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            _serial_lock = None
            _serial_lock_loop = None
            loop.close()
    except Exception:  # noqa: BLE001 — остановка потока не должна ломать shutdown процесса
        logger.warning("telegram bot loop stop failed", exc_info=True)

