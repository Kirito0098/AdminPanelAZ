"""mTLS certificate provisioning on a node agent (write files, env, optional restart)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.services.atomic_file import atomic_write_bytes, atomic_write_text
from app.services.node_agent_env import node_agent_env_lock, node_agent_env_targets
from app.services.node_update import resolve_repo_root, schedule_agent_restart

_DIR_MODE = 0o700
_KEY_MODE = 0o600
_CERT_MODE = 0o644

_MIN_PEM_LEN = 64
_CERT_MARKER_PAIRS = (("BEGIN CERTIFICATE", "END CERTIFICATE"),)
_KEY_MARKER_PAIRS = (
    ("BEGIN RSA PRIVATE KEY", "END RSA PRIVATE KEY"),
    ("BEGIN PRIVATE KEY", "END PRIVATE KEY"),
    ("BEGIN EC PRIVATE KEY", "END EC PRIVATE KEY"),
)


def _mtls_paths() -> dict[str, Path]:
    settings = get_settings()
    return {
        "ca_cert": Path(
            os.environ.get("NODE_AGENT_MTLS_CA_CERT", settings.node_agent_mtls_ca_cert)
        ),
        "server_cert": Path(
            os.environ.get(
                "NODE_AGENT_MTLS_SERVER_CERT", settings.node_agent_mtls_dir / "agent.crt"
            )
        ),
        "server_key": Path(
            os.environ.get(
                "NODE_AGENT_MTLS_SERVER_KEY", settings.node_agent_mtls_dir / "agent.key"
            )
        ),
    }


def _validate_pem(name: str, content: str, *, marker_pairs: tuple[tuple[str, str], ...]) -> None:
    text = (content or "").strip()
    if len(text) < _MIN_PEM_LEN:
        raise ValueError(f"{name}: PEM слишком короткий")
    if any(begin in text and end in text for begin, end in marker_pairs):
        return
    expected = " или ".join(f"{begin!r}" for begin, _ in marker_pairs)
    raise ValueError(f"{name}: ожидается PEM с маркером {expected}")


def validate_mtls_bundle(ca_pem: str, agent_cert_pem: str, agent_key_pem: str) -> None:
    _validate_pem("ca_pem", ca_pem, marker_pairs=_CERT_MARKER_PAIRS)
    _validate_pem("agent_cert_pem", agent_cert_pem, marker_pairs=_CERT_MARKER_PAIRS)
    _validate_pem("agent_key_pem", agent_key_pem, marker_pairs=_KEY_MARKER_PAIRS)


def _write_pem(path: Path, content: str, *, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, _DIR_MODE)
    atomic_write_bytes(path, (content.strip() + "\n").encode("utf-8"))
    os.chmod(path, mode)


def persist_mtls_files(ca_pem: str, agent_cert_pem: str, agent_key_pem: str) -> dict[str, str]:
    """Write CA, server cert, and server key to NODE_AGENT_MTLS_* paths."""
    validate_mtls_bundle(ca_pem, agent_cert_pem, agent_key_pem)
    paths = _mtls_paths()
    _write_pem(paths["ca_cert"], ca_pem, mode=_CERT_MODE)
    _write_pem(paths["server_cert"], agent_cert_pem, mode=_CERT_MODE)
    _write_pem(paths["server_key"], agent_key_pem, mode=_KEY_MODE)
    return {key: str(path) for key, path in paths.items()}


def _env_set_line(key: str, value: str) -> str:
    return f"{key}={value}"


def _write_env_updates(env_file: Path, updates: dict[str, str]) -> None:
    with node_agent_env_lock(env_file):
        lines: list[str] = []
        if env_file.is_file():
            lines = env_file.read_text(encoding="utf-8").splitlines()

        result: list[str] = []
        seen: set[str] = set()
        key_pattern = re.compile(r"^([A-Z0-9_]+)=")

        for line in lines:
            match = key_pattern.match(line)
            if match and match.group(1) in updates:
                key = match.group(1)
                result.append(_env_set_line(key, updates[key]))
                seen.add(key)
            else:
                result.append(line)

        for key, value in updates.items():
            if key not in seen:
                result.append(_env_set_line(key, value))

        atomic_write_text(env_file, "\n".join(result) + "\n")


def persist_node_agent_env_mtls(paths: dict[str, str]) -> None:
    """Enable mTLS in node_agent.env and persist cert paths."""
    updates = {
        "NODE_AGENT_MTLS_ENABLED": "true",
        "NODE_AGENT_MTLS_CA_CERT": paths["ca_cert"],
        "NODE_AGENT_MTLS_SERVER_CERT": paths["server_cert"],
        "NODE_AGENT_MTLS_SERVER_KEY": paths["server_key"],
    }

    for env_file in node_agent_env_targets():
        _write_env_updates(env_file, updates)


def persist_node_agent_env_mtls_disabled() -> None:
    """Disable mTLS in node_agent.env and keep the certificate path values for a later re-enable."""
    updates = {"NODE_AGENT_MTLS_ENABLED": "false"}
    for env_file in node_agent_env_targets():
        _write_env_updates(env_file, updates)


def disable_mtls_provision(
    *,
    restart: bool = True,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Switch the node agent back to plain HTTP and optionally schedule its restart."""
    persist_node_agent_env_mtls_disabled()
    restart_result: dict[str, Any] | None = None
    if restart:
        root = repo_root or resolve_repo_root()
        if root is None:
            restart_result = {
                "method": "none",
                "success": False,
                "output": "",
                "error": "Репозиторий node agent не найден для перезапуска",
            }
        else:
            schedule_agent_restart(root)
            restart_result = {
                "method": "scheduled",
                "success": True,
                "output": "",
                "error": None,
            }
    success = restart_result is None or restart_result.get("success", False)
    message = "mTLS отключён в node_agent.env"
    if restart_result is not None and not restart_result.get("success"):
        message += f", перезапуск не выполнен: {restart_result.get('error', 'ошибка')}"
    elif restart_result is not None:
        message += ", перезапуск запланирован"
    return {
        "success": success,
        "message": message,
        "mtls_enabled": False,
        "restart": restart_result,
    }


def provision_mtls(
    *,
    ca_pem: str,
    agent_cert_pem: str,
    agent_key_pem: str,
    restart: bool = True,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Persist mTLS materials, update env, and optionally restart the node agent."""
    paths = persist_mtls_files(ca_pem, agent_cert_pem, agent_key_pem)
    persist_node_agent_env_mtls(paths)

    restart_result: dict[str, Any] | None = None
    if restart:
        root = repo_root or resolve_repo_root()
        if root is None:
            restart_result = {
                "method": "none",
                "success": False,
                "output": "",
                "error": "Репозиторий node agent не найден для перезапуска",
            }
        else:
            schedule_agent_restart(root)
            restart_result = {
                "method": "scheduled",
                "success": True,
                "output": "",
                "error": None,
            }

    success = restart_result is None or restart_result.get("success", False)
    message = "mTLS материалы записаны"
    if restart_result is not None:
        if restart_result.get("success"):
            method = restart_result.get("method", "unknown")
            if method == "scheduled":
                message += ", перезапуск запланирован"
            else:
                message += f", перезапуск ({method})"
        else:
            message += f", перезапуск не выполнен: {restart_result.get('error', 'ошибка')}"

    return {
        "success": success,
        "message": message,
        "mtls_enabled": True,
        "paths": paths,
        "restart": restart_result,
    }
