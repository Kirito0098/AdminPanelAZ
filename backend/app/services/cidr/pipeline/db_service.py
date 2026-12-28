"""Service for downloading provider CIDRs and storing them in the database.

The nightly cron job calls refresh_all_providers() to populate ProviderCidr table.
Web UI then reads from DB when generating the final CIDR .txt files.
"""

import hashlib
import json
import logging
import math
import os
import re
import threading
import time
from copy import deepcopy
from collections import defaultdict
from concurrent.futures import (
    FIRST_COMPLETED,
    ThreadPoolExecutor,
    as_completed,
    wait,
)
from datetime import datetime, timezone
from itertools import chain
from pathlib import Path

from app.services.cidr.pipeline.ipv4_ranges import (
    IPV4_MAX,
    collapse_ranges,
    format_ipv4_cidr,
    merge_ranges,
    parse_ipv4_cidr,
    split_range,
)

logger = logging.getLogger(__name__)

# Lazy import to avoid circular deps at module load time
_models = None


def _get_models():
    global _models
    if _models is None:
        from app import models as m
        _models = m
    return _models


def _safe_progress(progress_callback, pct, stage) -> None:
    if progress_callback is None:
        return
    try:
        progress_callback(pct, stage)
    except Exception:
        logger.debug("CIDR progress callback failed at %s", stage, exc_info=True)


def _commit_db_with_retry(db) -> None:
    from sqlalchemy.exc import OperationalError

    for attempt in range(5):
        try:
            db.commit()
            return
        except OperationalError as exc:
            if "database is locked" not in str(exc).lower() or attempt == 4:
                raise
            time.sleep(0.1 * (attempt + 1))


_UNSET = object()

from app.services.app_setting_store import _get_setting, _set_setting
from app.services.cidr.pipeline.download import _download_text as _download_cidr_text

# Парсинг CIDR/ASN вынесен в db_extract.py; имена реэкспортируются для совместимости
# (db_service.ASN_TOKEN_PATTERN, db_service._extract_cidrs_with_meta и т.д.).
from app.services.cidr.pipeline.db_extract import (  # noqa: E402
    _extract_asns_from_source_name,
    _extract_asns_from_sources,
    _extract_asns_from_url,
    _extract_cidrs_with_meta,
    _normalize_asn,
)

RIPE_ANNOUNCED_PREFIXES_URL = "https://stat.ripe.net/data/announced-prefixes/data.json?resource=AS{asn}"
RIPE_GEO_BY_ASN_URL = "https://stat.ripe.net/data/maxmind-geo-lite-announced-by-as/data.json?resource=AS{asn}"
RIPE_BGP_STATE_URL = "https://stat.ripe.net/data/bgp-state/data.json?resource=AS{asn}"


def _read_positive_int_env(name, default):
    raw = os.getenv(name)
    if raw is None:
        return int(default)

    try:
        parsed = int(str(raw).strip())
    except (TypeError, ValueError):
        return int(default)

    if parsed <= 0:
        return int(default)

    return parsed


ASN_DISCOVERY_MAX_PER_PROVIDER = _read_positive_int_env(
    "CIDR_DB_ASN_DISCOVERY_MAX_PER_PROVIDER",
    256,
)
ASN_FETCH_WORKERS = _read_positive_int_env(
    "CIDR_DB_ASN_FETCH_WORKERS",
    4,
)
SOURCE_FETCH_WORKERS = _read_positive_int_env(
    "CIDR_DB_SOURCE_FETCH_WORKERS",
    4,
)
# Providers downloaded concurrently in the fetch phase of refresh_all_providers.
PROVIDER_FETCH_WORKERS = _read_positive_int_env(
    "CIDR_DB_PROVIDER_FETCH_WORKERS",
    3,
)
# Main-thread heartbeat while providers are being downloaded.
PROVIDER_FETCH_HEARTBEAT_SECONDS = 3.0
SOURCE_CACHE_TTL_SECONDS = _read_positive_int_env(
    "CIDR_DB_SOURCE_CACHE_TTL_SECONDS",
    900,
)
SOURCE_DISK_CACHE_MAX_AGE_SECONDS = _read_positive_int_env(
    "CIDR_DB_SOURCE_DISK_CACHE_MAX_AGE_SECONDS",
    7 * 24 * 60 * 60,
)
# Bound the on-disk source cache; oldest entries are evicted first.
SOURCE_DISK_CACHE_MAX_BYTES = 200 * 1024 * 1024
ASN_FETCH_SOURCE_TIMEOUT_SECONDS = _read_positive_int_env(
    "CIDR_DB_ASN_FETCH_TIMEOUT",
    30,
)
SOURCE_FETCH_TIMEOUT_SECONDS = _read_positive_int_env(
    "CIDR_DB_SOURCE_FETCH_TIMEOUT",
    90,
)
SOURCE_FETCH_RETRIES = _read_positive_int_env(
    "CIDR_DB_SOURCE_FETCH_RETRIES",
    3,
)
ASN_OPTIONAL_SOURCE_TIMEOUT_SECONDS = _read_positive_int_env(
    "CIDR_DB_ASN_OPTIONAL_FETCH_TIMEOUT",
    3,
)
OPTIONAL_SOURCE_GRACE_SECONDS = _read_positive_int_env(
    "CIDR_DB_OPTIONAL_SOURCE_GRACE",
    3,
)
ASN_FETCH_ATTEMPTS = _read_positive_int_env(
    "CIDR_DB_ASN_FETCH_ATTEMPTS",
    3,
)
CIDR_FALLBACK_DROP_RATIO_WITH_ERRORS = 0.45
CIDR_FALLBACK_MIN_CANDIDATE = _read_positive_int_env(
    "CIDR_DB_FALLBACK_MIN_CANDIDATE",
    500,
)


_CIDR_DB_USER_AGENT = "AdminAntizapret-CIDR-DB/1.0"
_GEO_FALLBACK_STATE = threading.local()


from app.services.cidr.pipeline.dbip_geo import (  # noqa: E402
    DbipGeo,
    dbip_marker_version as _extract_dbip_version,
    is_dbip_version as _is_valid_dbip_version,
)


_ANTIFILTER_SHRUNK_KEY = "cidr_antifilter_shrunk_to"


def _strip_dbip_marker(source):
    if not isinstance(source, str):
        return ""
    text = source.strip().rstrip("; ").strip()
    if text.startswith("dbip:"):
        return text.split(";", 1)[1].strip() if ";" in text else ""
    return text


def _create_dbip_geo():
    # Tests replace the module-level DbipGeo with a fake factory or instance.
    return DbipGeo() if callable(DbipGeo) else DbipGeo


def _download_text(url, timeout=45):
    return _download_cidr_text(url, timeout=timeout, user_agent=_CIDR_DB_USER_AGENT)


def _custom_provider_list_path():
    """Resolve the manual list lazily so tests can repoint LIST_DIR."""
    from app.services.cidr.pipeline.constants import LIST_DIR
    from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY

    return Path(LIST_DIR) / CUSTOM_PROVIDER_KEY


def _parse_custom_provider_text(text):
    """Parse a manual list into CIDR items.

    Returns (items, invalid_lines, negated_count). ``!`` negations cannot be
    stored in ProviderCidr: importing them as includes would silently widen
    the routing pool, so they are reported to the caller instead.
    """
    from app.services.cidr.pipeline.parsers import _normalize_cidrs

    items = []
    invalid_lines = []
    negated_count = 0
    for lineno, raw in enumerate(str(text or "").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!"):
            negated_count += 1
            continue
        normalized = _normalize_cidrs([line])
        if not normalized:
            invalid_lines.append(f"{lineno}: {line[:80]}")
            continue
        items.extend({"cidr": cidr, "region": None, "countries": None} for cidr in normalized)
    return items, invalid_lines, negated_count



# ──────────────────────────────────────────────────────────────────────
# Persistent last-good source cache
# ──────────────────────────────────────────────────────────────────────

def _source_disk_cache_dir() -> Path:
    """Directory for persisted source responses, next to the CSV staging files."""
    from app.config import get_settings
    from app.paths import resolve_backend_path

    return resolve_backend_path(get_settings().cidr_db_staging_dir) / "source_cache"


def _source_disk_cache_path(url, source_format) -> Path:
    # Timeout is intentionally excluded: changing retries/timeouts must not invalidate cache.
    key = hashlib.sha256(f"{url}|{source_format}".encode("utf-8")).hexdigest()
    return _source_disk_cache_dir() / f"{key}.json"


def _current_source_disk_cache_max_age_seconds() -> int:
    return _read_positive_int_env(
        "CIDR_DB_SOURCE_DISK_CACHE_MAX_AGE_SECONDS",
        SOURCE_DISK_CACHE_MAX_AGE_SECONDS,
    )


def _read_source_disk_cache(url, source_format):
    """Return cached payload when the file is fresh enough, else None."""
    path = _source_disk_cache_path(url, source_format)
    try:
        with open(path, encoding="utf-8") as fh:
            entry = json.load(fh)
    except FileNotFoundError:
        return None
    except Exception as exc:
        logger.warning("CIDR source disk cache read failed for %s: %s", path, exc)
        return None

    payload = entry.get("payload") if isinstance(entry, dict) else None
    if not isinstance(payload, str):
        return None
    try:
        fetched_at = float(entry.get("fetched_at") or 0)
    except (TypeError, ValueError):
        return None
    if time.time() - fetched_at > _current_source_disk_cache_max_age_seconds():
        return None
    return payload


def _prune_source_disk_cache(max_bytes=None) -> None:
    """Evict the oldest cache entries (by fetched_at, then mtime) above the size limit."""
    limit = SOURCE_DISK_CACHE_MAX_BYTES if max_bytes is None else int(max_bytes)
    cache_dir = _source_disk_cache_dir()
    entries = []
    total = 0
    try:
        paths = list(cache_dir.glob("*.json"))
    except OSError as exc:
        logger.warning("CIDR source disk cache listing failed for %s: %s", cache_dir, exc)
        return

    # Hot path stays stat-only: payloads are large and parsing them per write is wasteful.
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue
        entries.append((stat.st_mtime, stat.st_size, path))
        total += stat.st_size

    if total <= limit:
        return

    sized = []
    for mtime, size, path in entries:
        try:
            with open(path, encoding="utf-8") as fh:
                fetched_at = float((json.load(fh) or {}).get("fetched_at") or 0)
        except Exception:
            fetched_at = mtime
        sized.append((fetched_at, mtime, path, size))

    sized.sort(key=lambda item: (item[0], item[1]))
    for _fetched_at, _mtime, path, size in sized:
        if total <= limit:
            break
        try:
            path.unlink()
            total -= size
        except OSError as exc:
            logger.warning("CIDR source disk cache eviction failed for %s: %s", path, exc)


def _write_source_disk_cache(url, source_format, payload) -> None:
    """Store a raw source payload atomically; disk errors never break a refresh."""
    path = _source_disk_cache_path(url, source_format)
    tmp_path = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    entry = {
        "url": url,
        "format": source_format,
        "fetched_at": time.time(),
        "payload": str(payload or ""),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(entry, fh, ensure_ascii=False)
        os.replace(tmp_path, path)
    except Exception as exc:
        logger.warning("CIDR source disk cache write failed for %s: %s", path, exc)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return

    _prune_source_disk_cache()


# ──────────────────────────────────────────────────────────────────────
# Service class
# ──────────────────────────────────────────────────────────────────────

class CidrDbUpdaterService:
    _source_cache = {}
    _source_cache_lock = threading.Lock()
    _dbip_geo_lock = threading.Lock()

    # ASNs added by the user, per provider; filled at the start of a refresh.
    _manual_asns: dict[str, set[int]] = {}

    def __init__(self, *, db, cidr_db=None):
        self.db = db
        self._owns_cidr_db = cidr_db is None
        if cidr_db is None:
            from app.cidr_database import CidrSessionLocal

            self.cidr_db = CidrSessionLocal()
        else:
            self.cidr_db = cidr_db

    def close(self) -> None:
        if self._owns_cidr_db and self.cidr_db is not None:
            self.cidr_db.close()
            self.cidr_db = None

    def _get_dbip_geo(self):
        instance = getattr(self, "_dbip_geo_instance", None)
        if instance is not None:
            return instance
        with CidrDbUpdaterService._dbip_geo_lock:
            instance = getattr(self, "_dbip_geo_instance", None)
            if instance is None:
                instance = _create_dbip_geo()
                self._dbip_geo_instance = instance
        return instance

    @staticmethod
    def _current_asn_fetch_workers():
        return _read_positive_int_env("CIDR_DB_ASN_FETCH_WORKERS", ASN_FETCH_WORKERS)

    @staticmethod
    def _current_source_fetch_workers():
        return _read_positive_int_env("CIDR_DB_SOURCE_FETCH_WORKERS", SOURCE_FETCH_WORKERS)

    @staticmethod
    def _current_provider_fetch_workers():
        return max(1, min(_read_positive_int_env(
            "CIDR_DB_PROVIDER_FETCH_WORKERS", PROVIDER_FETCH_WORKERS
        ), 8))


    @staticmethod
    def _current_source_cache_ttl_seconds():
        ttl = _read_positive_int_env("CIDR_DB_SOURCE_CACHE_TTL_SECONDS", SOURCE_CACHE_TTL_SECONDS)
        return max(60, min(ttl, 3600))

    @staticmethod
    def _resolve_asn_fetch_workers(total_asn_rows, configured_workers=None):
        total = max(0, int(total_asn_rows or 0))
        if total <= 1:
            return total

        if configured_workers is None:
            configured_workers = CidrDbUpdaterService._current_asn_fetch_workers()

        workers = max(1, int(configured_workers or 1))
        # Keep thread count bounded to avoid oversubscription on small VPS hosts.
        workers = min(workers, 32)
        return min(workers, total)


    @staticmethod
    def _build_partial_reasons_by_source(source_details, asn_fetch_errors, fallback_applied):
        reasons = []
        for detail in source_details or []:
            if str(detail.get("status") or "") == "error":
                if detail.get("resolved_by_fallback"):
                    continue
                reason = detail.get("error") or "Источник вернул ошибку"
                fallback_error = str(detail.get("fallback_error") or "").strip()
                if fallback_error:
                    reason = f"{reason}; DB-IP: {fallback_error}"
                reasons.append({
                    "source": detail.get("name") or "unknown",
                    "reason": reason,
                })
        for err in asn_fetch_errors or []:
            source, _, reason = str(err).partition(":")
            reasons.append({
                "source": source.strip() or "asn-fetch",
                "reason": reason.strip() or str(err),
            })
        if fallback_applied:
            reasons.append({
                "source": "fallback",
                "reason": "Сохранен предыдущий пул CIDR из БД",
            })
        return reasons

    def _process_provider_refresh_context(
        self,
        *,
        file_name,
        sources,
        prev_cidr_count,
        prev_asn_count,
        prev_active_asn_count,
        progress_callback=None,
        previous_source=None,
    ):
        """Fetch one provider's CIDR pool (kept as the integration point for tests).

        Pure network/CPU work: no DB access, so it is safe to run in a worker
        thread of the parallel fetch phase.
        """
        return self._fetch_provider_refresh_context(
            file_name=file_name,
            sources=sources,
            prev_cidr_count=prev_cidr_count,
            prev_asn_count=prev_asn_count,
            prev_active_asn_count=prev_active_asn_count,
            progress_callback=progress_callback,
            previous_source=previous_source,
        )

    def _fetch_provider_refresh_context(
        self,
        *,
        file_name,
        sources,
        prev_cidr_count,
        prev_asn_count,
        prev_active_asn_count,
        progress_callback=None,
        previous_source=None,
    ):
        """Download and parse one provider. Never touches ``self.db``/``self.cidr_db``."""

        def _emit(rel_pct: int, stage: str) -> None:
            _safe_progress(progress_callback, max(0, min(100, int(rel_pct))), stage)

        _emit(5, f"{file_name}: обнаружение ASN…")
        has_explicit_geo = any(
            str(source.get("format") or "") == "ripe_geo_json"
            for source in (sources or [])
        )
        source_hint_asns = _extract_asns_from_sources(sources)
        discovered_asns, asn_discovery_sources = self._discover_provider_asns(
            sources,
            seed_asns=self._manual_asns.get(file_name),
            max_asns=ASN_DISCOVERY_MAX_PER_PROVIDER,
        )

        manual_asns = self._manual_asns.get(file_name) or set()
        manual_asn_failed = False
        priority_asns = set(source_hint_asns) | manual_asns
        discovered_asn_values = [
            int(asn)
            for asn in discovered_asns
            if _normalize_asn(asn) is not None
        ]

        asn_items = []
        asn_source_names = []
        fallback_versions = set()
        asn_fetch_errors = []
        asn_optional_errors = []
        asn_fetch_meta = {}
        total_asn_rows = len(discovered_asn_values)
        asn_fetch_results = {}
        worker_count = self._resolve_asn_fetch_workers(total_asn_rows)

        if total_asn_rows > 0:
            _emit(20, f"{file_name}: загрузка ASN-префиксов (0/{total_asn_rows})…")

        if total_asn_rows > 0 and worker_count > 1:
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                future_to_asn = {}
                for asn_value in discovered_asn_values:
                    if has_explicit_geo:
                        future = executor.submit(
                            self._download_asn_cidrs_with_meta,
                            asn_value,
                            allow_geo_fallback=False,
                        )
                    else:
                        future = executor.submit(
                            self._download_asn_cidrs_with_meta,
                            asn_value,
                        )
                    future_to_asn[future] = asn_value
                done_asn = 0
                for future in as_completed(future_to_asn):
                    asn_value = future_to_asn[future]
                    try:
                        asn_fetch_results[asn_value] = future.result()
                    except Exception as exc:
                        asn_fetch_results[asn_value] = ([], None, str(exc))
                    done_asn += 1
                    if done_asn == total_asn_rows or done_asn % max(1, total_asn_rows // 10) == 0:
                        _emit(
                            20 + int((done_asn / total_asn_rows) * 55),
                            f"{file_name}: загрузка ASN-префиксов ({done_asn}/{total_asn_rows})…",
                        )
        else:
            for asn_index, asn_value in enumerate(discovered_asn_values, start=1):
                if has_explicit_geo:
                    asn_fetch_results[asn_value] = self._download_asn_cidrs_with_meta(
                        asn_value,
                        allow_geo_fallback=False,
                    )
                else:
                    asn_fetch_results[asn_value] = self._download_asn_cidrs_with_meta(asn_value)
                if asn_index == total_asn_rows or asn_index % max(1, total_asn_rows // 10) == 0:
                    _emit(
                        20 + int((asn_index / max(total_asn_rows, 1)) * 55),
                        f"{file_name}: загрузка ASN-префиксов ({asn_index}/{total_asn_rows})…",
                    )

        for asn_value in discovered_asn_values:
            fetched_items, fetched_source, fetched_error = asn_fetch_results.get(
                asn_value,
                ([], None, "ASN результат не получен"),
            )
            fetched_items = fetched_items or []
            if fetched_error:
                if asn_value in manual_asns and not fetched_items:
                    manual_asn_failed = True
                if asn_value in priority_asns:
                    asn_fetch_errors.append(f"AS{asn_value}: {fetched_error}")
                else:
                    asn_optional_errors.append(f"AS{asn_value}: {fetched_error}")
                asn_fetch_meta[asn_value] = {
                    "status": "error",
                    "prefix_count": len(fetched_items),
                    "error": fetched_error,
                }
                if not fetched_items:
                    continue

            asn_items.extend(fetched_items)
            if fetched_source:
                asn_source_names.append(fetched_source)
                fetched_version = _extract_dbip_version(fetched_source)
                if fetched_version:
                    fallback_versions.add(fetched_version)
            if fetched_error:
                continue
            asn_fetch_meta[asn_value] = {
                "status": "ok",
                "prefix_count": len(fetched_items),
                "error": None,
            }

        _emit(82, f"{file_name}: загрузка прямых источников…")
        direct_items, direct_source_used, source_details = self._download_cidrs_with_meta(
            sources,
            return_source_details=True,
        )
        direct_version = _extract_dbip_version(direct_source_used)
        if direct_version:
            fallback_versions.add(direct_version)
        for detail in source_details or []:
            if not detail.get("resolved_by_fallback"):
                continue
            detail_version = detail.get("fallback_version")
            if _is_valid_dbip_version(detail_version):
                fallback_versions.add(detail_version)
        merged_items = self._merge_cidr_items(direct_items + asn_items)
        if fallback_versions:
            merged_items = self._prune_ungl_overlapping_items(merged_items)
        if not merged_items:
            raise ValueError("Все источники вернули пустой результат")

        candidate_cidr_count = self._count_unique_cidrs(merged_items)
        fallback_applied = self._should_preserve_previous_pool(
            previous_cidr_count=prev_cidr_count,
            candidate_cidr_count=candidate_cidr_count,
            asn_errors=asn_fetch_errors,
        )

        if fallback_applied:
            count = prev_cidr_count
            asn_count = prev_asn_count
            active_asn_count = prev_active_asn_count
            for detail in source_details or []:
                if detail.get("resolved_by_fallback") or detail.get("fallback_source"):
                    detail.pop("fallback_applied", None)
                    detail.pop("resolved_by_fallback", None)
                    detail.pop("fallback_version", None)
                    detail.pop("fallback_source", None)
                    detail["fallback_discarded"] = True
        else:
            count = candidate_cidr_count
            asn_count = len(discovered_asn_values)
            active_asn_count = asn_count

        expected_asn_min = len(source_hint_asns)
        failed_source_names = [
            str(detail.get("name") or "unknown")
            for detail in source_details
            if str(detail.get("status") or "") == "error"
            and not detail.get("resolved_by_fallback")
        ]
        anomaly_level, anomaly_reason = self._compute_provider_anomaly(
            expected_asn_min=expected_asn_min,
            active_asn_count=active_asn_count,
            current_cidr_count=count,
            previous_cidr_count=prev_cidr_count,
            asn_fetch_errors=asn_fetch_errors,
            source_errors=failed_source_names,
        )

        if fallback_applied:
            anomaly_level, anomaly_reason = self._merge_anomaly_reason(
                level=anomaly_level,
                reason=anomaly_reason,
                extra_level="warning",
                extra_reason=(
                    f"Применен safe-fallback: сохранён предыдущий пул CIDR "
                    f"({prev_cidr_count}, новый расчёт: {candidate_cidr_count})"
                ),
            )

        if fallback_applied:
            preserved_source = str(previous_source).strip() if previous_source is not None else ""
            source_used = preserved_source or "fallback:previous-db"
        else:
            source_chunks = []
            if direct_source_used:
                direct_label = _strip_dbip_marker(direct_source_used)
                if direct_label:
                    source_chunks.append(direct_label)
            if asn_source_names:
                source_chunks.append(f"ASN-pool:{len(asn_source_names)}")
            if asn_discovery_sources:
                source_chunks.append(f"ASN-discovery:{','.join(sorted(asn_discovery_sources))}")
            source_used = "; ".join(chunk for chunk in source_chunks if chunk)
            if fallback_versions:
                marker_version = sorted(fallback_versions)[-1]
                existing_version = _extract_dbip_version(source_used)
                if existing_version is None:
                    source_used = (
                        f"dbip:{marker_version}; {source_used}"
                        if source_used
                        else f"dbip:{marker_version}"
                    )
                elif existing_version != marker_version:
                    remainder = source_used.split(";", 1)[1].strip() if ";" in source_used else ""
                    source_used = (
                        f"dbip:{marker_version}; {remainder}"
                        if remainder
                        else f"dbip:{marker_version}"
                    )
        provider_status = (
            "partial"
            if (asn_fetch_errors or fallback_applied or failed_source_names)
            else "ok"
        )
        partial_reasons_by_source = self._build_partial_reasons_by_source(
            source_details,
            asn_fetch_errors,
            fallback_applied,
        )

        return {
            "status": provider_status,
            "cidr_count": count,
            "candidate_cidr_count": candidate_cidr_count,
            "source": source_used,
            "source_details": source_details,
            "partial_reasons_by_source": partial_reasons_by_source,
            "asn_count": asn_count,
            "active_asn_count": active_asn_count,
            "expected_asn_min": expected_asn_min,
            "anomaly_level": anomaly_level,
            "anomaly_reason": anomaly_reason,
            "asn_errors": asn_fetch_errors,
            "asn_optional_errors": asn_optional_errors,
            "asn_fetch_errors": asn_fetch_errors,
            "fallback_applied": fallback_applied,
            "merged_items": merged_items,
            "keep_previous_rows": manual_asn_failed,
            "discovered_asns": discovered_asn_values,
            "asn_fetch_meta": asn_fetch_meta,
            "dry_run_changes": {
                "previous_cidr_count": int(prev_cidr_count or 0),
                "candidate_cidr_count": int(candidate_cidr_count or 0),
                "final_cidr_count": int(count or 0),
                "would_insert": max(0, int(candidate_cidr_count or 0) - int(prev_cidr_count or 0)) if not fallback_applied else 0,
                "would_delete": max(0, int(prev_cidr_count or 0) - int(candidate_cidr_count or 0)) if not fallback_applied else 0,
                "fallback_applied": bool(fallback_applied),
            },
        }

    def _persist_provider_refresh_context(
        self,
        *,
        file_name,
        result,
        dry_run,
        log_entry=None,
        progress_callback=None,
    ):
        """Write one fetched provider result to the DB in the calling thread.

        Returns ``{"ok": bool, "count": int, "error": str | None}``. Errors are
        handled the same way as before: roll back, keep the previous pool,
        record the failure in provider meta and report it to the caller.
        """
        from app.services.cidr.pipeline.provider_sources import LOCAL_PROVIDER_KEYS

        provider_status = str(result.get("status") or "ok")
        count = int(result.get("cidr_count") or 0)
        asn_rows = []
        write_items = (
            not dry_run
            and not bool(result.get("fallback_applied"))
        )

        if write_items:
            try:
                merged_items = result.get("merged_items") or []
                if result.get("keep_previous_rows"):
                    # An ASN added by the user did not answer. Pool rows do not remember their ASN,
                    # so all previous rows stay until it does.
                    merged_items = chain(merged_items, self._pool_items(file_name))
                # "running" keeps the compile path away from a pool that is being
                # replaced: a killed import must never look like a usable pool.
                self._update_provider_meta(
                    file_name,
                    cidr_count=None,
                    source_used=None,
                    status="running",
                    error=None,
                    commit=True,
                )

                def _provider_write_progress(rel_pct: int, stage: str) -> None:
                    _safe_progress(progress_callback, rel_pct, stage)

                if file_name not in LOCAL_PROVIDER_KEYS:
                    # Manual ASNs live only in this provider; a file refresh must not deactivate them.
                    asn_rows = self._upsert_provider_asns(
                        file_name, result.get("discovered_asns") or [], commit=True
                    )
                self._apply_provider_asn_runtime_meta(
                    file_name, result.get("asn_fetch_meta") or {}, commit=True
                )
                count = self._upsert_provider_cidrs(
                    file_name,
                    merged_items,
                    commit=True,
                    progress_callback=_provider_write_progress,
                    progress_label=file_name,
                )
                self._update_provider_meta(
                    file_name,
                    cidr_count=count,
                    source_used=result.get("source"),
                    status=provider_status,
                    error=(
                        result.get("error")
                        or "; ".join((result.get("asn_errors") or [])[:6])
                        or None
                    ),
                    expected_asn_min=result.get("expected_asn_min"),
                    asn_count=(len(asn_rows) if asn_rows else result.get("asn_count")),
                    active_asn_count=(
                        len([row for row in asn_rows if row.active])
                        if asn_rows
                        else result.get("active_asn_count")
                    ),
                    anomaly_level=result.get("anomaly_level"),
                    anomaly_reason=result.get("anomaly_reason"),
                    commit=False,
                )
                if log_entry is not None and asn_rows:
                    self._write_provider_asn_snapshots(
                        log_entry.id, file_name, asn_rows, commit=False
                    )
                _commit_db_with_retry(self.db)
            except Exception as exc:
                self.db.rollback()
                err_msg = str(exc)
                # Never wipe the provider pool here: the CSV import runs in one
                # transaction (chunked commits only above cidr_db_csv_import_chunk_rows),
                # so a rollback leaves the previous rows intact. Even a partially
                # committed chunked import is a usable pool; deleting it would make
                # the next compile see no_db_data and drop the provider from routes.
                m = _get_models()
                try:
                    self.cidr_db.rollback()
                    pool_rows = int(
                        self.cidr_db.query(m.ProviderCidr)
                        .filter_by(provider_key=file_name)
                        .count() or 0
                    )
                except Exception as count_exc:
                    pool_rows = None
                    logger.warning(
                        "CIDR DB row count after persist failure for %s failed: %s",
                        file_name,
                        count_exc,
                    )
                logger.warning(
                    "CIDR DB persist failed for %s: %s; pool preserved after persist error (%s rows kept)",
                    file_name,
                    err_msg,
                    "unknown" if pool_rows is None else pool_rows,
                )
                try:
                    self._update_provider_meta(
                        file_name,
                        cidr_count=None,
                        source_used=None,
                        status="error",
                        error=err_msg,
                        anomaly_level="critical",
                        anomaly_reason=err_msg,
                        commit=True,
                    )
                except Exception:
                    self.db.rollback()
                    raise
                return {"ok": False, "count": count, "error": err_msg}
        elif not dry_run:
            source_used_value = result.get("source")
            if result.get("fallback_applied"):
                m = _get_models()
                existing_meta = (
                    self.db.query(m.ProviderMeta)
                    .filter_by(provider_key=file_name)
                    .first()
                )
                if existing_meta is not None:
                    source_used_value = existing_meta.source_used
            try:
                self._update_provider_meta(
                    file_name,
                    cidr_count=count,
                    source_used=source_used_value,
                    status=provider_status,
                    error=(
                        result.get("error")
                        or (
                            "safe-fallback to previous CIDR pool"
                            if result.get("fallback_applied")
                            else None
                        )
                    ),
                    expected_asn_min=result.get("expected_asn_min"),
                    asn_count=result.get("asn_count"),
                    active_asn_count=result.get("active_asn_count"),
                    anomaly_level=result.get("anomaly_level"),
                    anomaly_reason=result.get("anomaly_reason"),
                    commit=True,
                )
            except Exception:
                self.db.rollback()
                raise

        return {"ok": True, "count": count, "error": None}

    def _refresh_custom_provider(self, *, previous_cidr_count, dry_run=False):
        """Build the custom provider pool from the user's own entries and the prefixes of their ASNs.

        Edits of LIST_DIR/custom-ips.txt are taken over first; the file itself is not the
        source, a build overwrites it with a list cut to the route limit.
        """
        from app.services.cidr.pipeline.manual_entries import (
            custom_entries,
            read_custom_list,
            sync_custom_list,
        )
        from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY

        m = _get_models()
        path = _custom_provider_list_path()
        previous = int(previous_cidr_count or 0)
        asn_count = int(
            self.db.query(m.ProviderAsn).filter_by(provider_key=CUSTOM_PROVIDER_KEY).count() or 0
        )
        active_asn_count = int(
            self.db.query(m.ProviderAsn)
            .filter_by(provider_key=CUSTOM_PROVIDER_KEY, active=True)
            .count() or 0
        )

        asn_items, asn_fetch_meta, asn_errors = self._download_manual_asns(CUSTOM_PROVIDER_KEY)

        def _result(*, count, items, status, error, anomaly_level, anomaly_reason):
            return {
                "status": status,
                "cidr_count": count,
                "candidate_cidr_count": count,
                "source": "manual",
                "source_details": [{
                    "name": CUSTOM_PROVIDER_KEY,
                    # No URL: the content is local, do not render a fake link.
                    "url": None,
                    "status": "error" if error else "ok",
                    "count": count,
                    "error": error,
                    "cache_hit": False,
                    "stale": False,
                }],
                "partial_reasons_by_source": (
                    [{"source": CUSTOM_PROVIDER_KEY, "reason": error}] if error else []
                ),
                "asn_count": asn_count,
                "active_asn_count": active_asn_count,
                "expected_asn_min": 0,
                "anomaly_level": anomaly_level,
                "anomaly_reason": anomaly_reason,
                "asn_errors": asn_errors,
                "asn_optional_errors": [],
                "asn_fetch_errors": asn_errors,
                "fallback_applied": False,
                "merged_items": items,
                "keep_previous_rows": bool(asn_errors),
                "discovered_asns": [],
                "asn_fetch_meta": asn_fetch_meta,
                "error": error,
                "dry_run_changes": {
                    "previous_cidr_count": previous,
                    "candidate_cidr_count": count,
                    "final_cidr_count": count,
                    "would_insert": max(0, count - previous),
                    "would_delete": max(0, previous - count),
                    "fallback_applied": False,
                },
            }

        try:
            text = read_custom_list()
        except OSError as exc:
            raise ValueError(f"Не удалось прочитать {path}: {exc}") from exc

        items, invalid_lines, negated_count = _parse_custom_provider_text(text)
        problems = []
        if invalid_lines:
            problems.append(
                f"пропущены некорректные строки: {len(invalid_lines)} ({invalid_lines[0]})"
            )
        if negated_count:
            problems.append(
                f"строки с «!» ({negated_count}) не поддерживаются в БД и выпадут при сборке"
            )
        problems.extend(asn_errors)
        error = "; ".join(problems) or None

        if not items and (invalid_lines or negated_count):
            # A broken file must not wipe the previous pool.
            raise ValueError(error)

        read_entries = custom_entries if dry_run else sync_custom_list
        merged_items = [
            {"cidr": cidr, "region": None, "countries": None}
            for cidr in read_entries(self.db, self.cidr_db, text)
        ]
        merged_items = self._merge_cidr_items(merged_items + asn_items) if asn_items else merged_items
        count = len(merged_items)

        return _result(
            count=count,
            items=merged_items,
            status="partial" if error else "ok",
            error=error,
            anomaly_level="warning" if error else "none",
            anomaly_reason=error,
        )

    # ── Public API ────────────────────────────────────────────────────

    def refresh_all_providers(
        self,
        *,
        triggered_by="cron",
        selected_files=None,
        progress_callback=None,
        dry_run=False,
        task_id=None,
    ):
        """Download CIDRs from all providers and store/update in DB.

        Two phases: providers are fetched in parallel (network/CPU only, no DB
        access) and then persisted one by one in the original order, so both
        SQLAlchemy sessions stay in this thread. ``task_id`` enables cooperative
        cancel checks between fetch tasks when the caller owns the task.

        Returns a summary dict with status, counts, and per-provider details.
        """
        with CidrDbUpdaterService._dbip_geo_lock:
            cached_geo = getattr(self, "_dbip_geo_instance", None)
            if cached_geo is not None and getattr(cached_geo, "failed", False):
                self._dbip_geo_instance = None

        from app.services.cidr.pipeline.provider_sources import LOCAL_PROVIDER_KEYS, PROVIDER_SOURCES

        m = _get_models()

        requested_files = selected_files or list(PROVIDER_SOURCES.keys())
        files_to_update = [name for name in requested_files if name in PROVIDER_SOURCES]
        providers_updated = 0
        providers_failed = 0
        providers_partial = 0
        total_cidrs = 0
        per_provider = {}

        if not files_to_update:
            return {
                "success": False,
                "status": "error",
                "providers_updated": 0,
                "providers_failed": 0,
                "total_cidrs": 0,
                "per_provider": {},
            }

        log_entry = None
        if not dry_run:
            log_entry = m.CidrDbRefreshLog(
                started_at=datetime.now(timezone.utc),
                status="running",
                triggered_by=triggered_by,
            )
            self.db.add(log_entry)
            self.db.commit()

        if not dry_run:
            from app.services.cidr.pipeline.cidr_csv_import import cleanup_staging_csv

            cleanup_staging_csv()

        previous_cidr_counts = {
            file_name: int(self.cidr_db.query(m.ProviderCidr).filter_by(provider_key=file_name).count() or 0)
            for file_name in files_to_update
        }
        previous_asn_counts = {
            file_name: int(self.db.query(m.ProviderAsn).filter_by(provider_key=file_name).count() or 0)
            for file_name in files_to_update
        }
        previous_active_asn_counts = {
            file_name: int(self.db.query(m.ProviderAsn).filter_by(provider_key=file_name, active=True).count() or 0)
            for file_name in files_to_update
        }
        previous_source_labels = {
            pm.provider_key: pm.source_used
            for pm in self.db.query(m.ProviderMeta)
            .filter(m.ProviderMeta.provider_key.in_(files_to_update))
            .all()
        }

        total_files = max(len(files_to_update), 1)

        # Progress must stay monotonic: the fetch phase fills the first slice of
        # the bar, the persist phase returns to per-provider slots.
        progress_state = {"max_pct": 0}

        def _emit_progress(pct, stage):
            value = max(0, min(100, int(pct)))
            progress_state["max_pct"] = max(progress_state["max_pct"], value)
            _safe_progress(progress_callback, progress_state["max_pct"], stage)

        def _provider_progress_slot(index: int) -> tuple[int, int, int]:
            """Return (slot_base, write_base, slot_end) percents for one provider."""
            slot_base = 5 + int(((index - 1) / total_files) * 90)
            slot_end = 5 + int((index / total_files) * 90)
            slot_span = max(1, slot_end - slot_base)
            write_base = slot_base + max(1, int(slot_span * 0.25))
            return slot_base, write_base, slot_end

        def _cancel_requested() -> bool:
            if task_id is None:
                return False
            from app.services.cidr.cidr_tasks import is_cancel_requested

            return is_cancel_requested(task_id)

        def _cancel_signal() -> BaseException:
            from app.services.cidr.cidr_tasks import CidrTaskCancelled

            return CidrTaskCancelled(str(task_id))

        _emit_progress(3, "Подготовка обновления провайдеров")

        # ── Phase 1: fetch (parallel, no DB access) ───────────────────
        # Global providers only; the manual list is local and stays in phase 2.
        fetch_results = {}
        fetch_jobs = []
        for index, file_name in enumerate(files_to_update, start=1):
            if file_name in LOCAL_PROVIDER_KEYS:
                continue
            if not (PROVIDER_SOURCES.get(file_name) or []):
                fetch_results[file_name] = {
                    "status": "error",
                    "error": "Пустой список источников",
                }
                continue
            fetch_jobs.append((index, file_name))

        fetch_progress = {}
        self._manual_asns = {}
        for row in self.db.query(m.ProviderAsn).filter_by(source="manual", active=True).all():
            self._manual_asns.setdefault(row.provider_key, set()).add(int(row.asn))

        fetch_progress_lock = threading.Lock()

        def _collect_fetch_progress(file_name):
            def _collect(rel_pct, stage):
                with fetch_progress_lock:
                    fetch_progress[file_name] = (
                        max(0, min(100, int(rel_pct))),
                        str(stage or file_name),
                    )

            return _collect

        def _latest_fetch_stage():
            with fetch_progress_lock:
                if not fetch_progress:
                    return None
                return next(reversed(fetch_progress.values()))[1]

        fetch_done = 0
        fetch_total = max(len(fetch_jobs), 1)
        fetch_start_pct = 5
        fetch_end_pct = _provider_progress_slot(1)[2]

        def _emit_fetch_progress():
            span = max(0, fetch_end_pct - fetch_start_pct)
            pct = fetch_start_pct + int((fetch_done / fetch_total) * span)
            stage = f"Провайдеры: загрузка {fetch_done}/{len(fetch_jobs)}"
            latest = _latest_fetch_stage()
            if latest:
                stage = f"{stage} — {latest}"
            _emit_progress(pct, stage)

        if fetch_jobs:
            fetch_workers = min(self._current_provider_fetch_workers(), len(fetch_jobs))
            pending = list(fetch_jobs)
            running = {}
            cancelled = False
            executor = ThreadPoolExecutor(max_workers=fetch_workers)

            def _submit_next():
                index, file_name = pending.pop(0)
                _emit_progress(
                    fetch_start_pct,
                    f"Провайдер {index}/{total_files}: загрузка {file_name}…",
                )
                future = executor.submit(
                    self._process_provider_refresh_context,
                    file_name=file_name,
                    sources=PROVIDER_SOURCES.get(file_name) or [],
                    prev_cidr_count=previous_cidr_counts.get(file_name, 0),
                    prev_asn_count=previous_asn_counts.get(file_name, 0),
                    prev_active_asn_count=previous_active_asn_counts.get(file_name, 0),
                    progress_callback=_collect_fetch_progress(file_name),
                    previous_source=previous_source_labels.get(file_name),
                )
                running[future] = (index, file_name)

            try:
                while pending and len(running) < fetch_workers and not _cancel_requested():
                    _submit_next()

                while running and not cancelled:
                    done, _ = wait(
                        list(running),
                        timeout=PROVIDER_FETCH_HEARTBEAT_SECONDS,
                        return_when=FIRST_COMPLETED,
                    )
                    if not done:
                        # Heartbeat lives in this thread: the callback touches the task.
                        _emit_fetch_progress()
                        if _cancel_requested():
                            cancelled = True
                            break
                        continue
                    for future in done:
                        _index, file_name = running.pop(future)
                        try:
                            fetch_results[file_name] = future.result()
                        except Exception as exc:
                            fetch_results[file_name] = {
                                "status": "error",
                                "error": str(exc),
                            }
                        fetch_done += 1
                    _emit_fetch_progress()
                    # Cancellation check between completed providers.
                    if _cancel_requested():
                        cancelled = True
                        break
                    while pending and len(running) < fetch_workers:
                        _submit_next()
            finally:
                executor.shutdown(wait=False, cancel_futures=True)

            if cancelled:
                raise _cancel_signal()

        # ── Phase 2: persist (sequential, original order) ─────────────
        for index, file_name in enumerate(files_to_update, start=1):
            slot_base, write_base, slot_end = _provider_progress_slot(index)
            write_span = max(1, slot_end - write_base)

            if _cancel_requested():
                raise _cancel_signal()

            if file_name in LOCAL_PROVIDER_KEYS:
                # Manual list: the file in LIST_DIR is the source, nothing to download.
                _emit_progress(slot_base, f"Провайдер {index}/{total_files}: чтение {file_name}…")
                try:
                    result = self._refresh_custom_provider(
                        previous_cidr_count=previous_cidr_counts.get(file_name, 0),
                        dry_run=dry_run,
                    )
                except Exception as exc:
                    result = {"status": "error", "error": str(exc)}
            else:
                result = fetch_results.get(file_name) or {
                    "status": "error",
                    "error": "Результат загрузки не получен",
                }

            if "error" in result and result.get("status") == "error":
                err_msg = str(result.get("error") or "unknown error")
                logger.warning("CIDR DB refresh failed for %s: %s", file_name, err_msg)
                if not dry_run:
                    try:
                        self._update_provider_meta(
                            file_name,
                            cidr_count=None,
                            source_used=None,
                            # The previous pool is intact: builds keep using it.
                            status="partial" if self._has_source_data(file_name) else "error",
                            error=err_msg,
                            anomaly_level="critical",
                            anomaly_reason=err_msg,
                            commit=True,
                        )
                    except Exception:
                        self.db.rollback()
                        raise
                providers_failed += 1
                per_provider[file_name] = {"status": "error", "error": err_msg}
                _emit_progress(slot_end, f"Ошибка: {file_name} ({index}/{total_files})")
                continue

            provider_status = str(result.get("status") or "ok")

            count = int(result.get("cidr_count") or 0)
            total_cidrs += count

            _emit_progress(write_base, f"Провайдер {index}/{total_files}: запись {file_name}…")

            def _provider_write_progress(rel_pct: int, stage: str) -> None:
                abs_pct = write_base + int((max(0, min(100, int(rel_pct))) / 100) * write_span)
                _emit_progress(abs_pct, stage)

            persisted = self._persist_provider_refresh_context(
                file_name=file_name,
                result=result,
                dry_run=dry_run,
                log_entry=log_entry,
                progress_callback=_provider_write_progress,
            )
            if not persisted["ok"]:
                _emit_progress(slot_end, f"Ошибка записи: {file_name} ({index}/{total_files})")
                providers_failed += 1
                per_provider[file_name] = {
                    "status": "error",
                    "error": persisted["error"],
                }
                continue

            count = int(persisted["count"] or 0)

            # Count the provider only after its rows and meta were persisted, so a
            # persist failure lands in the refresh log as failed instead of "ok".
            providers_updated += 1
            if provider_status == "partial":
                providers_partial += 1

            per_provider[file_name] = {
                "status": provider_status,
                "cidr_count": count,
                "source": result.get("source"),
                "source_details": result.get("source_details") or [],
                "partial_reasons_by_source": result.get("partial_reasons_by_source") or [],
                "asn_count": int(result.get("asn_count") or 0),
                "active_asn_count": int(result.get("active_asn_count") or 0),
                "expected_asn_min": int(result.get("expected_asn_min") or 0),
                "anomaly_level": result.get("anomaly_level"),
                "anomaly_reason": result.get("anomaly_reason"),
                "asn_errors": result.get("asn_errors") or [],
                "asn_optional_errors": result.get("asn_optional_errors") or [],
                "fallback_applied": bool(result.get("fallback_applied")),
                "candidate_cidr_count": int(result.get("candidate_cidr_count") or 0),
                "dry_run_changes": result.get("dry_run_changes") or {},
            }

            _emit_progress(
                slot_end,
                f"Провайдер {index}/{total_files}: {file_name} — {count} CIDR",
            )

        final_status = "ok"
        if providers_failed > 0 and providers_updated == 0:
            final_status = "error"
        elif providers_failed > 0 or providers_partial > 0:
            final_status = "partial"

        if log_entry is not None:
            try:
                _emit_progress(96, "Сохранение журнала обновления…")
                log_entry.finished_at = datetime.now(timezone.utc)
                log_entry.status = final_status
                log_entry.providers_updated = providers_updated
                log_entry.providers_failed = providers_failed
                m = _get_models()
                full_pool_total = sum(pm.cidr_count for pm in self.db.query(m.ProviderMeta).all())
                log_entry.total_cidrs = full_pool_total
                total_cidrs = full_pool_total
                log_entry.details_json = json.dumps(per_provider, ensure_ascii=False)
                _commit_db_with_retry(self.db)
            except Exception as exc:
                self.db.rollback()
                logger.warning("CIDR DB refresh failed to persist: %s", exc)
                return {
                    "success": False,
                    "status": "error",
                    "message": str(exc),
                    "providers_updated": 0,
                    "providers_failed": len(files_to_update),
                    "total_cidrs": 0,
                    "per_provider": {},
                    "dry_run": bool(dry_run),
                }

        _emit_progress(100, "Dry-run завершен" if dry_run else "Обновление CIDR БД завершено")

        return {
            "success": final_status in ("ok", "partial"),
            "status": final_status,
            "providers_updated": providers_updated,
            "providers_failed": providers_failed,
            "total_cidrs": total_cidrs,
            "per_provider": per_provider,
            "dry_run": bool(dry_run),
            "log_id": log_entry.id if log_entry is not None else None,
        }

    def get_db_status(self):
        """Return current DB status: last refresh info + per-provider CIDR counts."""
        from app.services.cidr.pipeline.provider_sources import PROVIDER_SOURCES

        m = _get_models()

        last_log = (
            self.db.query(m.CidrDbRefreshLog)
            .order_by(m.CidrDbRefreshLog.started_at.desc())
            .first()
        )
        last_details = {}
        if last_log and last_log.details_json:
            try:
                parsed = json.loads(last_log.details_json or "{}")
                if isinstance(parsed, dict):
                    last_details = parsed
            except (TypeError, ValueError):
                last_details = {}
        metas = self.db.query(m.ProviderMeta).all()
        meta_by_key = {pm.provider_key: pm for pm in metas}
        total_cidrs = sum(pm.cidr_count for pm in metas)
        asn_rows = (
            self.db.query(m.ProviderAsn)
            .filter_by(active=True)
            .order_by(m.ProviderAsn.provider_key.asc(), m.ProviderAsn.asn.asc())
            .all()
        )
        asn_map = defaultdict(list)
        for row in asn_rows:
            # Contract with frontend types.ts: active_asns is number[], no "AS" prefix.
            asn_value = _normalize_asn(row.asn)
            if asn_value is not None:
                asn_map[row.provider_key].append(asn_value)

        providers_info = {}
        for provider_key in PROVIDER_SOURCES.keys():
            pm = meta_by_key.get(provider_key)
            if pm is None:
                detail = last_details.get(provider_key) if isinstance(last_details, dict) else {}
                providers_info[provider_key] = {
                    "cidr_count": 0,
                    "last_refreshed_at": None,
                    "refresh_status": "never",
                    "refresh_error": None,
                    "source_used": None,
                    "expected_asn_min": 0,
                    "asn_count": 0,
                    "active_asn_count": 0,
                    "active_asns": [],
                    "anomaly_level": "none",
                    "anomaly_reason": None,
                    "source_details": (detail.get("source_details") if isinstance(detail, dict) else []) or [],
                    "partial_reasons_by_source": (detail.get("partial_reasons_by_source") if isinstance(detail, dict) else []) or [],
                    "dry_run_changes": (detail.get("dry_run_changes") if isinstance(detail, dict) else {}) or {},
                }
                continue

            detail = last_details.get(provider_key) if isinstance(last_details, dict) else {}
            providers_info[provider_key] = {
                "cidr_count": pm.cidr_count,
                "last_refreshed_at": pm.last_refreshed_at.isoformat() if pm.last_refreshed_at else None,
                "refresh_status": pm.refresh_status,
                "refresh_error": pm.refresh_error,
                "source_used": pm.source_used,
                "expected_asn_min": pm.expected_asn_min,
                "asn_count": pm.asn_count,
                "active_asn_count": pm.active_asn_count,
                "active_asns": asn_map.get(provider_key, []),
                "anomaly_level": pm.anomaly_level or "none",
                "anomaly_reason": pm.anomaly_reason,
                "source_details": (detail.get("source_details") if isinstance(detail, dict) else []) or [],
                "partial_reasons_by_source": (detail.get("partial_reasons_by_source") if isinstance(detail, dict) else []) or [],
                "dry_run_changes": (detail.get("dry_run_changes") if isinstance(detail, dict) else {}) or {},
            }

        alerts = self._build_degradation_alerts(last_log, metas)

        return {
            "last_refresh_started": last_log.started_at.isoformat() if last_log else None,
            "last_refresh_finished": last_log.finished_at.isoformat() if (last_log and last_log.finished_at) else None,
            "last_refresh_status": last_log.status if last_log else "never",
            "last_refresh_triggered_by": last_log.triggered_by if last_log else None,
            "total_cidrs": total_cidrs,
            "providers": providers_info,
            "alerts": alerts,
        }

    def append_refresh_log_pipeline_details(self, log_id: int, pipeline: dict) -> None:
        """Merge cron pipeline metadata (compile/deploy) into refresh log details_json."""
        m = _get_models()
        log_entry = self.db.query(m.CidrDbRefreshLog).filter(m.CidrDbRefreshLog.id == log_id).first()
        if not log_entry:
            logger.warning("CIDR refresh log %s not found — pipeline details not saved", log_id)
            return

        try:
            details = json.loads(log_entry.details_json or "{}")
        except (TypeError, ValueError):
            details = {}
        if not isinstance(details, dict):
            details = {}

        existing = details.get("_pipeline")
        if not isinstance(existing, dict):
            existing = {}
        existing.update(pipeline)
        details["_pipeline"] = existing
        log_entry.details_json = json.dumps(details, ensure_ascii=False)
        self.db.commit()

    def get_refresh_history(self, limit=10):
        """Return last N refresh log entries."""
        m = _get_models()
        logs = (
            self.db.query(m.CidrDbRefreshLog)
            .order_by(m.CidrDbRefreshLog.started_at.desc())
            .limit(limit)
            .all()
        )
        result = []
        for entry in logs:
            result.append({
                "id": entry.id,
                "started_at": entry.started_at.isoformat(),
                "finished_at": entry.finished_at.isoformat() if entry.finished_at else None,
                "status": entry.status,
                "providers_updated": entry.providers_updated,
                "providers_failed": entry.providers_failed,
                "total_cidrs": entry.total_cidrs,
                "triggered_by": entry.triggered_by,
            })
        return result

    def get_last_failed_providers(self):
        """Return provider keys failed in the most recent non-cleared refresh log."""
        m = _get_models()
        log_entry = (
            self.db.query(m.CidrDbRefreshLog)
            .filter(m.CidrDbRefreshLog.status != "cleared")
            .order_by(m.CidrDbRefreshLog.started_at.desc())
            .first()
        )
        if not log_entry or not log_entry.details_json:
            return []

        try:
            details = json.loads(log_entry.details_json or "{}")
        except (TypeError, ValueError):
            return []

        if not isinstance(details, dict):
            return []

        failed = []
        for provider_key, provider_info in details.items():
            if str(provider_key).startswith("_"):
                continue
            if not isinstance(provider_info, dict):
                continue
            if str(provider_info.get("status") or "") == "error":
                failed.append(str(provider_key))
        return sorted(set(failed))

    def clear_provider_data(self, *, selected_files=None, triggered_by="manual"):
        """Delete stored CIDR/ASN/meta for all or selected providers."""
        from app.services.cidr.pipeline.provider_sources import PROVIDER_SOURCES

        m = _get_models()
        valid_keys = set(PROVIDER_SOURCES.keys())
        if selected_files is None:
            targets = sorted(valid_keys)
        else:
            targets = [str(name) for name in selected_files if str(name) in valid_keys]

        if not targets:
            return {
                "success": False,
                "message": "Нет валидных провайдеров для очистки",
                "providers_cleared": 0,
                "deleted": {},
                "triggered_by": triggered_by,
            }

        deleted = {
            "provider_cidr": self.cidr_db.query(m.ProviderCidr).filter(m.ProviderCidr.provider_key.in_(targets)).delete(synchronize_session=False),
            "provider_asn": self.db.query(m.ProviderAsn)
            .filter(m.ProviderAsn.provider_key.in_(targets), m.ProviderAsn.source != "manual")
            .delete(synchronize_session=False),
            "provider_asn_snapshot": self.db.query(m.ProviderAsnSnapshot).filter(m.ProviderAsnSnapshot.provider_key.in_(targets)).delete(synchronize_session=False),
            "provider_meta": self.db.query(m.ProviderMeta).filter(m.ProviderMeta.provider_key.in_(targets)).delete(synchronize_session=False),
        }
        full_clear = bool(valid_keys) and set(targets) == valid_keys
        if full_clear:
            deleted["cidr_db_refresh_log"] = self.db.query(m.CidrDbRefreshLog).delete(synchronize_session=False)
        else:
            now = datetime.now(timezone.utc)
            clear_log = m.CidrDbRefreshLog(
                started_at=now,
                finished_at=now,
                status="cleared",
                providers_updated=0,
                providers_failed=0,
                total_cidrs=0,
                triggered_by=triggered_by,
                details_json=json.dumps(
                    {"providers_cleared": targets, "deleted": deleted},
                    ensure_ascii=False,
                ),
            )
            self.db.add(clear_log)
        self.cidr_db.commit()
        self.db.commit()

        return {
            "success": True,
            "message": f"Очищено провайдеров: {len(targets)}",
            "providers_cleared": len(targets),
            "providers": targets,
            "deleted": deleted,
            "triggered_by": triggered_by,
        }


    # ── Private helpers ───────────────────────────────────────────────

    def _discover_provider_asns(self, sources, *, seed_asns=None, max_asns=ASN_DISCOVERY_MAX_PER_PROVIDER):
        """Discover provider ASN pool from manual entries and source names/URLs."""
        discovered = []
        discovered_set = set()

        def _append_asns(values):
            for asn_value in values:
                if asn_value is None or asn_value in discovered_set:
                    continue
                discovered.append(asn_value)
                discovered_set.add(asn_value)

        _append_asns(sorted(seed_asns or set()))
        discovery_sources = set()

        for source in sources or []:
            source_name = str(source.get("name") or "unknown")
            source_url = str(source.get("url") or "")

            from_source_meta = _extract_asns_from_source_name(source_name) | _extract_asns_from_url(source_url)
            if from_source_meta:
                _append_asns(sorted(from_source_meta))
                discovery_sources.add("source-meta")

        if len(discovered) > max_asns:
            discovered = discovered[:max_asns]

        return discovered, discovery_sources

    def _download_asn_cidrs_with_meta(self, asn, *, allow_geo_fallback=True):
        """Download prefixes for one ASN from RIPE endpoints with geo fallback."""
        asn_value = _normalize_asn(asn)
        if asn_value is None:
            return [], None, "Некорректный ASN"

        sources = [
            {
                "name": f"ripe-as{asn_value}",
                "url": RIPE_ANNOUNCED_PREFIXES_URL.format(asn=asn_value),
                "format": "ripe_json",
                "timeout": ASN_FETCH_SOURCE_TIMEOUT_SECONDS,
            },
            {
                "name": f"ripe-as{asn_value}-geo",
                "url": RIPE_GEO_BY_ASN_URL.format(asn=asn_value),
                "format": "ripe_geo_json",
                "timeout": ASN_FETCH_SOURCE_TIMEOUT_SECONDS,
            },
            {
                "name": f"ripe-as{asn_value}-bgpstate",
                "url": RIPE_BGP_STATE_URL.format(asn=asn_value),
                "format": "ripe_bgp_state_json",
                "timeout": ASN_OPTIONAL_SOURCE_TIMEOUT_SECONDS,
                "optional": True,
                "retries": 1,
            },
        ]

        last_error = None
        for attempt in range(ASN_FETCH_ATTEMPTS):
            try:
                if allow_geo_fallback:
                    items, source_used = self._download_cidrs_with_meta(sources)
                else:
                    items, source_used = self._download_cidrs_with_meta(
                        sources,
                        allow_geo_fallback=False,
                    )
                if allow_geo_fallback and not _extract_dbip_version(source_used):
                    name_tokens = {
                        part.strip()
                        for part in str(source_used or "").split(",")
                        if part.strip()
                    }
                    fallback_error = getattr(_GEO_FALLBACK_STATE, "error", None)
                    if (
                        f"ripe-as{asn_value}-geo" not in name_tokens
                        and f"ripe-as{asn_value}" in name_tokens
                        and fallback_error
                    ):
                        return items, source_used, f"DB-IP fallback: {fallback_error}"
                return items, source_used, None
            except Exception as exc:
                last_error = str(exc)
                if attempt < ASN_FETCH_ATTEMPTS - 1:
                    time.sleep(1 + attempt)
                    continue
        return [], None, last_error

    @staticmethod
    def _merge_cidr_items(items):
        """Deduplicate CIDR rows and preserve richer geo metadata where possible."""
        merged = {}
        for item in items:
            cidr = str(item.get("cidr") or "").strip()
            if not cidr:
                continue
            existing = merged.get(cidr)
            if existing is None:
                merged[cidr] = {
                    "cidr": cidr,
                    "region": item.get("region") or None,
                    "countries": (list(item.get("countries") or []) or None),
                }
                continue

            existing_countries = set(existing.get("countries") or [])
            new_countries = set(item.get("countries") or [])
            countries = sorted(existing_countries | new_countries)

            region = existing.get("region") or item.get("region") or None
            if (not existing.get("region") and item.get("region")) or (not existing_countries and new_countries):
                merged[cidr] = {
                    "cidr": cidr,
                    "region": region,
                    "countries": countries or None,
                }
            elif countries:
                existing["countries"] = countries

        return list(merged.values())

    def _upsert_provider_asns(self, provider_key, asns, *, commit=True):
        """Upsert provider ASN pool and deactivate ASN entries not seen in this refresh."""
        m = _get_models()
        now = datetime.now(timezone.utc)

        existing_rows = self.db.query(m.ProviderAsn).filter_by(provider_key=provider_key).all()
        existing_by_asn = {int(row.asn): row for row in existing_rows}
        target_asns = {int(asn) for asn in asns if _normalize_asn(asn) is not None}

        for asn in target_asns:
            row = existing_by_asn.get(asn)
            if row is None:
                row = m.ProviderAsn(
                    provider_key=provider_key,
                    asn=asn,
                    source="discovery",
                    active=True,
                    status="ok",
                    error=None,
                    prefix_count=0,
                    discovered_at=now,
                    last_seen_at=now,
                )
                self.db.add(row)
                existing_by_asn[asn] = row
            else:
                row.active = True
                row.last_seen_at = now

        for asn, row in existing_by_asn.items():
            if asn not in target_asns and row.source != "manual":
                row.active = False

        if commit:
            self.db.commit()
        return sorted((row for row in existing_by_asn.values() if row.active), key=lambda item: item.asn)

    def _apply_provider_asn_runtime_meta(self, provider_key, asn_fetch_meta, *, commit=True):
        """Persist per-AS fetch status and prefix counts for the latest refresh attempt."""
        m = _get_models()
        if not asn_fetch_meta:
            return

        rows = (
            self.db.query(m.ProviderAsn)
            .filter_by(provider_key=provider_key)
            .filter(m.ProviderAsn.asn.in_(list(asn_fetch_meta.keys())))
            .all()
        )
        now = datetime.now(timezone.utc)
        for row in rows:
            meta = asn_fetch_meta.get(int(row.asn)) or {}
            row.status = meta.get("status") or "ok"
            row.error = meta.get("error")
            row.prefix_count = int(meta.get("prefix_count") or 0)
            row.last_seen_at = now

        if commit:
            self.db.commit()

    def _write_provider_asn_snapshots(self, refresh_log_id, provider_key, asn_rows, *, commit=True):
        """Store ASN pool snapshot for refresh history and degradation analysis."""
        m = _get_models()
        if not asn_rows:
            return

        snapshots = [
            m.ProviderAsnSnapshot(
                refresh_log_id=refresh_log_id,
                provider_key=provider_key,
                asn=int(row.asn),
                status=row.status or "ok",
                prefix_count=row.prefix_count,
                created_at=datetime.now(timezone.utc),
            )
            for row in asn_rows
        ]
        self.db.bulk_save_objects(snapshots)
        if commit:
            self.db.commit()

    @staticmethod
    def _compute_provider_anomaly(
        *,
        expected_asn_min,
        active_asn_count,
        current_cidr_count,
        previous_cidr_count,
        asn_fetch_errors=None,
        source_errors=None,
    ):
        """Classify refresh degradation severity for one provider."""
        level = "none"
        reasons = []
        fetch_errors = list(asn_fetch_errors or [])
        failed_sources = [str(name) for name in (source_errors or []) if name]
        healthy_pool = current_cidr_count >= CIDR_FALLBACK_MIN_CANDIDATE

        if expected_asn_min > 0 and active_asn_count < expected_asn_min:
            level = "warning"
            reasons.append(f"ASN меньше ожидаемого: {active_asn_count}/{expected_asn_min}")

        drop_ratio = 0.0
        if previous_cidr_count > 0:
            drop_ratio = 1.0 - (float(current_cidr_count) / float(previous_cidr_count))
            if drop_ratio >= 0.5:
                level = "critical"
                reasons.append(f"CIDR упали на {int(drop_ratio * 100)}%")
            elif drop_ratio >= 0.25 and level != "critical":
                level = "warning"
                reasons.append(f"CIDR упали на {int(drop_ratio * 100)}%")

        no_cidr_drop = previous_cidr_count <= 0 or drop_ratio < 0.25

        if current_cidr_count == 0:
            level = "critical"
            reasons.append("CIDR-пул пуст")

        if fetch_errors:
            reasons.append(f"Ошибки ASN-источников: {len(fetch_errors)}")
            if healthy_pool and no_cidr_drop:
                if level == "none":
                    level = "info"
            elif not healthy_pool:
                if level == "none":
                    level = "warning"

        if failed_sources:
            reasons.append(
                f"Ошибки источников: {len(failed_sources)} ({', '.join(failed_sources)})"
            )
            if level == "none":
                level = "info" if healthy_pool and no_cidr_drop else "warning"

        return level, "; ".join(reasons) if reasons else None

    @staticmethod
    def _count_unique_cidrs(cidr_items):
        return len({str(item.get("cidr") or "").strip() for item in (cidr_items or []) if item.get("cidr")})

    @staticmethod
    def _should_preserve_previous_pool(*, previous_cidr_count, candidate_cidr_count, asn_errors):
        if previous_cidr_count <= 0:
            return False
        if candidate_cidr_count <= 0:
            return True

        # If the pool is stable and there are no ASN errors, do not trigger
        # safe-fallback for naturally small providers (e.g. Cloudflare official list).
        if candidate_cidr_count == previous_cidr_count and not asn_errors:
            return False

        drop_ratio = 1.0 - (float(candidate_cidr_count) / float(previous_cidr_count))

        # Align with critical anomaly (≥50%): preserve even without ASN errors.
        if drop_ratio >= 0.5:
            return True

        if candidate_cidr_count >= CIDR_FALLBACK_MIN_CANDIDATE and not asn_errors:
            return False

        if candidate_cidr_count < CIDR_FALLBACK_MIN_CANDIDATE:
            # Keep fallback for large historical pools collapsing to a tiny set.
            # But avoid warning churn for providers that are consistently small.
            if previous_cidr_count < CIDR_FALLBACK_MIN_CANDIDATE and not asn_errors:
                return False
            return True

        if asn_errors and drop_ratio >= CIDR_FALLBACK_DROP_RATIO_WITH_ERRORS:
            return True
        return False

    @staticmethod
    def _merge_anomaly_reason(*, level, reason, extra_level, extra_reason):
        severity_order = {"critical": 3, "warning": 2, "info": 1, "none": 0}
        current = str(level or "none")
        incoming = str(extra_level or "none")
        merged_level = current if severity_order.get(current, 0) >= severity_order.get(incoming, 0) else incoming

        reasons = []
        if reason:
            reasons.append(str(reason))
        if extra_reason:
            reasons.append(str(extra_reason))
        merged_reason = "; ".join(chunk for chunk in reasons if chunk) or None
        return merged_level, merged_reason

    @staticmethod
    def _should_emit_global_pool_drop_alert(*, last_log, prev_log, known_provider_count: int) -> bool:
        if not last_log or not prev_log:
            return False
        if prev_log.total_cidrs <= 0:
            return False
        if last_log.providers_updated < known_provider_count:
            return False  # partial ingest
        return last_log.total_cidrs < int(prev_log.total_cidrs * 0.7)

    def _build_degradation_alerts(self, last_log, metas):
        """Build compact alert list for UI based on provider anomaly flags and global drops."""
        from app.services.cidr.pipeline.provider_sources import PROVIDER_SOURCES

        m = _get_models()
        alerts = []

        for pm in metas:
            level = pm.anomaly_level or "none"
            if level in ("none", "info"):
                continue
            alerts.append({
                "scope": "provider",
                "provider_key": pm.provider_key,
                "level": level,
                "message": pm.anomaly_reason or "Обнаружена деградация данных провайдера",
            })

        if last_log:
            prev_log = (
                self.db.query(m.CidrDbRefreshLog)
                .filter(m.CidrDbRefreshLog.id != last_log.id)
                .order_by(m.CidrDbRefreshLog.started_at.desc())
                .first()
            )
            if prev_log and str(prev_log.status or "") != "cleared":
                if self._should_emit_global_pool_drop_alert(
                    last_log=last_log,
                    prev_log=prev_log,
                    known_provider_count=len(PROVIDER_SOURCES),
                ):
                    alerts.append({
                        "scope": "global",
                        "provider_key": None,
                        "level": "warning",
                        "message": f"Общий пул CIDR снизился: {last_log.total_cidrs} против {prev_log.total_cidrs}",
                    })

        severity_order = {"critical": 0, "warning": 1, "info": 2, "none": 3}
        alerts.sort(key=lambda item: severity_order.get(item.get("level"), 9))
        return alerts

    def _fetch_fresh_announced_items(self, asn):
        """Fetch announced prefixes for one AS bypassing memory/disk source caches."""
        asn_value = _normalize_asn(asn)
        if asn_value is None:
            raise ValueError("Некорректный ASN")
        url = RIPE_ANNOUNCED_PREFIXES_URL.format(asn=asn_value)
        retries = max(1, int(SOURCE_FETCH_RETRIES))
        for attempt in range(retries):
            try:
                text_data = _download_text(url, timeout=ASN_FETCH_SOURCE_TIMEOUT_SECONDS)
                items = _extract_cidrs_with_meta(text_data, "ripe_json")
            except Exception:
                if attempt == retries - 1:
                    raise
                time.sleep(1 + attempt)
                continue
            if items:
                return items
            if attempt < retries - 1:
                time.sleep(1 + attempt)
        return []

    @staticmethod
    def _normalize_dbip_enriched_items(enriched, candidates=None):
        if not isinstance(enriched, (list, tuple)):
            raise ValueError("DB-IP вернул некорректный результат")
        raw_entries = []
        for item in enriched:
            if not isinstance(item, dict):
                raise ValueError("Элемент DB-IP должен быть объектом")
            cidr = str(item.get("cidr") or "").strip()
            if not cidr:
                raise ValueError("DB-IP вернул пустой CIDR")
            try:
                start, end = parse_ipv4_cidr(cidr)
            except ValueError as exc:
                raise ValueError(f"Некорректный CIDR DB-IP: {cidr!r}") from exc
            if end - start == IPV4_MAX:
                raise ValueError(f"Некорректный IPv4 CIDR DB-IP: {cidr!r}")
            raw_countries = item.get("countries")
            countries = None
            if isinstance(raw_countries, str):
                code = raw_countries.strip().upper()
                countries = (code,) if code else None
            elif raw_countries:
                cleaned = tuple(
                    str(code).strip().upper()
                    for code in raw_countries
                    if str(code).strip()
                )
                countries = cleaned or None
            region = item.get("region") or None
            if not region and not countries:
                raise ValueError(f"DB-IP не заполнил геоданные для {cidr}")
            raw_entries.append((start, end, region, countries))
        if not raw_entries:
            raise ValueError("DB-IP вернул пустой результат")

        candidate_items = list(candidates) if candidates is not None else [
            {"cidr": format_ipv4_cidr(start, end)} for start, end, _region, _countries in raw_entries
        ]
        candidate_networks = []
        for item in candidate_items:
            cidr = str(item.get("cidr") or "").strip()
            if not cidr:
                raise ValueError("Пустой исходный CIDR для DB-IP")
            try:
                start, end = parse_ipv4_cidr(cidr)
            except ValueError as exc:
                raise ValueError(f"Некорректный исходный CIDR: {cidr!r}") from exc
            if end - start == IPV4_MAX:
                raise ValueError(f"Некорректный исходный IPv4 CIDR: {cidr!r}")
            candidate_networks.append((start, end, cidr))
        if not candidate_networks:
            raise ValueError("Список элементов CIDR пуст")

        import bisect
        import heapq

        candidate_rows = sorted(
            (start, end, order) for order, (start, end, _cidr) in enumerate(candidate_networks)
        )
        candidate_starts = [row[0] for row in candidate_rows]
        raw_rows = sorted(raw_entries, key=lambda row: (row[0], row[1]))
        assignments = [[] for _ in candidate_networks]
        active = []
        next_candidate = 0
        total_candidates = len(candidate_rows)
        for raw_start, raw_end, region, countries in raw_rows:
            while (
                next_candidate < total_candidates
                and candidate_rows[next_candidate][0] <= raw_start
            ):
                cand_start, cand_end, cand_order = candidate_rows[next_candidate]
                heapq.heappush(active, (cand_end, cand_order, cand_start))
                next_candidate += 1
            while active and active[0][0] < raw_start:
                heapq.heappop(active)
            for cand_end, cand_order, cand_start in active:
                if raw_end <= cand_end:
                    assignments[cand_order].append((raw_start, raw_end, region, countries))
                elif cand_start == raw_start:
                    assignments[cand_order].append((cand_start, cand_end, region, countries))
            position = bisect.bisect_right(candidate_starts, raw_start)
            while position < total_candidates and candidate_rows[position][0] <= raw_end:
                cand_start, cand_end, cand_order = candidate_rows[position]
                if cand_end <= raw_end:
                    assignments[cand_order].append((cand_start, cand_end, region, countries))
                position += 1

        normalized = []
        seen_outputs = set()
        for order, (input_start, input_end, input_cidr) in enumerate(candidate_networks):
            overlaps = assignments[order]
            if not overlaps:
                raise ValueError(f"DB-IP не покрывает диапазон {input_cidr}")
            by_range = {}
            for start, end, region, countries in overlaps:
                if start < input_start or end > input_end:
                    raise ValueError(f"DB-IP вышел за границы {input_cidr}")
                geo = (region, countries)
                if by_range.setdefault((start, end), geo) != geo:
                    raise ValueError(f"Противоречивые геоданные DB-IP для {format_ipv4_cidr(start, end)}")
            # Анонсы вкладываются друг в друга (/15 и /16 внутри неё): ответ по вложенной сети попадает и во
            # внешнюю. CIDR либо вложены, либо не пересекаются, поэтому достаточно сверить с последней внешней.
            groups = {}
            covered = 0
            outer_end = -1
            outer_geo = None
            for start, end in sorted(by_range, key=lambda item: (item[0], -item[1])):
                geo = by_range[start, end]
                if end <= outer_end:
                    if geo != outer_geo:
                        raise ValueError(f"Противоречивые геоданные DB-IP для {format_ipv4_cidr(start, end)}")
                    continue
                outer_end = end
                outer_geo = geo
                covered += end - start + 1
                groups.setdefault(geo, []).append((start, end))
            if covered != input_end - input_start + 1:
                raise ValueError(f"DB-IP не полностью покрывает диапазон {input_cidr}")
            # Группы внутри одной сети не пересекаются, поэтому начала блоков уникальны.
            ordered = sorted(
                (
                    (start, end, geo)
                    for geo, ranges in groups.items()
                    for start, end in collapse_ranges(ranges)
                ),
                key=lambda row: row[0],
            )
            for start, end, (region, countries) in ordered:
                key = (start, end, region, countries)
                if key in seen_outputs:
                    continue
                seen_outputs.add(key)
                normalized.append({
                    "cidr": format_ipv4_cidr(start, end),
                    "region": region,
                    "countries": list(countries) if countries else None,
                })
        return normalized

    @staticmethod
    def _prune_ungl_overlapping_items(items):
        import bisect

        intervals = []
        for item in items or []:
            if not (item.get("region") or item.get("countries")):
                continue
            try:
                intervals.append(parse_ipv4_cidr(str(item.get("cidr") or "")))
            except ValueError:
                continue
        if not intervals:
            return list(items or [])
        merged_intervals = merge_ranges(intervals)
        starts = [start for start, _end in merged_intervals]
        ends = [end for _start, end in merged_intervals]

        kept = []
        for item in items or []:
            if item.get("region") or item.get("countries"):
                kept.append(item)
                continue
            try:
                start, end = parse_ipv4_cidr(str(item.get("cidr") or ""))
            except ValueError:
                kept.append(item)
                continue
            idx = bisect.bisect_left(ends, start)
            cursor = start
            uncovered = []
            while idx < len(merged_intervals) and starts[idx] <= end:
                covered_start, covered_end = merged_intervals[idx]
                if covered_start > cursor:
                    uncovered.append((cursor, min(end, covered_start - 1)))
                if covered_end + 1 > cursor:
                    cursor = covered_end + 1
                if cursor > end:
                    break
                idx += 1
            if cursor <= end:
                uncovered.append((cursor, end))
            if not uncovered:
                continue
            if len(uncovered) == 1 and uncovered[0] == (start, end):
                kept.append(item)
                continue
            for range_start, range_end in uncovered:
                for block in split_range(range_start, range_end):
                    remainder = dict(item)
                    remainder["cidr"] = format_ipv4_cidr(*block)
                    kept.append(remainder)
        return kept

    @staticmethod
    def _merge_dbip_enriched_items(all_items, enriched_items):
        kept = []
        geolocated_cidrs = set()
        for item in all_items or []:
            cidr = str(item.get("cidr") or "").strip()
            if item.get("region") or item.get("countries"):
                kept.append(item)
                if cidr:
                    geolocated_cidrs.add(cidr)
                continue
            kept.append(item)
        for item in enriched_items:
            if item["cidr"] in geolocated_cidrs:
                continue
            kept.append(item)
        return CidrDbUpdaterService._prune_ungl_overlapping_items(kept)

    def _apply_geo_fallback(self, source_list, source_details, all_items):
        """Recover failed RIPE geo sources via fresh announced prefixes + DB-IP."""
        if len(source_list) != len(source_details):
            return all_items, None
        geo_pairs = [
            (source, detail)
            for source, detail in zip(source_list, source_details)
            if str(source.get("format") or "") == "ripe_geo_json"
        ]
        if any(str(detail.get("status") or "") == "ok" for _source, detail in geo_pairs):
            return all_items, None
        failed_geo = []
        for source, detail in geo_pairs:
            if str(detail.get("status") or "") != "error":
                continue
            if detail.get("resolved_by_fallback"):
                continue
            asns = sorted(
                _extract_asns_from_url(source.get("url"))
                | _extract_asns_from_source_name(source.get("name"))
            )
            if not asns:
                continue
            failed_geo.append((detail, asns))
        if not failed_geo:
            return all_items, None

        resolved_details = []
        candidate_items = []
        for detail, asns in failed_geo:
            source_items = []
            failure = None
            for asn in asns:
                try:
                    fresh_items = self._fetch_fresh_announced_items(asn)
                except Exception as exc:  # noqa: BLE001 - fallback failure must keep the provider partial
                    failure = f"AS{asn}: {exc.__class__.__name__}: {exc}"
                    break
                if not fresh_items:
                    failure = f"AS{asn}: пустой результат"
                    break
                source_items.extend(fresh_items)
            if failure is not None:
                detail["fallback_error"] = (
                    f"свежий announced-prefixes недоступен ({failure})"
                )
                continue
            if not source_items:
                detail["fallback_error"] = (
                    "свежий announced-prefixes недоступен (пустой результат)"
                )
                continue
            resolved_details.append(detail)
            candidate_items.extend(source_items)
        if not resolved_details:
            return all_items, None

        unique_candidates = []
        seen_cidrs = set()
        for item in candidate_items:
            cidr = str(item.get("cidr") or "").strip()
            if not cidr or cidr in seen_cidrs:
                continue
            seen_cidrs.add(cidr)
            unique_candidates.append({"cidr": cidr, "region": None, "countries": None})

        try:
            geo = self._get_dbip_geo()
            raw_enriched = geo.enrich(unique_candidates)
            version = getattr(geo, "version", None)
            if not _is_valid_dbip_version(version):
                raise ValueError("Некорректная версия DB-IP")
            enriched_items = self._normalize_dbip_enriched_items(
                raw_enriched,
                unique_candidates,
            )
        except Exception as exc:  # noqa: BLE001 - fallback failure must keep the provider partial
            error_text = f"{exc.__class__.__name__}: {exc}"
            for detail in resolved_details:
                detail["fallback_error"] = error_text
            return all_items, None

        merged_items = self._merge_dbip_enriched_items(all_items, enriched_items)
        for detail in resolved_details:
            detail["fallback_applied"] = True
            detail["resolved_by_fallback"] = True
            detail["fallback_version"] = version
            detail["fallback_source"] = f"dbip:{version}"
        return merged_items, version

    def _download_cidrs_with_meta(
        self,
        sources,
        *,
        return_source_details=False,
        allow_geo_fallback=True,
    ):
        """Try each source in order and merge all successful CIDR datasets."""
        all_items = []
        source_names_used = []
        source_details = []
        errors = []
        source_list = list(sources or [])
        if not source_list:
            raise ValueError("Список источников пуст")

        if allow_geo_fallback:
            _GEO_FALLBACK_STATE.error = None
        workers = max(1, int(self._current_source_fetch_workers() or 1))
        workers = min(workers, len(source_list), 16)

        def _source_retries(source):
            # Explicit retries: 0 means one attempt, not the default retry count.
            retries = source.get("retries")
            return max(1, int(SOURCE_FETCH_RETRIES if retries is None else retries))

        def _source_timeout(source):
            timeout = source.get("timeout", SOURCE_FETCH_TIMEOUT_SECONDS)
            try:
                timeout = int(timeout)
            except (TypeError, ValueError):
                timeout = SOURCE_FETCH_TIMEOUT_SECONDS
            return max(3, min(timeout, 180))

        def _source_detail(source, *, status, count, error, cache_hit):
            return {
                "name": source.get("name"),
                "url": source.get("url"),
                "status": status,
                "count": count,
                "error": error,
                "cache_hit": bool(cache_hit),
                "stale": source.get("url") in stale_source_urls,
            }

        # URLs served from the on-disk last-good cache during this call.
        stale_source_urls = set()

        def _fetch_single(source):
            fmt = source.get("format", "")
            timeout = _source_timeout(source)
            url = source.get("url")

            cache_ttl = self._current_source_cache_ttl_seconds()
            cache_key = f"{url}|{fmt}|{timeout}"
            retries = _source_retries(source)
            last_exc = None

            for attempt in range(retries):
                cache_hit = False
                text_data = None
                now = time.time()
                with self._source_cache_lock:
                    cached = self._source_cache.get(cache_key)
                    if cached and (now - float(cached.get("ts") or 0)) <= float(cache_ttl):
                        text_data = deepcopy(cached.get("payload") or "")
                        cache_hit = True

                if text_data is None:
                    try:
                        text_data = _download_text(url, timeout=timeout)
                    except Exception as exc:
                        last_exc = exc
                        if attempt < retries - 1:
                            time.sleep(1 + attempt)
                            continue
                        break

                try:
                    items = _extract_cidrs_with_meta(text_data, fmt)
                    if not items:
                        raise ValueError("Пустой результат")
                except Exception as exc:
                    last_exc = exc
                    if attempt < retries - 1:
                        time.sleep(1 + attempt)
                        continue
                    break

                if not cache_hit:
                    payload = str(text_data or "")
                    with self._source_cache_lock:
                        self._source_cache[cache_key] = {"ts": now, "payload": payload}
                    _write_source_disk_cache(url, fmt, payload)
                return items, cache_hit

            # Upstream failed after retries: fall back to the last good on-disk payload.
            stale_payload = _read_source_disk_cache(url, fmt)
            if stale_payload is not None:
                try:
                    stale_items = _extract_cidrs_with_meta(stale_payload, fmt)
                except Exception as exc:
                    logger.warning(
                        "CIDR source disk cache unusable for %s: %s", url, exc
                    )
                else:
                    if stale_items:
                        logger.warning("using stale disk cache for %s", url)
                        stale_source_urls.add(url)
                        return stale_items, True

            raise last_exc or ValueError("Не удалось загрузить источник")

        if workers <= 1:
            # Sequential mode: an optional source is already bounded by its short
            # per-source timeout (ASN_OPTIONAL_SOURCE_TIMEOUT_SECONDS), so the
            # parallel-only grace window is unnecessary here.
            for source in source_list:
                try:
                    items, cache_hit = _fetch_single(source)
                    all_items.extend(items)
                    source_names_used.append(source["name"])
                    source_details.append(_source_detail(
                        source,
                        status="ok",
                        count=len(items),
                        error=None,
                        cache_hit=cache_hit,
                    ))
                except Exception as exc:
                    err_msg = f"{source['name']}: {exc}"
                    errors.append(err_msg)
                    source_details.append(_source_detail(
                        source,
                        status="error",
                        count=0,
                        error=str(exc),
                        cache_hit=False,
                    ))
        else:
            success_by_index = {}
            error_by_index = {}
            cache_hit_by_index = {}
            required_indexes = [idx for idx, source in enumerate(source_list) if not source.get("optional")]
            optional_indexes = [idx for idx, source in enumerate(source_list) if source.get("optional")]

            def _wait_budget():
                # Required sources start in waves of `workers`; every wave after the
                # first waits for a free worker, so the budget must cover all waves.
                waves = max(1, math.ceil(len(required_indexes) / workers))
                per_source_worst = 0
                for idx in required_indexes:
                    source = source_list[idx]
                    retries = _source_retries(source)
                    # _fetch_single sleeps 1 + attempt between attempts; count it in.
                    backoff = sum(1 + attempt for attempt in range(retries - 1))
                    per_source_worst = max(
                        per_source_worst, _source_timeout(source) * retries + backoff
                    )
                return waves * per_source_worst + 5

            futures_by_index = {}
            executor = ThreadPoolExecutor(max_workers=workers)
            try:
                for idx, source in enumerate(source_list):
                    futures_by_index[idx] = executor.submit(_fetch_single, source)

                required_futures = [futures_by_index[idx] for idx in required_indexes]
                optional_futures = [futures_by_index[idx] for idx in optional_indexes]
                if required_futures:
                    budget = _wait_budget()
                    wait(required_futures, timeout=budget)
                    for idx in required_indexes:
                        if not futures_by_index[idx].done():
                            logger.warning(
                                "CIDR required source %s skipped after %.1fs budget",
                                source_list[idx].get("name"),
                                budget,
                            )
                if optional_futures:
                    # Short grace: a hung optional source must not delay the whole result.
                    grace = OPTIONAL_SOURCE_GRACE_SECONDS
                    wait(optional_futures, timeout=grace)
                    for idx in optional_indexes:
                        if not futures_by_index[idx].done():
                            logger.debug(
                                "CIDR source %s skipped after %.1fs grace",
                                source_list[idx].get("name"),
                                grace,
                            )

                for idx, future in futures_by_index.items():
                    source = source_list[idx]
                    if future.done() and not future.cancelled():
                        try:
                            items, cache_hit = future.result()
                            success_by_index[idx] = items
                            cache_hit_by_index[idx] = bool(cache_hit)
                        except Exception as exc:
                            error_by_index[idx] = f"{source['name']}: {exc}"
                    else:
                        error_by_index[idx] = (
                            f"{source['name']}: не получен за отведённое время"
                        )
            finally:
                # wait=False: a stuck urllib worker must not block the caller on exit.
                executor.shutdown(wait=False, cancel_futures=True)

            for idx, source in enumerate(source_list):
                if idx in success_by_index:
                    all_items.extend(success_by_index[idx])
                    source_names_used.append(source["name"])
                    source_details.append(_source_detail(
                        source,
                        status="ok",
                        count=len(success_by_index[idx]),
                        error=None,
                        cache_hit=cache_hit_by_index.get(idx),
                    ))
                elif idx in error_by_index:
                    errors.append(error_by_index[idx])
                    source_details.append(_source_detail(
                        source,
                        status="error",
                        count=0,
                        error=error_by_index[idx],
                        cache_hit=False,
                    ))

        fallback_version = None
        if source_details and allow_geo_fallback:
            all_items, fallback_version = self._apply_geo_fallback(
                source_list, source_details, all_items
            )
            fallback_errors = [
                str(detail.get("fallback_error") or "").strip()
                for detail in source_details
                if detail.get("fallback_error") and not detail.get("resolved_by_fallback")
            ]
            _GEO_FALLBACK_STATE.error = "; ".join(fallback_errors) if fallback_errors else None

        if not all_items:
            base_error = "; ".join(errors) if errors else "Все источники вернули пустой результат"
            fallback_errors = [
                str(detail.get("fallback_error") or "").strip()
                for detail in source_details
                if detail.get("fallback_error")
            ]
            if fallback_errors:
                base_error = f"{base_error}; DB-IP fallback: {'; '.join(fallback_errors)}"
            raise ValueError(base_error)

        names_used = ", ".join(source_names_used)
        if fallback_version:
            source_used = f"dbip:{fallback_version}; {names_used}"
        else:
            source_used = names_used
        if return_source_details:
            return all_items, source_used, source_details
        return all_items, source_used

    def _upsert_provider_cidrs(
        self,
        provider_key,
        cidr_items,
        *,
        commit=True,
        progress_callback=None,
        progress_label=None,
    ):
        """Replace provider CIDRs via CSV staging and native SQLite bulk import.

        Entries typed in by the user always stay in the pool, whatever the new source holds.
        """
        from app.services.cidr.pipeline.cidr_csv_import import (
            get_sqlite_db_path,
            import_provider_cidr_csv,
            write_provider_cidr_csv,
        )
        from app.services.cidr.pipeline.manual_entries import list_manual_cidrs

        manual_items = [
            {"cidr": cidr, "region": None, "countries": None}
            for cidr in list_manual_cidrs(self.db, provider_key)
        ]
        label = str(progress_label or provider_key)

        def _emit(rel_pct: int, stage: str) -> None:
            _safe_progress(progress_callback, rel_pct, stage)

        def _commit_sa_session() -> None:
            from sqlalchemy.exc import OperationalError

            for attempt in range(5):
                try:
                    self.db.commit()
                    return
                except OperationalError as exc:
                    if "database is locked" not in str(exc).lower() or attempt == 4:
                        raise
                    time.sleep(0.1 * (attempt + 1))

        refreshed_at = datetime.now(timezone.utc)
        _emit(5, f"{label}: запись CSV…")
        csv_path, total = write_provider_cidr_csv(
            provider_key,
            chain(cidr_items, manual_items),
            refreshed_at=refreshed_at,
        )
        _emit(35, f"{label}: запись CSV ({total} CIDR)…")

        if commit:
            _commit_sa_session()

        imported = import_provider_cidr_csv(
            get_sqlite_db_path(),
            provider_key,
            csv_path,
            total_rows=total,
            progress_callback=progress_callback,
        )
        return imported

    def _update_provider_meta(
        self,
        provider_key,
        *,
        cidr_count,
        source_used,
        status,
        error,
        expected_asn_min=None,
        asn_count=None,
        active_asn_count=None,
        anomaly_level=None,
        anomaly_reason=_UNSET,
        commit=True,
    ):
        m = _get_models()
        meta = self.db.query(m.ProviderMeta).filter_by(provider_key=provider_key).first()
        if not meta:
            meta = m.ProviderMeta(provider_key=provider_key)
            self.db.add(meta)
        if cidr_count is not None:
            meta.cidr_count = cidr_count
        if source_used is not None:
            meta.source_used = source_used
        if expected_asn_min is not None:
            meta.expected_asn_min = int(expected_asn_min)
        if asn_count is not None:
            meta.asn_count = int(asn_count)
        if active_asn_count is not None:
            meta.active_asn_count = int(active_asn_count)
        if anomaly_level is not None:
            meta.anomaly_level = str(anomaly_level)
        if anomaly_reason is not _UNSET:
            meta.anomaly_reason = str(anomaly_reason) if anomaly_reason else None
        elif anomaly_level is not None and str(anomaly_level) in ("none", "info"):
            # Belt-and-suspenders if a caller omits reason
            meta.anomaly_reason = None
        meta.refresh_status = status
        meta.refresh_error = error
        meta.last_refreshed_at = datetime.now(timezone.utc)
        if commit:
            self.db.commit()

    def add_custom_provider_entries(
        self,
        provider_key: str,
        *,
        cidrs: list[str] | None = None,
        cidrs_text: str | None = None,
        asns: list[str | int] | None = None,
        triggered_by: str = "manual",
    ) -> dict:
        """Add manual ASN/CIDR entries to CIDR DB for an existing provider key."""
        from app.services.cidr.constants import IP_FILES
        from app.services.cidr.pipeline.db_extract import _normalize_asn
        from app.services.cidr.pipeline.manual_entries import (
            list_manual_cidrs,
            store_manual_cidrs,
            sync_custom_list,
        )
        from app.services.cidr.pipeline.parsers import _normalize_cidrs
        from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY

        key = str(provider_key or "").strip()
        if key not in IP_FILES:
            return {
                "success": False,
                "message": f"Неизвестный провайдер: {key}",
                "provider_key": key,
                "cidrs_added": 0,
                "asns_added": 0,
            }

        parsed_cidrs: list[str] = []
        rejected: list[str] = []
        for line in [*(str(raw or "") for raw in cidrs or []), *str(cidrs_text or "").splitlines()]:
            for token in re.split(r"[\s,;]+", line.split("#", 1)[0].strip()):
                if not token:
                    continue
                normalized = _normalize_cidrs([token])
                if normalized:
                    parsed_cidrs.extend(normalized)
                else:
                    rejected.append(token[:40])

        deduped_cidrs = list(dict.fromkeys(parsed_cidrs))
        rejected_text = (
            f". Не распознано (нужен IPv4-адрес или подсеть): {', '.join(rejected[:10])}"
            + (f" и ещё {len(rejected) - 10}" if len(rejected) > 10 else "")
            if rejected
            else ""
        )

        parsed_asns: list[int] = []
        for raw in asns or []:
            asn = _normalize_asn(raw)
            if asn is not None:
                parsed_asns.append(asn)
        deduped_asns = list(dict.fromkeys(parsed_asns))

        if not deduped_cidrs and not deduped_asns:
            return {
                "success": False,
                "message": f"Укажите хотя бы один CIDR или ASN{rejected_text}",
                "provider_key": key,
                "cidrs_added": 0,
                "asns_added": 0,
            }

        m = _get_models()
        cidrs_added = 0

        if deduped_cidrs:
            manual_cidrs = (
                sync_custom_list(self.db, self.cidr_db)
                if key == CUSTOM_PROVIDER_KEY
                else list_manual_cidrs(self.db, key)
            )
            store_manual_cidrs(self.db, key, [*manual_cidrs, *deduped_cidrs])
            self.db.commit()
            before = int(self.cidr_db.query(m.ProviderCidr).filter_by(provider_key=key).count() or 0)
            self._rewrite_pool_with_manual_entries(key)
            self.cidr_db.expire_all()
            cidrs_added = int(self.cidr_db.query(m.ProviderCidr).filter_by(provider_key=key).count() or 0) - before

        asns_added = 0
        if deduped_asns:
            before_rows = self.db.query(m.ProviderAsn).filter_by(provider_key=key, active=True).all()
            before_asns = {int(row.asn) for row in before_rows}
            merged_asns = sorted(before_asns | set(deduped_asns))
            asn_rows = self._upsert_provider_asns(key, merged_asns, commit=True)
            for row in asn_rows:
                if int(row.asn) in deduped_asns and row.source != "manual":
                    row.source = "manual"
            self.db.commit()
            after_asns = {int(row.asn) for row in asn_rows if row.active}
            asns_added = len(after_asns - before_asns)

        total_cidrs = int(self.cidr_db.query(m.ProviderCidr).filter_by(provider_key=key).count() or 0)
        active_asn_count = int(
            self.db.query(m.ProviderAsn).filter_by(provider_key=key, active=True).count() or 0
        )
        meta = self.db.query(m.ProviderMeta).filter_by(provider_key=key).first()
        if meta is None or key == CUSTOM_PROVIDER_KEY:
            # A few own entries are not the provider's list: a build must not replace its file with them.
            has_list = key == CUSTOM_PROVIDER_KEY
            self._update_provider_meta(
                key,
                cidr_count=total_cidrs,
                source_used="manual",
                status="ok" if has_list else "never",
                error=None if has_list else "Список провайдера ещё не загружен: обновите БД",
                asn_count=active_asn_count,
                active_asn_count=active_asn_count,
                commit=False,
            )
            if not has_list:
                # Nothing was refreshed: a snapshot must not look older than this pool.
                self.db.flush()
                self.db.query(m.ProviderMeta).filter_by(provider_key=key).update({"last_refreshed_at": None})
            self.db.commit()
        else:
            meta.cidr_count = total_cidrs
            meta.active_asn_count = active_asn_count
            self.db.commit()

        return {
            "success": True,
            "message": (
                f"Добавлено CIDR: {cidrs_added}, ASN: {asns_added}"
                + (". Подсети ASN загрузятся при обновлении БД" if asns_added else "")
                + rejected_text
            ),
            "rejected": rejected,
            "provider_key": key,
            "cidrs_added": cidrs_added,
            "asns_added": asns_added,
            "total_cidrs": total_cidrs,
            "active_asn_count": active_asn_count,
            "triggered_by": triggered_by,
        }

    def _pool_items(self, provider_key) -> list[dict]:
        m = _get_models()
        return [
            {
                "cidr": row.cidr,
                "region": row.region_scope,
                "countries": [c.strip() for c in (row.country_codes or "").split(",") if c.strip()] or None,
            }
            for row in self.cidr_db.query(m.ProviderCidr).filter_by(provider_key=provider_key).all()
        ]

    def _download_manual_asns(self, provider_key) -> tuple[list[dict], dict, list[str]]:
        """Prefixes of the ASNs the user added: ``(items, per-ASN meta, errors)``."""
        m = _get_models()
        rows = self.db.query(m.ProviderAsn.asn).filter_by(provider_key=provider_key, source="manual", active=True)
        items, meta, errors = [], {}, []
        for asn in [int(row.asn) for row in rows.order_by(m.ProviderAsn.asn).all()]:
            fetched, _source, error = self._download_asn_cidrs_with_meta(asn)
            meta[asn] = {"status": "error" if error else "ok", "prefix_count": len(fetched or []), "error": error}
            items.extend(fetched or [])
            if not fetched:
                errors.append(f"AS{asn}: {error or 'подсетей не найдено'}")
        return items, meta, errors

    def _has_source_data(self, provider_key) -> bool:
        """The pool holds something besides the user's own entries."""
        from app.services.cidr.pipeline.manual_entries import list_manual_cidrs

        own = set(list_manual_cidrs(self.db, provider_key))
        return any(item["cidr"] not in own for item in self._pool_items(provider_key))

    def _rewrite_pool_with_manual_entries(self, provider_key, *, without=frozenset()):
        """Rebuild the stored pool so that it matches the user's entries right away."""
        self._upsert_provider_cidrs(
            provider_key,
            [item for item in self._pool_items(provider_key) if item["cidr"] not in without],
            commit=True,
            progress_label=f"{provider_key}: custom",
        )

    def get_manual_entries(self, provider_key: str) -> dict:
        from app.services.cidr.pipeline.manual_entries import (
            custom_entries,
            list_manual_cidrs,
            read_custom_list,
        )
        from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY

        m = _get_models()
        cidrs = (
            custom_entries(self.db, self.cidr_db, read_custom_list())
            if provider_key == CUSTOM_PROVIDER_KEY
            else list_manual_cidrs(self.db, provider_key)
        )
        asns = (
            self.db.query(m.ProviderAsn.asn)
            .filter_by(provider_key=provider_key, source="manual", active=True)
            .order_by(m.ProviderAsn.asn)
            .all()
        )
        return {"provider_key": provider_key, "cidrs": cidrs, "asns": [int(row.asn) for row in asns]}

    def remove_manual_entries(self, provider_key: str, *, cidrs: list[str], asns: list[int]) -> dict:
        """Forget the user's entries; what the provider itself publishes returns with the next refresh."""
        from app.services.cidr.pipeline.manual_entries import store_manual_cidrs, sync_custom_list
        from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY

        m = _get_models()
        if provider_key == CUSTOM_PROVIDER_KEY:
            sync_custom_list(self.db, self.cidr_db)
        entries = self.get_manual_entries(provider_key)
        gone = set(cidrs) & set(entries["cidrs"])
        gone_asns = set(asns) & set(entries["asns"])
        if gone:
            store_manual_cidrs(self.db, provider_key, [cidr for cidr in entries["cidrs"] if cidr not in gone])
        if gone_asns:
            self.db.query(m.ProviderAsn).filter(
                m.ProviderAsn.provider_key == provider_key, m.ProviderAsn.asn.in_(gone_asns)
            ).delete(synchronize_session=False)
        self.db.commit()
        if gone:
            self._rewrite_pool_with_manual_entries(provider_key, without=gone)
            meta = self.db.query(m.ProviderMeta).filter_by(provider_key=provider_key).first()
            if meta is not None:
                meta.cidr_count = int(
                    self.cidr_db.query(m.ProviderCidr).filter_by(provider_key=provider_key).count() or 0
                )
                self.db.commit()
        return {
            "success": True,
            "message": f"Удалено CIDR: {len(gone)}, ASN: {len(gone_asns)}",
            "cidrs_removed": len(gone),
            "asns_removed": len(gone_asns),
        }

    def edit_custom_list(self, before: str, after: str) -> None:
        """Take over an edit made in the panel editor.

        The text comes from the active node, which may not be the controller whose file the
        refresh reads, so the edit is applied here as well; repeating it changes nothing.
        """
        from app.services.cidr.pipeline.manual_entries import (
            apply_list_edit,
            store_manual_cidrs,
            sync_custom_list,
        )
        from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY

        entries = sync_custom_list(self.db, self.cidr_db)
        store_manual_cidrs(self.db, CUSTOM_PROVIDER_KEY, apply_list_edit(entries, before, after))
        self.db.commit()

    # ── Antifilter.download ────────────────────────────────────────────────

    def refresh_antifilter(self, *, triggered_by="manual", progress_callback=None):
        """Download blocked-in-Russia subnets from antifilter.download and store in DB."""
        import ipaddress
        from datetime import datetime, timezone
        from app.config import get_settings

        m = _get_models()
        ANTIFILTER_URL = get_settings().antifilter_url

        def emit(pct, stage):
            _safe_progress(progress_callback, pct, stage)

        emit(5, "Подключение к antifilter.download…")
        now = datetime.now(timezone.utc)

        def _mark_error(message: str) -> None:
            meta = self.db.query(m.AntifilterMeta).first() or m.AntifilterMeta()
            meta.refresh_status = "error"
            meta.refresh_error = message[:500]
            meta.last_refreshed_at = now
            self.db.add(meta)
            self.db.commit()

        try:
            text = _download_text(ANTIFILTER_URL, timeout=120)
        except Exception as exc:
            _mark_error(str(exc))
            return {"success": False, "message": f"Ошибка загрузки антифильтра: {exc}"}

        emit(25, "Парсинг CIDR…")
        cidrs = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                net = ipaddress.ip_network(line, strict=False)
                if net.version == 4 and net.prefixlen > 0:
                    cidrs.append(str(net))
            except ValueError:
                pass

        # A repeated line would break the unique index and the whole refresh.
        cidrs = list(dict.fromkeys(cidrs))
        total = len(cidrs)
        previous_total = int(self.db.query(m.AntifilterCidr).count() or 0)
        if 0 < total * 2 <= previous_total and _get_setting(self.db, _ANTIFILTER_SHRUNK_KEY, "") != str(total):
            # Probably a truncated answer. The same count twice in a row is a real change of the source.
            _set_setting(self.db, _ANTIFILTER_SHRUNK_KEY, str(total))
            message = (
                f"Источник вернул {total} подсетей вместо {previous_total}: похоже на обрыв. "
                "Прежние подсети сохранены. Если повторное обновление даст столько же, список будет принят"
            )
            _mark_error(message)
            emit(100, "Ошибка: список антифильтра резко уменьшился")
            return {"success": False, "message": message, "cidr_count": previous_total}
        if total == 0:
            # An upstream placeholder page parses into nothing: keep the last
            # good pool and the cached index instead of serving an empty table.
            _mark_error("Источник вернул 0 CIDR")
            emit(100, "Ошибка: источник вернул 0 CIDR")
            return {
                "success": False,
                "message": "Источник антифильтра вернул 0 CIDR. Прежние подсети сохранены.",
                "cidr_count": 0,
            }

        emit(45, f"Сохранение {total} CIDR в БД…")
        batch_size = 1000
        try:
            self.db.query(m.AntifilterCidr).delete(synchronize_session=False)
            for i in range(0, total, batch_size):
                batch = cidrs[i:i + batch_size]
                self.db.bulk_insert_mappings(m.AntifilterCidr, [{"cidr": c} for c in batch])
            self.db.commit()
        except Exception as exc:  # noqa: BLE001 - keep the last-good pool and report the failure
            self.db.rollback()
            _mark_error(f"Не удалось заменить пул антифильтра: {exc}")
            emit(100, "Ошибка замены пула антифильтра")
            return {
                "success": False,
                "message": f"Не удалось сохранить антифильтр: {exc}",
                "cidr_count": 0,
            }

        # Progress must be reported only after commit: the callback writes to the
        # main SQLite through a separate session, and a write inside this
        # transaction deadlocks against its own write lock.
        emit(95, f"Сохранение {total} CIDR в БД завершено")

        from app.services.cidr.pipeline.constants import _ANTIFILTER_INDEX_CACHE

        _ANTIFILTER_INDEX_CACHE["index"] = None
        _ANTIFILTER_INDEX_CACHE["expires_at"] = 0.0

        meta = self.db.query(m.AntifilterMeta).first() or m.AntifilterMeta()
        meta.cidr_count = len(cidrs)
        meta.last_refreshed_at = now
        meta.refresh_status = "ok"
        meta.refresh_error = None
        self.db.add(meta)
        self.db.commit()

        emit(100, f"Антифильтр: {len(cidrs)} заблокированных подсетей")
        logger.info("antifilter refresh OK: %d CIDRs (triggered_by=%s)", len(cidrs), triggered_by)
        return {"success": True, "message": f"Загружено {len(cidrs)} CIDR из antifilter.download", "cidr_count": len(cidrs)}

    def get_antifilter_status(self):
        """Return current antifilter DB status."""
        m = _get_models()
        meta = self.db.query(m.AntifilterMeta).first()
        if not meta:
            return {"cidr_count": 0, "last_refreshed_at": None, "refresh_status": "never", "refresh_error": None}
        return {
            "cidr_count": meta.cidr_count or 0,
            "last_refreshed_at": meta.last_refreshed_at.isoformat() if meta.last_refreshed_at else None,
            "refresh_status": meta.refresh_status or "never",
            "refresh_error": meta.refresh_error,
        }
