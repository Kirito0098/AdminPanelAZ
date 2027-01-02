"""Снимок CIDR-БД провайдеров: сборка в CI (GitHub Actions) и загрузка в панели.

Самая долгая часть CIDR-конвейера — обход RIPE Stat и списков облаков. Данные провайдеров
у всех установок одинаковые, поэтому CI собирает их раз в сутки в один zip и кладёт в
GitHub Release ``cidr-snapshots``, а панель по кнопке заменяет им пулы провайдеров.
Маршруты из пулов по своим настройкам (гео, бюджет, антифильтр) панель собирает как раньше.

Запись пула идёт тем же путём, что и обычное обновление
(``CidrDbUpdaterService._persist_provider_refresh_context``): статус ``running`` на время замены,
замена одной транзакцией, правило «не затирать рабочий пул пустым или обвалившимся».
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from itertools import chain
from pathlib import Path
from typing import Any

from app.services.cidr.pipeline import dbip_geo

logger = logging.getLogger(__name__)

SNAPSHOT_REPO = "Kirito0098/AdminPanelAZ"
SNAPSHOT_CHANNEL = "cidr-snapshots"
SCHEMA_VERSION = 2
SNAPSHOT_ASSET = f"adminpanelaz-cidr-snapshot-v{SCHEMA_VERSION}.zip"
USABLE_STATUSES = ("ok", "partial")

DBIP_NOTICE_MEMBER = "NOTICE.txt"

MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_MEMBER_BYTES = 32 * 1024 * 1024
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 128 * 1024 * 1024
MAX_PROVIDER_CIDRS = 500_000
MAX_SNAPSHOT_AGE_DAYS = 7
DOWNLOAD_TIMEOUT = 30
DOWNLOAD_DEADLINE_SECONDS = 180
DOWNLOAD_ATTEMPTS = 3
DOWNLOAD_RETRY_DELAYS = (0.5, 1.5)
DOWNLOAD_CHUNK_BYTES = 1024 * 1024
MAX_CHECKSUM_BYTES = 4096
CHECKSUM_PAIR_ATTEMPTS = 2
STREAM_COPY_CHUNK_BYTES = 1024 * 1024
# Пул, потерявший половину и больше адресов или выросший больше чем втрое, не принимаем.
# Считаем адреса, а не строки: geo-источник RIPE дробит те же префиксы по странам, и число
# строк меняется в разы при том же покрытии.
MAX_POOL_DROP_RATIO = 0.5
MAX_POOL_GROWTH_RATIO = 3.0
# Пул с геоданными не заменяем снимком, где доля строк с регионом/страной упала больше чем вдвое:
# без них сборка маршрутов по регионам теряет или пропускает префиксы провайдера.
MAX_GEO_SHARE_DROP_RATIO = 0.5
MIN_CIDR_PREFIXLEN = 8

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

ProgressCallback = Callable[[int, str], None] | None


class SnapshotError(Exception):
    """Снимок недоступен или повреждён; текст показывается пользователю."""


def snapshot_url(suffix: str = "") -> str:
    return f"https://github.com/{SNAPSHOT_REPO}/releases/download/{SNAPSHOT_CHANNEL}/{SNAPSHOT_ASSET}{suffix}"


def _models():
    from app import models

    return models


def _snapshot_provider_keys() -> list[str]:
    from app.services.cidr.pipeline.provider_sources import LOCAL_PROVIDER_KEYS, PROVIDER_SOURCES

    return [key for key in PROVIDER_SOURCES if key not in LOCAL_PROVIDER_KEYS]


def _emit(callback: ProgressCallback, percent: int, stage: str) -> None:
    if callback is None:
        return
    try:
        callback(max(0, min(100, int(percent))), stage)
    except Exception:  # noqa: BLE001 - прогресс не должен ронять загрузку
        pass


def get_snapshot_temp_root() -> Path:
    from app.config import get_settings
    from app.paths import resolve_backend_path

    root = Path(get_settings().backup_root)
    if not root.is_absolute():
        root = resolve_backend_path(root)
    return root


@contextmanager
def snapshot_workdir() -> Iterator[Path]:
    root = get_snapshot_temp_root()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix=".cidr-snapshot-", dir=str(root)))
    try:
        yield workdir
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(STREAM_COPY_CHUNK_BYTES)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _dbip_version_from_source(source: object, *, strict: bool = False) -> str | None:
    version = dbip_geo.dbip_marker_version(source)
    if version is None and strict and isinstance(source, str):
        text = source.strip()
        while text.startswith("snapshot:"):
            text = text[len("snapshot:"):]
        if text.startswith("dbip:"):
            raise SnapshotError(
                f"Снимок повреждён: некорректная версия DB-IP в источнике {source!r}"
            )
    return version


def _dbip_provenance(version: str) -> dict[str, Any]:
    return {
        "version": version,
        "source": dbip_geo.DBIP_CSV_URL,
        "mirror": dbip_geo.DBIP_MIRROR_URL,
        "checksum": dbip_geo.DBIP_CHECKSUM_URL,
        "attribution": dbip_geo.DBIP_ATTRIBUTION,
        "license": dbip_geo.DBIP_LICENSE,
        "license_url": dbip_geo.DBIP_LICENSE_URL,
        "notice": DBIP_NOTICE_MEMBER,
    }


def _dbip_notice(providers_versions: dict[str, str]) -> str:
    versions = sorted(set(providers_versions.values()))
    lines = [
        "AdminPanelAZ CIDR snapshot - DB-IP attribution and license notice",
        "",
        dbip_geo.DBIP_ATTRIBUTION,
        f"License: {dbip_geo.DBIP_LICENSE} - {dbip_geo.DBIP_LICENSE_URL}",
        f"DB-IP site: {dbip_geo.DBIP_DATA_URL}",
        "",
        f"Source mirror: {dbip_geo.DBIP_MIRROR_REPO} ({dbip_geo.DBIP_MIRROR_URL})",
        f"Dataset asset: {dbip_geo.DBIP_CSV_URL}",
        f"Dataset checksum: {dbip_geo.DBIP_CHECKSUM_URL}",
        "",
        "The DB-IP Country Lite data was adapted for AdminPanelAZ provider CIDR pools:",
        "an adapted mapping converts DB-IP IP-country ranges into provider CIDR region",
        "scopes and country codes. This licensed adapted data is included only when a",
        "provider actually used the DB-IP geo fallback, and this notice accompanies it.",
        "",
        f"DB-IP version(s) (UTC date of the mirror asset): {', '.join(versions)}",
        "Providers using DB-IP geo fallback:",
    ]
    for key in sorted(providers_versions):
        lines.append(f"  - {key}: dbip:{providers_versions[key]}")
    lines.append("")
    return "\n".join(lines)


def export_snapshot(
    db,
    cidr_db,
    out_path: Path,
    *,
    commit: str | None = None,
    require_all: bool = False,
) -> dict[str, Any]:
    """Пишет zip со снимком пулов провайдеров, которые обновились успешно (ok/partial)."""
    m = _models()
    allowed = set(_snapshot_provider_keys())
    out_path = Path(out_path)
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    providers: dict[str, dict[str, Any]] = {}
    dbip_versions: dict[str, str] = {}

    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            metas = db.query(m.ProviderMeta).order_by(m.ProviderMeta.provider_key.asc()).all()
            for meta in metas:
                key = meta.provider_key
                if key not in allowed or meta.refresh_status not in USABLE_STATUSES:
                    continue
                csv_tmp = tmp_path.with_name(f".{tmp_path.name}.{key}.csv")
                try:
                    row_count = 0
                    with csv_tmp.open("w", encoding="utf-8", newline="") as handle:
                        writer = csv.writer(handle)
                        rows = (
                            cidr_db.query(
                                m.ProviderCidr.cidr,
                                m.ProviderCidr.region_scope,
                                m.ProviderCidr.country_codes,
                            )
                            .filter(m.ProviderCidr.provider_key == key)
                            .order_by(m.ProviderCidr.cidr.asc())
                            .yield_per(5000)
                        )
                        for cidr, region, countries in rows:
                            writer.writerow([cidr, region or "", countries or ""])
                            row_count += 1
                    if row_count == 0:
                        continue
                    digest = _sha256_file(csv_tmp)
                    member = f"providers/{key}.csv"
                    archive.write(csv_tmp, arcname=member)
                finally:
                    csv_tmp.unlink(missing_ok=True)

                asns = (
                    db.query(m.ProviderAsn)
                    .filter(m.ProviderAsn.provider_key == key, m.ProviderAsn.active.is_(True))
                    .order_by(m.ProviderAsn.asn.asc())
                    .all()
                )
                dbip_version = _dbip_version_from_source(meta.source_used, strict=True)
                provider_entry = {
                    "file": member,
                    "sha256": digest,
                    "cidr_count": row_count,
                    "status": meta.refresh_status,
                    "source": meta.source_used,
                    "expected_asn_min": int(meta.expected_asn_min or 0),
                    "asn_count": int(meta.asn_count or 0),
                    "active_asn_count": int(meta.active_asn_count or 0),
                    "anomaly_level": meta.anomaly_level,
                    "anomaly_reason": meta.anomaly_reason,
                    "asns": [
                        {
                            "asn": int(row.asn),
                            "status": row.status,
                            "error": row.error,
                            "prefix_count": int(row.prefix_count or 0),
                        }
                        for row in asns
                    ],
                }
                if dbip_version is not None:
                    provider_entry["provenance"] = _dbip_provenance(dbip_version)
                    dbip_versions[key] = dbip_version
                providers[key] = provider_entry

            if not providers:
                raise SnapshotError("Нет ни одного успешно обновлённого провайдера: снимок не создан")
            if require_all:
                missing = [key for key in _snapshot_provider_keys() if key not in providers]
                if missing:
                    raise SnapshotError(
                        "Снимок неполный: не обновлены провайдеры: " + ", ".join(missing)
                    )
                # partial = часть источников не ответила (например, geo RIPE отдал 500):
                # такой пул хуже локального, публиковать его нельзя — останется прежний снимок.
                partial = sorted(key for key, info in providers.items() if info["status"] != "ok")
                if partial:
                    raise SnapshotError(
                        "Снимок неполный: частично обновлены провайдеры: " + ", ".join(partial)
                    )

            manifest = {
                "schema_version": SCHEMA_VERSION,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "commit": commit,
                "providers": providers,
            }
            if dbip_versions:
                archive.writestr(DBIP_NOTICE_MEMBER, _dbip_notice(dbip_versions))
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    tmp_path.replace(out_path)
    return manifest


def _ci_detail(value: object) -> str:
    # Upstream errors can contain newlines or GitHub Actions command markers.
    text = " ".join(str(value).split())
    return text.replace("::", ": :").replace("##[", "# # [")[:500]


def _provider_diagnostic_reasons(info: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    seen: set[str] = set()

    def _add(source: object, reason: object) -> None:
        src = _ci_detail(source or "unknown")
        text = _ci_detail(reason or "unknown").removeprefix(f"{src}: ")
        line = f"{src}: {text}"
        if line not in seen:
            seen.add(line)
            reasons.append(line)

    for detail in info.get("partial_reasons_by_source") or []:
        if not isinstance(detail, dict):
            continue
        _add(detail.get("source") or "unknown", detail.get("reason") or "unknown")
    for detail in info.get("source_details") or []:
        if not isinstance(detail, dict) or str(detail.get("status") or "") != "error":
            continue
        source = detail.get("name") or "unknown"
        reason = detail.get("error") or "unknown"
        text = _ci_detail(reason).removeprefix(f"{_ci_detail(source)}: ")
        if f"{_ci_detail(source)}: {text}" in seen:
            continue
        _add(source, reason)
    error = str(info.get("error") or "").strip()
    if error and not any(error in item for item in reasons):
        reasons.append(_ci_detail(error))
    anomaly = str(info.get("anomaly_reason") or "").strip()
    if anomaly and str(info.get("status") or "") != "ok" and not any(anomaly in item for item in reasons):
        reasons.append(_ci_detail(anomaly))
    return reasons


def _report_refresh(result: dict[str, Any]) -> list[str]:
    print(
        f"refresh: status={result.get('status')} updated={result.get('providers_updated')} "
        f"failed={result.get('providers_failed')}",
        file=sys.stderr,
    )
    partial = []
    for key, info in sorted((result.get("per_provider") or {}).items()):
        if not isinstance(info, dict):
            continue
        status = info.get("status")
        print(f"  {key}: {status} {info.get('cidr_count', '-')} {_ci_detail(info.get('error') or '')}", file=sys.stderr)
        if status == "partial":
            partial.append(key)
        dbip_version = _dbip_version_from_source(info.get("source"))
        if dbip_version:
            prefix = "recovered via fallback" if status == "ok" else "fallback used"
            print(f"    {key}: {prefix} dbip:{dbip_version}", file=sys.stderr)
        for line in _provider_diagnostic_reasons(info):
            source, separator, reason = line.partition(": ")
            if separator:
                print(f"    {key} / {source}: {reason}", file=sys.stderr)
            else:
                print(f"    {key} / diagnostic: {line}", file=sys.stderr)
    return partial


def _merge_refresh_results(
    initial: dict[str, Any], retry: dict[str, Any]
) -> dict[str, Any]:
    merged = dict(initial)
    providers = dict(initial.get("per_provider") or {})
    providers.update(retry.get("per_provider") or {})
    merged["per_provider"] = providers
    return merged


def _report_snapshot_gate(result: dict[str, Any]) -> list[str]:
    problems = []
    per_provider = result.get("per_provider") or {}
    for key in _snapshot_provider_keys():
        info = per_provider.get(key)
        if not isinstance(info, dict):
            problems.append(f"{key} (нет результата)")
            continue
        status = str(info.get("status") or "unknown")
        if status == "ok":
            continue
        reasons = _provider_diagnostic_reasons(info)
        suffix = f": {'; '.join(reasons)}" if reasons else ""
        problems.append(f"{key} ({status}){suffix}")
    if problems:
        print(
            "snapshot: снимок неполный, диагностика: " + " | ".join(problems),
            file=sys.stderr,
        )
    return problems


def _report_dbip_fallbacks(result: dict[str, Any]) -> list[str]:
    recovered = []
    for key, info in sorted((result.get("per_provider") or {}).items()):
        if not isinstance(info, dict) or str(info.get("status") or "") != "ok":
            continue
        version = _dbip_version_from_source(info.get("source"))
        if version:
            recovered.append(f"{key} (dbip:{version})")
    if recovered:
        print(
            "snapshot: providers recovered via fallback: " + ", ".join(recovered),
            file=sys.stderr,
        )
    return recovered


def build_snapshot(out_path: Path, *, commit: str | None = None) -> dict[str, Any]:
    """Собирает пулы провайдеров в пустых БД из окружения и пишет снимок (запуск в CI)."""
    import app.cidr_models  # noqa: F401
    import app.models  # noqa: F401
    from app.cidr_database import CidrBase, CidrSessionLocal, cidr_engine
    from app.database import Base, SessionLocal, engine
    from app.services.cidr.pipeline.db_service import CidrDbUpdaterService

    Base.metadata.create_all(bind=engine)
    CidrBase.metadata.create_all(bind=cidr_engine)

    db = SessionLocal()
    cidr_db = CidrSessionLocal()
    try:
        # The same service instance is reused for the cooldown retry so a shared
        # DbipGeo cache/version is not rebuilt between attempts.
        svc = CidrDbUpdaterService(db=db, cidr_db=cidr_db)
        result = svc.refresh_all_providers(triggered_by="snapshot-ci")
        partial = sorted(set(_report_refresh(result)).intersection(_snapshot_provider_keys()))
        final_result = result
        if partial:
            # Short per-request retries are already exhausted. Give the upstream
            # one cooldown without refetching providers that completed successfully.
            print(f"Повтор через 60 с: {', '.join(partial)}", file=sys.stderr, flush=True)
            time.sleep(60)
            retry_result = svc.refresh_all_providers(triggered_by="snapshot-ci", selected_files=partial)
            _report_refresh(retry_result)
            final_result = _merge_refresh_results(result, retry_result)
        _report_dbip_fallbacks(final_result)
        _report_snapshot_gate(final_result)
        manifest = export_snapshot(db, cidr_db, out_path, commit=commit, require_all=True)
    finally:
        cidr_db.close()
        db.close()
    return manifest


def _deadline_exceeded(deadline: float | None) -> bool:
    return deadline is not None and time.monotonic() > deadline


def _not_found_message(url: str) -> str:
    if url.endswith(".sha256"):
        return "Готовая CIDR БД на GitHub не опубликована или сейчас обновляется, повторите через минуту"
    return "Готовая CIDR БД на GitHub не опубликована"


def _network_error_message(exc: Exception | None) -> str:
    if isinstance(exc, http.client.IncompleteRead):
        return "Не удалось скачать снимок с GitHub: соединение прервано. Повторите попытку позже"
    if isinstance(exc, TimeoutError) or "timed out" in str(exc or "").lower():
        return "Не удалось скачать снимок с GitHub: истекло время ожидания. Проверьте доступ к github.com и повторите попытку"
    return "Не удалось скачать снимок с GitHub: проверьте доступ к github.com и повторите попытку"


def _stream_url_once(
    url: str,
    *,
    limit: int,
    dest_path: Path | None,
    deadline: float | None,
) -> tuple[bytes | None, str]:
    request = urllib.request.Request(url, headers={"User-Agent": "AdminPanelAZ-CIDR-Snapshot/1.0"})
    hasher = hashlib.sha256()
    buffer = bytearray()
    total = 0
    tmp_path = dest_path.with_name(dest_path.name + ".part") if dest_path is not None else None
    target = None
    success = False
    try:
        if tmp_path is not None:
            tmp_path.parent.mkdir(parents=True, exist_ok=True)
            target = tmp_path.open("wb")
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
            headers = getattr(response, "headers", None)
            content_length = headers.get("Content-Length") if headers is not None else None
            if content_length is not None:
                try:
                    declared = int(content_length)
                except (TypeError, ValueError):
                    declared = 0
                if declared > limit:
                    raise SnapshotError("Файл на GitHub больше допустимого размера")
            read_size = min(DOWNLOAD_CHUNK_BYTES, max(1, limit + 1))
            while True:
                if _deadline_exceeded(deadline):
                    raise SnapshotError(
                        "Превышено время ожидания загрузки снимка с GitHub, повторите попытку позже"
                    )
                chunk = response.read(read_size)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise SnapshotError("Файл на GitHub больше допустимого размера")
                hasher.update(chunk)
                if target is not None:
                    target.write(chunk)
                else:
                    buffer.extend(chunk)
        success = True
    finally:
        if target is not None:
            target.close()
        if not success and tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    if tmp_path is not None:
        tmp_path.replace(dest_path)
        return None, hasher.hexdigest()
    return bytes(buffer), hasher.hexdigest()


def _stream_url(
    url: str,
    *,
    limit: int,
    dest_path: Path | None,
    deadline: float | None,
) -> tuple[bytes | None, str]:
    last_error: Exception | None = None
    for attempt in range(DOWNLOAD_ATTEMPTS):
        if _deadline_exceeded(deadline):
            break
        try:
            return _stream_url_once(url, limit=limit, dest_path=dest_path, deadline=deadline)
        except SnapshotError:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise SnapshotError(_not_found_message(url)) from exc
            if 500 <= exc.code < 600 or exc.code == 429:
                last_error = exc
            else:
                raise SnapshotError(f"GitHub ответил {exc.code} при загрузке снимка") from exc
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            TimeoutError,
            OSError,
            ValueError,
        ) as exc:
            last_error = exc
        if attempt + 1 < DOWNLOAD_ATTEMPTS and not _deadline_exceeded(deadline):
            time.sleep(DOWNLOAD_RETRY_DELAYS[min(attempt, len(DOWNLOAD_RETRY_DELAYS) - 1)])
    if _deadline_exceeded(deadline):
        raise SnapshotError("Превышено время ожидания загрузки снимка с GitHub, повторите попытку позже")
    raise SnapshotError(_network_error_message(last_error)) from last_error


def _http_get(url: str, *, limit: int, deadline: float | None = None) -> bytes:
    data, _digest = _stream_url(url, limit=limit, dest_path=None, deadline=deadline)
    return data if data is not None else b""


def _http_download(url: str, dest_path: Path, *, limit: int, deadline: float | None = None) -> str:
    _data, digest = _stream_url(url, limit=limit, dest_path=Path(dest_path), deadline=deadline)
    return digest


def latest_checksum(deadline: float) -> str:
    checksum_text = _http_get(
        snapshot_url(".sha256"), limit=MAX_CHECKSUM_BYTES, deadline=deadline
    ).decode("utf-8", "replace").strip()
    expected = (checksum_text.split() or [""])[0].lower()
    if not _SHA256_RE.match(expected):
        raise SnapshotError("Контрольная сумма снимка на GitHub повреждена")
    return expected


def download_snapshot(dest_dir: Path) -> Path:
    """Скачивает снимок и сверяет sha256; возвращает путь к zip в ``dest_dir``."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + DOWNLOAD_DEADLINE_SECONDS

    for attempt in range(CHECKSUM_PAIR_ATTEMPTS):
        expected = latest_checksum(deadline)
        archive_tmp = dest_dir / f".{SNAPSHOT_ASSET}.download"
        actual = _http_download(snapshot_url(), archive_tmp, limit=MAX_ARCHIVE_BYTES, deadline=deadline)
        if hmac.compare_digest(actual, expected):
            path = dest_dir / SNAPSHOT_ASSET
            archive_tmp.replace(path)
            return path
        archive_tmp.unlink(missing_ok=True)
        if attempt + 1 < CHECKSUM_PAIR_ATTEMPTS and not _deadline_exceeded(deadline):
            time.sleep(DOWNLOAD_RETRY_DELAYS[0])

    raise SnapshotError("Снимок на GitHub обновляется: контрольная сумма не совпала. Повторите через минуту")


def _read_member_bytes(archive: zipfile.ZipFile, name: str, *, limit: int) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise SnapshotError(f"В снимке нет файла {name}") from exc
    if info.file_size > limit:
        raise SnapshotError(f"Файл {name} в снимке слишком большой")
    buffer = bytearray()
    with archive.open(info) as handle:
        while True:
            chunk = handle.read(STREAM_COPY_CHUNK_BYTES)
            if not chunk:
                break
            if len(buffer) + len(chunk) > limit:
                raise SnapshotError(f"Файл {name} в снимке слишком большой")
            buffer.extend(chunk)
    return bytes(buffer)


def _extract_member(
    archive: zipfile.ZipFile,
    name: str,
    dest: Path,
    *,
    limit: int,
    total_state: list[int],
) -> str:
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise SnapshotError(f"В снимке нет файла {name}") from exc
    if info.file_size > limit:
        raise SnapshotError(f"Файл {name} в снимке слишком большой")
    dest.parent.mkdir(parents=True, exist_ok=True)
    hasher = hashlib.sha256()
    written = 0
    try:
        with archive.open(info) as handle, dest.open("wb") as out:
            while True:
                chunk = handle.read(STREAM_COPY_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if written > limit:
                    raise SnapshotError(f"Файл {name} в снимке слишком большой")
                if total_state[0] + len(chunk) > MAX_TOTAL_UNCOMPRESSED_BYTES:
                    raise SnapshotError("Снимок слишком большой в распакованном виде")
                total_state[0] += len(chunk)
                hasher.update(chunk)
                out.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return hasher.hexdigest()


def _validate_cidr(cidr: str) -> None:
    try:
        network = ipaddress.ip_network(cidr, strict=True)
    except ValueError as exc:
        raise SnapshotError(f"неверный CIDR {cidr!r}") from exc
    if network.version != 4 or network.prefixlen == 0:
        raise SnapshotError(f"недопустимый CIDR {cidr}")
    if (
        network.prefixlen < MIN_CIDR_PREFIXLEN
        or not network.is_global
        or network.is_private
        or network.is_loopback
        or network.is_link_local
        or network.is_multicast
        or network.is_reserved
        or network.is_unspecified
    ):
        raise SnapshotError(f"недопустимый CIDR {cidr}")


def _parse_pool_file(source: Path, dest: Path, expected_count: int) -> int:
    seen: set[str] = set()
    count = 0
    try:
        with (
            source.open("r", encoding="utf-8", newline="") as src,
            dest.open("w", encoding="utf-8", newline="") as out,
        ):
            reader = csv.reader(src)
            writer = csv.writer(out)
            for row in reader:
                if len(row) < 3:
                    raise SnapshotError("строка CSV с неверным числом полей")
                cidr, region, countries = row[0].strip(), row[1].strip(), row[2].strip()
                _validate_cidr(cidr)
                if cidr in seen:
                    continue
                seen.add(cidr)
                writer.writerow([cidr, region, countries])
                count += 1
    except UnicodeDecodeError as exc:
        dest.unlink(missing_ok=True)
        raise SnapshotError("CSV провайдера не в кодировке UTF-8") from exc
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    if count != expected_count:
        dest.unlink(missing_ok=True)
        raise SnapshotError(f"в CSV {count} CIDR вместо {expected_count}")
    return count


class _PoolStats:
    """Покрытие пула: число адресов после схлопывания и доля строк с геоданными."""

    __slots__ = ("rows", "geo_rows", "addresses")

    def __init__(self, rows: int, geo_rows: int, addresses: int) -> None:
        self.rows = rows
        self.geo_rows = geo_rows
        self.addresses = addresses

    @property
    def geo_share(self) -> float:
        return self.geo_rows / self.rows if self.rows else 0.0


def _pool_stats(items: Iterable[tuple[str, str | None, str | None]]) -> _PoolStats:
    networks = []
    rows = 0
    geo_rows = 0
    for cidr, region, countries in items:
        try:
            networks.append(ipaddress.ip_network(cidr, strict=False))
        except ValueError:
            continue
        rows += 1
        if (region or "").strip() or (countries or "").strip():
            geo_rows += 1
    addresses = sum(
        net.num_addresses for net in ipaddress.collapse_addresses(n for n in networks if n.version == 4)
    )
    return _PoolStats(rows, geo_rows, addresses)


def _snapshot_pool_stats(path: Path) -> _PoolStats:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return _pool_stats((row[0], row[1], row[2]) for row in csv.reader(handle) if len(row) >= 3)


def _local_pool_stats(key: str) -> _PoolStats:
    """Читает локальный пул из того же файла CIDR-БД, куда пишет импорт CSV."""
    from app.services.cidr.pipeline import cidr_csv_import

    db_path = Path(cidr_csv_import.get_sqlite_db_path())
    if not db_path.exists():
        return _PoolStats(0, 0, 0)
    conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        rows = conn.execute(
            "SELECT cidr, region_scope, country_codes FROM provider_cidr WHERE provider_key = ?",
            (key,),
        )
        # Ошибку чтения не глотаем: без сравнения пул не заменяем (провайдер уйдёт в error).
        return _pool_stats(rows)
    finally:
        conn.close()


def _pool_guard_error(previous: _PoolStats, candidate: _PoolStats) -> str | None:
    """Причина отказа заменить локальный пул снимком или None."""
    if not previous.rows or not previous.addresses:
        return None
    if candidate.addresses < previous.addresses * MAX_POOL_DROP_RATIO:
        return (
            f"в снимке {candidate.rows} CIDR ({candidate.addresses} адресов) против "
            f"{previous.rows} CIDR ({previous.addresses} адресов), прежний пул сохранён"
        )
    if candidate.addresses > previous.addresses * MAX_POOL_GROWTH_RATIO:
        return (
            f"в снимке {candidate.rows} CIDR ({candidate.addresses} адресов) против "
            f"{previous.rows} CIDR ({previous.addresses} адресов): слишком большой рост, прежний пул сохранён"
        )
    if previous.geo_rows and candidate.geo_share < previous.geo_share * MAX_GEO_SHARE_DROP_RATIO:
        return (
            f"в снимке геоданные есть у {round(candidate.geo_share * 100)}% CIDR против "
            f"{round(previous.geo_share * 100)}% в локальном пуле, прежний пул сохранён"
        )
    return None


def _iter_pool_items(path: Path) -> Iterator[dict[str, Any]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.reader(handle):
            if len(row) < 3:
                continue
            cidr, region, countries = row[0], row[1], row[2]
            yield {
                "cidr": cidr,
                "region": region or None,
                "countries": [c for c in countries.split(",") if c] or None,
            }


def _parse_created_at(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise SnapshotError("Снимок повреждён: нет даты сборки")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SnapshotError("Снимок повреждён: дата сборки не читается") from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _provider_result(
    entry: dict[str, Any],
    cidr_count: int,
    merged_items: Iterator[dict[str, Any]],
) -> dict[str, Any]:
    asns = entry.get("asns") or []
    if not isinstance(asns, list):
        raise SnapshotError("некорректный список ASN в manifest")
    discovered_asns: list[int] = []
    asn_fetch_meta: dict[int, dict[str, Any]] = {}
    for item in asns:
        if not isinstance(item, dict):
            raise SnapshotError("некорректный список ASN в manifest")
        try:
            asn = int(item["asn"])
            prefix_count = int(item.get("prefix_count") or 0)
        except (KeyError, TypeError, ValueError) as exc:
            raise SnapshotError("некорректный список ASN в manifest") from exc
        discovered_asns.append(asn)
        asn_fetch_meta[asn] = {
            "status": item.get("status"),
            "error": item.get("error"),
            "prefix_count": prefix_count,
        }
    try:
        expected_asn_min = int(entry.get("expected_asn_min") or 0)
        asn_count = int(entry.get("asn_count") or 0)
        active_asn_count = int(entry.get("active_asn_count") or 0)
    except (TypeError, ValueError) as exc:
        raise SnapshotError("некорректные числовые поля провайдера в manifest") from exc
    return {
        "status": str(entry.get("status") or "ok"),
        "cidr_count": cidr_count,
        "merged_items": merged_items,
        "source": f"snapshot:{str(entry.get('source') or '')}"[:128],
        "discovered_asns": discovered_asns,
        "asn_fetch_meta": asn_fetch_meta,
        "expected_asn_min": expected_asn_min,
        "asn_count": asn_count,
        "active_asn_count": active_asn_count,
        "anomaly_level": entry.get("anomaly_level") or "none",
        "anomaly_reason": entry.get("anomaly_reason"),
        "asn_errors": [],
    }


def _finalize_snapshot_log(
    db,
    m,
    log_id: int,
    per_provider: dict[str, dict[str, Any]],
    final_status: str,
    failure_error: str | None,
) -> Any:
    for _attempt in range(2):
        try:
            db.rollback()
            log_row = db.get(m.CidrDbRefreshLog, log_id)
            if log_row is None:
                return None
            updated = sum(1 for info in per_provider.values() if info.get("status") in USABLE_STATUSES)
            failed = sum(1 for info in per_provider.values() if info.get("status") == "error")
            skipped = len(per_provider) - updated - failed
            log_row.finished_at = datetime.now(timezone.utc)
            log_row.status = final_status
            log_row.providers_updated = updated
            log_row.providers_failed = failed + skipped
            log_row.total_cidrs = sum(int(pm.cidr_count or 0) for pm in db.query(m.ProviderMeta).all())
            log_row.details_json = json.dumps(per_provider, ensure_ascii=False)
            if failure_error:
                log_row.error = failure_error[:512]
            db.commit()
            return log_row
        except Exception as exc:  # noqa: BLE001 - финализация журнала не должна скрывать исходную ошибку
            logger.warning("CIDR snapshot log finalization failed: %s", exc)
            try:
                db.rollback()
            except Exception:  # noqa: BLE001 - сессия может быть уже нерабочей
                pass
    return None


def import_snapshot(
    db,
    archive_path: Path,
    *,
    triggered_by: str,
    progress_callback: ProgressCallback = None,
) -> dict[str, Any]:
    """Заменяет пулы провайдеров данными из снимка; ручной список ``custom`` не трогает."""
    from app.services.cidr.pipeline.db_service import CidrDbUpdaterService

    m = _models()
    archive_path = Path(archive_path)
    try:
        archive = zipfile.ZipFile(archive_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise SnapshotError("Снимок повреждён: не открывается как zip") from exc

    with archive:
        manifest_raw = _read_member_bytes(archive, "manifest.json", limit=MAX_MANIFEST_BYTES)
        try:
            manifest = json.loads(manifest_raw)
        except (ValueError, UnicodeDecodeError) as exc:
            raise SnapshotError("Снимок повреждён: manifest.json не читается") from exc
        if not isinstance(manifest, dict):
            raise SnapshotError("Снимок повреждён: manifest.json не читается")
        if manifest.get("schema_version") != SCHEMA_VERSION:
            raise SnapshotError("Снимок собран новой версией панели: обновите панель и повторите")
        created_at = _parse_created_at(manifest.get("created_at"))
        now = datetime.now(timezone.utc)
        if now - created_at > timedelta(days=MAX_SNAPSHOT_AGE_DAYS):
            stamp = created_at.strftime("%Y-%m-%d %H:%M")
            raise SnapshotError(
                f"Снимок устарел: собран {stamp} UTC, допустимый возраст {MAX_SNAPSHOT_AGE_DAYS} сут. "
                "Обновите БД из интернета или повторите позже"
            )
        entries = manifest.get("providers")
        if not isinstance(entries, dict):
            raise SnapshotError("Снимок повреждён: нет списка провайдеров")

        keys = [key for key in _snapshot_provider_keys() if key in entries]
        if not keys:
            raise SnapshotError("В снимке нет подходящих провайдеров")

        declared_total = len(manifest_raw)
        for key in keys:
            entry = entries[key]
            if not isinstance(entry, dict):
                continue
            member = str(entry.get("file") or "")
            try:
                declared_total += archive.getinfo(member).file_size
            except KeyError:
                continue
        if declared_total > MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise SnapshotError("Снимок слишком большой в распакованном виде")

        per_provider: dict[str, dict[str, Any]] = {}
        final_status = "error"
        failure_error: str | None = None
        updated = 0
        failed = 0
        skipped = 0
        total_state = [len(manifest_raw)]
        log_id: int | None = None
        log_row = None
        svc = None
        try:
            work_dir = Path(
                tempfile.mkdtemp(prefix=".cidr-snapshot-providers-", dir=str(archive_path.parent))
            )
        except OSError as exc:
            raise SnapshotError("Не удалось подготовить временный каталог для загрузки снимка") from exc

        try:
            log_entry = m.CidrDbRefreshLog(
                started_at=datetime.now(timezone.utc),
                status="running",
                triggered_by=triggered_by[:64],
            )
            db.add(log_entry)
            try:
                db.commit()
            except Exception as exc:  # noqa: BLE001 - ошибка БД переводится в понятный текст
                db.rollback()
                raise SnapshotError("Не удалось начать загрузку снимка: ошибка базы данных") from exc
            log_id = log_entry.id
            svc = CidrDbUpdaterService(db=db)

            for index, key in enumerate(keys, start=1):
                base = int((index - 1) / len(keys) * 95)
                span = max(1, int(95 / len(keys)))
                _emit(progress_callback, base, f"Провайдер {index}/{len(keys)}: {key}…")
                try:
                    per_provider[key] = _import_provider(
                        db,
                        svc,
                        archive,
                        key,
                        entries[key],
                        log_entry,
                        lambda rel, stage, base=base, span=span: _emit(
                            progress_callback, base + int(rel / 100 * span), stage
                        ),
                        work_dir=work_dir,
                        created_at=created_at,
                        total_state=total_state,
                    )
                except Exception as exc:  # noqa: BLE001 - один провайдер не должен оставлять журнал running
                    logger.warning("CIDR snapshot provider %s failed: %s", key, exc)
                    try:
                        db.rollback()
                    except Exception:  # noqa: BLE001 - сессия может быть уже нерабочей
                        pass
                    per_provider[key] = {"status": "error", "error": "снимок: ошибка загрузки провайдера"}

            updated = sum(1 for info in per_provider.values() if info["status"] in USABLE_STATUSES)
            failed = sum(1 for info in per_provider.values() if info["status"] == "error")
            skipped = len(per_provider) - updated - failed
            if updated == 0:
                final_status = "error"
                if skipped and not failed:
                    failure_error = "Все провайдеры пропущены: локальные пулы новее снимка или защищены"
                else:
                    failure_error = "Ни один провайдер из готовой БД не загружен"
            elif failed or skipped:
                final_status = "partial"
            else:
                final_status = "ok"
        except BaseException as exc:
            failure_error = failure_error or "Ошибка загрузки снимка"
            logger.warning("CIDR snapshot import failed: %s", exc)
            raise
        finally:
            try:
                if svc is not None:
                    svc.close()
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)
                if log_id is not None:
                    log_row = _finalize_snapshot_log(
                        db, m, log_id, per_provider, final_status, failure_error
                    )

    problems = [
        f"{key} ({'пропущен' if info.get('status') == 'skipped' else 'ошибка'})"
        for key, info in per_provider.items()
        if info.get("status") not in USABLE_STATUSES
    ]
    total_cidrs = int(log_row.total_cidrs or 0) if log_row is not None else 0
    _emit(progress_callback, 100, "Готовая CIDR БД загружена")
    return {
        "success": final_status in USABLE_STATUSES,
        "status": final_status,
        "providers_updated": updated,
        "providers_failed": failed,
        "providers_skipped": skipped,
        "total_cidrs": total_cidrs,
        "snapshot_created_at": manifest.get("created_at"),
        "log_id": log_id,
        "per_provider": per_provider,
        "message": _summary_message(
            final_status, updated, failed + skipped, manifest.get("created_at"), problems
        ),
    }


def _summary_message(
    status: str,
    updated: int,
    not_updated: int,
    created_at: str | None,
    problems: list[str] | None = None,
) -> str:
    when = f" от {created_at[:16].replace('T', ' ')} UTC" if created_at else ""
    if status == "error":
        message = "Ни один провайдер из готовой БД не загружен"
        if problems:
            message += f": {', '.join(problems)}"
        return message
    tail = f", не обновлено: {not_updated}" if not_updated else ""
    message = f"Загружена готовая CIDR БД{when}: провайдеров {updated}{tail}"
    if problems:
        message += f"; не загружены: {', '.join(problems)}"
    return message


def _import_provider(
    db,
    svc,
    archive,
    key,
    entry,
    log_entry,
    progress_callback,
    *,
    work_dir: Path,
    created_at: datetime,
    total_state: list[int],
) -> dict[str, Any]:
    m = _models()
    raw_path = work_dir / f"{key}.csv.raw"
    normalized_path = work_dir / f"{key}.csv.norm"
    try:
        try:
            if not isinstance(entry, dict):
                raise SnapshotError("описание провайдера повреждено")
            status = str(entry.get("status") or "")
            if status not in USABLE_STATUSES:
                raise SnapshotError(f"неподходящий статус {status!r}")
            member = str(entry.get("file") or "")
            member_hash = _extract_member(
                archive,
                member,
                raw_path,
                limit=MAX_MEMBER_BYTES,
                total_state=total_state,
            )
            expected_hash = str(entry.get("sha256") or "").lower()
            if not hmac.compare_digest(member_hash, expected_hash):
                raise SnapshotError("контрольная сумма провайдера не совпала")
            expected_count = int(entry.get("cidr_count") or 0)
            count = _parse_pool_file(raw_path, normalized_path, expected_count)
        except SnapshotError as exc:
            return {"status": "error", "error": f"снимок: {exc}"}
        except (KeyError, TypeError, ValueError, AttributeError, UnicodeDecodeError) as exc:
            logger.warning("CIDR snapshot provider %s manifest invalid: %s", key, exc)
            return {"status": "error", "error": "снимок: некорректные данные провайдера в manifest"}

        if count == 0:
            return {"status": "skipped", "error": "в снимке пустой пул, прежний сохранён"}
        if count > MAX_PROVIDER_CIDRS:
            return {
                "status": "skipped",
                "error": f"в снимке {count} CIDR больше предела {MAX_PROVIDER_CIDRS}, прежний пул сохранён",
            }

        previous = db.query(m.ProviderMeta).filter_by(provider_key=key).first()
        if previous is not None and previous.last_refreshed_at is not None:
            if _as_utc(previous.last_refreshed_at) > created_at:
                return {"status": "skipped", "error": "локальный пул обновлён позже снимка"}
        guard_error = _pool_guard_error(_local_pool_stats(key), _snapshot_pool_stats(normalized_path))
        if guard_error:
            return {"status": "skipped", "error": guard_error}

        try:
            result = _provider_result(entry, count, _iter_pool_items(normalized_path))
            # The snapshot knows nothing about the ASNs the user added.
            asn_items, asn_meta, asn_errors = svc._download_manual_asns(key)
            if asn_meta:
                result["merged_items"] = chain(result["merged_items"], asn_items)
                result["asn_fetch_meta"] = {**(result.get("asn_fetch_meta") or {}), **asn_meta}
                result["keep_previous_rows"] = bool(asn_errors)
                if asn_errors:
                    result["status"] = "partial"
                    result["asn_errors"] = [*(result.get("asn_errors") or []), *asn_errors]
            persisted = svc._persist_provider_refresh_context(
                file_name=key,
                result=result,
                dry_run=False,
                log_entry=log_entry,
                progress_callback=progress_callback,
            )
        except SnapshotError as exc:
            return {"status": "error", "error": f"снимок: {exc}"}
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            logger.warning("CIDR snapshot provider %s manifest invalid: %s", key, exc)
            return {"status": "error", "error": "снимок: некорректные данные провайдера в manifest"}
        except Exception as exc:  # noqa: BLE001 - ошибка записи одного провайдера не должна ронять весь снимок и журнал
            logger.warning("CIDR snapshot persist failed for %s: %s", key, exc)
            try:
                db.rollback()
            except Exception:  # noqa: BLE001 - сессия может быть уже нерабочей
                pass
            return {"status": "error", "error": "снимок: не удалось записать пул провайдера"}
        if not persisted.get("ok"):
            logger.warning("CIDR snapshot persist returned error for %s: %s", key, persisted.get("error"))
            return {"status": "error", "error": "снимок: не удалось записать пул провайдера"}
        imported = {"status": status, "cidr_count": persisted["count"], "source": entry.get("source")}
        provenance = entry.get("provenance")
        if isinstance(provenance, dict) and provenance:
            imported["provenance"] = provenance
        return imported
    finally:
        raw_path.unlink(missing_ok=True)
        normalized_path.unlink(missing_ok=True)


def verify_snapshot(archive_path: Path) -> dict[str, Any]:
    """Пробный импорт снимка в пустые БД из окружения перед публикацией в CI."""
    import app.cidr_models  # noqa: F401
    import app.models  # noqa: F401
    from app.cidr_database import CidrBase, CidrSessionLocal, cidr_engine
    from app.database import Base, SessionLocal, engine

    Base.metadata.create_all(bind=engine)
    CidrBase.metadata.create_all(bind=cidr_engine)
    db = SessionLocal()
    cidr_db = CidrSessionLocal()
    try:
        result = import_snapshot(db, Path(archive_path), triggered_by="snapshot-verify")
    finally:
        cidr_db.close()
        db.close()
    if result.get("status") != "ok" or not result.get("success"):
        raise SnapshotError(f"Проверочный импорт снимка не прошёл: {result.get('message') or 'неполный снимок'}")
    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Собрать снимок CIDR БД провайдеров (для CI)")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--verify", type=Path, default=None)
    parser.add_argument("--commit", default=None)
    args = parser.parse_args()
    if args.verify is not None:
        try:
            checked = verify_snapshot(args.verify)
        except SnapshotError as exc:
            print(f"::error::{exc}", file=sys.stderr)
            sys.exit(1)
        print(
            f"verify: status={checked['status']} providers={checked['providers_updated']} "
            f"cidrs={checked['total_cidrs']}"
        )
        sys.exit(0)
    if args.out is None:
        parser.error("нужен --out или --verify")
    try:
        built = build_snapshot(args.out, commit=args.commit)
    except SnapshotError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        sys.exit(1)
    total = sum(item["cidr_count"] for item in built["providers"].values())
    print(f"snapshot: {len(built['providers'])} providers, {total} CIDR -> {args.out}")
