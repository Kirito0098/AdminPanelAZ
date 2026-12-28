"""Reusable SSH local-forward pool for node agents."""

from __future__ import annotations

import atexit
import asyncio
import json
import logging
import threading
import time
from collections.abc import Iterator
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import asyncssh

from app.config import get_settings
from app.services.crypto import decrypt_secret
from app.services.node_link_errors import CODE_SSH_AUTH, CODE_SSH_TUNNEL, CODE_SSH_UNREACHABLE

logger = logging.getLogger(__name__)

DEFAULT_IDLE_TIMEOUT_SECONDS = 600.0
DEFAULT_OPERATION_TIMEOUT_SECONDS = 30.0
DEFAULT_CLEANUP_INTERVAL_SECONDS = 30.0
_KEEPALIVE_INTERVAL_SECONDS = 15.0
_KEEPALIVE_COUNT_MAX = 3
_CLOSE_TIMEOUT_SECONDS = 5.0
_LOOP_START_TIMEOUT_SECONDS = 5.0
_SSH_HOST_KEY_METADATA_KEY = "ssh_host_key"


class SshTunnelError(ValueError):
    """Stable SSH transport failure with a link-error compatible code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class _TunnelSession:
    signature: tuple[Any, ...]
    connection: Any
    listener: Any
    local_port: int
    last_used: float
    active_requests: int = 0


@dataclass(frozen=True)
class EnsureResult:
    local_port: int


def stored_ssh_host_key_text(node: Any) -> str:
    column = str(getattr(node, "ssh_host_key", "") or "").strip()
    if column:
        return column
    raw_metadata = str(getattr(node, "node_metadata", "") or "").strip()
    if not raw_metadata:
        return ""
    try:
        metadata = json.loads(raw_metadata)
    except json.JSONDecodeError:
        return ""
    if not isinstance(metadata, dict):
        return ""
    return str(metadata.get(_SSH_HOST_KEY_METADATA_KEY, "") or "").strip()


def normalize_ssh_host_key_fingerprint(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if " " in text:
        return ssh_host_key_fingerprint(text) or ""
    if text[:7].lower() == "sha256:":
        body = text[7:].strip().rstrip("=")
        return f"SHA256:{body}" if body else ""
    if ":" not in text:
        body = text.rstrip("=")
        return f"SHA256:{body}" if body else ""
    return ""


def ssh_host_key_fingerprint(host_key_text: str | None) -> str | None:
    text = str(host_key_text or "").strip()
    if not text:
        return None
    try:
        key = asyncssh.import_public_key(text)
        raw = key.get_fingerprint("sha256")
    except Exception:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("ascii")
    return normalize_ssh_host_key_fingerprint(str(raw)) or None


async def _discover_ssh_host_key_async(host: str, port: int) -> str:
    try:
        host_key = await asyncssh.get_server_host_key(host, port=port)
        if host_key is None:
            raise SshTunnelError(CODE_SSH_TUNNEL, "SSH host key discovery returned no host key")
        return SshTunnelPool._export_host_key_text(host_key)
    except SshTunnelError:
        raise
    except asyncssh.HostKeyNotVerifiable as exc:
        raise SshTunnelError(CODE_SSH_AUTH, f"SSH host key verification failed: {exc}") from exc
    except (asyncssh.ConnectionLost, asyncssh.DisconnectError, OSError, asyncio.TimeoutError) as exc:
        raise SshTunnelError(CODE_SSH_UNREACHABLE, f"SSH host is unreachable: {exc}") from exc
    except Exception as exc:
        raise SshTunnelError(CODE_SSH_TUNNEL, f"SSH host key discovery failed: {exc}") from exc


def discover_ssh_host_key_text(host: str, port: int) -> str:
    try:
        return asyncio.run(
            asyncio.wait_for(
                _discover_ssh_host_key_async(host, port),
                timeout=DEFAULT_OPERATION_TIMEOUT_SECONDS,
            )
        )
    except SshTunnelError:
        raise
    except asyncio.TimeoutError as exc:
        raise SshTunnelError(
            CODE_SSH_UNREACHABLE,
            "SSH host key discovery timed out",
        ) from exc
    except RuntimeError as exc:
        raise SshTunnelError(CODE_SSH_TUNNEL, f"SSH host key discovery failed: {exc}") from exc


class _PinnedHostKeyClient(asyncssh.SSHClient):
    def __init__(self, *, expected_host_key: Any):
        self._expected_host_key = expected_host_key

    def validate_host_public_key(self, host: str, addr: str, port: int, key: Any) -> bool:
        del host, addr, port
        try:
            return self._export_public_key_bytes(key) == self._export_public_key_bytes(self._expected_host_key)
        except Exception:
            return False

    @staticmethod
    def _export_public_key_bytes(key: Any) -> bytes:
        exported = key.export_public_key()
        if isinstance(exported, bytes):
            return exported.strip()
        return str(exported).encode("utf-8").strip()


class SshTunnelPool:
    def __init__(
        self,
        *,
        idle_timeout_seconds: float = DEFAULT_IDLE_TIMEOUT_SECONDS,
        operation_timeout_seconds: float = DEFAULT_OPERATION_TIMEOUT_SECONDS,
        cleanup_interval_seconds: float = DEFAULT_CLEANUP_INTERVAL_SECONDS,
        time_fn=time.monotonic,
        start_cleaner: bool = True,
    ) -> None:
        self._idle_timeout_seconds = max(0.0, float(idle_timeout_seconds))
        self._operation_timeout_seconds = max(1.0, float(operation_timeout_seconds))
        self._cleanup_interval_seconds = max(1.0, float(cleanup_interval_seconds))
        self._time = time_fn
        # _lock guards the dicts only; opening or closing a tunnel holds just that node's lock.
        self._lock = threading.Lock()
        self._sessions: dict[int, _TunnelSession] = {}
        self._node_locks: dict[int, threading.Lock] = {}
        self._closed = False

        self._loop = asyncio.new_event_loop()
        self._loop_ready = threading.Event()
        self._loop_thread = threading.Thread(
            target=self._run_loop,
            name="ssh-tunnel-pool-loop",
            daemon=True,
        )
        self._loop_thread.start()
        if not self._loop_ready.wait(timeout=_LOOP_START_TIMEOUT_SECONDS):
            raise RuntimeError("SSH tunnel event loop did not start")

        self._cleaner_stop = threading.Event()
        self._cleaner_thread: threading.Thread | None = None
        if start_cleaner:
            self._cleaner_thread = threading.Thread(
                target=self._run_cleaner,
                name="ssh-tunnel-pool-cleaner",
                daemon=True,
            )
            self._cleaner_thread.start()

    def ensure(self, node: Any) -> EnsureResult:
        node_id = int(node.id)
        signature = self._node_signature(node)
        with self._node_lock(node_id):
            now = self._time()
            with self._lock:
                self._assert_open()
                current = self._sessions.get(node_id)
                if current and current.signature == signature and self._is_alive(current):
                    current.last_used = now
                    return EnsureResult(local_port=current.local_port)
                if current:
                    self._sessions.pop(node_id, None)
            if current:
                self._close_session_noexcept(current)
            session = self._run_coroutine(
                self._open_session(node=node, signature=signature, now=now),
                timeout=self._operation_timeout_seconds,
            )
            with self._lock:
                closed = self._closed
                if not closed:
                    self._sessions[node_id] = session
            if closed:
                self._close_session_noexcept(session)
                self._assert_open()
            return EnsureResult(local_port=session.local_port)

    @contextmanager
    def hold(self, local_port: int) -> Iterator[None]:
        """Keep the tunnel out of idle cleanup while a request runs through it."""
        with self._lock:
            session = next((s for s in self._sessions.values() if s.local_port == local_port), None)
            if session is not None:
                session.active_requests += 1
        try:
            yield
        finally:
            if session is not None:
                with self._lock:
                    session.active_requests -= 1
                    session.last_used = self._time()

    def drop(self, node_id: int) -> None:
        with self._lock:
            session = self._sessions.pop(int(node_id), None)
        if session is not None:
            self._close_session_noexcept(session)

    def drop_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        self._close_sessions_noexcept(sessions)

    def _node_lock(self, node_id: int) -> threading.Lock:
        with self._lock:
            return self._node_locks.setdefault(node_id, threading.Lock())

    @staticmethod
    def _is_alive(session: _TunnelSession) -> bool:
        return not session.connection.is_closed()

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._cleaner_stop.set()
        if self._cleaner_thread is not None:
            self._cleaner_thread.join(timeout=1.0)
        self.drop_all()
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._loop_thread.join(timeout=1.0)

    def _assert_open(self) -> None:
        if self._closed:
            raise RuntimeError("SSH tunnel pool is shut down")

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop_ready.set()
        try:
            self._loop.run_forever()
        finally:
            pending = [task for task in asyncio.all_tasks(self._loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self._loop.close()

    def _run_cleaner(self) -> None:
        while not self._cleaner_stop.wait(self._cleanup_interval_seconds):
            try:
                if self._closed:
                    return
                self.expire_idle()
            except Exception:
                logger.debug("SSH tunnel idle cleanup failed", exc_info=True)

    def expire_idle(self) -> None:
        """Close idle sessions and sessions whose SSH connection is gone."""
        cutoff = self._time() - self._idle_timeout_seconds if self._idle_timeout_seconds > 0 else None
        with self._lock:
            expired = [
                node_id
                for node_id, session in self._sessions.items()
                if (cutoff is not None and not session.active_requests and session.last_used <= cutoff)
                or not self._is_alive(session)
            ]
            sessions = [self._sessions.pop(node_id) for node_id in expired]
        self._close_sessions_noexcept(sessions)

    def _close_sessions_noexcept(self, sessions: list[_TunnelSession]) -> None:
        for session in sessions:
            self._close_session_noexcept(session)

    def _close_session_noexcept(self, session: _TunnelSession) -> None:
        try:
            self._run_coroutine(
                self._close_session_async(session),
                timeout=_CLOSE_TIMEOUT_SECONDS,
            )
        except Exception:
            logger.debug("Failed to close SSH tunnel session cleanly", exc_info=True)

    def _run_coroutine(self, coro: Any, *, timeout: float) -> Any:
        try:
            future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        except RuntimeError as exc:
            raise RuntimeError("SSH tunnel event loop is unavailable") from exc
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError as exc:
            future.cancel()
            raise SshTunnelError(
                CODE_SSH_UNREACHABLE,
                "SSH tunnel operation timed out",
            ) from exc

    async def _open_session(
        self,
        *,
        node: Any,
        signature: tuple[Any, ...],
        now: float,
    ) -> _TunnelSession:
        host, port, username, key_encrypted, passphrase_encrypted, remote_host, remote_port = signature
        key = self._decrypt_credential(key_encrypted, required=True)
        passphrase = self._decrypt_credential(passphrase_encrypted, required=False)

        if not host or not username:
            raise SshTunnelError(CODE_SSH_AUTH, "SSH host or username is not configured")
        if remote_port <= 0:
            raise SshTunnelError(CODE_SSH_TUNNEL, "SSH remote agent port is not configured")

        try:
            client_key = asyncssh.import_private_key(key, passphrase=passphrase or None)
        except Exception as exc:
            raise SshTunnelError(
                CODE_SSH_AUTH,
                "SSH private key or passphrase is invalid",
            ) from exc

        connection = None
        expected_host_key = await self._resolve_expected_host_key(node=node, host=host, port=port)
        try:
            connection = await asyncssh.connect(
                host,
                port=port,
                username=username,
                client_keys=[client_key],
                client_factory=lambda: _PinnedHostKeyClient(expected_host_key=expected_host_key),
                # Truthy empty known_hosts: do NOT fall back to ~/.ssh/known_hosts.
                # Pin validation is exclusively via _PinnedHostKeyClient.
                known_hosts=([], [], []),
                server_host_key_algs="default",
                connect_timeout=self._operation_timeout_seconds,
                keepalive_interval=_KEEPALIVE_INTERVAL_SECONDS,
                keepalive_count_max=_KEEPALIVE_COUNT_MAX,
            )
            listener = await connection.forward_local("127.0.0.1", 0, remote_host, remote_port)
            local_port = int(listener.get_port())
            return _TunnelSession(
                signature=signature,
                connection=connection,
                listener=listener,
                local_port=local_port,
                last_used=now,
            )
        except asyncssh.HostKeyNotVerifiable as exc:
            if connection is not None:
                await self._close_connection_only(connection)
            raise SshTunnelError(CODE_SSH_AUTH, f"SSH host key verification failed: {exc}") from exc
        except asyncssh.PermissionDenied as exc:
            if connection is not None:
                await self._close_connection_only(connection)
            raise SshTunnelError(CODE_SSH_AUTH, f"SSH authentication failed: {exc}") from exc
        except (asyncssh.ConnectionLost, asyncssh.DisconnectError, OSError, asyncio.TimeoutError) as exc:
            if connection is not None:
                await self._close_connection_only(connection)
            raise SshTunnelError(CODE_SSH_UNREACHABLE, f"SSH host is unreachable: {exc}") from exc
        except asyncio.CancelledError:
            if connection is not None:
                connection.close()
            raise
        except Exception as exc:
            if connection is not None:
                await self._close_connection_only(connection)
            raise SshTunnelError(CODE_SSH_TUNNEL, f"SSH tunnel setup failed: {exc}") from exc

    async def _close_session_async(self, session: _TunnelSession) -> None:
        try:
            session.listener.close()
        finally:
            await self._maybe_wait_closed(session.listener)
        await self._close_connection_only(session.connection)

    async def _close_connection_only(self, connection: Any) -> None:
        try:
            connection.close()
        finally:
            await self._maybe_wait_closed(connection)

    async def _maybe_wait_closed(self, obj: Any) -> None:
        waiter = getattr(obj, "wait_closed", None)
        if waiter is None:
            return
        result = waiter()
        if asyncio.iscoroutine(result):
            await result

    def _decrypt_credential(self, encrypted: str, *, required: bool) -> str:
        text = str(encrypted or "").strip()
        if not text:
            if required:
                raise SshTunnelError(CODE_SSH_AUTH, "SSH private key is not configured")
            return ""
        try:
            return decrypt_secret(text, get_settings().secret_key)
        except Exception as exc:
            code = CODE_SSH_AUTH if required else CODE_SSH_TUNNEL
            raise SshTunnelError(code, "Failed to decrypt SSH credentials") from exc

    def _node_signature(self, node: Any) -> tuple[Any, ...]:
        return (
            (node.ssh_host or "").strip(),
            node.ssh_port,
            (node.ssh_username or "").strip(),
            node.ssh_private_key_encrypted,
            node.ssh_passphrase_encrypted,
            (node.ssh_remote_agent_host or "127.0.0.1").strip(),
            node.ssh_remote_agent_port or node.port,
        )

    async def _resolve_expected_host_key(self, *, node: Any, host: str, port: int) -> Any:
        del host, port
        stored_host_key = self._stored_host_key_text(node)
        if not stored_host_key:
            raise SshTunnelError(
                CODE_SSH_AUTH,
                "SSH host key is not confirmed — confirm the server fingerprint in node SSH settings",
            )
        try:
            return asyncssh.import_public_key(stored_host_key)
        except Exception as exc:
            raise SshTunnelError(CODE_SSH_AUTH, "Stored SSH host key is invalid") from exc

    def _stored_host_key_text(self, node: Any) -> str:
        return stored_ssh_host_key_text(node)

    @staticmethod
    def _export_host_key_text(host_key: Any) -> str:
        exported_key = host_key.export_public_key()
        if isinstance(exported_key, bytes):
            return exported_key.decode("utf-8").strip()
        return str(exported_key).strip()

    @staticmethod
    def store_expected_host_key_text(node: Any, host_key_text: str | None) -> bool:
        """Persist pin on dedicated column (avoids node_metadata RMW races)."""
        host_key_text = str(host_key_text or "").strip()
        if not host_key_text:
            return False
        current = node.ssh_host_key.strip()
        if current == host_key_text:
            return False
        setattr(node, "ssh_host_key", host_key_text)
        return True


def forget_ssh_host_key(node: Any) -> None:
    """Drop the pinned server key so the next connection pins the new endpoint (TOFU)."""
    node.ssh_host_key = ""
    raw_metadata = node.node_metadata.strip()
    if not raw_metadata:
        return
    try:
        metadata = json.loads(raw_metadata)
    except json.JSONDecodeError:
        return
    if isinstance(metadata, dict) and metadata.pop(_SSH_HOST_KEY_METADATA_KEY, None) is not None:
        node.node_metadata = json.dumps(metadata)


_pool_singleton: SshTunnelPool | None = None
_pool_singleton_lock = threading.Lock()


def get_ssh_tunnel_pool() -> SshTunnelPool:
    global _pool_singleton
    with _pool_singleton_lock:
        if _pool_singleton is None:
            _pool_singleton = SshTunnelPool()
        return _pool_singleton


def hold_tunnel_for_url(url: str) -> AbstractContextManager[None]:
    """``SshTunnelPool.hold`` for a node URL; does nothing for nodes reached without a tunnel."""
    pool = _pool_singleton
    parts = urlsplit(url)
    if pool is None or parts.hostname != "127.0.0.1" or parts.port is None:
        return nullcontext()
    return pool.hold(parts.port)


def _shutdown_singleton() -> None:
    global _pool_singleton
    with _pool_singleton_lock:
        pool = _pool_singleton
        _pool_singleton = None
    if pool is not None:
        pool.shutdown()


atexit.register(_shutdown_singleton)
