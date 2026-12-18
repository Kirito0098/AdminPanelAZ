"""Inline-result cache must be bounded: stale keys were never evicted (telegram-02-F3)."""

from __future__ import annotations

from app.services import telegram_bot_inline_cache as cache_module
from app.services.telegram_bot_inline_cache import get_cached_inline_results


def test_expired_entries_are_dropped_on_write(monkeypatch):
    cache_module._cache.clear()
    clock = [1000.0]
    monkeypatch.setattr(cache_module.time, "monotonic", lambda: clock[0])

    get_cached_inline_results("stale", 5, lambda: [{"id": "stale"}])
    clock[0] += 10

    get_cached_inline_results("fresh", 5, lambda: [{"id": "fresh"}])

    assert "stale" not in cache_module._cache
    assert "fresh" in cache_module._cache


def test_entry_count_is_bounded(monkeypatch):
    cache_module._cache.clear()
    monkeypatch.setattr(cache_module.time, "monotonic", lambda: 1000.0)

    for index in range(cache_module.INLINE_RESULTS_MAX_ENTRIES + 50):
        get_cached_inline_results(f"key:{index}", 60, lambda index=index: [{"id": str(index)}])

    assert len(cache_module._cache) <= cache_module.INLINE_RESULTS_MAX_ENTRIES
    assert "key:0" not in cache_module._cache
    assert f"key:{cache_module.INLINE_RESULTS_MAX_ENTRIES + 49}" in cache_module._cache


def test_hit_keeps_the_cached_result_without_calling_the_fetcher(monkeypatch):
    cache_module._cache.clear()
    monkeypatch.setattr(cache_module.time, "monotonic", lambda: 1000.0)
    calls: list[str] = []

    def fetch() -> list[dict]:
        calls.append("fetch")
        return [{"id": "cached"}]

    first = get_cached_inline_results("hit", 60, fetch)
    second = get_cached_inline_results("hit", 60, fetch)

    assert first == second == [{"id": "cached"}]
    assert calls == ["fetch"]
