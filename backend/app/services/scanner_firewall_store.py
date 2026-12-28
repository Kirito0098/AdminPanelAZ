"""Persistent scanner bans + server-level ipset/iptables blocking (ported from AdminAntizapret)."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.services.shared_helpers import env_bool as _env_bool

logger = logging.getLogger(__name__)

DEFAULT_DATA_VERSION = 2
DEFAULT_STRIKES_FOR_YEAR = 5
DEFAULT_YEAR_BAN_SECONDS = 365 * 24 * 3600
DEFAULT_UNBAN_GRACE_SECONDS = 1800
IPSET_V4 = "aa_scanner_v4"
IPSET_V6 = "aa_scanner_v6"
# (ipset name, ipset family, iptables tool)
FIREWALL_FAMILIES = ((IPSET_V4, "inet", "iptables"), (IPSET_V6, "inet6", "ip6tables"))
# ``timeout 0`` lets each entry carry its own timeout; without it ``ipset add ... timeout`` fails.
_SET_OPTIONS = ("hashsize", "4096", "maxelem", "65536", "timeout", "0")

Runner = Callable[[list[str], float], subprocess.CompletedProcess]
Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def _default_runner(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def _drop_rule(tool: str, action: str, ipset_name: str) -> list[str]:
    return [tool, action, "INPUT", "-m", "set", "--match-set", ipset_name, "src", "-j", "DROP"]


def _header_has_timeout(listing: str) -> bool:
    return re.search(r"\btimeout\b", listing) is not None


def cloudflare_networks() -> list[Network]:
    """Cloudflare edge ranges from the nginx realip snippet the panel maintains."""
    path = Path(os.environ.get("NGINX_SNIPPETS_DIR", "/etc/nginx/snippets")) / "cloudflare-realip.conf"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    networks: list[Network] = []
    for match in re.finditer(r"^\s*set_real_ip_from\s+([^;\s]+)\s*;", text, re.MULTILINE):
        try:
            networks.append(ipaddress.ip_network(match.group(1), strict=False))
        except ValueError:
            continue
    return networks


def _trusted_proxy_ips() -> set[str]:
    from app.config import get_settings

    return set(get_settings().trusted_proxy_ip_list)


def check_scanner_firewall(*, run_cmd: Runner | None = None) -> list[str]:
    """Problems that keep scanner bans out of the firewall; empty when bans can be applied."""
    run = run_cmd or _default_runner
    issues: list[str] = []
    for ipset_name, _family, tool in FIREWALL_FAMILIES:
        listing = run(["ipset", "list", "-t", ipset_name], 10.0)
        if listing.returncode != 0:
            issues.append(f"набор {ipset_name} не создан")
        elif not _header_has_timeout(listing.stdout or ""):
            issues.append(f"набор {ipset_name} создан без поддержки timeout — баны в него не добавляются")
        if run(_drop_rule(tool, "-C", ipset_name), 10.0).returncode != 0:
            issues.append(f"нет правила {tool} INPUT DROP для {ipset_name}")
    return issues


def _env_int(name: str, default: int, *, minimum: int = 1, maximum: int = 10**9) -> int:
    raw = (os.getenv(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


class ScannerFirewallStore:
    def __init__(
        self,
        data_path: Path | str | None = None,
        *,
        strikes_for_year: int | None = None,
        year_ban_seconds: int | None = None,
        firewall_enabled: bool | None = None,
        dry_run: bool | None = None,
        runner: Runner | None = None,
        excluded_networks: Callable[[], list[Network]] | None = None,
    ) -> None:
        root = Path(__file__).resolve().parents[2]
        default_path = root / "data" / "scanner_blocks.json"
        self.data_path = Path(data_path or os.getenv("SCANNER_BLOCKS_FILE", str(default_path)))
        self.strikes_for_year = strikes_for_year or _env_int(
            "IP_SCANNER_STRIKES_FOR_YEAR_BAN", DEFAULT_STRIKES_FOR_YEAR, minimum=1, maximum=100
        )
        self.year_ban_seconds = year_ban_seconds or _env_int(
            "IP_SCANNER_YEAR_BAN_SECONDS", DEFAULT_YEAR_BAN_SECONDS, minimum=3600, maximum=10 * 365 * 86400
        )
        self.firewall_enabled = (
            firewall_enabled if firewall_enabled is not None else _env_bool("IP_SCANNER_FIREWALL_ENABLED", True)
        )
        self.dry_run = dry_run if dry_run is not None else _env_bool("IP_SCANNER_FIREWALL_DRY_RUN", False)
        self.unban_grace_seconds = _env_int(
            "IP_SCANNER_UNBAN_GRACE_SECONDS", DEFAULT_UNBAN_GRACE_SECONDS, minimum=60, maximum=86400
        )
        self._runner = runner or _default_runner
        self._excluded_networks = excluded_networks or cloudflare_networks
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {"version": DEFAULT_DATA_VERSION, "entries": {}}
        self._lock_depth = 0
        self._file_version: tuple[int, int] | None = None
        self._load()

    def _disk_version(self) -> tuple[int, int] | None:
        try:
            info = self.data_path.stat()
        except OSError:
            return None
        return info.st_ino, info.st_mtime_ns

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Take the lock and pick up changes of another process: the recovery script lifts bans in this file."""
        with self._lock:
            if self._lock_depth == 0 and self._disk_version() != self._file_version:
                self._load()
            self._lock_depth += 1
            try:
                yield
            finally:
                self._lock_depth -= 1

    def _load(self) -> None:
        self.data_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.data_path.exists():
            self._save_unlocked()
            return
        self._file_version = self._disk_version()
        try:
            raw = json.loads(self.data_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Не удалось прочитать %s: %s", self.data_path, exc)
            return
        if isinstance(raw, dict) and isinstance(raw.get("entries"), dict):
            self._data = raw
            if "version" not in self._data:
                self._data["version"] = DEFAULT_DATA_VERSION

    def _save_unlocked(self) -> None:
        self.data_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._data, ensure_ascii=False, indent=2, sort_keys=True)
        fd, temp_path = tempfile.mkstemp(
            prefix=f".{self.data_path.name}.",
            dir=str(self.data_path.parent),
            text=True,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.data_path)
            self._file_version = self._disk_version()
        finally:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass

    def _save(self) -> None:
        with self._lock:
            self._save_unlocked()

    def _entry(self, ip: str) -> dict[str, Any]:
        entries = self._data.setdefault("entries", {})
        record = entries.get(ip)
        if not isinstance(record, dict):
            record = {
                "ip": ip,
                "strikes": 0,
                "ban_until": 0.0,
                "long_term": False,
                "recent_attempts": [],
                "ip_blocked_since": None,
                "unban_grace_until": 0.0,
                "events": [],
            }
            entries[ip] = record
        return record

    def is_in_unban_grace(self, ip: str, *, now: float | None = None) -> bool:
        now = now or time.time()
        with self._locked():
            record = (self._data.get("entries") or {}).get(ip)
            if not isinstance(record, dict):
                return False
            grace_until = float(record.get("unban_grace_until") or 0)
            return grace_until > now

    def _can_apply_firewall_ban(self, ip: str, *, now: float | None = None) -> bool:
        return not self.is_in_unban_grace(ip, now=now)

    def _run_command(self, args: list[str]) -> tuple[bool, str]:
        """``(ok, stdout)`` on success, ``(False, error)`` otherwise."""
        try:
            result = self._runner(args, 15.0)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        if result.returncode == 0:
            return True, result.stdout or ""
        return False, (result.stderr or result.stdout or "").strip()

    def _ip_version(self, ip: str) -> int:
        return 6 if ":" in ip else 4

    def _ipset_name(self, ip: str) -> str:
        return IPSET_V6 if self._ip_version(ip) == 6 else IPSET_V4

    def ensure_firewall_infrastructure(self) -> bool:
        if not self.firewall_enabled or self.dry_run:
            return True
        ready = False
        for ipset_name, family, tool in FIREWALL_FAMILIES:
            ok, err = self._ensure_set(ipset_name, family)
            if ok:
                ok, err = self._ensure_drop_rule(tool, ipset_name)
            if not ok:
                logger.warning("scanner firewall %s: %s", ipset_name, err)
            ready = ready or ok
        return ready

    def _ensure_set(self, ipset_name: str, family: str) -> tuple[bool, str]:
        listed, listing = self._run_command(["ipset", "list", "-t", ipset_name])
        if listed and _header_has_timeout(listing):
            return True, ""
        create = ["ipset", "create", ipset_name, "hash:ip", "family", family, *_SET_OPTIONS]
        if not listed:
            return self._run_command([*create, "-exist"])
        # Sets from older panel versions lack timeout support; swap keeps the iptables rule attached.
        staging = f"{ipset_name}_tmp"
        self._run_command(["ipset", "destroy", staging])
        ok, err = self._run_command(["ipset", "create", staging, *create[3:]])
        if ok:
            ok, err = self._run_command(["ipset", "swap", staging, ipset_name])
        self._run_command(["ipset", "destroy", staging])
        return ok, err

    def _ensure_drop_rule(self, tool: str, ipset_name: str) -> tuple[bool, str]:
        if self._run_command(_drop_rule(tool, "-C", ipset_name))[0]:
            return True, ""
        return self._run_command(_drop_rule(tool, "-I", ipset_name))

    def _firewall_eligible(self, ip: str) -> bool:
        """Only public peers are dropped; proxies, VPN and local addresses stay banned in the panel only."""
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if not address.is_global or address.is_multicast or ip in _trusted_proxy_ips():
            return False
        return not any(address.version == net.version and address in net for net in self._excluded_networks())

    def _firewall_add(self, ip: str, timeout_seconds: int) -> bool:
        if not self.firewall_enabled or not self._firewall_eligible(ip):
            return False
        if self.dry_run:
            logger.info("scanner firewall dry-run add %s timeout=%s", ip, timeout_seconds)
            return True
        self.ensure_firewall_infrastructure()
        ipset_name = self._ipset_name(ip)
        args = ["ipset", "add", ipset_name, ip, "-exist"]
        if timeout_seconds > 0:
            args.extend(["timeout", str(int(timeout_seconds))])
        ok, err = self._run_command(args)
        if not ok:
            logger.warning("ipset add failed for %s: %s", ip, err)
        return ok

    def _firewall_remove(self, ip: str) -> None:
        if not self.firewall_enabled or self.dry_run:
            return
        ipset_name = self._ipset_name(ip)
        self._run_command(["ipset", "del", ipset_name, ip, "-exist"])

    def sync_firewall_from_store(self) -> None:
        if not self.firewall_enabled:
            return
        now = time.time()
        with self._locked():
            entries = dict(self._data.get("entries") or {})
        self.ensure_firewall_infrastructure()
        for ip, record in entries.items():
            if not isinstance(record, dict):
                continue
            ban_until = float(record.get("ban_until") or 0)
            if ban_until <= now:
                continue
            if record.get("panel_only"):
                continue
            timeout = max(1, int(ban_until - now))
            self._firewall_add(ip, timeout)

    def is_banned(self, ip: str, *, now: float | None = None) -> bool:
        now = now or time.time()
        with self._locked():
            record = (self._data.get("entries") or {}).get(ip)
            if not isinstance(record, dict):
                return False
            ban_until = float(record.get("ban_until") or 0)
            if ban_until > now:
                return True
            if ban_until > 0:
                record["ban_until"] = 0.0
                self._firewall_remove(ip)
                self._save_unlocked()
            return False

    def get_ban_until(self, ip: str) -> float:
        with self._locked():
            record = (self._data.get("entries") or {}).get(ip)
            if not isinstance(record, dict):
                return 0.0
            return float(record.get("ban_until") or 0)

    def prune_attempts(self, ip: str, window_seconds: int, *, now: float | None = None) -> list[float]:
        now = now or time.time()
        cutoff = now - window_seconds
        with self._locked():
            record = self._entry(ip)
            attempts = [float(ts) for ts in (record.get("recent_attempts") or []) if float(ts) >= cutoff]
            record["recent_attempts"] = attempts
            return attempts

    def record_attempt(self, ip: str, window_seconds: int, *, now: float | None = None) -> int:
        now = now or time.time()
        with self._locked():
            attempts = self.prune_attempts(ip, window_seconds, now=now)
            record = self._entry(ip)
            attempts.append(now)
            record["recent_attempts"] = attempts
            self._save_unlocked()
            return len(attempts)

    def touch_ip_blocked(self, ip: str, *, max_gap_seconds: float, now: float | None = None) -> float:
        """Return when the current stay on the denial page began; a pause over the gap starts a new one."""
        now = now or time.time()
        with self._locked():
            record = self._entry(ip)
            since = record.get("ip_blocked_since")
            last_seen = float(record.get("ip_blocked_last_seen") or 0)
            # Kept in memory between saves: the page pings every few seconds.
            record["ip_blocked_last_seen"] = now
            if since is None or now - last_seen > max_gap_seconds:
                record["ip_blocked_since"] = now
                self._save_unlocked()
                return now
            return float(since)

    def unban_networks(self, networks: Iterable[Network]) -> list[str]:
        """Lift active bans that overlap ``networks`` (an IPv6 ban may be stored as a /64)."""
        targets = list(networks)
        released: list[str] = []
        for ban in self.get_active_bans():
            banned = ipaddress.ip_network(ban["ip"], strict=False)
            if any(banned.version == net.version and banned.overlaps(net) for net in targets):
                self.unban_ip(ban["ip"])
                released.append(ban["ip"])
        return released

    def register_ban(
        self,
        ip: str,
        *,
        reason: str,
        short_ban_seconds: int,
        now: float | None = None,
        panel_only: bool = False,
    ) -> dict[str, Any] | None:
        """Ban ``ip``; ``panel_only`` leaves the firewall and the count towards a year-long ban alone."""
        now = now or time.time()
        if not self._can_apply_firewall_ban(ip, now=now):
            return None
        with self._locked():
            record = self._entry(ip)
            strikes = int(record.get("strikes") or 0) + (0 if panel_only else 1)
            record["panel_only"] = panel_only
            record["strikes"] = strikes
            record["ip_blocked_since"] = None
            record["recent_attempts"] = []
            long_term = not panel_only and strikes >= self.strikes_for_year
            ban_seconds = self.year_ban_seconds if long_term else max(60, int(short_ban_seconds))
            record["long_term"] = long_term
            ban_until = now + ban_seconds
            record["ban_until"] = ban_until
            events = list(record.get("events") or [])
            events.append(
                {
                    "at": now,
                    "reason": reason,
                    "ban_seconds": ban_seconds,
                    "strike": strikes,
                    "long_term": long_term,
                    "firewall": self.firewall_enabled and not self.dry_run and not panel_only,
                }
            )
            record["events"] = events[-50:]
            self._save_unlocked()
        firewall_applied = not panel_only and self._firewall_add(ip, ban_seconds)
        return {
            "ip": ip,
            "strikes": strikes,
            "ban_until": ban_until,
            "remaining_seconds": int(ban_until - now),
            "long_term": long_term,
            "firewall": firewall_applied,
        }

    def get_active_bans(self, *, now: float | None = None) -> list[dict[str, Any]]:
        now = now or time.time()
        active: list[dict[str, Any]] = []
        with self._locked():
            entries = dict(self._data.get("entries") or {})
            changed = False
            for ip, record in entries.items():
                if not isinstance(record, dict):
                    continue
                ban_until = float(record.get("ban_until") or 0)
                if ban_until <= now:
                    if ban_until > 0:
                        record["ban_until"] = 0.0
                        self._firewall_remove(ip)
                        changed = True
                    continue
                active.append(
                    {
                        "ip": ip,
                        "ban_until": ban_until,
                        "remaining_seconds": int(ban_until - now),
                        "strikes": int(record.get("strikes") or 0),
                        "long_term": bool(record.get("long_term")),
                    }
                )
            if changed:
                self._save_unlocked()
        active.sort(key=lambda item: item["ban_until"], reverse=True)
        return active


    def unban_ip(self, ip: str, *, clear_strikes: bool = True, grace_seconds: int | None = None) -> bool:
        ip_key = (ip or "").strip()
        if not ip_key:
            return False
        grace = grace_seconds if grace_seconds is not None else self.unban_grace_seconds
        grace_until = time.time() + max(60, int(grace))
        with self._locked():
            entries = self._data.setdefault("entries", {})
            if clear_strikes:
                entries[ip_key] = {
                    "ip": ip_key,
                    "strikes": 0,
                    "ban_until": 0.0,
                    "long_term": False,
                    "recent_attempts": [],
                    "ip_blocked_since": None,
                    "unban_grace_until": grace_until,
                    "events": [],
                }
            elif ip_key in entries and isinstance(entries[ip_key], dict):
                record = entries[ip_key]
                record["ban_until"] = 0.0
                record["long_term"] = False
                record["recent_attempts"] = []
                record["ip_blocked_since"] = None
                record["unban_grace_until"] = grace_until
            else:
                entries[ip_key] = {
                    "ip": ip_key,
                    "strikes": 0,
                    "ban_until": 0.0,
                    "long_term": False,
                    "recent_attempts": [],
                    "ip_blocked_since": None,
                    "unban_grace_until": grace_until,
                    "events": [],
                }
            self._save_unlocked()
        self._firewall_remove(ip_key)
        return True

    def clear_all(self) -> None:
        with self._locked():
            entries = dict(self._data.get("entries") or {})
            for ip in list(entries.keys()):
                self._firewall_remove(ip)
            self._data["entries"] = {}
            self._save_unlocked()


scanner_firewall_store = ScannerFirewallStore()
