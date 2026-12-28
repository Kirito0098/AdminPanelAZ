"""Read/write .env values (ported from AdminAntizapret env_file.py)."""

import fcntl
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.config import get_settings
from app.services.atomic_file import atomic_write_text

_BACKEND_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class EnvFileService:
    def __init__(self, env_file_path: Path | str):
        self.env_file_path = Path(env_file_path)

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        """Serialize read-modify-write across workers so concurrent saves don't drop each other's keys."""
        target = self.env_file_path.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(target.with_name(f"{target.name}.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def set_env_value(self, key: str, value: str) -> None:
        with self._exclusive():
            self._set_env_value(key, value)

    def _set_env_value(self, key: str, value: str) -> None:
        if not _ENV_KEY_RE.match(key or ""):
            raise ValueError("Некорректное имя ключа .env")
        if "\n" in value or "\r" in value:
            raise ValueError("Перевод строки в значении .env недопустим")
        env_path = self.env_file_path
        lines: list[str] = []
        if env_path.exists():
            lines = env_path.read_text(encoding="utf-8").splitlines(keepends=True)

        updated = False
        new_lines: list[str] = []
        for line in lines:
            if line.startswith(f"{key}="):
                new_lines.append(f"{key}={value}\n")
                updated = True
            else:
                new_lines.append(line if line.endswith("\n") else line + "\n")

        if not updated:
            new_lines.append(f"{key}={value}\n")

        atomic_write_text(env_path, "".join(new_lines))

    def remove_env_key(self, key: str) -> None:
        """Drop ``KEY=…`` lines from ``.env`` (no-op if file/key missing)."""
        with self._exclusive():
            self._remove_env_key(key)

    def _remove_env_key(self, key: str) -> None:
        env_path = self.env_file_path
        if not env_path.exists():
            return
        lines = env_path.read_text(encoding="utf-8").splitlines(keepends=True)
        new_lines = [line for line in lines if not line.startswith(f"{key}=")]
        if len(new_lines) == len(lines):
            return
        atomic_write_text(env_path, "".join(new_lines))

    def get_env_value(self, key: str, default: str = "") -> str:
        env_path = self.env_file_path
        found = False
        value = ""
        if env_path.exists():
            for raw in env_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith(f"{key}="):
                    value = line.split("=", 1)[1].strip()
                    found = True
        if found:
            return value
        return os.getenv(key, default)

    def env_key_defined_in_file(self, key: str) -> bool:
        env_path = self.env_file_path
        if not env_path.exists():
            return False
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith(f"{key}="):
                return True
        return False


def adopt_env_file_settings(prefixes: tuple[str, ...], env_file: Path | None = None) -> None:
    """Take settings another panel process wrote to ``.env``: ``os.environ`` keeps the start-up values."""
    path = env_file or _BACKEND_ENV_FILE
    if not path.is_file():
        return
    changed = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        key, separator, value = raw.strip().partition("=")
        if separator and key.startswith(prefixes) and os.environ.get(key) != value.strip():
            os.environ[key] = value.strip()
            changed = True
    if changed:
        get_settings.cache_clear()


RETENTION_ENV_PREFIXES = (
    "RETENTION_",
    "TRAFFIC_SAMPLE_RETENTION_DAYS",
    "TRAFFIC_SESSION_RETENTION_DAYS",
    "ACTION_LOG_RETENTION_DAYS",
    "RESOURCE_METRICS_RETENTION_DAYS",
    "PANEL_RESOURCE_METRICS_RETENTION_DAYS",
)
CIDR_SCHEDULE_ENV_PREFIXES = ("CIDR_DB_REFRESH_",)
