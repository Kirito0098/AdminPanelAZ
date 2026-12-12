"""DB-backed CIDR file generation pipeline."""
import ipaddress
import os

from app.services.cidr.constants import IP_FILES
from app.services.cidr.pipeline.antifilter import (
    _cidr_overlaps_index,
    _load_antifilter_index,
)
from app.services.cidr.pipeline import constants
from app.services.cidr.pipeline.constants import _get_openvpn_route_total_cidr_limit
from app.services.cidr.pipeline.geo import (
    _exclude_ru_country_cidrs,
    _is_strict_geo_country_set,
    _matches_country_scope,
    _matches_region_scope,
    _matches_strict_scope_value,
    _normalize_region_scopes,
)
from app.services.cidr.pipeline.parsers import _normalize_cidrs, _render_file_content
from app.services.cidr.pipeline.route_limits import (
    _apply_total_route_limit,
    _apply_total_route_limit_counts,
)
from app.services.cidr.pipeline.file_pipeline import (
    _emit_progress,
    _make_runtime_backup,
)

ANTIFILTER_EMPTY_MESSAGE = (
    "Фильтр по антифильтру запрошен, но БД антифильтра пуста. Сначала обновите антифильтр."
)


def _effective_route_limit(total_cidr_limit):
    """Explicit limit wins; otherwise the env-driven default for both build and preview."""
    if total_cidr_limit and int(total_cidr_limit) > 0:
        return int(total_cidr_limit)
    return _get_openvpn_route_total_cidr_limit()


def _resolve_antifilter_index(filter_by_antifilter):
    """Load the antifilter overlap index once; shared by build and preview."""
    if not filter_by_antifilter:
        return None
    return _load_antifilter_index()


def _select_scoped_cidrs(
    rows,
    *,
    normalized_scopes,
    is_all_scope,
    strict_geo_filter,
    include_non_geo_fallback,
):
    """Rows that belong to the requested region/country scope.

    An empty ``region_scope``/``country_codes`` means "no geo data", never
    "geo scope ''": old ingest wrote ``''`` for absent geo and region-scoped
    builds then dropped every such row.
    """
    if is_all_scope:
        return [row.cidr for row in rows]

    cidrs = []
    for row in rows:
        region_scope = row.region_scope or None
        country_codes = row.country_codes or None
        if region_scope:
            if not _matches_region_scope(region_scope, normalized_scopes):
                continue
            if strict_geo_filter and not _matches_strict_scope_value(region_scope, normalized_scopes):
                continue
            cidrs.append(row.cidr)
        elif country_codes:
            countries = country_codes.split(",")
            if not any(_matches_country_scope(c, normalized_scopes) for c in countries):
                continue
            if strict_geo_filter and not _is_strict_geo_country_set(set(countries)):
                continue
            cidrs.append(row.cidr)
        elif include_non_geo_fallback:
            cidrs.append(row.cidr)
    return cidrs


def _apply_antifilter(cidrs, af_index):
    """Drop CIDRs overlapping the antifilter index; returns ``(cidrs, meta)``."""
    if af_index is None:
        return cidrs, None
    before = len(cidrs)
    filtered = [c for c in cidrs if _cidr_overlaps_index(c, *af_index)]
    return filtered, {"before": before, "after": len(filtered)}


def _collapse_cidrs(cidrs):
    """Collapse overlapping/adjacent prefixes (same aggregation as file rendering)."""
    values = [value for value in (cidrs or []) if value]
    if not values:
        return []
    try:
        parsed = [ipaddress.ip_network(value, strict=False) for value in values]
    except (ValueError, TypeError):
        return list(cidrs)
    return [str(network) for network in ipaddress.collapse_addresses(parsed)]


def _collapse_planned_cidrs(entries):
    """Collapse per-entry prefixes before route budgeting.

    Overlapping prefixes must not inflate the route count, otherwise the global
    limit cuts more routes than necessary. Rendering collapses again (idempotent).
    """
    for item in entries:
        item["cidrs"] = _collapse_cidrs(item.get("cidrs"))


def update_cidr_files_from_db(
    selected_files=None,
    region_scopes=None,
    include_non_geo_fallback=False,
    exclude_ru_cidrs=False,
    strict_geo_filter=False,
    filter_by_antifilter=False,
    total_cidr_limit=None,
    dpi_priority_files=None,
    dpi_mandatory_files=None,
    dpi_priority_min_budget=0,
    progress_callback=None,
):
    """Generate CIDR route files by reading provider data from the local DB.

    Unlike the legacy file-download pipeline, this function does NOT download anything —
    it relies on data previously loaded by CidrDbUpdaterService.refresh_all_providers().
    """
    from app.cidr_database import CidrSessionLocal
    from app.database import SessionLocal

    db = SessionLocal()
    cidr_db = CidrSessionLocal()
    try:
        return _update_cidr_files_from_db_impl(
            db=db,
            cidr_db=cidr_db,
            selected_files=selected_files,
            region_scopes=region_scopes,
            include_non_geo_fallback=include_non_geo_fallback,
            exclude_ru_cidrs=exclude_ru_cidrs,
            strict_geo_filter=strict_geo_filter,
            filter_by_antifilter=filter_by_antifilter,
            total_cidr_limit=total_cidr_limit,
            dpi_priority_files=dpi_priority_files,
            dpi_mandatory_files=dpi_mandatory_files,
            dpi_priority_min_budget=dpi_priority_min_budget,
            progress_callback=progress_callback,
        )
    finally:
        cidr_db.close()
        db.close()


def _update_cidr_files_from_db_impl(
    *,
    db,
    cidr_db,
    selected_files=None,
    region_scopes=None,
    include_non_geo_fallback=False,
    exclude_ru_cidrs=False,
    strict_geo_filter=False,
    filter_by_antifilter=False,
    total_cidr_limit=None,
    dpi_priority_files=None,
    dpi_mandatory_files=None,
    dpi_priority_min_budget=0,
    progress_callback=None,
):
    from app.models import ProviderCidr, ProviderMeta

    _emit_progress(progress_callback, 2, "Подготовка: чтение данных из БД")

    # Load antifilter index once (if requested) before processing files
    af_index = None
    if filter_by_antifilter:
        _emit_progress(progress_callback, 4, "Загрузка антифильтра из БД…")
        af_index = _resolve_antifilter_index(filter_by_antifilter)
        if af_index is None:
            _emit_progress(progress_callback, 100, "Ошибка: антифильтр не загружен в БД")
            return {
                "success": False,
                "message": ANTIFILTER_EMPTY_MESSAGE,
                "updated": [],
                "failed": [],
                "skipped": [],
            }

    normalized_scopes = _normalize_region_scopes(region_scopes)
    is_all_scope = "all" in normalized_scopes

    requested = selected_files or list(IP_FILES.keys())
    normalized = [name for name in requested if name in IP_FILES]

    if not normalized:
        _emit_progress(progress_callback, 100, "Нет файлов для обновления")
        return {
            "success": False,
            "message": "Не выбраны корректные CIDR-файлы",
            "updated": [],
            "failed": [],
            "skipped": [],
        }

    _emit_progress(progress_callback, 8, "Создание резервной копии текущих CIDR-файлов")
    backup_dir, backup_files = _make_runtime_backup(normalized)

    planned_updates = []
    failed = []
    skipped = []
    quality_by_file = {}
    total_files = len(normalized)

    # Single bulk query for all provider metadata and CIDR rows
    all_meta = {
        pm.provider_key: pm
        for pm in db.query(ProviderMeta).filter(ProviderMeta.provider_key.in_(normalized)).all()
    }
    _emit_progress(progress_callback, 9, "Загрузка CIDR из БД…")
    all_rows_by_provider: dict = {}
    for row in (
        cidr_db.query(ProviderCidr)
        .filter(ProviderCidr.provider_key.in_(normalized))
        .with_entities(ProviderCidr.provider_key, ProviderCidr.cidr,
                       ProviderCidr.region_scope, ProviderCidr.country_codes)
        .all()
    ):
        all_rows_by_provider.setdefault(row.provider_key, []).append(row)

    for index, file_name in enumerate(normalized, start=1):
        progress_start = 10 + int(((index - 1) / max(total_files, 1)) * 82)
        _emit_progress(progress_callback, progress_start, f"Обработка {file_name} из БД")

        file_quality = {
            "raw_db_count": 0,
            "after_scope_count": 0,
            "after_ru_exclusion_count": 0,
            "after_antifilter_count": 0,
            "final_after_limit_count": 0,
            "status": "pending",
            "skip_reason": None,
        }

        meta = all_meta.get(file_name)
        if not meta or meta.refresh_status not in ("ok", "partial") or meta.cidr_count == 0:
            reason = "no_db_data" if (not meta or meta.cidr_count == 0) else f"db_status:{meta.refresh_status}"
            skipped.append({"file": file_name, "reason": reason})
            file_quality["status"] = "skipped"
            file_quality["skip_reason"] = reason
            quality_by_file[file_name] = file_quality
            _emit_progress(progress_callback, progress_start, f"Файл {file_name} пропущен: {reason}")
            continue

        rows = all_rows_by_provider.get(file_name) or []
        file_quality["raw_db_count"] = len(rows)

        cidrs = _select_scoped_cidrs(
            rows,
            normalized_scopes=normalized_scopes,
            is_all_scope=is_all_scope,
            strict_geo_filter=strict_geo_filter,
            include_non_geo_fallback=include_non_geo_fallback,
        )

        # Extra safety: enforce IPv4-only output even if legacy DB rows contain IPv6.
        cidrs = _normalize_cidrs(cidrs)
        file_quality["after_scope_count"] = len(cidrs)

        if not cidrs:
            skipped.append({"file": file_name, "reason": "empty_after_geo_filter"})
            file_quality["status"] = "skipped"
            file_quality["skip_reason"] = "empty_after_geo_filter"
            quality_by_file[file_name] = file_quality
            _emit_progress(progress_callback, progress_start, f"Файл {file_name} пропущен: empty_after_geo_filter")
            continue

        country_exclusion_meta = None
        if exclude_ru_cidrs:
            cidrs, country_exclusion_meta = _exclude_ru_country_cidrs(cidrs)
            if not cidrs:
                skipped.append({"file": file_name, "reason": "empty_after_ru_exclusion"})
                file_quality["after_ru_exclusion_count"] = 0
                file_quality["status"] = "skipped"
                file_quality["skip_reason"] = "empty_after_ru_exclusion"
                quality_by_file[file_name] = file_quality
                continue
            file_quality["after_ru_exclusion_count"] = len(cidrs)
        else:
            file_quality["after_ru_exclusion_count"] = len(cidrs)

        antifilter_meta = None
        cidrs, antifilter_meta = _apply_antifilter(cidrs, af_index)
        if af_index is not None and not cidrs:
            skipped.append({"file": file_name, "reason": "empty_after_antifilter"})
            file_quality["after_antifilter_count"] = 0
            file_quality["status"] = "skipped"
            file_quality["skip_reason"] = "empty_after_antifilter"
            quality_by_file[file_name] = file_quality
            continue
        file_quality["after_antifilter_count"] = len(cidrs)

        planned_updates.append({
            "file": file_name,
            "cidrs": cidrs,
            "source": f"db:{meta.source_used or 'unknown'}",
            "country_exclusion": country_exclusion_meta,
            "antifilter": antifilter_meta,
        })
        file_quality["status"] = "planned"
        quality_by_file[file_name] = file_quality

        progress_done = 10 + int((index / max(total_files, 1)) * 82)
        _emit_progress(progress_callback, progress_done, f"Файл {file_name}: {len(cidrs)} CIDR из БД")

    effective_limit = _effective_route_limit(total_cidr_limit)
    _collapse_planned_cidrs(planned_updates)
    planned_updates, global_route_optimization_meta = _apply_total_route_limit(
        planned_updates,
        effective_limit,
        dpi_priority_files=dpi_priority_files,
        dpi_mandatory_files=dpi_mandatory_files,
        dpi_priority_min_budget=dpi_priority_min_budget,
    )

    os.makedirs(constants.LIST_DIR, exist_ok=True)
    updated = []
    final_counts_by_file = {}

    for item in planned_updates:
        file_name = item["file"]
        cidrs = item.get("cidrs") or []
        source_name = item.get("source") or "db"
        final_counts_by_file[file_name] = len(cidrs)

        if not cidrs:
            # Do not overwrite the last-good artifact with an empty (header-only) file.
            file_quality = quality_by_file[file_name]
            file_quality["status"] = "skipped"
            file_quality["skip_reason"] = "empty_after_total_limit"
            file_quality["final_after_limit_count"] = 0
            skipped.append({"file": file_name, "reason": "empty_after_total_limit"})
            continue

        out_path = os.path.join(constants.LIST_DIR, file_name)
        try:
            content = _render_file_content(file_name, cidrs, source_name)
            with open(out_path, "w", encoding="utf-8") as handle:
                handle.write(content)
        except OSError as exc:
            failed.append({"file": file_name, "error": str(exc)})
            file_quality = quality_by_file[file_name]
            file_quality["status"] = "failed"
            file_quality["skip_reason"] = None
            continue

        updated_item = {"file": file_name, "cidr_count": len(cidrs), "source": source_name}
        if item.get("country_exclusion"):
            updated_item["country_exclusion"] = item["country_exclusion"]
        if item.get("global_route_optimization"):
            updated_item["global_route_optimization"] = item["global_route_optimization"]
        updated.append(updated_item)

    for file_name in normalized:
        file_quality = quality_by_file.setdefault(
            file_name,
            {
                "raw_db_count": 0,
                "after_scope_count": 0,
                "after_ru_exclusion_count": 0,
                "after_antifilter_count": 0,
                "final_after_limit_count": 0,
                "status": "skipped",
                "skip_reason": "not_processed",
            },
        )
        file_quality["final_after_limit_count"] = int(final_counts_by_file.get(file_name, 0))
        if file_quality["status"] == "planned":
            if file_quality["final_after_limit_count"] > 0:
                file_quality["status"] = "updated"
                file_quality["skip_reason"] = None
            else:
                file_quality["status"] = "skipped"
                file_quality["skip_reason"] = "empty_after_total_limit"

    _emit_progress(progress_callback, 100, "Генерация CIDR-файлов из БД завершена")

    success = bool(updated)
    if updated and (failed or skipped):
        message = "CIDR-файлы обновлены из БД (часть пропущена или с ошибкой)"
    elif updated:
        message = "CIDR-файлы успешно обновлены из БД"
    elif failed:
        message = "Не удалось обновить CIDR-файлы из БД"
    else:
        message = "Нет данных в БД для обновления"

    result = {
        "success": success,
        "message": message,
        "updated": updated,
        "failed": failed,
        "skipped": skipped,
        "backup_dir": backup_dir,
        "backup_files": backup_files,
        "quality_report": {
            "providers": quality_by_file,
            "totals": {
                "requested_files": len(normalized),
                "raw_db_cidrs": sum(int(item.get("raw_db_count") or 0) for item in quality_by_file.values()),
                "after_scope_cidrs": sum(int(item.get("after_scope_count") or 0) for item in quality_by_file.values()),
                "after_ru_exclusion_cidrs": sum(int(item.get("after_ru_exclusion_count") or 0) for item in quality_by_file.values()),
                "after_antifilter_cidrs": sum(int(item.get("after_antifilter_count") or 0) for item in quality_by_file.values()),
                "final_after_limit_cidrs": sum(int(item.get("final_after_limit_count") or 0) for item in quality_by_file.values()),
            },
            "dropped_mandatory_files": ((global_route_optimization_meta or {}).get("dpi_mandatory") or {}).get("dropped_mandatory_files", []),
            "warnings": [
                warning
                for warning in [
                    (global_route_optimization_meta or {}).get("warning"),
                ]
                if warning
            ],
        },
    }

    if global_route_optimization_meta:
        result["global_route_optimization"] = global_route_optimization_meta

    return result

def estimate_cidr_matches_from_db(
    selected_files=None,
    region_scopes=None,
    include_non_geo_fallback=False,
    exclude_ru_cidrs=False,
    strict_geo_filter=False,
    filter_by_antifilter=False,
    total_cidr_limit=None,
    dpi_priority_files=None,
    dpi_mandatory_files=None,
    dpi_priority_min_budget=0,
    progress_callback=None,
):
    """Preview how many CIDRs would be written from DB, without modifying any files."""
    from app.cidr_database import CidrSessionLocal
    from app.database import SessionLocal

    db = SessionLocal()
    cidr_db = CidrSessionLocal()
    try:
        return _estimate_cidr_matches_from_db_impl(
            db=db,
            cidr_db=cidr_db,
            selected_files=selected_files,
            region_scopes=region_scopes,
            include_non_geo_fallback=include_non_geo_fallback,
            exclude_ru_cidrs=exclude_ru_cidrs,
            strict_geo_filter=strict_geo_filter,
            filter_by_antifilter=filter_by_antifilter,
            total_cidr_limit=total_cidr_limit,
            dpi_priority_files=dpi_priority_files,
            dpi_mandatory_files=dpi_mandatory_files,
            dpi_priority_min_budget=dpi_priority_min_budget,
            progress_callback=progress_callback,
        )
    finally:
        cidr_db.close()
        db.close()


def _estimate_cidr_matches_from_db_impl(
    *,
    db,
    cidr_db,
    selected_files=None,
    region_scopes=None,
    include_non_geo_fallback=False,
    exclude_ru_cidrs=False,
    strict_geo_filter=False,
    filter_by_antifilter=False,
    total_cidr_limit=None,
    dpi_priority_files=None,
    dpi_mandatory_files=None,
    dpi_priority_min_budget=0,
    progress_callback=None,
):
    from app.models import ProviderCidr, ProviderMeta

    def _report_progress(percent, stage):
        if not callable(progress_callback):
            return
        try:
            progress_callback(percent, stage)
        except Exception:
            return

    _report_progress(3, "Подготовка оценки CIDR из БД...")

    normalized_scopes = _normalize_region_scopes(region_scopes)
    is_all_scope = "all" in normalized_scopes

    af_index = _resolve_antifilter_index(filter_by_antifilter)
    if filter_by_antifilter and af_index is None:
        _report_progress(100, "Ошибка: антифильтр не загружен в БД")
        return {
            "success": False,
            "message": ANTIFILTER_EMPTY_MESSAGE,
            "estimated": [],
            "failed": [],
            "skipped": [],
        }

    requested = selected_files or list(IP_FILES.keys())
    normalized = [name for name in requested if name in IP_FILES]

    if not normalized:
        return {
            "success": False,
            "message": "Не выбраны корректные CIDR-файлы",
            "estimated": [],
            "failed": [],
            "skipped": [],
        }

    planned_estimated = []
    failed = []
    skipped = []
    quality_by_file = {}
    total_files = max(len(normalized), 1)

    all_meta = {
        pm.provider_key: pm
        for pm in db.query(ProviderMeta).filter(ProviderMeta.provider_key.in_(normalized)).all()
    }

    is_fast_aggregate_mode = is_all_scope and not exclude_ru_cidrs and af_index is None
    if is_fast_aggregate_mode:
        _report_progress(8, "Быстрая оценка по агрегатам БД...")
        pre_limit_counts_by_file = {}
        source_by_file = {}

        for idx, file_name in enumerate(normalized, start=1):
            _report_progress(
                10 + int((idx - 1) * 65 / total_files),
                f"Оценка провайдера {idx}/{total_files}: {file_name}",
            )
            file_quality = {
                "raw_db_count": 0,
                "after_scope_count": 0,
                "after_ru_exclusion_count": 0,
                "after_antifilter_count": 0,
                "final_after_limit_count": 0,
                "status": "pending",
                "skip_reason": None,
            }

            meta = all_meta.get(file_name)
            if not meta or meta.refresh_status not in ("ok", "partial") or meta.cidr_count == 0:
                reason = "no_db_data" if (not meta or meta.cidr_count == 0) else f"db_status:{meta.refresh_status}"
                skipped.append({"file": file_name, "reason": reason})
                file_quality["status"] = "skipped"
                file_quality["skip_reason"] = reason
                quality_by_file[file_name] = file_quality
                continue

            count_value = meta.cidr_count
            file_quality["raw_db_count"] = count_value
            file_quality["after_scope_count"] = count_value
            file_quality["after_ru_exclusion_count"] = count_value
            file_quality["after_antifilter_count"] = count_value
            file_quality["status"] = "planned"
            quality_by_file[file_name] = file_quality
            pre_limit_counts_by_file[file_name] = count_value
            source_by_file[file_name] = f"db:{meta.source_used or 'unknown'}"

        _report_progress(80, "Оптимизация и применение лимита маршрутов...")
        final_counts_by_file, global_route_optimization_meta = _apply_total_route_limit_counts(
            pre_limit_counts_by_file,
            _effective_route_limit(total_cidr_limit),
            dpi_priority_files=dpi_priority_files,
            dpi_mandatory_files=dpi_mandatory_files,
            dpi_priority_min_budget=dpi_priority_min_budget,
        )

        estimated = []
        for file_name in normalized:
            raw_count = int(pre_limit_counts_by_file.get(file_name, 0))
            final_count = int(final_counts_by_file.get(file_name, 0))
            if raw_count <= 0:
                continue
            estimated.append(
                {
                    "file": file_name,
                    "cidr_count": final_count,
                    "raw_cidr_count": raw_count,
                    "cidr_count_after_limit": final_count,
                    "source": source_by_file.get(file_name) or "db",
                    **({"limit_applied": True} if raw_count != final_count else {}),
                }
            )

        for file_name in normalized:
            file_quality = quality_by_file.setdefault(
                file_name,
                {
                    "raw_db_count": 0,
                    "after_scope_count": 0,
                    "after_ru_exclusion_count": 0,
                    "after_antifilter_count": 0,
                    "final_after_limit_count": 0,
                    "status": "skipped",
                    "skip_reason": "not_processed",
                },
            )
            file_quality["final_after_limit_count"] = int(final_counts_by_file.get(file_name, 0))
            if file_quality["status"] == "planned":
                if file_quality["final_after_limit_count"] > 0:
                    file_quality["status"] = "estimated"
                    file_quality["skip_reason"] = None
                else:
                    file_quality["status"] = "skipped"
                    file_quality["skip_reason"] = "empty_after_total_limit"

        result = {
            "success": True,
            "message": "Оценка CIDR из БД готова",
            "estimated": estimated,
            "failed": failed,
            "skipped": skipped,
            "quality_report": {
                "providers": quality_by_file,
                "totals": {
                    "requested_files": len(normalized),
                    "raw_db_cidrs": sum(int(item.get("raw_db_count") or 0) for item in quality_by_file.values()),
                    "after_scope_cidrs": sum(int(item.get("after_scope_count") or 0) for item in quality_by_file.values()),
                    "after_ru_exclusion_cidrs": sum(int(item.get("after_ru_exclusion_count") or 0) for item in quality_by_file.values()),
                    "after_antifilter_cidrs": sum(int(item.get("after_antifilter_count") or 0) for item in quality_by_file.values()),
                    "final_after_limit_cidrs": sum(int(item.get("final_after_limit_count") or 0) for item in quality_by_file.values()),
                },
                "dropped_mandatory_files": ((global_route_optimization_meta or {}).get("dpi_mandatory") or {}).get("dropped_mandatory_files", []),
                "warnings": [
                    warning
                    for warning in [
                        (global_route_optimization_meta or {}).get("warning"),
                    ]
                    if warning
                ],
            },
        }

        if global_route_optimization_meta:
            result["global_route_optimization"] = global_route_optimization_meta

        _report_progress(98, "Формирование результата оценки...")
        return result

    _report_progress(8, "Загрузка CIDR из БД...")
    all_rows_by_provider = {}
    for row in (
        cidr_db.query(ProviderCidr)
        .filter(ProviderCidr.provider_key.in_(normalized))
        .with_entities(ProviderCidr.provider_key, ProviderCidr.cidr, ProviderCidr.region_scope, ProviderCidr.country_codes)
        .all()
    ):
        all_rows_by_provider.setdefault(row.provider_key, []).append(row)

    for idx, file_name in enumerate(normalized, start=1):
        _report_progress(
            5 + int((idx - 1) * 75 / total_files),
            f"Оценка провайдера {idx}/{total_files}: {file_name}",
        )
        file_quality = {
            "raw_db_count": 0,
            "after_scope_count": 0,
            "after_ru_exclusion_count": 0,
            "after_antifilter_count": 0,
            "final_after_limit_count": 0,
            "status": "pending",
            "skip_reason": None,
        }
        meta = all_meta.get(file_name)
        if not meta or meta.refresh_status not in ("ok", "partial") or meta.cidr_count == 0:
            reason = "no_db_data" if (not meta or meta.cidr_count == 0) else f"db_status:{meta.refresh_status}"
            skipped.append({"file": file_name, "reason": reason})
            file_quality["status"] = "skipped"
            file_quality["skip_reason"] = reason
            quality_by_file[file_name] = file_quality
            continue

        rows = all_rows_by_provider.get(file_name) or []
        file_quality["raw_db_count"] = len(rows)

        cidrs = _select_scoped_cidrs(
            rows,
            normalized_scopes=normalized_scopes,
            is_all_scope=is_all_scope,
            strict_geo_filter=strict_geo_filter,
            include_non_geo_fallback=include_non_geo_fallback,
        )

        cidrs = _normalize_cidrs(cidrs)
        file_quality["after_scope_count"] = len(cidrs)
        if not cidrs:
            skipped.append({"file": file_name, "reason": "empty_after_geo_filter"})
            file_quality["status"] = "skipped"
            file_quality["skip_reason"] = "empty_after_geo_filter"
            quality_by_file[file_name] = file_quality
            continue

        if exclude_ru_cidrs:
            cidrs, _ = _exclude_ru_country_cidrs(cidrs)
            if not cidrs:
                skipped.append({"file": file_name, "reason": "empty_after_ru_exclusion"})
                file_quality["after_ru_exclusion_count"] = 0
                file_quality["status"] = "skipped"
                file_quality["skip_reason"] = "empty_after_ru_exclusion"
                quality_by_file[file_name] = file_quality
                continue
            file_quality["after_ru_exclusion_count"] = len(cidrs)
        else:
            file_quality["after_ru_exclusion_count"] = len(cidrs)

        if af_index is not None:
            cidrs, _antifilter_meta = _apply_antifilter(cidrs, af_index)
            if not cidrs:
                skipped.append({"file": file_name, "reason": "empty_after_antifilter"})
                file_quality["after_antifilter_count"] = 0
                file_quality["status"] = "skipped"
                file_quality["skip_reason"] = "empty_after_antifilter"
                quality_by_file[file_name] = file_quality
                continue
            file_quality["after_antifilter_count"] = len(cidrs)
        else:
            file_quality["after_antifilter_count"] = len(cidrs)

        planned_estimated.append({
            "file": file_name,
            "cidrs": cidrs,
            "source": f"db:{meta.source_used or 'unknown'}",
        })
        file_quality["status"] = "planned"
        quality_by_file[file_name] = file_quality

    effective_limit = _effective_route_limit(total_cidr_limit)
    _collapse_planned_cidrs(planned_estimated)
    pre_limit_counts_by_file = {
        item["file"]: len(item.get("cidrs") or [])
        for item in planned_estimated
    }

    planned_estimated, global_route_optimization_meta = _apply_total_route_limit(
        planned_estimated,
        effective_limit,
        dpi_priority_files=dpi_priority_files,
        dpi_mandatory_files=dpi_mandatory_files,
        dpi_priority_min_budget=dpi_priority_min_budget,
    )
    _report_progress(88, "Оптимизация и применение лимита маршрутов...")

    estimated = [
        {
            "file": item["file"],
            "cidr_count": len(item.get("cidrs") or []),
            "raw_cidr_count": int(pre_limit_counts_by_file.get(item["file"], len(item.get("cidrs") or []))),
            "cidr_count_after_limit": len(item.get("cidrs") or []),
            "source": item.get("source") or "db",
            **({"limit_applied": True} if int(pre_limit_counts_by_file.get(item["file"], len(item.get("cidrs") or []))) != len(item.get("cidrs") or []) else {}),
        }
        for item in planned_estimated
    ]

    final_counts_by_file = {item["file"]: len(item.get("cidrs") or []) for item in planned_estimated}
    for file_name in normalized:
        file_quality = quality_by_file.setdefault(
            file_name,
            {
                "raw_db_count": 0,
                "after_scope_count": 0,
                "after_ru_exclusion_count": 0,
                "after_antifilter_count": 0,
                "final_after_limit_count": 0,
                "status": "skipped",
                "skip_reason": "not_processed",
            },
        )
        file_quality["final_after_limit_count"] = int(final_counts_by_file.get(file_name, 0))
        if file_quality["status"] == "planned":
            if file_quality["final_after_limit_count"] > 0:
                file_quality["status"] = "estimated"
                file_quality["skip_reason"] = None
            else:
                file_quality["status"] = "skipped"
                file_quality["skip_reason"] = "empty_after_total_limit"

    result = {
        "success": True,
        "message": "Оценка CIDR из БД готова",
        "estimated": estimated,
        "failed": failed,
        "skipped": skipped,
        "quality_report": {
            "providers": quality_by_file,
            "totals": {
                "requested_files": len(normalized),
                "raw_db_cidrs": sum(int(item.get("raw_db_count") or 0) for item in quality_by_file.values()),
                "after_scope_cidrs": sum(int(item.get("after_scope_count") or 0) for item in quality_by_file.values()),
                "after_ru_exclusion_cidrs": sum(int(item.get("after_ru_exclusion_count") or 0) for item in quality_by_file.values()),
                "after_antifilter_cidrs": sum(int(item.get("after_antifilter_count") or 0) for item in quality_by_file.values()),
                "final_after_limit_cidrs": sum(int(item.get("final_after_limit_count") or 0) for item in quality_by_file.values()),
            },
            "dropped_mandatory_files": ((global_route_optimization_meta or {}).get("dpi_mandatory") or {}).get("dropped_mandatory_files", []),
            "warnings": [
                warning
                for warning in [
                    (global_route_optimization_meta or {}).get("warning"),
                ]
                if warning
            ],
        },
    }

    if global_route_optimization_meta:
        result["global_route_optimization"] = global_route_optimization_meta

    _report_progress(98, "Формирование результата оценки...")

    return result

