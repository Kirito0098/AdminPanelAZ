"""Cross-request TTL cache for remote node monitoring overview."""

from __future__ import annotations

import time
from threading import Lock
from typing import Any, Callable, TypeVar

T = TypeVar("T")

MAX_CACHE_ENTRIES = 128
MAX_CACHED_ENTRY_BYTES = 16 * 1024 * 1024
_MAX_SIZE_DEPTH = 8

_lock = Lock()
_overview_cache: dict[str, tuple[float, Any]] = {}


def monitoring_overview_cache_key(host: str, port: int) -> str:
    return f"{host}:{port}"


FEDERATED_OVERVIEW_CACHE_KEY = "federated:overview:all"


def _estimated_size(value: Any, limit: int, depth: int = 0) -> int:
    if limit <= 0:
        return limit + 1
    if value is None:
        return 1
    if isinstance(value, (str, bytes, bytearray)):
        return len(value)
    if isinstance(value, (int, float, bool)):
        return 8
    if isinstance(value, dict):
        total = 16
        if depth >= _MAX_SIZE_DEPTH:
            return total
        for key, item in value.items():
            total += _estimated_size(key, limit - total, depth + 1)
            if total > limit:
                return total
            total += _estimated_size(item, limit - total, depth + 1)
            if total > limit:
                return total
        return total
    if isinstance(value, (list, tuple, set, frozenset)):
        total = 16
        if depth >= _MAX_SIZE_DEPTH:
            return total
        for item in value:
            total += _estimated_size(item, limit - total, depth + 1)
            if total > limit:
                return total
        return total
    attributes = getattr(value, "__dict__", None)
    if isinstance(attributes, dict):
        if depth >= _MAX_SIZE_DEPTH:
            return 16
        total = 16
        for item in attributes.values():
            total += _estimated_size(item, limit - total, depth + 1)
            if total > limit:
                return total
        return total
    return 64


def _prune_expired_locked(now: float) -> None:
    expired = [key for key, entry in _overview_cache.items() if now >= entry[0]]
    for key in expired:
        _overview_cache.pop(key, None)


def _enforce_entry_limit_locked() -> None:
    if MAX_CACHE_ENTRIES <= 0:
        _overview_cache.clear()
        return
    while len(_overview_cache) >= MAX_CACHE_ENTRIES:
        oldest_key = min(_overview_cache, key=lambda key: _overview_cache[key][0])
        _overview_cache.pop(oldest_key, None)


def get_cached_monitoring_overview(
    cache_key: str,
    ttl_seconds: int,
    fetcher: Callable[[], T],
) -> tuple[T, bool]:
    """Return (value, served_from_cache)."""
    ttl = max(0, int(ttl_seconds))
    now = time.monotonic()
    if ttl > 0:
        with _lock:
            _prune_expired_locked(now)
            entry = _overview_cache.get(cache_key)
            if entry is not None and now < entry[0]:
                return entry[1], True

    overview = fetcher()
    if (
        ttl > 0
        and MAX_CACHE_ENTRIES > 0
        and _estimated_size(overview, MAX_CACHED_ENTRY_BYTES) <= MAX_CACHED_ENTRY_BYTES
    ):
        with _lock:
            _prune_expired_locked(now)
            _overview_cache.pop(cache_key, None)
            _enforce_entry_limit_locked()
            _overview_cache[cache_key] = (now + ttl, overview)
    return overview, False


