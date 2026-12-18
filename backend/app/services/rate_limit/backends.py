"""Sliding-window rate limit backends (memory or Redis)."""

from __future__ import annotations

import logging
import threading
import time
from abc import ABC, abstractmethod
from collections import OrderedDict

logger = logging.getLogger(__name__)


class RateLimitBackend(ABC):
    @abstractmethod
    def count(self, key: str, window: float) -> int: ...

    @abstractmethod
    def add(self, key: str, window: float) -> None: ...

    @abstractmethod
    def clear(self, key: str) -> None: ...


class MemoryRateLimitBackend(RateLimitBackend):
    MAX_KEYS = 10000

    def __init__(self, max_keys: int = MAX_KEYS) -> None:
        self._lock = threading.Lock()
        self._events: OrderedDict[str, list[float]] = OrderedDict()
        self._windows: dict[str, float] = {}
        self._max_keys = max(1, int(max_keys))
        self._last_sweep = time.monotonic()

    def _prune(self, key: str, window: float, now: float) -> list[float]:
        events = self._events.get(key)
        if events is None:
            return []
        fresh = [ts for ts in events if now - ts <= window]
        if fresh:
            self._events[key] = fresh
        else:
            self._events.pop(key, None)
            self._windows.pop(key, None)
        return fresh

    def _sweep(self, now: float) -> None:
        stale = [
            key
            for key, events in self._events.items()
            if not events or now - max(events) > self._windows.get(key, 0.0)
        ]
        for key in stale:
            self._events.pop(key, None)
            self._windows.pop(key, None)

    def count(self, key: str, window: float) -> int:
        now = time.time()
        with self._lock:
            return len(self._prune(key, window, now))

    def add(self, key: str, window: float) -> None:
        now = time.time()
        with self._lock:
            if key not in self._events and len(self._events) >= self._max_keys:
                if now - self._last_sweep >= 1.0 or len(self._events) > self._max_keys:
                    self._sweep(now)
                    self._last_sweep = now
            self._prune(key, window, now)
            if key in self._events:
                self._events.move_to_end(key)
            self._events.setdefault(key, []).append(now)
            self._windows[key] = float(window)
            while len(self._events) > self._max_keys:
                old_key = next(iter(self._events))
                self._events.pop(old_key, None)
                self._windows.pop(old_key, None)

    def clear(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)
            self._windows.pop(key, None)


class RedisRateLimitBackend(RateLimitBackend):
    def __init__(self, redis_url: str, prefix: str) -> None:
        import redis

        self._client = redis.from_url(redis_url, decode_responses=True)
        self._prefix = prefix

    def _key(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def count(self, key: str, window: float) -> int:
        return int(self._client.zcount(self._key(key), time.time() - window, "+inf"))

    def add(self, key: str, window: float) -> None:
        redis_key = self._key(key)
        now = time.time()
        pipe = self._client.pipeline()
        pipe.zadd(redis_key, {str(now): now})
        pipe.zremrangebyscore(redis_key, 0, now - window)
        pipe.expire(redis_key, int(window) + 1)
        pipe.execute()

    def clear(self, key: str) -> None:
        self._client.delete(self._key(key))


def _uvicorn_worker_count() -> int:
    import os

    raw = os.environ.get("UVICORN_WORKERS")
    if raw is None or not str(raw).strip():
        try:
            from app.config import get_settings

            raw = get_settings().uvicorn_workers
        except Exception:  # noqa: BLE001 - backend factory must not fail on settings import
            raw = 1
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 1


def create_rate_limit_backend(
    *,
    backend: str,
    redis_url: str,
    prefix: str,
    label: str,
) -> RateLimitBackend:
    if backend == "redis" and redis_url:
        try:
            instance = RedisRateLimitBackend(redis_url, prefix)
            instance._client.ping()
            logger.info("%s rate limit: Redis backend enabled", label)
            return instance
        except Exception as exc:
            if _uvicorn_worker_count() > 1:
                raise RuntimeError(
                    f"{label} rate limit: Redis недоступен при UVICORN_WORKERS>1 — "
                    "отказ от per-worker memory-бэкенда"
                ) from exc
            logger.warning("%s rate limit: Redis unavailable, falling back to memory: %s", label, exc)
    return MemoryRateLimitBackend()
