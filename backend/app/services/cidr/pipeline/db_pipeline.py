"""DB-backed CIDR file generation pipeline."""
import bisect
import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path

from app.services.cidr.constants import IP_FILES
from app.services.cidr.list_files import write_list_text
from app.services.cidr.pipeline.antifilter import (
    _cidr_overlaps_index,
    _load_antifilter_index,
)
from app.services.cidr.pipeline import constants
from app.services.cidr.pipeline.constants import _get_openvpn_route_total_cidr_limit
from app.services.cidr.pipeline.deploy import list_compile_artifacts
from app.services.cidr.pipeline.enabled_providers import enabled_provider_files
from app.services.cidr.pipeline.geo import (
    _exclude_ru_country_cidrs,
    _is_strict_geo_country_set,
    _matches_country_scope,
    _matches_region_scope,
    _matches_strict_scope_value,
    _normalize_region_scopes,
)
from app.services.cidr.pipeline.ipv4_ranges import collapse_cidrs
from app.services.cidr.pipeline.parsers import _normalize_cidrs, _render_file_content
from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY
from app.services.cidr.pipeline.route_limits import _apply_total_route_limit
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
    """Collapse prefixes as file rendering does.

    Done before route budgeting: overlapping prefixes must not inflate the route count,
    otherwise the global limit cuts more routes than necessary.
    """
    values = [value for value in (cidrs or []) if value]
    if not values:
        return []
    try:
        return collapse_cidrs(values)
    except ValueError:
        return list(cidrs)


def _own_cidrs(db, cidr_db) -> dict[str, list[str]]:
    """What the user typed in, by provider: the route limit never cuts it."""
    from app.services.cidr.pipeline.manual_entries import custom_entries, list_manual_cidrs, read_custom_list

    own = {name: list_manual_cidrs(db, name) for name in IP_FILES}
    own[CUSTOM_PROVIDER_KEY] = custom_entries(db, cidr_db, read_custom_list())
    return own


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
        enabled_files, node_warnings = enabled_provider_files(db)
        result = _update_cidr_files_from_db_impl(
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
            enabled_files=enabled_files,
            own_cidrs=_own_cidrs(db, cidr_db),
        )
        result["warnings"] = [*node_warnings, *(result.get("quality_report") or {}).get("warnings", [])]
        return result
    finally:
        cidr_db.close()
        db.close()


@dataclass
class _CidrPlan:
    """What a build would write: shared by the build and its preview, so they cannot disagree."""

    files: list[str] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    enabled_files: set[str] | None = None
    counts_before_limit: dict[str, int] = field(default_factory=dict)
    skipped: list[dict] = field(default_factory=list)
    quality: dict[str, dict] = field(default_factory=dict)
    limit_meta: dict | None = None
    error: str | None = None

    def skip(self, file_name: str, reason: str) -> None:
        self.skipped.append({"file": file_name, "reason": reason})
        self.quality[file_name].update(status="skipped", skip_reason=reason)


def _covering_cidrs(cidrs, own):
    """Collapsed CIDRs that carry the user's own entries (an entry may be merged into a bigger one)."""
    if not own:
        return []
    networks = [ipaddress.ip_network(value) for value in _normalize_cidrs(own)]
    starts = sorted(int(net.network_address) for net in networks)
    covering = []
    for cidr in cidrs:
        net = ipaddress.ip_network(cidr)
        index = bisect.bisect_left(starts, int(net.network_address))
        if index < len(starts) and starts[index] <= int(net.broadcast_address):
            covering.append(cidr)
    return covering


_SKIP_REASONS = {
    "no_db_data": "нет данных в БД, обновите её",
    "empty_after_geo_filter": "ничего не осталось после фильтра по регионам",
    "empty_after_ru_exclusion": "ничего не осталось после исключения российских сетей",
    "empty_after_antifilter": "ничего не осталось после Антифильтра",
    "empty_after_total_limit": "не хватило места в лимите маршрутов",
}


def _provider_name(file_name: str) -> str:
    return str(IP_FILES[file_name].get("name") or file_name)


def _limit_warnings(plan: _CidrPlan) -> list[str]:
    enabled_files = plan.enabled_files
    limit = (plan.limit_meta or {}).get("limit")
    shared, idle = [], []
    for item in plan.entries:
        name, kept = item["file"], len(item.get("cidrs") or [])
        before = plan.counts_before_limit[name]
        if 0 < kept < before:
            target = shared if enabled_files is None or name in enabled_files else idle
            target.append(f"{_provider_name(name)} — {kept} из {before}")
    warnings = []
    if shared:
        warnings.append(f"Лимит {limit} маршрутов: списки взяты не целиком: {'; '.join(shared)}")
    if idle:
        warnings.append(f"Не включены ни на одном узле и урезаны до лимита {limit}: {'; '.join(idle)}")
    used = int((plan.limit_meta or {}).get("compressed_total_cidr_count") or 0)
    if limit and used > limit:
        warnings.append(f"Свои записи не урезаются, и маршрутов стало {used} при лимите {limit}")
    elif enabled_files and limit:
        # Lists built earlier load the same node.
        artifacts = list_compile_artifacts()
        others = [name for name in artifacts if name in enabled_files and name not in plan.files]
        total = used + sum(int(artifacts[name]["cidr_count"]) for name in others)
        if others and total > limit:
            warnings.append(
                f"Вместе с собранными раньше списками включённых провайдеров получится {total} маршрутов "
                f"при лимите {limit}. Соберите всех включённых сразу"
            )
    return warnings


def _requested_files(selected_files):
    return [name for name in (selected_files or list(IP_FILES.keys())) if name in IP_FILES]


def _scan_provider_rows(rows, meta, quality, *, scope, exclude_ru_cidrs, af_index):
    """Filter one provider's rows; returns ``(entry, skip_reason)`` and fills ``quality``."""
    if not meta or meta.cidr_count == 0:
        return None, "no_db_data"
    if meta.refresh_status not in ("ok", "partial"):
        return None, f"db_status:{meta.refresh_status}"

    quality["raw_db_count"] = len(rows)
    # Extra safety: enforce IPv4-only output even if legacy DB rows contain IPv6.
    cidrs = _normalize_cidrs(_select_scoped_cidrs(rows, **scope))
    quality["after_scope_count"] = len(cidrs)
    if not cidrs:
        return None, "empty_after_geo_filter"

    country_exclusion = None
    if exclude_ru_cidrs:
        cidrs, country_exclusion = _exclude_ru_country_cidrs(cidrs)
    quality["after_ru_exclusion_count"] = len(cidrs)
    if not cidrs:
        return None, "empty_after_ru_exclusion"

    cidrs, antifilter = _apply_antifilter(cidrs, af_index)
    quality["after_antifilter_count"] = len(cidrs)
    if not cidrs:
        return None, "empty_after_antifilter"

    return {
        "cidrs": _collapse_cidrs(cidrs),
        "source": f"db:{meta.source_used or 'unknown'}",
        "country_exclusion": country_exclusion,
        "antifilter": antifilter,
    }, None


def _plan_cidr_files(
    *,
    db,
    cidr_db,
    files,
    region_scopes,
    include_non_geo_fallback,
    exclude_ru_cidrs,
    strict_geo_filter,
    filter_by_antifilter,
    total_cidr_limit,
    dpi_priority_files,
    dpi_mandatory_files,
    dpi_priority_min_budget,
    progress_callback,
    enabled_files=None,
    own_cidrs=None,
) -> _CidrPlan:
    from app.models import ProviderCidr, ProviderMeta

    plan = _CidrPlan(files=files, enabled_files=enabled_files)
    af_index = None
    if filter_by_antifilter:
        _emit_progress(progress_callback, 4, "Загрузка антифильтра из БД…")
        af_index = _resolve_antifilter_index(filter_by_antifilter)
        if af_index is None:
            plan.error = ANTIFILTER_EMPTY_MESSAGE
            return plan

    normalized_scopes = _normalize_region_scopes(region_scopes)
    scope = {
        "normalized_scopes": normalized_scopes,
        "is_all_scope": "all" in normalized_scopes,
        "strict_geo_filter": strict_geo_filter,
        "include_non_geo_fallback": include_non_geo_fallback,
    }

    all_meta = {
        pm.provider_key: pm
        for pm in db.query(ProviderMeta).filter(ProviderMeta.provider_key.in_(files)).all()
    }
    _emit_progress(progress_callback, 9, "Загрузка CIDR из БД…")
    rows_by_provider: dict = {}
    for row in (
        cidr_db.query(ProviderCidr)
        .filter(ProviderCidr.provider_key.in_(files))
        .with_entities(ProviderCidr.provider_key, ProviderCidr.cidr,
                       ProviderCidr.region_scope, ProviderCidr.country_codes)
        .all()
    ):
        rows_by_provider.setdefault(row.provider_key, []).append(row)

    for index, file_name in enumerate(files):
        progress = 10 + int((index / len(files)) * 80)
        _emit_progress(progress_callback, progress, f"Обработка {file_name} из БД")
        quality = plan.quality[file_name] = {
            "raw_db_count": 0,
            "after_scope_count": 0,
            "after_ru_exclusion_count": 0,
            "after_antifilter_count": 0,
            "final_after_limit_count": 0,
            "status": "planned",
            "skip_reason": None,
        }
        entry, skip_reason = _scan_provider_rows(
            rows_by_provider.get(file_name) or [],
            all_meta.get(file_name),
            quality,
            scope=scope,
            exclude_ru_cidrs=exclude_ru_cidrs,
            af_index=af_index,
        )
        if entry is None:
            plan.skip(file_name, skip_reason)
            _emit_progress(progress_callback, progress, f"Файл {file_name} пропущен: {skip_reason}")
            continue
        entry["pinned"] = _covering_cidrs(entry["cidrs"], (own_cidrs or {}).get(file_name) or [])
        plan.entries.append({"file": file_name, **entry})
        plan.counts_before_limit[file_name] = len(entry["cidrs"])

    _emit_progress(progress_callback, 91, "Оптимизация и применение лимита маршрутов...")
    plan.entries, plan.limit_meta = _apply_total_route_limit(
        plan.entries,
        _effective_route_limit(total_cidr_limit),
        dpi_priority_files=dpi_priority_files,
        dpi_mandatory_files=dpi_mandatory_files,
        dpi_priority_min_budget=dpi_priority_min_budget,
        enabled_files=enabled_files,
    )
    for item in plan.entries:
        count = len(item.get("cidrs") or [])
        plan.quality[item["file"]]["final_after_limit_count"] = count
        if not count:
            plan.skip(item["file"], "empty_after_total_limit")
    plan.warnings.extend(_limit_warnings(plan))
    return plan


def _quality_report(plan: _CidrPlan) -> dict:
    def total(key):
        return sum(int(item.get(key) or 0) for item in plan.quality.values())

    limit_meta = plan.limit_meta or {}
    return {
        "providers": plan.quality,
        "totals": {
            "requested_files": len(plan.files),
            "raw_db_cidrs": total("raw_db_count"),
            "after_scope_cidrs": total("after_scope_count"),
            "after_ru_exclusion_cidrs": total("after_ru_exclusion_count"),
            "after_antifilter_cidrs": total("after_antifilter_count"),
            "final_after_limit_cidrs": total("final_after_limit_count"),
        },
        "dropped_mandatory_files": (limit_meta.get("dpi_mandatory") or {}).get("dropped_mandatory_files", []),
        "warnings": _plan_warnings(plan),
    }


def _plan_warnings(plan: _CidrPlan) -> list[str]:
    limit_warning = (plan.limit_meta or {}).get("warning")
    skipped = [
        f"{_provider_name(item['file'])}: {_SKIP_REASONS.get(item['reason'], 'последнее обновление не удалось')}"
        for item in plan.skipped
        if (plan.enabled_files is None or item["file"] in plan.enabled_files)
        and (item["file"], item["reason"]) != (CUSTOM_PROVIDER_KEY, "no_db_data")
    ]
    return [
        *([limit_warning] if limit_warning else []),
        *plan.warnings,
        *([f"Не собраны, на узлах останутся прежние списки: {'; '.join(skipped)}"] if skipped else []),
    ]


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
    enabled_files=None,
    own_cidrs=None,
):
    from app.services.cidr.pipeline.manual_entries import (
        parse_list,
        read_custom_list,
        remember_custom_list,
        sync_custom_list,
    )

    _emit_progress(progress_callback, 2, "Подготовка: чтение данных из БД")
    files = _requested_files(selected_files)
    if not files:
        _emit_progress(progress_callback, 100, "Нет файлов для обновления")
        return {
            "success": False,
            "message": "Не выбраны корректные CIDR-файлы",
            "updated": [],
            "failed": [],
            "skipped": [],
        }

    plan = _plan_cidr_files(
        db=db,
        cidr_db=cidr_db,
        files=files,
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
        enabled_files=enabled_files,
        own_cidrs=own_cidrs,
    )
    if plan.error:
        _emit_progress(progress_callback, 100, plan.error)
        return {"success": False, "message": plan.error, "updated": [], "failed": [], "skipped": []}

    _emit_progress(progress_callback, 93, "Создание резервной копии текущих CIDR-файлов")
    backup_dir, backup_files = _make_runtime_backup(files)

    os.makedirs(constants.LIST_DIR, exist_ok=True)
    updated = []
    failed = []
    if (
        {"file": CUSTOM_PROVIDER_KEY, "reason": "no_db_data"} in plan.skipped
        and parse_list(read_custom_list() or "")
        and not sync_custom_list(db, cidr_db)
    ):
        # The user removed the last own entry: unlike a failed download, an empty list is the result.
        plan.skipped = [item for item in plan.skipped if item["file"] != CUSTOM_PROVIDER_KEY]
        content = _render_file_content(CUSTOM_PROVIDER_KEY, [], "db:manual")
        write_list_text(Path(constants.LIST_DIR) / CUSTOM_PROVIDER_KEY, content)
        remember_custom_list(db, content)
        plan.quality[CUSTOM_PROVIDER_KEY].update(status="updated", skip_reason=None)
        updated.append({"file": CUSTOM_PROVIDER_KEY, "cidr_count": 0, "source": "db:manual"})
    for item in plan.entries:
        file_name = item["file"]
        cidrs = item.get("cidrs") or []
        if not cidrs:
            # Do not overwrite the last-good artifact with an empty (header-only) file.
            continue

        content = _render_file_content(file_name, cidrs, item["source"])
        try:
            if file_name == CUSTOM_PROVIDER_KEY:
                # The file is about to become build output: save what the user typed into it first.
                sync_custom_list(db, cidr_db)
            write_list_text(Path(constants.LIST_DIR) / file_name, content)
        except OSError as exc:
            failed.append({"file": file_name, "error": str(exc)})
            plan.quality[file_name].update(status="failed", skip_reason=None)
            continue
        if file_name == CUSTOM_PROVIDER_KEY:
            remember_custom_list(db, content)

        plan.quality[file_name]["status"] = "updated"
        updated_item = {"file": file_name, "cidr_count": len(cidrs), "source": item["source"]}
        for key in ("country_exclusion", "global_route_optimization"):
            if item.get(key):
                updated_item[key] = item[key]
        updated.append(updated_item)

    _emit_progress(progress_callback, 100, "Генерация CIDR-файлов из БД завершена")

    if updated and (failed or plan.skipped):
        message = "CIDR-файлы обновлены из БД (часть пропущена или с ошибкой)"
    elif updated:
        message = "CIDR-файлы успешно обновлены из БД"
    elif failed:
        message = "Не удалось обновить CIDR-файлы из БД"
    else:
        message = "Нет данных в БД для обновления"

    result = {
        "success": bool(updated),
        "message": message,
        "updated": updated,
        "failed": failed,
        "skipped": plan.skipped,
        "backup_dir": backup_dir,
        "backup_files": backup_files,
        "quality_report": _quality_report(plan),
    }
    if plan.limit_meta:
        result["global_route_optimization"] = plan.limit_meta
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
        enabled_files, node_warnings = enabled_provider_files(db)
        result = _estimate_cidr_matches_from_db_impl(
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
            enabled_files=enabled_files,
            own_cidrs=_own_cidrs(db, cidr_db),
        )
        result["warnings"] = [*node_warnings, *(result.get("quality_report") or {}).get("warnings", [])]
        return result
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
    enabled_files=None,
    own_cidrs=None,
):
    _emit_progress(progress_callback, 3, "Подготовка оценки CIDR из БД...")
    files = _requested_files(selected_files)
    if not files:
        return {
            "success": False,
            "message": "Не выбраны корректные CIDR-файлы",
            "estimated": [],
            "failed": [],
            "skipped": [],
        }

    plan = _plan_cidr_files(
        db=db,
        cidr_db=cidr_db,
        files=files,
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
        enabled_files=enabled_files,
        own_cidrs=own_cidrs,
    )
    if plan.error:
        _emit_progress(progress_callback, 100, plan.error)
        return {"success": False, "message": plan.error, "estimated": [], "failed": [], "skipped": []}

    estimated = []
    for item in plan.entries:
        file_name = item["file"]
        count = len(item.get("cidrs") or [])
        raw_count = plan.counts_before_limit[file_name]
        if count:
            plan.quality[file_name]["status"] = "estimated"
        estimated.append(
            {
                "file": file_name,
                "cidr_count": count,
                "raw_cidr_count": raw_count,
                "cidr_count_after_limit": count,
                "source": item["source"],
                **({"limit_applied": True} if raw_count != count else {}),
            }
        )

    result = {
        "success": True,
        "message": "Оценка CIDR из БД готова",
        "estimated": estimated,
        "failed": [],
        "skipped": plan.skipped,
        "quality_report": _quality_report(plan),
    }
    if plan.limit_meta:
        result["global_route_optimization"] = plan.limit_meta
    _emit_progress(progress_callback, 98, "Формирование результата оценки...")
    return result
