"""TTL cache for Telegram inline query results."""

from __future__ import annotations

import time
from threading import Lock
from typing import Any, Callable

_lock = Lock()
_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

INLINE_RESULTS_TTL_SECONDS = 60
# Bounded like the bot's other per-user caches: one entry per user/query would otherwise
# grow for the process lifetime, since entries are only read by their own key.
INLINE_RESULTS_MAX_ENTRIES = 1000


def inline_results_cache_key(
    telegram_user_id: str,
    query: str,
    *,
    user_id: int | None = None,
    role: str | None = None,
) -> str:
    normalized = (query or "").strip().lower()
    binding = f"{user_id if user_id is not None else ''}:{role or ''}"
    return f"{telegram_user_id}:{binding}:{normalized}"


def get_cached_inline_results(
    cache_key: str,
    ttl_seconds: int,
    fetcher: Callable[[], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    ttl = max(0, int(ttl_seconds))
    now = time.monotonic()
    if ttl > 0:
        with _lock:
            entry = _cache.get(cache_key)
            if entry is not None and now < entry[0]:
                return entry[1]

    results = fetcher()
    if ttl > 0:
        with _lock:
            _prune_locked(now)
            _cache[cache_key] = (now + ttl, results)
    return results


def _prune_locked(now: float) -> None:
    """Drop expired keys and the oldest ones above the cap; caller holds ``_lock``."""
    for key in [key for key, (expires, _) in _cache.items() if expires <= now]:
        del _cache[key]
    while len(_cache) >= INLINE_RESULTS_MAX_ENTRIES:
        _cache.pop(next(iter(_cache)))
