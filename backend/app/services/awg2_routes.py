"""AZ-AWG2: refresh of client ``AllowedIPs`` after the AntiZapret CIDR list changes.

The overlay (``/opt/antizapret-awg``) bakes the split-tunnel route list into a
client profile only when the client is created (``client-awg.sh add``), and its
``regen-all`` deliberately keeps keys, client IP and peers untouched.  Neither
``doall.sh ips`` nor ``client.sh 7`` looks at the overlay, so existing AWG 2.0
profiles keep the CIDR list from their creation day.

This module rewrites just the ``AllowedIPs`` line from ``/etc/wireguard/ips``
(+ ``services.env``: ``AZ_SUBNET`` / ``AZ_DNS``), exactly like
``client-awg.sh`` builds it on ``add``, keeps every other byte of the profile
(keys, address, obfuscation, comments, line endings) and re-exports the
``.vpn`` / QR artefacts with the overlay ``awg-export.py``.
"""

from __future__ import annotations

import fcntl
import ipaddress
import logging
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.services import awg2
from app.services.shared_helpers import read_kv_file

logger = logging.getLogger(__name__)

AWG2_IPS_FILE = Path(os.environ.get("AWG2_IPS_FILE", "/etc/wireguard/ips"))
ROUTES_BACKUP_SUFFIX = ".routes.bak"
_ALLOWED_IPS_RE = re.compile(r"^\s*AllowedIPs\s*=\s*(.*)$", re.IGNORECASE)
_EXPORT_SCRIPT_NAMES = ("awg-export.py", "bin/awg-export.py")


def parse_cidr_list(text: str | None) -> list[str]:
    """Comma/newline separated CIDR text → ordered list without blanks and duplicates."""
    tokens: list[str] = []
    for raw in str(text or "").replace("\n", ",").split(","):
        token = raw.strip()
        if token and token not in tokens:
            tokens.append(token)
    return tokens


def _is_ip_network(value: str) -> bool:
    try:
        ipaddress.ip_network(value, strict=False)
    except ValueError:
        return False
    return True


def read_ips_file(path: Path = AWG2_IPS_FILE) -> list[str]:
    """Routes of the AntiZapret CIDR list as ``client-awg.sh`` reads them."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError as exc:
        raise ValueError(f"Не найден список CIDR {path}") from exc
    values = parse_cidr_list(text)
    invalid = [value for value in values if not _is_ip_network(value)]
    if invalid:
        raise ValueError(f"Некорректные CIDR в {path}: {', '.join(invalid[:5])}")
    if not values:
        raise ValueError(f"Пустой список CIDR в {path}")
    return values


def route_prefixes(services_env: dict[str, str], ips: Sequence[str]) -> list[str]:
    """Client ``AllowedIPs`` prefix: server subnet, DNS, then the CIDR list."""
    subnet = (services_env.get("AZ_SUBNET") or "10.29.8").strip().rstrip(".")
    dns = (services_env.get("AZ_DNS") or f"{subnet}.1").strip()
    routes: list[str] = []
    for candidate in (f"{subnet}.0/24", f"{dns}/32", *ips):
        value = str(candidate).strip()
        if value and _is_ip_network(value) and value not in routes:
            routes.append(value)
    return routes


def rewrite_allowedips(
    conf_text: str, routes: Sequence[str]
) -> tuple[str, list[str], list[str], bool]:
    """Replace the profile's ``AllowedIPs`` line; every other byte stays as-is.

    Returns ``(new_text, added, removed, changed)``.  Raises ``ValueError`` when
    the profile has no ``AllowedIPs`` line (never write such a profile).
    """
    target: list[str] = []
    for route in routes:
        value = str(route).strip()
        if value and value not in target:
            target.append(value)
    lines = conf_text.splitlines(keepends=True)
    index: int | None = None
    current: list[str] = []
    for position, line in enumerate(lines):
        if _ALLOWED_IPS_RE.match(line.rstrip("\r\n")):
            index = position
            current = parse_cidr_list(_ALLOWED_IPS_RE.match(line.rstrip("\r\n")).group(1))
            break
    if index is None:
        raise ValueError("в профиле нет строки AllowedIPs")
    added = [route for route in target if route not in current]
    removed = [route for route in current if route not in target]
    if not added and not removed and current == target:
        return conf_text, [], [], False
    original = lines[index]
    ending = "\r\n" if original.endswith("\r\n") else "\n" if original.endswith("\n") else ""
    lines[index] = "AllowedIPs = " + ", ".join(target) + ending
    return "".join(lines), added, removed, True


def _write_conf_atomic(conf: Path, text: str) -> None:
    """Write via a sibling temp file, keeping a ``.routes.bak`` of the previous version."""
    shutil.copy2(conf, conf.with_name(conf.name + ROUTES_BACKUP_SUFFIX))
    temp = conf.with_name(conf.name + ".tmp")
    try:
        temp.write_text(text, encoding="utf-8")
        os.chmod(temp, conf.stat().st_mode & 0o7777)
        os.replace(temp, conf)
    finally:
        if temp.exists():
            temp.unlink()


@contextmanager
def _client_lock() -> Iterator[None]:
    """Same lock as ``awg-client add/del/regen-all`` so peers and profiles don't race."""
    try:
        awg2.AWG2_CLIENT_LOCK.parent.mkdir(parents=True, exist_ok=True)
        handle = open(awg2.AWG2_CLIENT_LOCK, "a+", encoding="utf-8")
    except OSError:
        logger.warning("awg2 routes: cannot open client lock, continuing unlocked", exc_info=True)
        yield
        return
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(handle, fcntl.LOCK_UN)
        finally:
            handle.close()


def _export_script() -> Path | None:
    for relative in _EXPORT_SCRIPT_NAMES:
        candidate = awg2.AWG2_OVERLAY_DIR / relative
        if candidate.is_file():
            return candidate
    return None


def _export_artifacts(conf: Path, tunnel: str, name: str) -> str:
    """Re-export ``.vpn`` / QR / ``-vpnuri.txt`` after the profile changed."""
    script = _export_script()
    if script is None:
        raise RuntimeError("не найден awg-export.py в overlay AZ-AWG2")
    python = shutil.which("python3") or sys.executable
    completed = subprocess.run(
        [
            python,
            str(script),
            str(conf),
            "--name",
            f"{tunnel}-{name}",
            "--outdir",
            str(conf.parent),
            "--all",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout or "awg-export.py failed").strip()
        raise RuntimeError(message)
    return (completed.stdout or "").strip()


def _require_installed() -> None:
    if not awg2.is_awg2_installed():
        raise awg2.Awg2NotInstalledError(
            "AZ-AWG2 не установлен на узле. Установите: " + awg2.AWG2_INSTALL_CMD
        )


def _client_name(conf: Path, tunnel: str) -> str:
    prefix = f"{tunnel}-"
    suffix = "-am.conf"
    name = conf.name
    if name.startswith(prefix):
        name = name[len(prefix) :]
    if name.endswith(suffix):
        name = name[: -len(suffix)]
    return name


def refresh_client_routes(
    *,
    dry_run: bool = False,
    only: Sequence[str] | None = None,
    tunnel: str = "antizapret",
) -> dict[str, Any]:
    """Rewrite ``AllowedIPs`` of every split-tunnel AWG 2.0 profile from current CIDR.

    ``dry_run`` only reports the diff.  ``only`` limits the run to the named
    clients.  The ``vpn`` tunnel is a full-tunnel profile and is never touched.
    Any per-profile failure is reported in ``clients[*].error`` instead of
    aborting the rest of the run.
    """
    _require_installed()
    if tunnel == "vpn":
        raise ValueError("Профили полного туннеля (vpn) не пересчитываются")
    services_env = read_kv_file(awg2.AWG2_SERVICES_ENV)
    routes = route_prefixes(services_env, read_ips_file(AWG2_IPS_FILE))
    selected = {str(item).strip() for item in (only or []) if str(item).strip()}
    clients: list[dict[str, Any]] = []
    summary = {"total": 0, "updated": 0, "unchanged": 0, "failed": 0, "routes": len(routes)}
    tunnel_dir = awg2.AWG2_CLIENT_DIR / tunnel
    with _client_lock():
        for conf in sorted(tunnel_dir.glob(f"{tunnel}-*-am.conf")):
            name = _client_name(conf, tunnel)
            if selected and name not in selected:
                continue
            summary["total"] += 1
            entry: dict[str, Any] = {
                "name": name,
                "tunnel": tunnel,
                "path": str(conf),
                "changed": False,
                "added": [],
                "removed": [],
                "exported": False,
                "error": None,
            }
            try:
                updated_text, added, removed, changed = rewrite_allowedips(
                    conf.read_text(encoding="utf-8"), routes
                )
                entry.update(added=added, removed=removed, changed=changed)
                if changed and not dry_run:
                    _write_conf_atomic(conf, updated_text)
                    _export_artifacts(conf, tunnel, name)
                    entry["exported"] = True
            except Exception as exc:  # noqa: BLE001 - one bad profile must not stop the rest
                logger.warning("awg2 routes: %s: %s", conf, exc)
                entry["error"] = str(exc)
                summary["failed"] += 1
            else:
                if entry["changed"]:
                    summary["updated"] += 1
                else:
                    summary["unchanged"] += 1
            clients.append(entry)
    return {
        "dry_run": bool(dry_run),
        "routes": routes,
        "clients": clients,
        "summary": summary,
    }
