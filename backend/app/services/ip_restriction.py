"""IP restriction, scanner detection, and dwell tracking (ported from AdminAntizapret)."""

from __future__ import annotations

import heapq
import ipaddress
import threading
import time
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.services.panel_paths import get_ip_blocked_paths, with_access_path
from app.services.scanner_firewall_store import scanner_firewall_store
from app.services.security import SecurityService, parse_allowed_network
from app.services.shared_state import get_state, is_shared, mutate_state

settings = get_settings()

# Browsers slow a background tab's timers down to one ping a minute; a longer silence means the
# visitor left, and the next visit is counted from zero.
DWELL_MAX_GAP_SECONDS = 90
LOGIN_ATTEMPTS: dict[str, dict[str, Any]] = {}
LOGIN_ATTEMPTS_NAMESPACE = "login_attempts"
LOGIN_LOCK = threading.Lock()
MAX_LOGIN_ATTEMPT_ENTRIES = 10000


def rate_limit_ip_key(ip_str: str) -> str:
    """Bucket key for per-IP limiter state: IPv4 exact, IPv6 aggregated to /64."""
    raw = (ip_str or "").strip()
    if raw.startswith("::ffff:"):
        raw = raw[7:]
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return raw
    if isinstance(addr, ipaddress.IPv6Address):
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def request_peer_ip(request) -> str:
    client = getattr(request, "client", None)
    host = getattr(client, "host", "") if client is not None else ""
    if not isinstance(host, str):
        return ""
    return ip_restriction_service._normalize_remote_ip(host)


def request_scheme(request) -> str:
    """Browser-facing scheme; X-Forwarded-Proto is honoured only from trusted proxies."""
    url = getattr(request, "url", None)
    scheme = (getattr(url, "scheme", "") or "").strip().lower()
    if scheme == "https":
        return "https"
    headers = getattr(request, "headers", None)
    forwarded = ""
    if headers is not None:
        forwarded = (headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if forwarded and ip_restriction_service._remote_is_trusted_proxy(request_peer_ip(request)):
        return forwarded
    return scheme


def request_is_https(request) -> bool:
    return request_scheme(request) == "https"


class IpRestrictionService:
    def __init__(self):
        self._scanner_lock = threading.Lock()
        self._firewall = scanner_firewall_store
        self._security = SecurityService()
        self.scanner_window_seconds = 60
        self.block_ip_blocked_dwell = True
        self.ip_blocked_dwell_seconds = 120

    def _normalize_remote_ip(self, remote_ip: str) -> str:
        ip = (remote_ip or "").strip()
        if ip.startswith("::ffff:"):
            ip = ip[7:]
        return ip

    def _remote_is_trusted_proxy(self, remote_ip: str) -> bool:
        from app.config import get_settings

        normalized = self._normalize_remote_ip(remote_ip)
        if not normalized:
            return False
        return normalized in set(get_settings().trusted_proxy_ip_list)

    def get_client_ip(self, request) -> str:
        remote_ip = (request.client.host if request.client else "") or ""
        remote_ip = self._normalize_remote_ip(remote_ip)
        if not self._remote_is_trusted_proxy(remote_ip):
            return remote_ip
        hops = [hop.strip() for hop in request.headers.get("x-forwarded-for", "").split(",") if hop.strip()]
        if not hops:
            return remote_ip
        # Proxies append the peer they saw, so only the rightmost untrusted hop is reliable.
        for hop in reversed(hops):
            if not self._remote_is_trusted_proxy(hop):
                return self._normalize_remote_ip(hop)
        return self._normalize_remote_ip(hops[0])

    def _normalize_ip(self, ip_str: str) -> str | None:
        ip_str = (ip_str or "").strip()
        if not ip_str:
            return None
        try:
            return str(ipaddress.ip_address(ip_str))
        except ValueError:
            return None

    def is_ip_allowed(self, db: Session, client_ip: str, *, settings: dict | None = None) -> bool:
        return self._security.is_ip_allowed(db, client_ip, settings=settings)

    def get_settings(self, db: Session) -> dict:
        return self._security.get_settings(db)

    def _scanner_runtime_settings(self, db: Session) -> dict:
        settings = self.get_settings(db)
        return {
            "scanner_window_seconds": max(
                10,
                min(3600, int(settings.get("scanner_window_seconds") or self.scanner_window_seconds)),
            ),
            "block_ip_blocked_dwell": bool(
                settings.get("block_ip_blocked_dwell", self.block_ip_blocked_dwell)
            ),
            "ip_blocked_dwell_seconds": max(
                30,
                min(3600, int(settings.get("ip_blocked_dwell_seconds") or self.ip_blocked_dwell_seconds)),
            ),
        }

    def release_allowed(self, entries: list[str]) -> list[str]:
        """Lift server-level bans from addresses that have just been allowed."""
        networks = [net for net in map(parse_allowed_network, entries) if net is not None]
        with self._scanner_lock:
            return self._firewall.unban_networks(networks)

    def _scanner_ban_keys(self, client_ip: str) -> list[str]:
        ip_key = self._normalize_ip(client_ip)
        if not ip_key:
            return []
        prefix_key = rate_limit_ip_key(ip_key)
        if prefix_key != ip_key:
            return [prefix_key, ip_key]
        return [ip_key]

    def is_scanner_banned(self, db: Session, client_ip: str, *, settings: dict | None = None) -> bool:
        if self.is_ip_allowed(db, client_ip, settings=settings):
            return False
        keys = self._scanner_ban_keys(client_ip)
        return any(self._firewall.is_banned(key) for key in keys)

    def should_hard_deny(
        self, db: Session, client_ip: str, *, settings: dict | None = None
    ) -> bool:
        settings = settings or self.get_settings(db)
        if not settings["ip_restriction_enabled"]:
            return False
        if self.is_ip_allowed(db, client_ip, settings=settings):
            return False
        return self.is_scanner_banned(db, client_ip, settings=settings)

    def should_count_denied_access(self, path: str) -> bool:
        blocked_paths = get_ip_blocked_paths(settings)
        assets_prefix = f"{with_access_path(settings, '/assets')}"
        if path in blocked_paths or path.startswith(f"{assets_prefix}/") or path == assets_prefix:
            return False
        return True

    def record_denied_access(self, db: Session, client_ip: str) -> bool:
        settings = self.get_settings(db)
        if not settings.get("block_scanners"):
            return False
        scanner_settings = self._scanner_runtime_settings(db)
        keys = self._scanner_ban_keys(client_ip)
        if not keys or self._firewall.is_in_unban_grace(keys[0]):
            return False
        now = time.time()
        with self._scanner_lock:
            if any(self._firewall.is_banned(key, now=now) for key in keys):
                return True
            attempt_count = self._firewall.record_attempt(
                keys[0],
                scanner_settings["scanner_window_seconds"],
                now=now,
            )
            if attempt_count >= int(settings.get("scanner_max_attempts") or 5):
                short_ban = int(settings.get("scanner_ban_seconds") or 3600)
                ban_info = self._firewall.register_ban(
                    keys[0],
                    reason="rate_limit",
                    short_ban_seconds=short_ban,
                    now=now,
                )
                if len(keys) > 1:
                    self._firewall.register_ban(
                        keys[1],
                        reason="rate_limit",
                        short_ban_seconds=short_ban,
                        now=now,
                    )
                return ban_info is not None
        return False

    def touch_ip_blocked_presence(self, db: Session, client_ip: str) -> dict:
        settings = self.get_settings(db)
        scanner_settings = self._scanner_runtime_settings(db)
        if not settings.get("ip_restriction_enabled") or not scanner_settings["block_ip_blocked_dwell"]:
            return {"banned": False, "tracking": False}
        keys = self._scanner_ban_keys(client_ip)
        if not keys:
            return {"banned": False, "tracking": False}
        ip_key = keys[0]
        now = time.time()
        with self._scanner_lock:
            if any(self._firewall.is_banned(key, now=now) for key in keys):
                ban_until = max(self._firewall.get_ban_until(key) for key in keys)
                return {
                    "banned": True,
                    "tracking": True,
                    "ban_remaining_seconds": max(0, int(ban_until - now)),
                }
            first_seen = self._firewall.touch_ip_blocked(
                ip_key,
                max_gap_seconds=min(DWELL_MAX_GAP_SECONDS, scanner_settings["ip_blocked_dwell_seconds"]),
                now=now,
            )
            if self._firewall.is_in_unban_grace(ip_key, now=now):
                return {
                    "banned": False,
                    "tracking": True,
                    "grace": True,
                    "elapsed_seconds": int(now - first_seen),
                    "dwell_seconds": scanner_settings["ip_blocked_dwell_seconds"],
                }
            elapsed = now - first_seen
            limit = scanner_settings["ip_blocked_dwell_seconds"]
            if elapsed >= limit:
                short_ban = int(settings.get("scanner_ban_seconds") or 3600)
                # An admin whose address changed reads this page too: SSH and VPN must stay open.
                self._firewall.register_ban(
                    ip_key,
                    reason="ip_blocked_dwell",
                    short_ban_seconds=short_ban,
                    now=now,
                    panel_only=True,
                )
                if len(keys) > 1:
                    self._firewall.register_ban(
                        keys[1],
                        reason="ip_blocked_dwell",
                        short_ban_seconds=short_ban,
                        now=now,
                        panel_only=True,
                    )
                return {
                    "banned": True,
                    "tracking": True,
                    "dwell_exceeded": True,
                    "dwell_seconds": limit,
                }
            return {
                "banned": False,
                "tracking": True,
                "elapsed_seconds": int(elapsed),
                "dwell_seconds": limit,
                "remaining_seconds": max(0, int(limit - elapsed)),
            }

    def get_active_bans(self) -> list[dict]:
        return self._firewall.get_active_bans()

    def unban_ip(self, ip: str) -> bool:
        keys = [ip]
        exact = self._normalize_ip(ip)
        if exact:
            prefix_key = rate_limit_ip_key(exact)
            if prefix_key != exact:
                keys.append(prefix_key)
        with self._scanner_lock:
            results = [self._firewall.unban_ip(key, clear_strikes=True) for key in keys]
            return any(results)

    def clear_all_bans(self) -> int:
        with self._scanner_lock:
            cleared = len(self._firewall.get_active_bans())
            self._firewall.clear_all()
            return cleared

    def sync_firewall(self) -> None:
        self._firewall.sync_firewall_from_store()

    def sync_whitelist_port_firewall(self, db: Session) -> bool:
        return self._security.sync_whitelist_port_firewall(db)

    def _login_attempt_window_seconds(self) -> float:
        from app.config import get_settings

        return float(get_settings().auth_rate_limit_window_seconds)

    def _prune_login_attempts_locked(self, now: float, window: float) -> None:
        if len(LOGIN_ATTEMPTS) < 512:
            return
        stale = [
            key
            for key, entry in LOGIN_ATTEMPTS.items()
            if not entry.get("last") or now - float(entry["last"]) > window
        ]
        for key in stale:
            LOGIN_ATTEMPTS.pop(key, None)
        overflow = len(LOGIN_ATTEMPTS) - MAX_LOGIN_ATTEMPT_ENTRIES
        if overflow > 0:
            oldest = heapq.nsmallest(
                overflow, LOGIN_ATTEMPTS, key=lambda key: float(LOGIN_ATTEMPTS[key].get("last") or 0)
            )
            for key in oldest:
                LOGIN_ATTEMPTS.pop(key, None)

    def record_login_attempt(self, client_ip: str, success: bool) -> int:
        now = time.time()
        window = self._login_attempt_window_seconds()
        key = rate_limit_ip_key(client_ip)
        if is_shared():
            if not success:
                def _increment(entry: dict[str, Any] | None) -> dict[str, Any]:
                    current = entry or {"count": 0, "last": 0}
                    if current.get("last") and now - float(current["last"]) > window:
                        current["count"] = 0
                    current["count"] = int(current.get("count") or 0) + 1
                    current["last"] = now
                    return current

                updated = mutate_state(
                    LOGIN_ATTEMPTS_NAMESPACE,
                    key,
                    _increment,
                    ttl=timedelta(seconds=max(window, 1.0)),
                )
                return int(updated.get("count") or 0)
            entry = get_state(LOGIN_ATTEMPTS_NAMESPACE, key) or {}
            if entry.get("last") and now - float(entry["last"]) > window:
                return 0
            return int(entry.get("count") or 0)
        with LOGIN_LOCK:
            entry = LOGIN_ATTEMPTS.setdefault(key, {"count": 0, "last": 0})
            if entry.get("last") and now - float(entry["last"]) > window:
                entry["count"] = 0
            if not success:
                entry["count"] = int(entry.get("count") or 0) + 1
                entry["last"] = now
            self._prune_login_attempts_locked(now, window)
            return int(entry.get("count") or 0)

    def login_needs_captcha(self, client_ip: str) -> bool:
        now = time.time()
        window = self._login_attempt_window_seconds()
        key = rate_limit_ip_key(client_ip)
        if is_shared():
            entry = get_state(LOGIN_ATTEMPTS_NAMESPACE, key) or {}
            if entry.get("last") and now - float(entry["last"]) > window:
                return False
            return int(entry.get("count") or 0) > 2
        with LOGIN_LOCK:
            entry = LOGIN_ATTEMPTS.get(key) or {}
            if entry.get("last") and now - float(entry["last"]) > window:
                return False
            return int(entry.get("count") or 0) > 2


ip_restriction_service = IpRestrictionService()
