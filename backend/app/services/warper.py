"""AZ-WARP (WARPER) integration via warper_api on the VPN node."""

from __future__ import annotations

import fcntl
import ipaddress
import json
import logging
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import HTTPException, status

from app.config import get_settings
from app.services.antizapret_settings import read_antizapret_settings
from app.services.chart_timezone import naive_utc_to_local
from app.services.service_failure import service_failure
from app.services.warper_exits import exits_action as _exits_action

WARPER_BIN = Path("/usr/local/bin/warper")
WARPER_SCRIPT = Path("/root/warper/warper.sh")
WARPER_DIR = Path("/root/warper")
WARPER_API_DIR = WARPER_DIR / "py"
WARPER_API_INIT = WARPER_API_DIR / "warper_api" / "__init__.py"
WARPER_IP_RANGES_FILE = WARPER_DIR / "ip-ranges.txt"
WARPER_DOMAINS_FILE = WARPER_DIR / "domains.txt"
WARPER_TRAFFIC_FILE = WARPER_DIR / "traffic.json"
WARPER_VERSION_FILE = WARPER_DIR / "version"
WARPER_UPDATE_MARKER = WARPER_DIR / ".update-complete"
WARPER_UPDATE_LOCK = Path(os.environ.get("WARPER_UPDATE_LOCK", "/run/az-warp-update.lock"))
WARPER_UPDATE_STREAM_TIMEOUT_SECONDS = 600.0
WARPER_UPDATE_WAIT_TIMEOUT_SECONDS = 600
WARPER_CONFIG_ROOTS: tuple[Path, ...] = (Path("/root"), Path("/root/warper"))
WARP_KEY_SOURCES = ("system", "wgcf", "root", "generate")
SINGBOX_ACTIONS = ("start", "stop", "restart", "enable", "disable", "upgrade")
_BUILTIN_LIST_MARKERS = {
    "gemini": ("# --- GEMINI ---", "# --- END GEMINI ---"),
    "chatgpt": ("# --- CHATGPT ---", "# --- END CHATGPT ---"),
}

_DOMAIN_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$",
    re.IGNORECASE,
)
_PROXY_LINK_RE = re.compile(r"(?:ss|vless|hy2|hysteria2)://[^\s\"']+", re.IGNORECASE)

logger = logging.getLogger(__name__)


class WarperNotInstalledError(Exception):
    """WARPER is not installed on this node."""


def _validate_warper_config_path(config_path: str, *, suffix: str, empty_detail: str) -> str:
    raw = (config_path or "").strip()
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=empty_detail)
    suffix_detail = f"Укажите путь к файлу {suffix}"
    if not raw.endswith(suffix):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=suffix_detail)
    candidate = Path(raw)
    allowed_parents = {root.resolve(strict=False) for root in WARPER_CONFIG_ROOTS}
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Некорректный путь к файлу конфигурации",
        ) from exc
    if not candidate.is_absolute() or resolved.parent not in allowed_parents:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Допустимы только файлы конфигурации в /root или /root/warper",
        )
    if not resolved.name.endswith(suffix):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=suffix_detail)
    return str(resolved)


def detect_warper_installation() -> dict[str, Any]:
    """Probe standard AZ-WARP paths on the current machine (node agent host)."""
    bin_ok = WARPER_BIN.is_file()
    script_ok = WARPER_SCRIPT.is_file()
    api_ok = WARPER_API_INIT.is_file()
    missing: list[str] = []
    if not api_ok:
        missing.append("warper_api")
    if not bin_ok:
        missing.append("warper_bin")
    elif not WARPER_BIN.resolve().is_file():
        missing.append("warper_bin_broken_symlink")
    if script_ok and not bin_ok:
        missing.append("warper_symlink")
    return {
        "installed": api_ok and (bin_ok or script_ok),
        "warper_bin": bin_ok,
        "warper_script": script_ok,
        "warper_api": api_ok,
        "missing_components": missing,
    }


def is_warper_installed() -> bool:
    return bool(detect_warper_installation()["installed"])


def _version_tuple(value: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in value.strip().split("."):
        digits = re.match(r"\d+", chunk)
        if not digits:
            break
        parts.append(int(digits.group()))
    return tuple(parts)


def _read_stripped(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def is_update_pending() -> bool:
    """True when `warper update` from 1.4.x installed 1.5+ files but did not finish (marker mismatch)."""
    version = _read_stripped(WARPER_VERSION_FILE)
    if not version or _version_tuple(version) < (1, 5, 0):
        return False
    return _read_stripped(WARPER_UPDATE_MARKER) != version


def _antizapret_setup_path() -> Path:
    return get_settings().antizapret_path / "setup"


def az_warp_mode(value: str | None) -> Literal["off", "all", "selective"]:
    """Map AntiZapret ANTIZAPRET_WARP / VPN_WARP (legacy y/n or 1–4) like AZ-WARP az_warp_mode."""
    raw = (value or "").strip().lower()
    if raw in {"y", "2"}:
        return "all"
    if raw in {"3", "4"}:
        return "selective"
    return "off"


def _antizapret_warp_modes() -> dict[str, str]:
    try:
        settings = read_antizapret_settings(_antizapret_setup_path())
    except Exception:
        settings = {}
    return {
        "antizapret_warp_mode": az_warp_mode(settings.get("ANTIZAPRET_WARP")),
        "vpn_warp_mode": az_warp_mode(settings.get("VPN_WARP")),
    }


def _ensure_installed() -> None:
    if not is_warper_installed():
        raise WarperNotInstalledError(
            "WARPER не установлен на узле. Установите AZ-WARP: "
            "curl -fsSL https://raw.githubusercontent.com/Liafanx/AZ-WARP/main/install.sh | bash"
        )


def _normalize_cidr(cidr: str) -> str:
    value = (cidr or "").strip()
    if not value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректный CIDR")
    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Некорректный CIDR: {cidr}") from exc
    return str(network)


def _normalize_domain(domain: str) -> str:
    value = (domain or "").strip().lower()
    if not value or " " in value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректный домен")
    if value.startswith("*."):
        value = value[2:]
    if not _DOMAIN_RE.match(value):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Некорректный домен: {domain}")
    return value


def _normalize_proxy_link_scheme(link: str) -> str:
    scheme, sep, rest = link.partition("://")
    if sep and scheme.lower() in {"ss", "vless", "hy2", "hysteria2"}:
        return f"{scheme.lower()}://{rest}"
    return link


def extract_proxy_link(text: str | None) -> str:
    """Pull the donor link out of pasted `warperslave link` output or a `warper mode … '<link>'` line."""
    value = (text or "").strip()
    match = _PROXY_LINK_RE.search(value)
    link = match.group(0) if match else value
    return _normalize_proxy_link_scheme(link)


_API_MODULE_STAMP: tuple[float, float] | None = None


def _warper_api_stamp() -> tuple[float, float]:
    stamps: list[float] = []
    for path in (WARPER_API_INIT, WARPER_DIR / "version"):
        try:
            stamps.append(path.stat().st_mtime)
        except OSError:
            stamps.append(0.0)
    return stamps[0], stamps[1]


def _purge_warper_api_modules() -> None:
    for name in list(sys.modules):
        if name == "warper_api" or name.startswith("warper_api."):
            sys.modules.pop(name, None)


def _load_warper_api():
    global _API_MODULE_STAMP
    api_path = str(WARPER_API_DIR)
    if api_path not in sys.path:
        sys.path.insert(0, api_path)
    stamp = _warper_api_stamp()
    if _API_MODULE_STAMP is not None and stamp != _API_MODULE_STAMP:
        _purge_warper_api_modules()
    _API_MODULE_STAMP = stamp
    from warper_api import WarperAPI  # noqa: PLC0415

    return WarperAPI()


def _result_or_raise(result: Any, *, default: Any = None) -> Any:
    """Normalize WarperResult or plain values from warper_api (some methods return str/int)."""
    if result is None:
        return default
    if isinstance(result, (str, int, float, bool)):
        return result
    if isinstance(result, (list, dict)):
        return result
    ok = getattr(result, "ok", None)
    if ok is None:
        data = getattr(result, "data", None)
        return data if data is not None else result
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=getattr(result, "message", None) or "Ошибка WARPER",
        )
    if default is not None and result.data is None:
        return default
    return result.data if result.data is not None else {"message": result.message}


def _dns_patch_orphaned(api: Any) -> bool:
    """sing-box is stopped but kresd.conf still sends AZ-WARP domains to its DNS on 127.0.0.1:40000."""
    try:
        raw = _result_or_raise(api.get_status(), default={})
    except Exception:
        return False
    if not isinstance(raw, dict):
        return False
    singbox = raw.get("singbox") if isinstance(raw.get("singbox"), dict) else {}
    kresd = raw.get("kresd") if isinstance(raw.get("kresd"), dict) else {}
    return singbox.get("running") is False and bool(kresd.get("patched") or kresd.get("fullvpn_patched"))


def _has_list_block(list_name: str, text: str | None = None) -> bool:
    marker = _BUILTIN_LIST_MARKERS.get(list_name)
    if not marker:
        return False
    if text is None:
        if not WARPER_DOMAINS_FILE.is_file():
            return False
        text = WARPER_DOMAINS_FILE.read_text(encoding="utf-8", errors="replace")
    return marker[0] in text


def _read_domains_file_text() -> str:
    if not WARPER_DOMAINS_FILE.is_file():
        return ""
    return WARPER_DOMAINS_FILE.read_text(encoding="utf-8", errors="replace")


def get_domain_lists_status(text: str | None = None) -> dict[str, bool]:
    if text is None:
        text = _read_domains_file_text()
    return {name: _has_list_block(name, text) for name in _BUILTIN_LIST_MARKERS}


def _parse_domains_file(text: str | None = None) -> list[dict[str, Any]]:
    if text is None:
        if not WARPER_DOMAINS_FILE.is_file():
            return []
        text = WARPER_DOMAINS_FILE.read_text(encoding="utf-8", errors="replace")
    has_gemini = _has_list_block("gemini", text)
    has_chatgpt = _has_list_block("chatgpt", text)
    items: list[dict[str, Any]] = []
    in_gemini = False
    in_chatgpt = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line == _BUILTIN_LIST_MARKERS["gemini"][0]:
            in_gemini, in_chatgpt = True, False
            continue
        if line == _BUILTIN_LIST_MARKERS["gemini"][1]:
            in_gemini = False
            continue
        if line == _BUILTIN_LIST_MARKERS["chatgpt"][0]:
            in_chatgpt, in_gemini = True, False
            continue
        if line == _BUILTIN_LIST_MARKERS["chatgpt"][1]:
            in_chatgpt = False
            continue
        if not line or line.startswith("#"):
            continue
        if in_gemini:
            items.append({"name": line, "domain": line, "type": "gemini", "enabled": has_gemini})
        elif in_chatgpt:
            items.append({"name": line, "domain": line, "type": "chatgpt", "enabled": has_chatgpt})
        else:
            items.append({"name": line, "domain": line, "type": "user", "enabled": True})
    return items


def _read_ip_ranges_file() -> list[str]:
    if not WARPER_IP_RANGES_FILE.is_file():
        return []
    ranges: list[str] = []
    for line in WARPER_IP_RANGES_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
        value = line.strip()
        if value and not value.startswith("#"):
            ranges.append(value)
    return ranges


def _read_ip_ranges_file_text() -> str:
    if not WARPER_IP_RANGES_FILE.is_file():
        return ""
    return WARPER_IP_RANGES_FILE.read_text(encoding="utf-8", errors="replace")


def _extract_user_domains_text(text: str | None = None) -> str:
    if text is None:
        if not WARPER_DOMAINS_FILE.is_file():
            return "# Пользовательские домены:\n"
        text = WARPER_DOMAINS_FILE.read_text(encoding="utf-8", errors="replace")
    lines_out: list[str] = []
    in_gemini = False
    in_chatgpt = False
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if stripped == _BUILTIN_LIST_MARKERS["gemini"][0]:
            in_gemini, in_chatgpt = True, False
            continue
        if stripped == _BUILTIN_LIST_MARKERS["gemini"][1]:
            in_gemini = False
            continue
        if stripped == _BUILTIN_LIST_MARKERS["chatgpt"][0]:
            in_chatgpt, in_gemini = True, False
            continue
        if stripped == _BUILTIN_LIST_MARKERS["chatgpt"][1]:
            in_chatgpt = False
            continue
        if in_gemini or in_chatgpt:
            continue
        lines_out.append(line)
    body = "\n".join(lines_out).rstrip()
    return f"{body}\n" if body else "# Пользовательские домены:\n"


def domains_payload_from_text(text: str) -> dict[str, Any]:
    """Derive lists/domains/user_text from a single domains.txt snapshot."""
    return {
        "lists": get_domain_lists_status(text=text),
        "domains": _parse_domains_file(text=text),
        "user_text": _extract_user_domains_text(text),
    }


def _text_from_api_result(result: Any, *, fallback: str = "") -> str:
    if isinstance(result, str):
        return result
    unwrapped = _result_or_raise(result, default=fallback)
    if isinstance(unwrapped, str):
        return unwrapped
    if isinstance(unwrapped, dict):
        for key in ("text", "content", "data"):
            value = unwrapped.get(key)
            if isinstance(value, str):
                return value
    return fallback


def _normalize_string_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        items: list[str] = []
        for item in raw:
            if isinstance(item, str):
                items.append(item)
            elif isinstance(item, dict):
                for key in ("path", "name", "id", "key", "value"):
                    value = item.get(key)
                    if isinstance(value, str) and value:
                        items.append(value)
                        break
        return items
    unwrapped = _result_or_raise(raw, default=[])
    return _normalize_string_list(unwrapped)


def build_user_domains_text_from_items(domains: list[Any]) -> str:
    lines = ["# Пользовательские домены:"]
    for item in domains:
        if isinstance(item, str):
            lines.append(item)
            continue
        if not isinstance(item, dict):
            continue
        if item.get("type") not in {None, "user"}:
            continue
        domain = item.get("domain") or item.get("name")
        if isinstance(domain, str) and domain.strip():
            lines.append(domain.strip())
    body = "\n".join(lines).rstrip()
    return f"{body}\n"


def build_ip_ranges_text_from_items(ranges: list[Any]) -> str:
    lines: list[str] = []
    for item in ranges:
        if isinstance(item, str):
            value = item.strip()
            if value:
                lines.append(value)
            continue
        if not isinstance(item, dict):
            continue
        cidr = item.get("cidr") or item.get("range") or item.get("network")
        if isinstance(cidr, str) and cidr.strip():
            lines.append(cidr.strip())
    body = "\n".join(lines).rstrip()
    return f"{body}\n" if body else ""


def _http_exception_from_service(exc: Exception) -> HTTPException:
    if isinstance(exc, WarperNotInstalledError):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, HTTPException):
        return exc
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


def _read_traffic_hourly_map() -> dict[str, dict[str, int]]:
    if not WARPER_TRAFFIC_FILE.is_file():
        return {}
    try:
        raw = json.loads(WARPER_TRAFFIC_FILE.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return {}
    hourly = raw.get("hourly") if isinstance(raw, dict) else None
    if not isinstance(hourly, dict):
        return {}
    parsed: dict[str, dict[str, int]] = {}
    for key, value in hourly.items():
        if not isinstance(value, dict):
            continue
        try:
            parsed[str(key)] = {
                "rx": int(value.get("rx") or 0),
                "tx": int(value.get("tx") or 0),
            }
        except (TypeError, ValueError):
            continue
    return parsed


def _parse_traffic_hour_key(value: str) -> datetime | None:
    raw = (value or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%dT%H", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _normalize_hourly_points(hourly_points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for point in hourly_points:
        if not isinstance(point, dict):
            continue
        ts = str(point.get("ts") or "").strip()
        if not ts or _parse_traffic_hour_key(ts) is None:
            continue
        try:
            normalized.append(
                {
                    "ts": ts,
                    "rx": int(point["rx"]),
                    "tx": int(point["tx"]),
                }
            )
        except (TypeError, ValueError, KeyError):
            continue
    return normalized


def _hourly_map_from_points(hourly_points: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    return {
        point["ts"]: {"rx": point["rx"], "tx": point["tx"]}
        for point in _normalize_hourly_points(hourly_points)
    }


def _filter_traffic_hourly(
    hourly: dict[str, dict[str, int]],
    period: str,
    tz_name: str | None = None,
) -> list[dict[str, Any]]:
    tz = tz_name or "UTC"
    now_local = naive_utc_to_local(datetime.now(timezone.utc), tz)
    items = sorted(hourly.items())
    if period == "today":
        start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        end_local = start_local + timedelta(days=1)
        filtered = []
        for key, value in items:
            utc_dt = _parse_traffic_hour_key(key)
            if utc_dt is None:
                continue
            local_dt = naive_utc_to_local(utc_dt, tz)
            if start_local <= local_dt < end_local:
                filtered.append((key, value))
    elif period == "week":
        cutoff = (now_local - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
        filtered = []
        for key, value in items:
            utc_dt = _parse_traffic_hour_key(key)
            if utc_dt is None:
                continue
            if naive_utc_to_local(utc_dt, tz) >= cutoff:
                filtered.append((key, value))
    elif period == "month":
        cutoff = (now_local - timedelta(days=30)).replace(hour=0, minute=0, second=0, microsecond=0)
        filtered = []
        for key, value in items:
            utc_dt = _parse_traffic_hour_key(key)
            if utc_dt is None:
                continue
            if naive_utc_to_local(utc_dt, tz) >= cutoff:
                filtered.append((key, value))
    else:
        filtered = [(key, value) for key, value in items if _parse_traffic_hour_key(key) is not None]
    return [{"ts": key, "rx": value["rx"], "tx": value["tx"]} for key, value in filtered]


def _chart_points_from_hourly(
    hourly_points: list[dict[str, Any]],
    period: str,
    tz_name: str | None = None,
) -> list[dict[str, Any]]:
    if not hourly_points:
        return []

    if period == "today":
        points: list[dict[str, Any]] = []
        for point in hourly_points:
            ts = str(point.get("ts") or "").strip()
            if not ts:
                continue
            points.append(
                {
                    "ts": ts,
                    "rx": int(point["rx"]),
                    "tx": int(point["tx"]),
                }
            )
        return points

    tz = tz_name or "UTC"
    by_day: dict[str, dict[str, Any]] = {}
    for point in hourly_points:
        utc_dt = _parse_traffic_hour_key(str(point.get("ts") or ""))
        if utc_dt is None:
            continue
        local_dt = naive_utc_to_local(utc_dt, tz)
        day = local_dt.strftime("%Y-%m-%d")
        bucket = by_day.setdefault(day, {"rx": 0, "tx": 0, "ts": None})
        bucket["rx"] += int(point["rx"])
        bucket["tx"] += int(point["tx"])
        if bucket["ts"] is None:
            day_start_local = local_dt.replace(hour=0, minute=0, second=0, microsecond=0)
            bucket["ts"] = (
                day_start_local.astimezone(timezone.utc)
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z")
            )

    return [
        {
            "ts": values["ts"] or day,
            "rx": values["rx"],
            "tx": values["tx"],
        }
        for day, values in sorted(by_day.items())
    ]


def _build_traffic_chart_from_hourly_points(
    hourly_points: list[dict[str, Any]],
    period: str,
    tz_name: str | None = None,
) -> list[dict[str, Any]]:
    hourly_map = _hourly_map_from_points(hourly_points)
    if not hourly_map:
        return []
    filtered = _filter_traffic_hourly(hourly_map, period, tz_name=tz_name)
    return _chart_points_from_hourly(filtered, period, tz_name=tz_name)


def _synthetic_traffic_chart(payload: dict[str, Any], period: str) -> list[dict[str, Any]]:
    rx = int(payload.get("period_rx") or payload.get("today_rx") or 0)
    tx = int(payload.get("period_tx") or payload.get("today_tx") or 0)
    if rx <= 0 and tx <= 0:
        return []
    labels = {"today": "Сегодня", "week": "Неделя", "month": "Месяц", "all": "Всё время"}
    return [{"label": labels.get(period, period), "rx": rx, "tx": tx}]


def enrich_warper_traffic_payload(
    payload: dict[str, Any],
    period: str,
    tz_name: str | None = None,
) -> dict[str, Any]:
    hourly_points = payload.get("hourly_points")
    usable_hourly_points = (
        _normalize_hourly_points(hourly_points) if isinstance(hourly_points, list) else []
    )
    if usable_hourly_points:
        hourly_map = _hourly_map_from_points(usable_hourly_points)
    else:
        chart = payload.get("chart")
        if isinstance(chart, list) and chart:
            return payload
        hourly_map = _read_traffic_hourly_map()
        if not hourly_map:
            synthetic = _synthetic_traffic_chart(payload, period)
            if synthetic:
                payload["chart"] = synthetic
            return payload

    filtered = _filter_traffic_hourly(hourly_map, period, tz_name=tz_name)
    payload["period_rx"] = sum(int(point["rx"]) for point in filtered)
    payload["period_tx"] = sum(int(point["tx"]) for point in filtered)
    payload["hourly_points"] = filtered
    payload["chart"] = _chart_points_from_hourly(filtered, period, tz_name=tz_name)
    return payload


class WarperService:
    def __init__(self):
        self._api: Any | None = None
        self._api_stamp: tuple[float, float] | None = None

    def _api_client(self):
        _ensure_installed()
        stamp = _warper_api_stamp()
        if self._api is None or stamp != self._api_stamp:
            self._api = _load_warper_api()
            self._api_stamp = stamp
        return self._api

    def _api_method(self, name: str, *, min_version: str = "1.5.0"):
        method = getattr(self._api_client(), name, None)
        if not callable(method):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"{name} недоступен в warper_api. Обновите AZ-WARP на узле (нужна версия ≥ {min_version}).",
            )
        return method


    def exits_action(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        # Serialize panel writers on the target host across workers. A bulk append
        # must see the latest file and keep its lock until WARPER saves it.
        if isinstance(action, str) and action.startswith(("add_", "remove_", "save_", "append_", "bind_", "unbind_")):
            handle = self._acquire_update_lock()
            if handle is None:
                raise HTTPException(409, "Узел занят изменением AZ-WARP. Повторите попытку.")
            with handle:
                return _exits_action(self._api_client(), action, payload, _validate_warper_config_path)
        return _exits_action(self._api_client(), action, payload, _validate_warper_config_path)

    def get_health(self) -> dict[str, Any]:
        detection = detect_warper_installation()
        installed = bool(detection["installed"])
        payload: dict[str, Any] = {
            "installed": installed,
            "active": False,
            "version": None,
            "conflict_antizapret_warp": False,
            **_antizapret_warp_modes(),
            "update_pending": False,
            "dns_patch_orphaned": False,
            "warper_bin": detection["warper_bin"],
            "warper_script": detection["warper_script"],
            "warper_api": detection["warper_api"],
            "missing_components": detection["missing_components"],
        }
        if not installed:
            return payload
        payload["update_pending"] = is_update_pending()
        try:
            api = self._api_client()
            payload["version"] = getattr(api, "version", None) or _safe_version(api)
            payload["active"] = bool(api.is_active())
        except (WarperNotInstalledError, HTTPException):
            raise
        except Exception as exc:
            payload["health_error"] = str(exc)
            return payload
        if not payload["active"]:
            payload["dns_patch_orphaned"] = _dns_patch_orphaned(api)
        return payload

    def get_status(self) -> dict[str, Any]:
        api = self._api_client()
        payload = _result_or_raise(api.get_status(), default={})
        if isinstance(payload, dict) and isinstance(payload.get("slave"), dict):
            payload["slave"] = {k: v for k, v in payload["slave"].items() if k != "password"}
        if isinstance(payload, dict):
            payload = {**payload, "resolve_failure": service_failure("warper-resolve.service")}
        return payload

    def doctor(self) -> list[dict[str, Any]]:
        api = self._api_client()
        raw = api.doctor()
        if hasattr(raw, "ok"):
            if isinstance(raw.data, list) and raw.data:
                return _normalize_doctor_checks(raw.data)
            stdout = getattr(raw, "raw_stdout", None) or ""
            if stdout:
                return _parse_doctor_stdout(stdout)
            if not raw.ok:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=getattr(raw, "message", None) or "Ошибка WARPER",
                )
            return []
        data = _result_or_raise(raw, default=[])
        if isinstance(data, list):
            return _normalize_doctor_checks(data)
        return _normalize_doctor_checks([data]) if data else []

    def toggle(self) -> dict[str, Any]:
        api = self._api_client()
        return _result_or_raise(api.toggle(), default={"message": "OK"})

    def list_domains(self) -> list[Any]:
        api = self._api_client()
        try:
            raw = api.list_domains()
            if hasattr(raw, "ok"):
                if raw.ok:
                    data = raw.data if raw.data is not None else []
                    if isinstance(data, list) and data:
                        return _normalize_domain_items(data)
                    parsed = _parse_domains_file()
                    return parsed if parsed else (data if isinstance(data, list) else [])
                return _parse_domains_file()
            data = _result_or_raise(raw, default=[])
            return _normalize_domain_items(data) if isinstance(data, list) else []
        except HTTPException:
            return _parse_domains_file()

    def get_domains_bundle(self) -> dict[str, Any]:
        """Build /warper/domains payload with at most one domains.txt read."""
        text = _read_domains_file_text()
        file_payload = domains_payload_from_text(text)
        domains = file_payload["domains"]
        user_text = file_payload["user_text"]
        lists = file_payload["lists"]

        api = self._api_client()
        try:
            raw = api.list_domains()
            if hasattr(raw, "ok"):
                if raw.ok:
                    data = raw.data if raw.data is not None else []
                    if isinstance(data, list) and data:
                        domains = _normalize_domain_items(data)
            else:
                data = _result_or_raise(raw, default=[])
                if isinstance(data, list) and data:
                    domains = _normalize_domain_items(data)
        except HTTPException:
            pass

        getter = getattr(api, "get_user_domains_text", None)
        if callable(getter):
            try:
                user_text = _text_from_api_result(getter(), fallback=user_text)
            except HTTPException:
                pass

        return {"lists": lists, "domains": domains, "user_text": user_text}

    def add_domain(self, domain: str) -> dict[str, Any]:
        normalized = _normalize_domain(domain)
        api = self._api_client()
        return _result_or_raise(api.add_domain(normalized), default={"message": "OK"})

    def remove_domain(self, domain: str) -> dict[str, Any]:
        normalized = _normalize_domain(domain)
        api = self._api_client()
        return _result_or_raise(api.remove_domain(normalized), default={"message": "OK"})

    def sync_domains(self) -> dict[str, Any]:
        api = self._api_client()
        return _result_or_raise(api.sync_domains(), default={"message": "OK"})

    def add_domains_bulk(self, domains: list[str]) -> dict[str, Any]:
        added: list[str] = []
        errors: list[dict[str, str]] = []
        for raw in domains:
            value = (raw or "").strip()
            if not value or value.startswith("#"):
                continue
            try:
                normalized = _normalize_domain(value)
                self.add_domain(normalized)
                added.append(normalized)
            except HTTPException as exc:
                errors.append({"domain": value, "error": str(exc.detail)})
        return {"added": added, "added_count": len(added), "errors": errors}

    def set_domain_list(self, name: str, *, enable: bool) -> dict[str, Any]:
        list_name = name.strip().lower()
        if list_name not in {"gemini", "chatgpt"}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Поддерживаются списки: gemini, chatgpt")
        api = self._api_client()
        action = api.enable_list if enable else api.disable_list
        return _result_or_raise(action(list_name), default={"message": "OK"})

    def get_user_domains_text(self) -> str:
        api = self._api_client()
        getter = getattr(api, "get_user_domains_text", None)
        if callable(getter):
            try:
                return _text_from_api_result(getter(), fallback=_extract_user_domains_text())
            except HTTPException:
                return _extract_user_domains_text()
        return _extract_user_domains_text()

    def save_user_domains_text(self, text: str) -> dict[str, Any]:
        api = self._api_client()
        saver = getattr(api, "save_user_domains_text", None)
        if not callable(saver):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="save_user_domains_text недоступен в warper_api",
            )
        return _result_or_raise(saver(text), default={"message": "OK"})

    def get_ip_ranges_text(self) -> str:
        api = self._api_client()
        getter = getattr(api, "get_ip_ranges_text", None)
        if callable(getter):
            try:
                return _text_from_api_result(getter(), fallback=_read_ip_ranges_file_text())
            except HTTPException:
                return _read_ip_ranges_file_text()
        return _read_ip_ranges_file_text()

    def save_ip_ranges_text(self, text: str) -> dict[str, Any]:
        api = self._api_client()
        saver = getattr(api, "save_ip_ranges_text", None)
        if not callable(saver):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="save_ip_ranges_text недоступен в warper_api",
            )
        return _result_or_raise(saver(text), default={"message": "OK"})

    def list_ip_ranges(self) -> list[Any]:
        api = self._api_client()
        try:
            raw = api.list_ip_ranges()
            if hasattr(raw, "ok"):
                if raw.ok:
                    data = raw.data if raw.data is not None else []
                    return data if isinstance(data, list) else []
                return _read_ip_ranges_file()
            data = _result_or_raise(raw, default=[])
            return data if isinstance(data, list) else []
        except HTTPException:
            return _read_ip_ranges_file()

    def add_ip_range(self, cidr: str) -> dict[str, Any]:
        normalized = _normalize_cidr(cidr)
        api = self._api_client()
        return _result_or_raise(api.add_ip_range(normalized), default={"message": "OK"})

    def remove_ip_range(self, cidr: str) -> dict[str, Any]:
        normalized = _normalize_cidr(cidr)
        api = self._api_client()
        return _result_or_raise(api.remove_ip_range(normalized), default={"message": "OK"})

    def sync_ip_ranges(self) -> dict[str, Any]:
        api = self._api_client()
        return _result_or_raise(api.sync_ip_ranges(), default={"message": "OK"})

    def set_ip_route_mode(self, mode: str) -> dict[str, Any]:
        allowed = {"antizapret", "all_vpn", "all"}
        if mode not in allowed:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Режим должен быть одним из: {', '.join(sorted(allowed))}")
        api = self._api_client()
        return _result_or_raise(api.set_ip_route_mode(mode), default={"message": "OK"})

    def set_ip_export(self, *, enable: bool) -> dict[str, Any]:
        api = self._api_client()
        return _result_or_raise(api.set_ip_export(enable), default={"message": "OK"})

    def get_traffic(self, period: str = "today") -> dict[str, Any]:
        allowed = {"today", "week", "month", "all"}
        if period not in allowed:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Период должен быть одним из: {', '.join(sorted(allowed))}")
        api = self._api_client()
        payload = _result_or_raise(api.get_traffic(period), default={})
        if not isinstance(payload, dict):
            payload = {}
        hourly_points = _filter_traffic_hourly(_read_traffic_hourly_map(), "all")
        payload["hourly_points"] = hourly_points
        payload["chart"] = _build_traffic_chart_from_hourly_points(hourly_points, period)
        if not payload["chart"]:
            payload["chart"] = _synthetic_traffic_chart(payload, period)
        return payload

    def get_logs(self, lines: int = 200) -> list[str]:
        lines = max(1, min(int(lines), 2000))
        api = self._api_client()
        data = _result_or_raise(api.get_logs(lines), default=[])
        if isinstance(data, list):
            return [str(line) for line in data]
        return [str(data)] if data else []

    def get_mode(self) -> dict[str, Any]:
        api = self._api_client()
        mode = api.get_mode()
        if isinstance(mode, str):
            payload: dict[str, Any] = {"outbound_mode": mode, "mode": mode}
        else:
            unwrapped = _result_or_raise(mode, default={})
            payload = unwrapped if isinstance(unwrapped, dict) else {"mode": unwrapped}

        # Реальные параметры берём из полного status JSON (вложенные ключи).
        try:
            raw_status = _result_or_raise(api.get_status(), default={})
        except Exception:
            raw_status = {}
        if isinstance(raw_status, dict):
            singbox = raw_status.get("singbox") if isinstance(raw_status.get("singbox"), dict) else {}
            subnet_block = raw_status.get("subnet") if isinstance(raw_status.get("subnet"), dict) else {}
            outbound = raw_status.get("outbound_mode")
            if isinstance(outbound, str) and outbound:
                payload.setdefault("outbound_mode", outbound)
                payload.setdefault("mode", outbound)
            if isinstance(singbox.get("mtu"), int):
                payload["mtu"] = singbox["mtu"]
            if isinstance(singbox.get("log_level"), str):
                payload["log_level"] = singbox["log_level"]
            fake = subnet_block.get("fake")
            if isinstance(fake, str) and fake:
                payload["subnet"] = fake
            fullvpn_raw = raw_status.get("fullvpn_warp_resolve")
            if isinstance(fullvpn_raw, bool):
                payload["fullvpn"] = fullvpn_raw
            elif isinstance(fullvpn_raw, str):
                payload["fullvpn"] = fullvpn_raw.strip().lower() in {"y", "yes", "1", "true", "on"}
            if isinstance(raw_status.get("autopatch_enabled"), bool):
                payload["autopatch"] = raw_status["autopatch_enabled"]
            if isinstance(raw_status.get("warp_keys_source"), str):
                payload.setdefault("warp_keys_source", raw_status["warp_keys_source"])
            outbound_info = raw_status.get("outbound")
            if isinstance(outbound_info, dict):
                payload["outbound"] = {k: v for k, v in outbound_info.items() if v is not None}
            if isinstance(raw_status.get("outbound_label"), str):
                payload["outbound_label"] = raw_status["outbound_label"]
            for key in ("antizapret_warp_mode", "vpn_warp_mode"):
                if isinstance(raw_status.get(key), str):
                    payload[key] = raw_status[key]
            if isinstance(singbox.get("running"), bool):
                payload["singbox_running"] = singbox["running"]
            if isinstance(singbox.get("enabled"), bool):
                payload["singbox_enabled"] = singbox["enabled"]

        # Fallback на отдельные геттеры, если status не дал значений.
        if "mtu" not in payload:
            getter = getattr(api, "get_mtu", None)
            if callable(getter):
                try:
                    value = getter()
                    if isinstance(value, int):
                        payload["mtu"] = value
                except Exception:  # noqa: BLE001 - optional getter varies across Warper releases
                    logger.debug("Warper status returned without MTU")
        if "log_level" not in payload:
            getter = getattr(api, "get_log_level", None)
            if callable(getter):
                try:
                    value = getter()
                    if isinstance(value, str):
                        payload["log_level"] = value
                except Exception:  # noqa: BLE001 - missing log level must not discard the rest of the status
                    logger.debug("Warper status returned without log level")
        return payload

    def list_warp_keys(self) -> list[str]:
        api = self._api_client()
        lister = getattr(api, "list_warp_keys", None)
        if not callable(lister):
            return []
        try:
            return _normalize_string_list(lister())
        except HTTPException:
            return []

    def list_wg_configs(self) -> list[str]:
        api = self._api_client()
        lister = getattr(api, "list_wg_configs", None)
        if not callable(lister):
            return []
        try:
            return _normalize_string_list(lister())
        except HTTPException:
            return []

    def list_warp_key_items(self) -> list[dict[str, Any]]:
        api = self._api_client()
        lister = getattr(api, "list_warp_keys", None)
        if not callable(lister):
            return []
        try:
            raw = _result_or_raise(lister(), default=[])
        except HTTPException:
            return []
        items: list[dict[str, Any]] = []
        for item in raw if isinstance(raw, list) else []:
            if isinstance(item, str):
                items.append({"source": "", "path": item, "address": "", "is_current": False})
            elif isinstance(item, dict) and isinstance(item.get("path"), str):
                items.append(
                    {
                        "source": str(item.get("source") or ""),
                        "path": item["path"],
                        "address": str(item.get("address") or ""),
                        "is_current": bool(item.get("is_current")),
                    }
                )
        return items

    def list_ovpn_configs(self) -> list[dict[str, Any]]:
        api = self._api_client()
        lister = getattr(api, "list_ovpn_configs", None)
        if not callable(lister):
            return []
        try:
            raw = _result_or_raise(lister(), default=[])
        except HTTPException:
            return []
        items: list[dict[str, Any]] = []
        for item in raw if isinstance(raw, list) else []:
            if isinstance(item, dict) and isinstance(item.get("path"), str):
                items.append(
                    {
                        "path": item["path"],
                        "server": str(item.get("server") or ""),
                        "needs_auth": bool(item.get("needs_auth")),
                        "saved_user": str(item.get("saved_user") or ""),
                    }
                )
        return items

    def set_mode_warp(self, key_source: str | None = None) -> dict[str, Any]:
        setter = self._api_method("set_mode_warp", min_version="1.3.8")
        source = (key_source or "").strip().lower()
        if not source:
            return _result_or_raise(setter(), default={"message": "OK"})
        if source not in WARP_KEY_SOURCES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"key_source должен быть одним из: {', '.join(WARP_KEY_SOURCES)}",
            )
        return _result_or_raise(setter(source), default={"message": "OK"})

    def set_mode_slave(
        self,
        host: str | None = None,
        port: int | None = None,
        key: str | None = None,
        *,
        link: str | None = None,
    ) -> dict[str, Any]:
        link_value = extract_proxy_link(link)
        if not link_value and (host or "").strip().startswith("ss://"):
            link_value = (host or "").strip()
        setter = self._api_method("set_mode_slave", min_version="1.3.8")
        if link_value:
            if not link_value.startswith("ss://"):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ожидается ссылка ss://")
            if _version_tuple(str(getattr(self._api_client(), "version", "") or "")) < (1, 5, 0):
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Ссылка ss:// поддерживается с AZ-WARP 1.5.0 — обновите AZ-WARP на узле",
                )
            logger.info("Warper slave mode requested from proxy link")
            return _result_or_raise(setter(link_value), default={"message": "OK"})
        host_value = (host or "").strip()
        key_value = (key or "").strip()
        if not host_value or not key_value or port is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите ссылку ss:// или host, port и key")
        if not 1 <= int(port) <= 65535:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Порт должен быть 1–65535")
        logger.info("Warper slave mode requested host=%s port=%s", host_value, int(port))
        return _result_or_raise(setter(host_value, int(port), key_value), default={"message": "OK"})

    def set_mode_vless(self, link: str) -> dict[str, Any]:
        value = extract_proxy_link(link)
        if not value.startswith("vless://"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ожидается ссылка vless://")
        return _result_or_raise(self._api_method("set_mode_vless")(value), default={"message": "OK"})

    def set_mode_hy2(self, link: str) -> dict[str, Any]:
        value = extract_proxy_link(link)
        if not value.startswith(("hy2://", "hysteria2://")):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ожидается ссылка hy2:// или hysteria2://")
        return _result_or_raise(self._api_method("set_mode_hy2")(value), default={"message": "OK"})

    def set_mode_openvpn(
        self,
        config_path: str,
        username: str | None = None,
        password: str | None = None,
    ) -> dict[str, Any]:
        path_value = _validate_warper_config_path(
            config_path, suffix=".ovpn", empty_detail="Укажите путь к файлу .ovpn"
        )
        user_value = (username or "").strip() or None
        if user_value and not password:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите пароль OpenVPN")
        setter = self._api_method("set_mode_openvpn")
        return _result_or_raise(
            setter(path_value, user_value, password if user_value else None),
            default={"message": "OK"},
        )

    def forget_ovpn_credentials(self, config_path: str) -> dict[str, Any]:
        path_value = _validate_warper_config_path(
            config_path, suffix=".ovpn", empty_detail="Укажите путь к файлу .ovpn"
        )
        return _result_or_raise(self._api_method("forget_ovpn_credentials")(path_value), default={"message": "OK"})

    def set_mode_wg(self, config_path: str) -> dict[str, Any]:
        path_value = _validate_warper_config_path(
            config_path, suffix=".conf", empty_detail="Укажите путь к .conf"
        )
        api = self._api_client()
        setter = getattr(api, "set_mode_wg", None)
        if not callable(setter):
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="set_mode_wg недоступен в warper_api")
        return _result_or_raise(setter(path_value), default={"message": "OK"})

    def set_fullvpn(self, *, enable: bool) -> dict[str, Any]:
        api = self._api_client()
        setter = getattr(api, "set_fullvpn", None)
        if not callable(setter):
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="set_fullvpn недоступен в warper_api")
        return _result_or_raise(setter(enable), default={"message": "OK"})

    def set_subnet(self, subnet: str) -> dict[str, Any]:
        subnet_value = (subnet or "").strip()
        if not subnet_value:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите подсеть")
        try:
            ipaddress.ip_network(subnet_value, strict=False)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Некорректная подсеть: {subnet}") from exc
        api = self._api_client()
        setter = getattr(api, "set_subnet", None)
        if not callable(setter):
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="set_subnet недоступен в warper_api")
        return _result_or_raise(setter(subnet_value), default={"message": "OK"})

    def set_mtu(self, mtu: int) -> dict[str, Any]:
        if not 1280 <= int(mtu) <= 1500:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="MTU должен быть в диапазоне 1280–1500")
        api = self._api_client()
        return _result_or_raise(api.set_mtu(int(mtu)), default={"message": "OK"})

    def set_log_level(self, level: str) -> dict[str, Any]:
        allowed = {"debug", "info", "warn", "error"}
        level = level.strip().lower()
        if level not in allowed:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Уровень логов: {', '.join(sorted(allowed))}")
        api = self._api_client()
        return _result_or_raise(api.set_log_level(level), default={"message": "OK"})

    def singbox_action(self, action: str) -> dict[str, Any]:
        if action not in SINGBOX_ACTIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Допустимо: {', '.join(SINGBOX_ACTIONS)}",
            )
        default = {"message": f"sing-box {action}: ok", "success": True}
        if action == "upgrade":
            return _result_or_raise(self._api_method("singbox_upgrade")(), default=default)
        method = getattr(self._api_client(), f"singbox_{action}", None)
        if callable(method):
            return _result_or_raise(method(), default=default)
        return _singbox_systemctl(action)

    def singbox_status(self) -> dict[str, Any]:
        data = _result_or_raise(self._api_method("singbox_status")(), default={})
        if not isinstance(data, dict):
            return {}
        payload: dict[str, Any] = {
            "active": data.get("active") == "active",
            "enabled": data.get("enabled") == "enabled",
            "state": data.get("active") or "unknown",
            "version": data.get("version") or None,
            "log_level": data.get("log_level") or None,
        }
        try:
            payload["mtu"] = int(data["mtu"])
        except (KeyError, TypeError, ValueError):
            payload["mtu"] = None
        return payload

    def set_autopatch(self, *, enable: bool) -> dict[str, Any]:
        return _result_or_raise(self._api_method("set_autopatch", min_version="1.3.8")(enable), default={"message": "OK"})

    def resync(self) -> dict[str, Any]:
        return _result_or_raise(self._api_method("resync")(), default={"message": "OK"})

    def restart_kresd(self) -> dict[str, Any]:
        """Re-patch kresd and restart it even when the domain list did not change (`warper sync --force`)."""
        api = self._api_client()
        # Before 1.5.1 `warper sync` ignores --force and skips the restart without saying so.
        if _version_tuple(str(getattr(api, "version", "") or "")) < (1, 5, 1):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Перезапуск kresd поддерживается с AZ-WARP 1.5.1 — обновите AZ-WARP на узле",
            )
        # `warper sync` only patches kresd while AZ-WARP is active; otherwise it just syncs files.
        if not api.is_active():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="AZ-WARP не активен (sing-box остановлен или DNS не пропатчен) — kresd не перезапускался. "
                "Запустите sing-box или выполните resync.",
            )
        from warper_api._runner import run_warper  # noqa: PLC0415

        return _result_or_raise(run_warper("sync", "--force", timeout=120), default={"message": "kresd перезапущен"})

    def update_lists(self) -> dict[str, Any]:
        return _result_or_raise(self._api_method("update_lists")(), default={"message": "OK"})

    def get_auto_resolve(self) -> dict[str, Any]:
        result = self._api_method("get_auto_resolve")()
        data = _result_or_raise(result, default=getattr(result, "message", None) or False)
        if isinstance(data, dict):
            data = data.get("message") or data.get("enabled")
        if isinstance(data, str):
            data = data.strip().lower() == "enabled"
        return {"enabled": bool(data)}

    def set_auto_resolve(self, *, enable: bool) -> dict[str, Any]:
        return _result_or_raise(self._api_method("set_auto_resolve")(enable), default={"message": "OK"})

    def resolve_sync(self, *, force: bool = False) -> dict[str, Any]:
        return _result_or_raise(self._api_method("resolve_sync")(force), default={"message": "OK"})

    def resolve_clean(self, domain: str | None = None) -> dict[str, Any]:
        value = (domain or "").strip()
        normalized = _normalize_domain(value) if value else None
        return _result_or_raise(self._api_method("resolve_clean")(normalized), default={"message": "OK"})

    def list_ip_routes(self) -> list[str]:
        data = _result_or_raise(self._api_method("list_ip_routes", min_version="1.3.8")(), default=[])
        return [str(item) for item in data] if isinstance(data, list) else []

    def clear_ip_routes(self) -> dict[str, Any]:
        return _result_or_raise(self._api_method("clear_ip_routes")(), default={"message": "OK"})

    def get_subnets(self) -> dict[str, str]:
        data = _result_or_raise(self._api_method("get_subnets")(), default={})
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def _catalog_method(self, name: str):
        api = self._api_client()
        method = getattr(api, name, None)
        if not callable(method):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"{name} недоступен в warper_api. Обновите AZ-WARP на узле (нужна версия ≥ 1.3.8).",
            )
        return method

    def catalog_search(self, query: str = "") -> list[dict[str, Any]]:
        method = self._catalog_method("catalog_search")
        data = _result_or_raise(method((query or "").strip()), default=[])
        return data if isinstance(data, list) else []

    def catalog_show(self, name: str) -> dict[str, Any]:
        list_name = (name or "").strip().lower()
        if not list_name:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите имя категории")
        method = self._catalog_method("catalog_show")
        data = _result_or_raise(method(list_name), default={})
        return data if isinstance(data, dict) else {}

    def catalog_add(self, name: str) -> dict[str, Any]:
        list_name = (name or "").strip().lower()
        if not list_name:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите имя категории")
        method = self._catalog_method("catalog_add")
        return _result_or_raise(method(list_name), default={"message": "OK"})

    def catalog_remove(self, name: str) -> dict[str, Any]:
        list_name = (name or "").strip().lower()
        if not list_name:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Укажите имя категории")
        method = self._catalog_method("catalog_remove")
        return _result_or_raise(method(list_name), default={"message": "OK"})

    def catalog_update(self, name: str = "") -> dict[str, Any]:
        list_name = (name or "").strip().lower()
        method = self._catalog_method("catalog_update")
        return _result_or_raise(method(list_name), default={"message": "OK"})

    def catalog_list_installed(self) -> list[dict[str, Any]]:
        method = self._catalog_method("catalog_list_installed")
        data = _result_or_raise(method(), default=[])
        return data if isinstance(data, list) else []

    def catalog_refresh_cache(self) -> dict[str, Any]:
        method = self._catalog_method("catalog_refresh_cache")
        return _result_or_raise(method(), default={"message": "OK"})

    def _updates_method(self, name: str):
        api = self._api_client()
        method = getattr(api, name, None)
        if not callable(method):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"{name} недоступен в warper_api. Обновите AZ-WARP на узле (нужна версия ≥ 1.4.0).",
            )
        return method

    def check_for_updates(self, *, force: bool = False) -> dict[str, Any]:
        result = self._updates_method("check_for_updates")(force=force)
        if hasattr(result, "data") and isinstance(result.data, dict):
            payload = dict(result.data)
            message = getattr(result, "message", None)
            if message:
                payload["message"] = message
        else:
            unwrapped = _result_or_raise(result, default={})
            payload = unwrapped if isinstance(unwrapped, dict) else {"raw": unwrapped}
        pending = is_update_pending()
        payload["update_pending"] = pending
        if pending:
            payload["update_available"] = True
            payload["message"] = (
                "Обновление AZ-WARP не завершено (его запускала старая версия). "
                "Запустите обновление ещё раз, чтобы доустановить sing-box, модули и таймеры."
            )
        return payload

    def _after_update(self) -> None:
        self._api = None
        _purge_warper_api_modules()
        try:
            invalidate = getattr(self._api_client(), "invalidate_version_cache", None)
            if callable(invalidate):
                invalidate()
        except Exception:  # noqa: BLE001 - cleanup must not mask the update outcome
            logger.debug("Warper version cache invalidation failed")

    def apply_update(self, timeout: int = 600) -> dict[str, Any]:
        timeout = max(60, min(int(timeout), 900))
        try:
            return _result_or_raise(self._updates_method("update")(timeout=timeout), default={"message": "OK"})
        finally:
            self._after_update()

    def _acquire_update_lock(self):
        WARPER_UPDATE_LOCK.parent.mkdir(parents=True, exist_ok=True)
        handle = WARPER_UPDATE_LOCK.open("a+", encoding="utf-8")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return None
        return handle

    @staticmethod
    def _kill_update_process_group(proc) -> None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except OSError:
                pass

    @staticmethod
    def _iter_update_stdout(proc, deadline: float) -> Iterator[str]:
        stdout = proc.stdout
        if stdout is None:
            return
        lines: queue.Queue[str | None] = queue.Queue()

        def _reader() -> None:
            try:
                for raw in iter(stdout.readline, ""):
                    lines.put(raw)
            finally:
                lines.put(None)

        thread = threading.Thread(target=_reader, name="warper-update-reader", daemon=True)
        thread.start()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Таймаут обновления AZ-WARP: процесс не завершился вовремя")
            try:
                item = lines.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError("Таймаут обновления AZ-WARP: процесс не завершился вовремя") from exc
            if item is None:
                return
            yield item

    def iter_update_stream_events(self) -> Iterator[dict[str, Any]]:
        lock_handle = self._acquire_update_lock()
        if lock_handle is None:
            yield {"event": "error", "detail": "Обновление AZ-WARP уже выполняется: lock занят"}
            return
        proc = None
        try:
            stream_fn = self._updates_method("update_stream")
            proc, err = stream_fn()
            if err:
                yield {"event": "error", "detail": err}
                return
            if proc is None:
                yield {"event": "error", "detail": "Не удалось запустить обновление"}
                return
            if proc.stdout is None:
                yield {"event": "error", "detail": "stdout обновления недоступен"}
                return
            deadline = time.monotonic() + WARPER_UPDATE_STREAM_TIMEOUT_SECONDS
            for line in self._iter_update_stdout(proc, deadline):
                if line:
                    yield {"event": "log", "line": line.rstrip("\n")}
            remaining = max(0.0, deadline - time.monotonic())
            if proc.poll() is None:
                if remaining <= 0:
                    raise TimeoutError("Таймаут обновления AZ-WARP: процесс не завершился вовремя")
                rc = proc.wait(timeout=min(float(WARPER_UPDATE_WAIT_TIMEOUT_SECONDS), remaining))
            else:
                rc = proc.returncode
            self._after_update()
            done: dict[str, Any] = {"event": "done", "return_code": rc, "success": rc == 0}
            if rc == 0 and is_update_pending():
                done["update_pending"] = True
            yield done
        except TimeoutError as exc:
            yield {"event": "error", "detail": str(exc) or "Таймаут обновления AZ-WARP"}
        except subprocess.TimeoutExpired:
            yield {"event": "error", "detail": "Таймаут обновления AZ-WARP"}
        except Exception as exc:
            yield {"event": "error", "detail": str(exc)}
        finally:
            try:
                if proc is not None and proc.poll() is None:
                    self._kill_update_process_group(proc)
            finally:
                lock_handle.close()


def _singbox_systemctl(action: str) -> dict[str, Any]:
    """Fallback for AZ-WARP < 1.5.0, where warper_api has no singbox_* method."""
    try:
        proc = subprocess.run(
            ["systemctl", action, "sing-box"],
            capture_output=True,
            text=True,
            timeout=90,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Таймаут: sing-box {action}",
        ) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Не удалось выполнить systemctl {action} sing-box: {exc}",
        ) from exc

    if proc.returncode != 0:
        stderr = (proc.stderr or proc.stdout or "").strip()
        detail = f"sing-box {action}: ошибка"
        if stderr:
            detail = f"{detail} ({stderr[:300]})"
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=detail)

    return {"message": f"sing-box {action}: ok", "success": True}


_DOCTOR_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


def _normalize_doctor_checks(items: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            normalized.append({"status": "info", "text": item})
            continue
        if not isinstance(item, dict):
            continue
        text = item.get("text") or item.get("check") or item.get("name") or item.get("message") or ""
        raw_status = str(item.get("status") or item.get("result") or "info").lower()
        if raw_status in {"ok", "pass", "1", "true", "success"}:
            check_status = "ok"
        elif raw_status in {"error", "fail", "failed", "0", "false"}:
            check_status = "error"
        elif raw_status in {"warn", "warning"}:
            check_status = "warn"
        else:
            check_status = "info"
        normalized.append({"status": check_status, "text": str(text)})
    return normalized


def _parse_doctor_stdout(stdout: str) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for raw_line in stdout.splitlines():
        line = _DOCTOR_ANSI_RE.sub("", raw_line).strip()
        if not line:
            continue
        if line.startswith("==") or line.startswith("--") or "WARPER DOCTOR" in line:
            continue
        if "Диагностика завершена" in line:
            continue
        check_status = "info"
        if line.startswith("✔"):
            check_status = "ok"
        elif line.startswith("✘"):
            check_status = "error"
        elif line.startswith("!"):
            check_status = "warn"
        text = re.sub(r"^[✔✘!]\s*", "", line)
        checks.append({"status": check_status, "text": text})
    return checks


def _normalize_domain_items(items: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            normalized.append({"name": item, "domain": item, "type": "user", "enabled": True})
            continue
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("domain") or ""
        normalized.append(
            {
                **item,
                "name": name,
                "domain": item.get("domain") or name,
                "type": item.get("type") or "user",
                "enabled": item.get("enabled", item.get("status") == "1"),
            }
        )
    return normalized


def _safe_version(api: Any) -> str | None:
    try:
        result = api.get_version()
        if result and getattr(result, "ok", False):
            data = result.data
            if isinstance(data, str):
                return data
            if isinstance(data, dict):
                return data.get("version")
    except Exception:
        return None
    return None


def run_warper_action(operation: str, **kwargs: Any) -> Any:
    """Dispatch for node agent; converts service exceptions to HTTPException."""
    service = WarperService()
    actions = {
        "health": lambda: service.get_health(),
        "exits_action": lambda: service.exits_action(kwargs.get("action", ""), kwargs.get("payload", {})),
        "status": lambda: service.get_status(),
        "doctor": lambda: service.doctor(),
        "toggle": lambda: service.toggle(),
        "list_domains": lambda: service.list_domains(),
        "domains_bundle": lambda: service.get_domains_bundle(),
        "add_domain": lambda: service.add_domain(kwargs["domain"]),
        "remove_domain": lambda: service.remove_domain(kwargs["domain"]),
        "sync_domains": lambda: service.sync_domains(),
        "add_domains_bulk": lambda: service.add_domains_bulk(kwargs["domains"]),
        "set_domain_list": lambda: service.set_domain_list(kwargs["name"], enable=kwargs["enable"]),
        "get_user_domains_text": lambda: service.get_user_domains_text(),
        "save_user_domains_text": lambda: service.save_user_domains_text(kwargs["text"]),
        "get_ip_ranges_text": lambda: service.get_ip_ranges_text(),
        "save_ip_ranges_text": lambda: service.save_ip_ranges_text(kwargs["text"]),
        "list_warp_keys": lambda: service.list_warp_keys(),
        "list_warp_key_items": lambda: service.list_warp_key_items(),
        "list_wg_configs": lambda: service.list_wg_configs(),
        "list_ovpn_configs": lambda: service.list_ovpn_configs(),
        "set_mode_warp": lambda: service.set_mode_warp(kwargs.get("key_source")),
        "set_mode_slave": lambda: service.set_mode_slave(
            kwargs.get("host"), kwargs.get("port"), kwargs.get("key"), link=kwargs.get("link")
        ),
        "set_mode_wg": lambda: service.set_mode_wg(kwargs["config_path"]),
        "set_mode_vless": lambda: service.set_mode_vless(kwargs["link"]),
        "set_mode_hy2": lambda: service.set_mode_hy2(kwargs["link"]),
        "set_mode_openvpn": lambda: service.set_mode_openvpn(
            kwargs["config_path"], kwargs.get("username"), kwargs.get("password")
        ),
        "forget_ovpn_credentials": lambda: service.forget_ovpn_credentials(kwargs["config_path"]),
        "set_fullvpn": lambda: service.set_fullvpn(enable=kwargs["enable"]),
        "set_autopatch": lambda: service.set_autopatch(enable=kwargs["enable"]),
        "set_subnet": lambda: service.set_subnet(kwargs["subnet"]),
        "resync": lambda: service.resync(),
        "restart_kresd": lambda: service.restart_kresd(),
        "update_lists": lambda: service.update_lists(),
        "get_auto_resolve": lambda: service.get_auto_resolve(),
        "set_auto_resolve": lambda: service.set_auto_resolve(enable=kwargs["enable"]),
        "resolve_sync": lambda: service.resolve_sync(force=kwargs.get("force", False)),
        "resolve_clean": lambda: service.resolve_clean(kwargs.get("domain")),
        "list_ip_routes": lambda: service.list_ip_routes(),
        "clear_ip_routes": lambda: service.clear_ip_routes(),
        "get_subnets": lambda: service.get_subnets(),
        "singbox_status": lambda: service.singbox_status(),
        "list_ip_ranges": lambda: service.list_ip_ranges(),
        "add_ip_range": lambda: service.add_ip_range(kwargs["cidr"]),
        "remove_ip_range": lambda: service.remove_ip_range(kwargs["cidr"]),
        "sync_ip_ranges": lambda: service.sync_ip_ranges(),
        "set_ip_route_mode": lambda: service.set_ip_route_mode(kwargs["mode"]),
        "set_ip_export": lambda: service.set_ip_export(enable=kwargs["enable"]),
        "get_traffic": lambda: service.get_traffic(kwargs.get("period", "today")),
        "get_logs": lambda: service.get_logs(kwargs.get("lines", 200)),
        "get_mode": lambda: service.get_mode(),
        "set_mtu": lambda: service.set_mtu(kwargs["mtu"]),
        "set_log_level": lambda: service.set_log_level(kwargs["level"]),
        "singbox_action": lambda: service.singbox_action(kwargs["action"]),
        "catalog_search": lambda: service.catalog_search(kwargs.get("query", "")),
        "catalog_show": lambda: service.catalog_show(kwargs["name"]),
        "catalog_add": lambda: service.catalog_add(kwargs["name"]),
        "catalog_remove": lambda: service.catalog_remove(kwargs["name"]),
        "catalog_update": lambda: service.catalog_update(kwargs.get("name", "")),
        "catalog_list_installed": lambda: service.catalog_list_installed(),
        "catalog_refresh_cache": lambda: service.catalog_refresh_cache(),
        "check_for_updates": lambda: service.check_for_updates(force=kwargs.get("force", False)),
        "apply_update": lambda: service.apply_update(kwargs.get("timeout", 600)),
    }
    if operation not in actions:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown action")
    try:
        return actions[operation]()
    except (WarperNotInstalledError, HTTPException) as exc:
        raise _http_exception_from_service(exc) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc) or "Ошибка WARPER",
        ) from exc
