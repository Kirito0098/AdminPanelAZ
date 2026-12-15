"""Startup validation for production deployments."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterable
from pathlib import Path

from app.config import DEFAULT_ADMIN_PASSWORD, DEFAULT_NODE_AGENT_KEY, DEFAULT_SECRET_KEY, Settings

logger = logging.getLogger(__name__)
_WEAK_ADMIN_PASSWORDS = frozenset({"password", "123456"})


def _fail(message: str) -> None:
    logger.critical(message)
    print(f"SECURITY: {message}", file=sys.stderr)
    raise SystemExit(1)


def _redis_reachable(redis_url: str) -> bool:
    try:
        import redis

        client = redis.from_url(redis_url, socket_connect_timeout=3, socket_timeout=3)
        return bool(client.ping())
    except Exception:  # noqa: BLE001 - startup check reports a readable failure instead of raising
        return False


def _validate_redis_rate_limit(settings: Settings) -> None:
    import os

    raw_workers = os.environ.get("UVICORN_WORKERS")
    if raw_workers is None or not str(raw_workers).strip():
        raw_workers = settings.uvicorn_workers or 1
    try:
        workers = max(1, int(raw_workers))
    except (TypeError, ValueError):
        workers = 1
    if workers > 1:
        if not (settings.redis_url or "").strip():
            _fail(
                "Для UVICORN_WORKERS>1 или *_RATE_LIMIT_BACKEND=redis задайте REDIS_URL "
                "(см. SECURITY.md)."
            )
        if settings.auth_rate_limit_backend != "redis":
            logger.warning(
                "UVICORN_WORKERS=%d, AUTH_RATE_LIMIT_BACKEND=%s — принудительно включён redis",
                workers,
                settings.auth_rate_limit_backend,
            )
            settings.auth_rate_limit_backend = "redis"
        if settings.api_rate_limit_backend != "redis":
            logger.warning(
                "UVICORN_WORKERS=%d, API_RATE_LIMIT_BACKEND=%s — принудительно включён redis",
                workers,
                settings.api_rate_limit_backend,
            )
            settings.api_rate_limit_backend = "redis"
        if not _redis_reachable(settings.redis_url.strip()):
            _fail(
                "Redis недоступен по REDIS_URL при UVICORN_WORKERS>1: лимиты нельзя "
                "считать общими без Redis (см. SECURITY.md)."
            )
        return
    needs_redis = settings.auth_rate_limit_backend == "redis" or settings.api_rate_limit_backend == "redis"
    if needs_redis and not (settings.redis_url or "").strip():
        _fail(
            "Для UVICORN_WORKERS>1 или *_RATE_LIMIT_BACKEND=redis задайте REDIS_URL "
            "(см. SECURITY.md)."
        )


def _validate_admin_bootstrap_password(settings: Settings) -> None:
    """A production panel must not start with the documented default admin password."""
    if (settings.default_admin_password or "").strip().lower() == DEFAULT_ADMIN_PASSWORD:
        _fail(
            "В production нельзя оставлять DEFAULT_ADMIN_PASSWORD по умолчанию (admin). "
            "Задайте надёжный пароль в backend/.env или запустите install.sh — он сгенерирует случайный."
        )


def validate_panel_settings(settings: Settings) -> None:
    if settings.is_production:
        _validate_redis_rate_limit(settings)
        _validate_admin_bootstrap_password(settings)
    if not settings.is_production or not settings.require_production_secrets:
        return
    if settings.secret_key == DEFAULT_SECRET_KEY or len(settings.secret_key) < 32:
        _fail(
            "В production задайте SECRET_KEY (минимум 32 случайных символа). "
            "Пример: openssl rand -hex 32"
        )
    bootstrap_password = (settings.default_admin_password or "").strip()
    if bootstrap_password and bootstrap_password.lower() in _WEAK_ADMIN_PASSWORDS:
        _fail(
            "В production нельзя использовать слабый DEFAULT_ADMIN_PASSWORD при установке. "
            "Задайте надёжный пароль в мастере установки; после входа он хранится только в БД."
        )


_SQLITE_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")


def restrict_sensitive_file_permissions(paths: Iterable[Path]) -> None:
    """Keep secrets (.env, SQLite DBs and their WAL/SHM files) readable by the owner only."""
    for path in paths:
        candidates = [path, *(path.with_name(path.name + suffix) for suffix in _SQLITE_SIDECAR_SUFFIXES)]
        for candidate in candidates:
            try:
                if candidate.is_file() and candidate.stat().st_mode & 0o077:
                    candidate.chmod(0o600)
            except OSError as exc:
                logger.warning("Could not restrict permissions on %s: %s", candidate, exc)


def restrict_backup_dir_permissions(backup_root: Path) -> None:
    """Backup archives contain the panel DB and .env; tighten ones written before this was enforced."""
    if not backup_root.is_dir():
        return
    archives = [path for path in backup_root.glob("adminpanelaz_*") if path.is_file()]
    for path, mode in [(backup_root, 0o700), *((archive, 0o600) for archive in archives)]:
        try:
            if path.stat().st_mode & 0o077:
                path.chmod(mode)
        except OSError as exc:
            logger.warning("Could not restrict permissions on %s: %s", path, exc)


_WEAK_API_KEY_MARKERS = (
    "adminpanelaz",
    "change-me",
    "changeme",
    "password",
    "qwerty",
    "secret",
    "default",
    "example",
    "node-agent",
    "node_agent",
    "node-key",
    "proxy-agent",
    "proxy_agent",
    "0123456789",
)


def api_key_strength_error(api_key: str, *, default_key: str | None = None) -> str | None:
    """Return a human-readable reason when a node/proxy agent key is too weak, else None."""
    value = api_key or ""
    if not value:
        return "ключ не задан"
    if default_key is not None and value == default_key:
        return "используется ключ по умолчанию"
    if len(value) < 24:
        return "нужно минимум 24 символа"
    if len(set(value)) < 8:
        return "слишком мало разных символов"
    lowered = value.lower()
    for marker in _WEAK_API_KEY_MARKERS:
        if marker in lowered:
            return f"содержит предсказуемый фрагмент «{marker}»"
    for size in range(1, len(value) // 2 + 1):
        if len(value) % size == 0 and value == value[:size] * (len(value) // size):
            return "состоит из повтора короткой строки"
    return None


def validate_node_agent_key(api_key: str, *, production: bool) -> None:
    if not production:
        return
    problem = api_key_strength_error(api_key, default_key=DEFAULT_NODE_AGENT_KEY)
    if problem:
        _fail(
            "В production задайте NODE_AGENT_API_KEY (минимум 24 случайных символа): "
            f"{problem}. Пример: openssl rand -hex 32"
        )
