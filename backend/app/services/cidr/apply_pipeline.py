"""Single apply pipeline: sync providers → doall.sh → client profiles → multihome.

Routing apply, manual doall and the CIDR deploy used to run these steps with
their own order, progress texts and result keys. The order is fixed here:

    sync → doall → recreate profiles → openvpn multihome

The steps run under :func:`apply_slot`: one heavy apply per node at a time. The
enqueue guards (``HEAVY_APPLY_TASK_TYPES`` in ``background_tasks``) reject a
second task up front; the slot covers the window between that guard and the
actual run, and direct callers that never enqueue a task.

The slot is a thread lock plus a file lock, so it also holds between panel processes.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from fastapi import HTTPException

from app.services.access_policy import _banned_clients_lock_dir
from app.services.openvpn_multihome import maybe_ensure_openvpn_multihome
from app.services.openvpn_profile_repair import recreate_openvpn_profiles

ProgressCallback = Callable[[int, str, str | None], None]

logger = logging.getLogger(__name__)


def _refresh_awg2_routes_after_doall(adapter: Any) -> dict[str, Any] | None:
    """Update AZ-AWG2 client routes after a successful doall (best-effort, never raises)."""
    try:
        from app.services.awg2 import is_awg2_installed

        if not is_awg2_installed():
            return None
        refresh = getattr(adapter, "awg2_refresh_client_routes", None)
        if refresh is None:
            return None
        return refresh()
    except Exception:  # noqa: BLE001 - routes refresh must not fail the apply
        logger.warning("awg2 routes refresh after doall failed", exc_info=True)
        return {"error": "не удалось обновить маршруты AWG2"}

APPLY_BUSY_MESSAGE = "Применение конфигурации уже выполняется"
# Default key: callers that cannot name the node still share one slot.
_DEFAULT_APPLY_KEY = ""

# Per-node slots: HA replicas are separate hosts and may apply in parallel, while
# two applies on one host race for config/, result/ and iptables. RLock because
# the same task nests applies (task doall → HA file replicate → replica doall).
_APPLY_LOCKS: dict[str, threading.RLock] = {}
_APPLY_GUARD = threading.Lock()
_APPLY_FILES: dict[str, int] = {}

# Per-step progress; the task runner owns 0 and 100.
_STEP_PROGRESS: dict[str, tuple[int, str]] = {
    "sync": (5, "Синхронизация провайдеров…"),
    "doall": (10, "AntiZapret: запуск doall.sh…"),
    "profiles": (65, "AntiZapret: пересоздание профилей клиентов…"),
    "multihome": (90, "AntiZapret: восстановление OpenVPN multihome…"),
}


def apply_key_for_adapter(adapter: Any) -> str:
    """Slot key of the node behind ``adapter`` (same host for the same node)."""
    base_url = getattr(adapter, "base_url", None)
    if isinstance(base_url, str) and base_url:
        return f"remote:{base_url}"
    service = getattr(adapter, "_service", None)
    base_path = getattr(service, "base_path", None)
    if isinstance(base_path, (str, Path)):
        return f"local:{base_path}"
    return _DEFAULT_APPLY_KEY


def _apply_lock(key: str) -> threading.RLock:
    with _APPLY_GUARD:
        lock = _APPLY_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _APPLY_LOCKS[key] = lock
        return lock


@contextmanager
def apply_slot(*, timeout: float = 0.0, node_key: str | None = None) -> Iterator[None]:
    """Hold the apply slot of one node for the duration of the block.

    ``timeout=0`` is non-blocking: a second apply raises 409 instead of queueing
    behind the first one. The slot is reentrant inside the same thread, so a
    task that nests an apply step (doall → profiles → HA replicate) keeps it.
    """
    key = node_key or _DEFAULT_APPLY_KEY
    lock = _apply_lock(key)
    acquired = lock.acquire(timeout=timeout) if timeout > 0 else lock.acquire(blocking=False)
    if not acquired:
        raise HTTPException(status_code=409, detail=APPLY_BUSY_MESSAGE)
    try:
        # Other panel processes do not see the RLock; a nested apply already holds the file.
        fd = None if key in _APPLY_FILES else _lock_apply_file(key, timeout=timeout)
        try:
            if fd is not None:
                _APPLY_FILES[key] = fd
            yield
        finally:
            if fd is not None:
                del _APPLY_FILES[key]
                os.close(fd)
    finally:
        lock.release()


def _lock_apply_file(key: str, *, timeout: float) -> int:
    name = hashlib.sha256(key.encode()).hexdigest()[:16]
    path = _banned_clients_lock_dir() / f"apply-{name}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                raise HTTPException(status_code=409, detail=APPLY_BUSY_MESSAGE) from None
            time.sleep(0.2)


def _step_text(value: Any) -> str:
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value or "").strip()


def apply_routing_changes(
    adapter: Any,
    *,
    sync: bool = True,
    doall: bool = True,
    ips_only: bool = True,
    recreate_profiles: bool = False,
    hosts: list[str] | None = None,
    ensure_multihome: bool = False,
    run_config_queue: bool = False,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Run the configured apply steps in a fixed order and report each step.

    Holds the node's apply slot for the whole pipeline: a second apply on the
    same node raises 409 before its first step starts.

    Result keys, present only for the steps that ran: ``sync`` (adapter payload),
    ``doall_output`` (doall text), ``profiles`` (client.sh 7 text),
    ``openvpn_multihome`` (adapter payload), ``config_queue`` (flag echoed for the
    task report; the queue itself is owned by ``config_apply_queue``).

    Errors propagate as-is: a failed doall aborts before profiles, a failed
    profiles step keeps the already applied doall (no rollback), and multihome is
    skipped in both cases.
    """
    result: dict[str, Any] = {}

    with apply_slot(node_key=apply_key_for_adapter(adapter)):
        if sync:
            if progress:
                progress(*_STEP_PROGRESS["sync"], None)
            result["sync"] = adapter.sync_cidr_providers()

        if doall:
            if progress:
                progress(*_STEP_PROGRESS["doall"], None)
            # ``ips_only`` skips the ~100 MB hosts download: CIDR routes never read those lists.
            result["doall_output"] = adapter.apply_config_changes(ips_only=ips_only)
            awg2_routes = _refresh_awg2_routes_after_doall(adapter)
            if awg2_routes is not None:
                result["awg2_routes"] = awg2_routes

        if recreate_profiles:
            if progress:
                progress(*_STEP_PROGRESS["profiles"], None)
            profiles = recreate_openvpn_profiles(adapter, hosts=hosts)
            if not profiles.success:
                raise RuntimeError(
                    profiles.errors[0] if profiles.errors else "Ошибка пересоздания профилей"
                )
            result["profiles"] = profiles.output

        if ensure_multihome and doall:
            if progress:
                progress(*_STEP_PROGRESS["multihome"], None)
            multihome = maybe_ensure_openvpn_multihome(
                adapter, enabled=True, restart_if_unchanged=False
            )
            if multihome is not None:
                result["openvpn_multihome"] = multihome

        if run_config_queue:
            result["config_queue"] = True

    return result


def format_apply_output(result: dict[str, Any]) -> str:
    """Step outputs as one log text, in step order (task ``output`` field)."""
    parts = [
        _step_text(result.get("sync")),
        _step_text(result.get("doall_output")),
        _step_text(result.get("profiles")),
        _step_text(result.get("openvpn_multihome")),
    ]
    awg2_routes = result.get("awg2_routes")
    if isinstance(awg2_routes, dict):
        if awg2_routes.get("error"):
            parts.append(f"AWG2: {awg2_routes['error']}")
        else:
            summary = awg2_routes.get("summary") or {}
            parts.append(
                "AWG2 маршруты: обновлено "
                f"{summary.get('updated', 0)} из {summary.get('total', 0)} профилей"
            )
    return "\n".join(part for part in parts if part).strip()
