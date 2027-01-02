"""Client endpoint formatting and approximate IP geolocation."""

from __future__ import annotations

import ipaddress
import logging
import re
import time
from pathlib import Path
from threading import Lock

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

# OpenVPN status may prefix peers as tcp4:, udp4-server:, tcp6-client:, etc.
_PROTOCOL_PREFIX_RE = re.compile(
    r"^(?:udp|tcp)[46](?:-(?:server|client))?:",
    re.IGNORECASE,
)
_GEO_CACHE_TTL_SECONDS = 86_400
_GEO_CACHE_MAX_ENTRIES = 2_000
_geo_cache: dict[str, tuple[float, dict[str, str | None]]] = {}
_geo_cache_lock = Lock()
_local_geo_initialized = False
_geo_signature = None
_geo_load_lock = Lock()
_GEO_NETWORK_PAUSE_SECONDS = 300
_geo_network_retry_at = 0.0


def strip_protocol_prefix(address: str) -> str:
    addr = (address or "").strip()
    return _PROTOCOL_PREFIX_RE.sub("", addr, count=1).strip()


def parse_client_endpoint(real_address: str | None) -> dict[str, str | None]:
    if not real_address or not real_address.strip():
        return {
            "client_ip": None,
            "port": None,
            "display_address": "—",
            "lookup_ip": None,
        }

    addr = strip_protocol_prefix(real_address)
    if addr.startswith("["):
        end = addr.find("]")
        if end != -1:
            client_ip = addr[: end + 1]
            lookup_ip = client_ip.strip("[]")
            rest = addr[end + 1 :].lstrip(":")
            port = rest if rest.isdigit() else None
            display_address = f"{client_ip}:{port}" if port else client_ip
            return {
                "client_ip": client_ip,
                "port": port,
                "display_address": display_address,
                "lookup_ip": lookup_ip,
            }

    host, _, maybe_port = addr.rpartition(":")
    if maybe_port.isdigit():
        return {
            "client_ip": host,
            "port": maybe_port,
            "display_address": f"{host}:{maybe_port}",
            "lookup_ip": host,
        }

    return {
        "client_ip": addr,
        "port": None,
        "display_address": addr,
        "lookup_ip": addr,
    }


def normalize_client_ip(real_address: str | None) -> str:
    parsed = parse_client_endpoint(real_address)
    return parsed["client_ip"] or parsed["lookup_ip"] or "неизвестно"


def _is_public_ip(ip: str | None) -> bool:
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip.strip("[]"))
    except ValueError:
        return False
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
    )


def _read_geo_cache(ip: str) -> dict[str, str | None] | None:
    with _geo_cache_lock:
        cached = _geo_cache.get(ip)
        if not cached:
            return None
        cached_at, payload = cached
        if time.time() - cached_at > _GEO_CACHE_TTL_SECONDS:
            _geo_cache.pop(ip, None)
            return None
        return payload


def _write_geo_cache(ip: str, payload: dict[str, str | None]) -> None:
    with _geo_cache_lock:
        if len(_geo_cache) >= _GEO_CACHE_MAX_ENTRIES:
            # Вытесняем старейшую половину, а не чистим весь кэш: полная очистка
            # на большой установке даёт всплеск запросов к ip-api.
            for stale in sorted(_geo_cache, key=lambda key: _geo_cache[key][0])[
                : _GEO_CACHE_MAX_ENTRIES // 2
            ]:
                _geo_cache.pop(stale, None)
        _geo_cache[ip] = (time.time(), payload)


def _empty_geo() -> dict[str, str | None]:
    return {
        "city": None,
        "country": None,
        "isp": None,
        "location_label": None,
        "geo_label": None,
    }


def build_geo_label(city: str | None, isp: str | None) -> str | None:
    parts = [part for part in (city, isp) if part]
    return " · ".join(parts) if parts else None


def _geo_from_api_item(item: dict) -> dict[str, str | None]:
    if item.get("status") != "success":
        return _empty_geo()
    city = (item.get("city") or "").strip() or None
    country = (item.get("country") or "").strip() or None
    isp = (item.get("isp") or item.get("org") or "").strip() or None
    location_parts = [part for part in (city, country) if part]
    location_label = ", ".join(location_parts) if location_parts else None
    return {
        "city": city,
        "country": country,
        "isp": isp,
        "location_label": location_label,
        "geo_label": build_geo_label(city, isp),
    }


def _file_id(path: Path | None):
    try:
        info = path.stat() if path else None
        return (info.st_ino, info.st_mtime_ns) if info else None
    except OSError:
        return None


def _ensure_local_geo_loaded() -> None:
    global _local_geo_initialized, _geo_signature
    from app.services import geoip_local

    settings = get_settings()
    city = _resolve_geoip_path(Path(settings.geoip_city_mmdb_path))
    asn = _resolve_geoip_path(Path(settings.geoip_asn_mmdb_path)) if settings.geoip_asn_mmdb_path else None
    with _geo_load_lock:
        signature = (city, _file_id(city), asn, _file_id(asn))
        if _local_geo_initialized and _geo_signature == signature:
            return
        geoip_local.try_load_geoip_databases(city, asn, force=True)
        _local_geo_initialized = True
        _geo_signature = signature
        with _geo_cache_lock:
            _geo_cache.clear()


def is_local_geoip_loaded() -> bool:
    _ensure_local_geo_loaded()
    from app.services import geoip_local

    return geoip_local.is_geoip_db_loaded()


def _resolve_geoip_path(path: Path | None) -> Path | None:
    if path is None:
        return None
    if path.is_absolute():
        return path
    app_root = Path(__file__).resolve().parents[2]
    return app_root / path


def _geoip_file_status(path: Path | None, key: str) -> dict[str, int | bool | None]:
    from app.services.geoip_updates import InvalidRelease, _version

    version = None
    try:
        info = path.stat() if path and path.is_file() else None
    except OSError:
        info = None
    if info and path:
        try:
            version = _version(path, "GeoLite2-City" if key == "city" else "GeoLite2-ASN")
        except InvalidRelease:
            pass  # Keep file details even when its release cannot be verified.
    return {
        f"{key}_version": version,
        f"{key}_mmdb_exists": info is not None,
        f"{key}_bytes": info.st_size if info else None,
        f"{key}_mtime": int(info.st_mtime) if info else None,
    }


def get_geoip_status() -> dict[str, bool | int | str | None]:
    """Return local GeoIP DB onboarding status for admin UI."""
    _ensure_local_geo_loaded()
    from app.services import geoip_local

    settings = get_settings()
    resolved_city = _resolve_geoip_path(Path(settings.geoip_city_mmdb_path))
    resolved_asn = _resolve_geoip_path(
        Path(settings.geoip_asn_mmdb_path) if settings.geoip_asn_mmdb_path else None
    )
    loaded = geoip_local.is_geoip_db_loaded()
    return {
        "loaded": loaded,
        "source": "local" if loaded else "ip-api",
        "city_mmdb_path": str(resolved_city) if resolved_city else None,
        "asn_mmdb_path": str(resolved_asn) if resolved_asn else None,
        **_geoip_file_status(resolved_city, "city"),
        **_geoip_file_status(resolved_asn, "asn"),
    }


def _lookup_local_geo(lookup_ip: str) -> dict[str, str | None] | None:
    _ensure_local_geo_loaded()
    from app.services import geoip_local

    if not geoip_local.is_geoip_db_loaded():
        return None
    return geoip_local.lookup_geo_local(lookup_ip)


def lookup_ip_geo(ip: str | None, *, allow_network: bool = True) -> dict[str, str | None]:
    lookup_ip = (ip or "").strip("[]")
    if not lookup_ip or not _is_public_ip(lookup_ip):
        return _empty_geo()

    _ensure_local_geo_loaded()
    cached = _read_geo_cache(lookup_ip)
    if cached is not None:
        return cached

    local_payload = _lookup_local_geo(lookup_ip)
    if local_payload is not None:
        _write_geo_cache(lookup_ip, local_payload)
        return local_payload

    if not allow_network:
        return _empty_geo()

    try:
        with httpx.Client(timeout=3.0) as client:
            response = client.get(
                f"http://ip-api.com/json/{lookup_ip}",
                params={"fields": "status,message,city,country,isp,org,query"},
            )
            response.raise_for_status()
            payload = _geo_from_api_item(response.json())
    except Exception:
        payload = _empty_geo()

    _write_geo_cache(lookup_ip, payload)
    return payload


def lookup_ips_geo(
    ips: list[str | None], *, allow_network: bool = True
) -> dict[str, dict[str, str | None]]:
    global _geo_network_retry_at
    normalized_ips: list[str] = []
    seen: set[str] = set()
    for ip in ips:
        lookup_ip = (ip or "").strip("[]")
        if not lookup_ip or lookup_ip in seen or not _is_public_ip(lookup_ip):
            continue
        seen.add(lookup_ip)
        normalized_ips.append(lookup_ip)

    results: dict[str, dict[str, str | None]] = {}
    to_fetch: list[str] = []
    use_local_only = is_local_geoip_loaded()

    for lookup_ip in normalized_ips:
        cached = _read_geo_cache(lookup_ip)
        if cached is not None:
            results[lookup_ip] = cached
            continue
        if use_local_only:
            payload = _lookup_local_geo(lookup_ip) or _empty_geo()
            results[lookup_ip] = payload
            _write_geo_cache(lookup_ip, payload)
        elif allow_network and time.monotonic() >= _geo_network_retry_at:
            to_fetch.append(lookup_ip)
        else:
            # Cache-only best effort: no local DB and network disabled, so do not
            # turn hundreds of historical IPs into minutes of ip-api timeouts.
            results[lookup_ip] = _empty_geo()

    # ip-api /batch принимает максимум 100 элементов: режем на пачки, иначе
    # адреса после первой сотни остаются с пустым городом/ISP молча.
    for start in range(0, len(to_fetch), 100):
        chunk = to_fetch[start : start + 100]
        batch_payload = [
            {"query": lookup_ip, "fields": "status,message,city,country,isp,org,query"}
            for lookup_ip in chunk
        ]
        try:
            with httpx.Client(timeout=5.0) as client:
                response = client.post("http://ip-api.com/batch", json=batch_payload)
                response.raise_for_status()
                for item in response.json():
                    lookup_ip = (item.get("query") or "").strip()
                    if not lookup_ip:
                        continue
                    payload = _geo_from_api_item(item)
                    results[lookup_ip] = payload
                    _write_geo_cache(lookup_ip, payload)
        except Exception:  # noqa: BLE001 - geo is optional; asking address by address took minutes
            logger.info("ip-api.com is unavailable; next attempt in %d s", _GEO_NETWORK_PAUSE_SECONDS)
            _geo_network_retry_at = time.monotonic() + _GEO_NETWORK_PAUSE_SECONDS
            break

    for lookup_ip in to_fetch:
        results.setdefault(lookup_ip, _empty_geo())

    return results
