"""Parts of a panel backup that describe the server: its ``.env`` keys, node certificates, DDNS."""

from __future__ import annotations

import os
import re
from pathlib import Path

from app.config import get_settings
from app.services.atomic_file import atomic_write_bytes
from app.services.ddns_settings import ddns_config_path

# Ports, domain, publishing and paths belong to the server, not to the panel data: nginx and systemd of
# this server already match the current values. Everything else, SECRET_KEY included, comes from the archive.
SERVER_ENV_KEYS = frozenset(
    {
        "ACCESS_PATH",
        "ADMIN_PANEL_AZ_SERVICE_NAME",
        "ANTIZAPRET_PATH",
        "API_RATE_LIMIT_BACKEND",
        "AUTH_RATE_LIMIT_BACKEND",
        "BACKEND_HOST",
        "BACKEND_PORT",
        "BACKUP_ROOT",
        "BEHIND_NGINX",
        "CIDR_DATABASE_URL",
        "CIDR_LIST_DIR",
        "CLOUDFLARE_ORIGIN_LOCK",
        "CLOUDFLARE_PROXY_ENABLED",
        "CORS_ORIGINS",
        "DATABASE_URL",
        "DOMAIN",
        "ENFORCE_HTTPS",
        "FORWARDED_ALLOW_IPS",
        "HTTPS_PUBLIC_PORT",
        "HTTP_ACME_PORT",
        "PUBLISH_MODE",
        "REDIS_URL",
        "REFRESH_TOKEN_COOKIE_SECURE",
        "SSL_CERT",
        "SSL_KEY",
        "TRUSTED_PROXY_IPS",
        "USE_HTTPS",
        "UVICORN_WORKERS",
    }
)
MTLS_PREFIX = "server/mtls/"
DDNS_MEMBER = "server/ddns.env"
_MTLS_FILE = re.compile(r"(?:(?:ca|panel)|nodes/\d{1,18}/agent)\.(?:crt|key)")


def default_server_file_paths() -> dict[str, Path]:
    """``BackupManager`` arguments for this installation."""
    return {"mtls_dir": Path(get_settings().node_agent_mtls_dir), "ddns_config": ddns_config_path()}


def _env_key(line: str) -> str | None:
    if line.lstrip().startswith("#") or "=" not in line:
        return None
    return line.split("=", 1)[0].strip()


def _server_values(text: str) -> dict[str, str]:
    return {
        key: line.split("=", 1)[1].strip().strip("\"'")
        for line in text.splitlines()
        if (key := _env_key(line)) in SERVER_ENV_KEYS
    }


def keep_server_env(archived: bytes, current: bytes | None) -> bytes:
    """The archived ``.env`` with this server's own keys; without a current file it is taken whole."""
    if current is None:
        return archived
    lines = [line for line in archived.decode("utf-8").splitlines() if _env_key(line) not in SERVER_ENV_KEYS]
    lines += [line for line in current.decode("utf-8").splitlines() if _env_key(line) in SERVER_ENV_KEYS]
    return ("\n".join(lines) + "\n").encode("utf-8")


def server_env_differences(archived: bytes, current: bytes | None) -> list[str]:
    """Names of the server keys whose archived value was not used."""
    if current is None:
        return []
    old, new = _server_values(archived.decode("utf-8")), _server_values(current.decode("utf-8"))
    return [key for key in sorted(old.keys() | new.keys()) if old.get(key, "") != new.get(key, "")]


def collect_server_files(mtls_dir: Path | None, ddns_config: Path | None) -> dict[str, Path]:
    """Archive member name -> file. The local agent's own certificate in the root of the directory stays out."""
    files: dict[str, Path] = {}
    if mtls_dir is not None and mtls_dir.is_dir():
        for path in sorted(mtls_dir.rglob("*")):
            relative = path.relative_to(mtls_dir).as_posix()
            if _MTLS_FILE.fullmatch(relative) and path.is_file():
                files[f"{MTLS_PREFIX}{relative}"] = path
    if ddns_config is not None and ddns_config.is_file():
        files[DDNS_MEMBER] = ddns_config
    return files


def is_server_file_member(name: str) -> bool:
    return name == DDNS_MEMBER or (
        name.startswith(MTLS_PREFIX) and _MTLS_FILE.fullmatch(name[len(MTLS_PREFIX) :]) is not None
    )


def _write_new(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write_bytes(path, data)
    os.chmod(path, 0o644 if path.suffix == ".crt" else 0o600)


def restore_server_files(files: dict[str, bytes], mtls_dir: Path | None, ddns_config: Path | None) -> list[str]:
    """Put back certificates and DDNS only where the server has none; returns warnings."""
    warnings: list[str] = []
    mtls = {name[len(MTLS_PREFIX) :]: data for name, data in files.items() if name.startswith(MTLS_PREFIX)}
    if mtls and mtls_dir is not None:
        ca = mtls_dir / "ca.crt"
        try:
            if not any((mtls_dir / name).exists() for name in ("ca.crt", "ca.key", "panel.crt", "panel.key")):
                for name, data in mtls.items():
                    _write_new(mtls_dir / name, data)
            elif "ca.crt" in mtls and (not ca.is_file() or ca.read_bytes() != mtls["ca.crt"]):
                warnings.append(
                    f"На сервере уже есть свои сертификаты связи с узлами ({mtls_dir}), сертификаты из архива не "
                    "применены. Узлы с mTLS из архива могут быть недоступны"
                )
        except OSError as exc:
            warnings.append(f"Сертификаты связи с узлами не восстановлены: {exc}")
    ddns = files.get(DDNS_MEMBER)
    if ddns is not None and ddns_config is not None and not ddns_config.exists():
        try:
            _write_new(ddns_config, ddns)
            warnings.append(
                "Настройки DDNS взяты из архива. Проверьте их и включите обновление адреса в «Сеть и HTTPS»"
            )
        except OSError as exc:
            warnings.append(f"Настройки DDNS не восстановлены: {exc}")
    return warnings
