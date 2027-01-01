"""IP whitelist and scanner blocking settings (ported from AdminAntizapret)."""

import ipaddress
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models import AppSetting
from app.services.env_file import EnvFileService
from app.services.panel_port_firewall import panel_port_firewall
from app.services.panel_publish_info import is_whitelist_port_firewall_applicable
from app.services.portal_link_settings import get_portal_link_ttl_days, set_portal_link_ttl_days
from app.services.public_download_settings import is_public_download_enabled, set_public_download_enabled

logger = logging.getLogger(__name__)

# The IP gate asks for these settings on every HTTP request. Reading them costs ~14
# SELECTs on app_settings plus several backend/.env reads, so the snapshot is cached
# per process and dropped on every write (cache is per uvicorn worker).
SETTINGS_CACHE_TTL_SECONDS = 5.0
_settings_cache_lock = threading.Lock()
_settings_cache: tuple[float, dict] | None = None


def clear_settings_cache() -> None:
    """Drop the cached security snapshot (called on writes and by tests)."""
    global _settings_cache
    with _settings_cache_lock:
        _settings_cache = None


def _copy_settings(settings: dict) -> dict:
    return {**settings, "temp_whitelist": list(settings.get("temp_whitelist") or [])}

EMPTY_ALLOWLIST_DETAIL = (
    "Список разрешённых адресов пуст: ограничение не действует, панель открыта всем. "
    "Добавьте хотя бы один IP или подсеть."
)

_empty_allowlist_warned = False


def _get(db: Session, key: str, default: str = "") -> str:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    return row.value if row else default


def _set(db: Session, key: str, value: str) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    # A write invalidates the snapshot even before it is committed; the read after
    # commit re-fills it, so callers still see the new value immediately.
    clear_settings_cache()


def parse_allowed_network(entry: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    """Single parser for allowlist entries: a bare IP address or a CIDR subnet.

    An IPv6 zone (``fe80::1%eth0``) never matches a client address, so it is rejected.
    """
    entry = entry.strip()
    if "%" in entry:
        return None
    try:
        return ipaddress.ip_network(entry, strict=False)
    except ValueError:
        return None


def _split_allowed_ips(raw_entries: list[str]) -> tuple[list[str], list[str]]:
    valid: list[str] = []
    invalid: list[str] = []
    for raw in raw_entries:
        entry = raw.strip()
        if not entry:
            continue
        if parse_allowed_network(entry) is None:
            invalid.append(entry)
        else:
            valid.append(entry)
    return valid, invalid


def allowed_ip_notes(db: Session, addresses: list[str]) -> dict[str, str]:
    try:
        notes = json.loads(_get(db, "security_allowed_ip_notes", "{}"))
    except json.JSONDecodeError:
        return {}
    if not isinstance(notes, dict):
        return {}
    return {ip: notes[ip] for ip in addresses if isinstance(notes.get(ip), str) and notes[ip]}


def _stored_allowed_ips(db: Session) -> list[str]:
    raw = _get(db, "security_allowed_ips", "")
    return [ip.strip() for ip in raw.split(",") if ip.strip()]


def _warn_ineffective_restriction_once() -> None:
    global _empty_allowlist_warned
    if _empty_allowlist_warned:
        return
    _empty_allowlist_warned = True
    logger.warning(
        "IP restriction is enabled but the allowlist is empty — every IP is allowed. "
        "Add allowed_ips or disable the restriction."
    )


class SecurityService:
    def _env_file(self) -> EnvFileService:
        from pathlib import Path

        env_path = Path(__file__).resolve().parents[2] / ".env"
        return EnvFileService(env_path)

    def _firewall_whitelist_entries(self, settings: dict) -> list[str]:
        entries = list(settings.get("allowed_ips") or [])
        for row in settings.get("temp_whitelist") or []:
            ip = (row.get("ip") if isinstance(row, dict) else None) or ""
            ip = str(ip).strip()
            if ip:
                entries.append(ip)
        return entries

    def is_whitelist_port_firewall_active(self, db: Session) -> bool:
        settings = self.get_settings(db)
        return (
            bool(settings.get("ip_restriction_enabled"))
            and bool(settings.get("whitelist_firewall"))
            and self.is_whitelist_port_firewall_applicable()
        )

    def is_whitelist_port_firewall_applicable(self) -> bool:
        env = self._env_file()
        return is_whitelist_port_firewall_applicable(get_env_value=env.get_env_value)

    def get_settings(self, db: Session) -> dict:
        """Security settings snapshot, cached for ``SETTINGS_CACHE_TTL_SECONDS``.

        Callers must treat the returned dict as read-only; the cache is invalidated
        by every write through this service (``_set``).
        """
        global _settings_cache
        cached = _settings_cache
        if cached is not None and time.monotonic() - cached[0] < SETTINGS_CACHE_TTL_SECONDS:
            return _copy_settings(cached[1])
        result = self._load_settings(db)
        with _settings_cache_lock:
            _settings_cache = (time.monotonic(), result)
        return _copy_settings(result)

    def _load_settings(self, db: Session) -> dict:
        allowed = _stored_allowed_ips(db)
        temp_raw = _get(db, "security_temp_whitelist", "[]")
        try:
            temp_list = json.loads(temp_raw)
        except json.JSONDecodeError:
            temp_list = []
        now = datetime.now(timezone.utc)
        active_temp = [
            e for e in temp_list
            if datetime.fromisoformat(e["expires_at"].replace("Z", "+00:00")) > now
        ]
        applicable = self.is_whitelist_port_firewall_applicable()
        whitelist_firewall = _get(db, "security_whitelist_firewall", "false") == "true"
        ip_restriction_enabled = _get(db, "security_ip_restriction", "false") == "true"
        result = {
            "ip_restriction_enabled": ip_restriction_enabled,
            "allowed_ips": allowed,
            # Legacy stored state: enabled with an empty list lets everyone in; the UI
            # must say so instead of claiming the panel is closed.
            "ip_restriction_ineffective": ip_restriction_enabled and not allowed,
            "block_scanners": _get(db, "security_block_scanners", "false") == "true",
            "scanner_max_attempts": int(_get(db, "security_scanner_max_attempts", "5") or "5"),
            "scanner_ban_seconds": int(_get(db, "security_scanner_ban_seconds", "3600") or "3600"),
            "scanner_window_seconds": int(_get(db, "security_scanner_window_seconds", "60") or "60"),
            "block_ip_blocked_dwell": _get(db, "security_block_ip_blocked_dwell", "true") == "true",
            "ip_blocked_dwell_seconds": int(_get(db, "security_ip_blocked_dwell_seconds", "120") or "120"),
            "temp_whitelist": active_temp,
            "public_download_enabled": is_public_download_enabled(db),
            "portal_domain": _get(db, "portal_domain", ""),
            "portal_title": _get(db, "portal_title", ""),
            "portal_link_ttl_days": get_portal_link_ttl_days(db),
            "whitelist_firewall": whitelist_firewall,
            "whitelist_firewall_applicable": applicable,
            "whitelist_firewall_active": False,
        }
        result["whitelist_firewall_active"] = (
            bool(result["ip_restriction_enabled"])
            and bool(result["whitelist_firewall"])
            and applicable
        )
        return result

    def update_settings(self, db: Session, payload: dict) -> dict:
        payload = dict(payload)
        if "allowed_ips" in payload:
            validated, invalid = _split_allowed_ips(payload["allowed_ips"])
            if invalid:
                raise ValueError(
                    f"Некорректные адреса: {', '.join(invalid)}. "
                    "Укажите IP или подсеть, например 192.168.1.0/24."
                )
            payload["allowed_ips"] = validated
        if "ip_restriction_enabled" in payload or "allowed_ips" in payload:
            enabled = payload.get("ip_restriction_enabled")
            if enabled is None:
                enabled = _get(db, "security_ip_restriction", "false") == "true"
            allowed = payload.get("allowed_ips")
            if allowed is None:
                allowed = _stored_allowed_ips(db)
            if enabled and not allowed:
                raise ValueError(EMPTY_ALLOWLIST_DETAIL)
        if "ip_restriction_enabled" in payload:
            _set(db, "security_ip_restriction", "true" if payload["ip_restriction_enabled"] else "false")
        if "allowed_ips" in payload:
            _set(db, "security_allowed_ips", ",".join(payload["allowed_ips"]))
        if "allowed_ip_notes" in payload or "allowed_ips" in payload:
            addresses = payload["allowed_ips"] if "allowed_ips" in payload else _stored_allowed_ips(db)
            notes = payload.get("allowed_ip_notes")
            if notes is None:
                notes = allowed_ip_notes(db, addresses)
            filtered = {ip: notes[ip].strip() for ip in addresses if notes.get(ip, "").strip()}
            _set(db, "security_allowed_ip_notes", json.dumps(filtered, ensure_ascii=False))
        if "block_scanners" in payload:
            _set(db, "security_block_scanners", "true" if payload["block_scanners"] else "false")
        if "scanner_max_attempts" in payload:
            _set(db, "security_scanner_max_attempts", str(max(1, min(20, int(payload["scanner_max_attempts"])))))
        if "scanner_ban_seconds" in payload:
            _set(db, "security_scanner_ban_seconds", str(max(60, min(86400, int(payload["scanner_ban_seconds"])))))
        if "scanner_window_seconds" in payload:
            _set(
                db,
                "security_scanner_window_seconds",
                str(max(10, min(3600, int(payload["scanner_window_seconds"])))),
            )
        if "block_ip_blocked_dwell" in payload:
            _set(db, "security_block_ip_blocked_dwell", "true" if payload["block_ip_blocked_dwell"] else "false")
        if "ip_blocked_dwell_seconds" in payload:
            _set(
                db,
                "security_ip_blocked_dwell_seconds",
                str(max(30, min(3600, int(payload["ip_blocked_dwell_seconds"])))),
            )
        if "public_download_enabled" in payload:
            set_public_download_enabled(db, bool(payload["public_download_enabled"]))
        if "portal_domain" in payload:
            from app.services.client_portal import set_portal_domain

            set_portal_domain(db, payload.get("portal_domain"))
        if "portal_title" in payload:
            _set(db, "portal_title", (payload["portal_title"] or "").strip())
        if "portal_link_ttl_days" in payload:
            set_portal_link_ttl_days(db, payload["portal_link_ttl_days"])
        if "whitelist_firewall" in payload:
            requested = bool(payload["whitelist_firewall"])
            if requested and not self.is_whitelist_port_firewall_applicable():
                requested = False
            _set(db, "security_whitelist_firewall", "true" if requested else "false")
        db.commit()
        clear_settings_cache()
        return self.get_settings(db)

    def sync_whitelist_port_firewall(self, db: Session) -> bool:
        settings = self.get_settings(db)
        try:
            if not self.is_whitelist_port_firewall_applicable():
                if settings.get("whitelist_firewall"):
                    _set(db, "security_whitelist_firewall", "false")
                    db.commit()
                panel_port_firewall.disable()
                return False

            if not self.is_whitelist_port_firewall_active(db):
                db.commit()
                panel_port_firewall.disable()
                return False

            entries = self._firewall_whitelist_entries(settings)
            db.commit()
            return panel_port_firewall.sync(entries)
        except Exception:
            logger.exception("whitelist port firewall sync failed")
            return False

    def add_temp_whitelist(self, db: Session, ip: str, hours: int) -> dict:
        try:
            ipaddress.ip_address(ip.strip())
        except ValueError as exc:
            raise ValueError("Некорректный IP-адрес") from exc
        temp_raw = _get(db, "security_temp_whitelist", "[]")
        try:
            temp_list = json.loads(temp_raw)
        except json.JSONDecodeError:
            temp_list = []
        expires = datetime.now(timezone.utc) + timedelta(hours=hours)
        temp_list.append({"ip": ip.strip(), "expires_at": expires.isoformat(), "hours": hours})
        _set(db, "security_temp_whitelist", json.dumps(temp_list))
        db.commit()
        clear_settings_cache()
        return self.get_settings(db)

    def remove_temp_whitelist(self, db: Session, ip: str) -> dict:
        ip = ip.strip()
        temp_raw = _get(db, "security_temp_whitelist", "[]")
        try:
            temp_list = json.loads(temp_raw)
        except json.JSONDecodeError:
            temp_list = []
        temp_list = [e for e in temp_list if e.get("ip") != ip]
        _set(db, "security_temp_whitelist", json.dumps(temp_list))
        db.commit()
        clear_settings_cache()
        return self.get_settings(db)

    def is_ip_allowed(self, db: Session, client_ip: str, *, settings: dict | None = None) -> bool:
        settings = settings or self.get_settings(db)
        if not settings["ip_restriction_enabled"]:
            return True
        if not settings["allowed_ips"]:
            _warn_ineffective_restriction_once()
            return True
        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError:
            return False
        for entry in settings["allowed_ips"] + [e["ip"] for e in settings["temp_whitelist"]]:
            network = parse_allowed_network(entry)
            if network is not None and addr in network:
                return True
        return False
