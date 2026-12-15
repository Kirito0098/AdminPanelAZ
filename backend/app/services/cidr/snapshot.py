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
import io
import ipaddress
import json
import logging
import re
import sys
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SNAPSHOT_REPO = "Kirito0098/AdminPanelAZ"
SNAPSHOT_CHANNEL = "cidr-snapshots"
SNAPSHOT_ASSET = "adminpanelaz-cidr-snapshot.zip"
SCHEMA_VERSION = 1
USABLE_STATUSES = ("ok", "partial")

MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_MEMBER_BYTES = 128 * 1024 * 1024
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
DOWNLOAD_TIMEOUT = 60
# Пул, потерявший половину и больше, не принимаем: так же ведёт себя обычное обновление.
MAX_POOL_DROP_RATIO = 0.5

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


def export_snapshot(db, cidr_db, out_path: Path, *, commit: str | None = None) -> dict[str, Any]:
    """Пишет zip со снимком пулов провайдеров, которые обновились успешно (ok/partial)."""
    m = _models()
    allowed = set(_snapshot_provider_keys())
    out_path = Path(out_path)
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    providers: dict[str, dict[str, Any]] = {}

    with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        metas = db.query(m.ProviderMeta).order_by(m.ProviderMeta.provider_key.asc()).all()
        for meta in metas:
            key = meta.provider_key
            if key not in allowed or meta.refresh_status not in USABLE_STATUSES:
                continue
            rows = (
                cidr_db.query(m.ProviderCidr.cidr, m.ProviderCidr.region_scope, m.ProviderCidr.country_codes)
                .filter(m.ProviderCidr.provider_key == key)
                .order_by(m.ProviderCidr.cidr.asc())
                .all()
            )
            if not rows:
                continue

            buffer = io.StringIO(newline="")
            writer = csv.writer(buffer)
            for cidr, region, countries in rows:
                writer.writerow([cidr, region or "", countries or ""])
            payload = buffer.getvalue().encode("utf-8")
            member = f"providers/{key}.csv"
            archive.writestr(member, payload)

            asns = (
                db.query(m.ProviderAsn)
                .filter(m.ProviderAsn.provider_key == key, m.ProviderAsn.active.is_(True))
                .order_by(m.ProviderAsn.asn.asc())
                .all()
            )
            providers[key] = {
                "file": member,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "cidr_count": len(rows),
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

        if not providers:
            tmp_path.unlink(missing_ok=True)
            raise SnapshotError("Нет ни одного успешно обновлённого провайдера: снимок не создан")

        manifest = {
            "schema_version": SCHEMA_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "commit": commit,
            "providers": providers,
        }
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    tmp_path.replace(out_path)
    return manifest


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
        svc = CidrDbUpdaterService(db=db, cidr_db=cidr_db)
        result = svc.refresh_all_providers(triggered_by="snapshot-ci")
        print(
            f"refresh: status={result.get('status')} updated={result.get('providers_updated')} "
            f"failed={result.get('providers_failed')}",
            file=sys.stderr,
        )
        for key, info in sorted((result.get("per_provider") or {}).items()):
            print(f"  {key}: {info.get('status')} {info.get('cidr_count', '-')} {info.get('error', '')}", file=sys.stderr)
        manifest = export_snapshot(db, cidr_db, out_path, commit=commit)
    finally:
        cidr_db.close()
        db.close()
    return manifest


def _http_get(url: str, *, limit: int) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "AdminPanelAZ-CIDR-Snapshot/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
            data = response.read(limit + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise SnapshotError("Готовая CIDR БД на GitHub ещё не опубликована") from exc
        raise SnapshotError(f"GitHub ответил {exc.code}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise SnapshotError(f"GitHub недоступен: {exc}") from exc
    if len(data) > limit:
        raise SnapshotError("Файл на GitHub больше допустимого размера")
    return data


def download_snapshot(dest_dir: Path) -> Path:
    """Скачивает снимок и сверяет sha256; возвращает путь к zip в ``dest_dir``."""
    checksum_text = _http_get(snapshot_url(".sha256"), limit=4096).decode("utf-8", "replace").strip()
    expected = (checksum_text.split() or [""])[0].lower()
    if not _SHA256_RE.match(expected):
        raise SnapshotError("Контрольная сумма снимка на GitHub повреждена")

    payload = _http_get(snapshot_url(), limit=MAX_ARCHIVE_BYTES)
    if hashlib.sha256(payload).hexdigest() != expected:
        raise SnapshotError("Контрольная сумма снимка не совпала: файл повреждён при загрузке")

    path = Path(dest_dir) / SNAPSHOT_ASSET
    path.write_bytes(payload)
    return path


def _read_member(archive: zipfile.ZipFile, name: str, *, limit: int) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise SnapshotError(f"В снимке нет файла {name}") from exc
    if info.file_size > limit:
        raise SnapshotError(f"Файл {name} в снимке слишком большой")
    with archive.open(info) as handle:
        return handle.read(limit + 1)


def _parse_pool(payload: bytes, expected_count: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in csv.reader(io.StringIO(payload.decode("utf-8"), newline="")):
        if len(row) < 3:
            raise SnapshotError("строка CSV с неверным числом полей")
        cidr, region, countries = row[0].strip(), row[1].strip(), row[2].strip()
        try:
            network = ipaddress.ip_network(cidr, strict=True)
        except ValueError as exc:
            raise SnapshotError(f"неверный CIDR {cidr!r}") from exc
        if network.version != 4 or network.prefixlen == 0:
            raise SnapshotError(f"недопустимый CIDR {cidr}")
        if cidr in seen:
            continue
        seen.add(cidr)
        items.append(
            {
                "cidr": cidr,
                "region": region or None,
                "countries": [c for c in countries.split(",") if c] or None,
            }
        )
    if len(items) != expected_count:
        raise SnapshotError(f"в CSV {len(items)} CIDR вместо {expected_count}")
    return items


def _provider_result(entry: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
    asns = entry.get("asns") or []
    source = str(entry.get("source") or "")
    return {
        "status": entry["status"],
        "cidr_count": len(items),
        "merged_items": items,
        "source": f"snapshot:{source}"[:128],
        "discovered_asns": [int(item["asn"]) for item in asns],
        "asn_fetch_meta": {
            int(item["asn"]): {
                "status": item.get("status"),
                "error": item.get("error"),
                "prefix_count": int(item.get("prefix_count") or 0),
            }
            for item in asns
        },
        "expected_asn_min": int(entry.get("expected_asn_min") or 0),
        "asn_count": int(entry.get("asn_count") or 0),
        "active_asn_count": int(entry.get("active_asn_count") or 0),
        "anomaly_level": entry.get("anomaly_level") or "none",
        "anomaly_reason": entry.get("anomaly_reason"),
        "asn_errors": [],
    }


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
    try:
        archive = zipfile.ZipFile(archive_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise SnapshotError("Снимок повреждён: не открывается как zip") from exc

    with archive:
        try:
            manifest = json.loads(_read_member(archive, "manifest.json", limit=MAX_MANIFEST_BYTES))
        except (ValueError, UnicodeDecodeError) as exc:
            raise SnapshotError("Снимок повреждён: manifest.json не читается") from exc
        if manifest.get("schema_version") != SCHEMA_VERSION:
            raise SnapshotError("Снимок собран новой версией панели: обновите панель и повторите")
        entries = manifest.get("providers")
        if not isinstance(entries, dict):
            raise SnapshotError("Снимок повреждён: нет списка провайдеров")

        keys = [key for key in _snapshot_provider_keys() if key in entries]
        if not keys:
            raise SnapshotError("В снимке нет подходящих провайдеров")

        log_entry = m.CidrDbRefreshLog(
            started_at=datetime.now(timezone.utc),
            status="running",
            triggered_by=triggered_by[:64],
        )
        db.add(log_entry)
        db.commit()

        svc = CidrDbUpdaterService(db=db)
        per_provider: dict[str, dict[str, Any]] = {}
        try:
            for index, key in enumerate(keys, start=1):
                base = int((index - 1) / len(keys) * 95)
                span = max(1, int(95 / len(keys)))
                _emit(progress_callback, base, f"Провайдер {index}/{len(keys)}: {key}…")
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
                )
        finally:
            svc.close()

        updated = sum(1 for info in per_provider.values() if info["status"] in USABLE_STATUSES)
        failed = sum(1 for info in per_provider.values() if info["status"] == "error")
        skipped = len(per_provider) - updated - failed
        if updated == 0:
            final_status = "error"
        elif failed or skipped:
            final_status = "partial"
        else:
            final_status = "ok"

        log_entry.finished_at = datetime.now(timezone.utc)
        log_entry.status = final_status
        log_entry.providers_updated = updated
        log_entry.providers_failed = failed + skipped
        log_entry.total_cidrs = sum(int(pm.cidr_count or 0) for pm in db.query(m.ProviderMeta).all())
        log_entry.details_json = json.dumps(per_provider, ensure_ascii=False)
        db.commit()

    _emit(progress_callback, 100, "Готовая CIDR БД загружена")
    return {
        "success": final_status in USABLE_STATUSES,
        "status": final_status,
        "providers_updated": updated,
        "providers_failed": failed,
        "providers_skipped": skipped,
        "total_cidrs": log_entry.total_cidrs,
        "snapshot_created_at": manifest.get("created_at"),
        "per_provider": per_provider,
        "message": _summary_message(final_status, updated, failed + skipped, manifest.get("created_at")),
    }


def _summary_message(status: str, updated: int, not_updated: int, created_at: str | None) -> str:
    when = f" от {created_at[:16].replace('T', ' ')} UTC" if created_at else ""
    if status == "error":
        return "Ни один провайдер из готовой БД не загружен"
    tail = f", не обновлено: {not_updated}" if not_updated else ""
    return f"Загружена готовая CIDR БД{when}: провайдеров {updated}{tail}"


def _import_provider(db, svc, archive, key, entry, log_entry, progress_callback) -> dict[str, Any]:
    m = _models()
    try:
        status = str(entry.get("status") or "")
        if status not in USABLE_STATUSES:
            raise SnapshotError(f"неподходящий статус {status!r}")
        payload = _read_member(archive, str(entry.get("file") or ""), limit=MAX_MEMBER_BYTES)
        if hashlib.sha256(payload).hexdigest() != entry.get("sha256"):
            raise SnapshotError("контрольная сумма провайдера не совпала")
        items = _parse_pool(payload, int(entry.get("cidr_count") or 0))
    except (SnapshotError, ValueError, TypeError, UnicodeDecodeError) as exc:
        return {"status": "error", "error": f"снимок: {exc}"}

    if not items:
        return {"status": "skipped", "error": "в снимке пустой пул, прежний сохранён"}

    previous = db.query(m.ProviderMeta).filter_by(provider_key=key).first()
    previous_count = int(previous.cidr_count or 0) if previous is not None else 0
    if previous_count and len(items) < previous_count * MAX_POOL_DROP_RATIO:
        return {
            "status": "skipped",
            "error": f"в снимке {len(items)} CIDR против {previous_count}, прежний пул сохранён",
        }

    persisted = svc._persist_provider_refresh_context(
        file_name=key,
        result=_provider_result(entry, items),
        dry_run=False,
        log_entry=log_entry,
        progress_callback=progress_callback,
    )
    if not persisted["ok"]:
        return {"status": "error", "error": persisted["error"]}
    return {"status": status, "cidr_count": persisted["count"], "source": entry.get("source")}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Собрать снимок CIDR БД провайдеров (для CI)")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--commit", default=None)
    args = parser.parse_args()
    try:
        built = build_snapshot(args.out, commit=args.commit)
    except SnapshotError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        sys.exit(1)
    total = sum(item["cidr_count"] for item in built["providers"].values())
    print(f"snapshot: {len(built['providers'])} providers, {total} CIDR -> {args.out}")
