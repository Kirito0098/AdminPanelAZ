from __future__ import annotations

import asyncio
import threading
import time

from app.services import telegram_bot_loop as bot_loop


def test_bot_loop_runs_updates_one_at_a_time():
    order: list[str] = []
    first_started = threading.Event()

    async def first() -> None:
        order.append("start1")
        first_started.set()
        await asyncio.sleep(0.05)
        order.append("end1")

    async def second() -> None:
        order.append("start2")
        await asyncio.sleep(0.01)
        order.append("end2")

    async def holder() -> None:
        task1 = asyncio.create_task(bot_loop.run_on_bot_loop(first()))
        assert await asyncio.to_thread(first_started.wait, 2.0)
        task2 = asyncio.create_task(bot_loop.run_on_bot_loop(second()))
        await asyncio.gather(task1, task2)

    try:
        asyncio.run(holder())
    finally:
        bot_loop.stop_bot_loop(timeout=2.0)

    assert order == ["start1", "end1", "start2", "end2"]


def test_watchdog_tracks_every_active_call_once(monkeypatch):
    monkeypatch.setattr(bot_loop, "STALL_REPORT_SECONDS", 1.0)
    first = bot_loop._register_call("first")
    second = bot_loop._register_call("second")
    try:
        report = bot_loop.check_stall(now=time.monotonic() + 5.0)
        assert report is not None
        assert "handler 'first'" in report
        assert "handler 'second'" in report
        assert bot_loop.check_stall(now=time.monotonic() + 6.0) is None
    finally:
        bot_loop._finish_call(first)
        bot_loop._finish_call(second)


def test_stop_bot_loop_joins_thread_and_clears_loop():
    async def work() -> int:
        return 7

    async def holder() -> int:
        return await bot_loop.run_on_bot_loop(work())

    assert asyncio.run(holder()) == 7
    thread = bot_loop._thread
    assert thread is not None and thread.is_alive()

    bot_loop.stop_bot_loop(timeout=2.0)

    assert not thread.is_alive()
    assert bot_loop._loop is None
    assert bot_loop._thread is None
