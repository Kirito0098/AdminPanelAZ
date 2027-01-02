"""Read-only comparison of route-ips.txt with the inputs of the next provider sync."""

from typing import Any

from fastapi import HTTPException

from app.services.cidr.constants import IP_FILES
from app.services.cidr.ip_manager import masked_include_name
from app.services.cidr.pipeline.constants import _get_openvpn_route_total_cidr_limit
from app.services.cidr.pipeline.ipv4_ranges import format_ipv4_cidr, parse_ipv4_cidr

Block = tuple[int, int]
RESULT = "route-ips.txt"
INCLUDE = "include-ips.txt"
EXCLUDE = "exclude-ips.txt"


def _read_inputs(adapter: Any, overview: dict) -> dict[str, str | None]:
    stats = overview["route_stats"]
    files: dict[str, str | None] = {}
    known = {INCLUDE}
    for provider in overview["providers"]:
        if not provider["enabled"]:
            continue
        name = provider["filename"]
        known.update((masked_include_name(name), masked_include_name(name).removeprefix("AP-")))
        files[name] = None
        if name not in IP_FILES or not provider.get("has_source"):
            continue
        try:
            files[name] = adapter.get_provider_content(name)["content"]
        except Exception:  # noqa: BLE001 - preserve other files on a partial agent failure
            continue
    for name, count in stats["config_include_per_file"].items():
        if count and name not in known:
            files[name] = None  # arbitrary includes are not exposed by the agent
    for name in (INCLUDE, EXCLUDE):
        try:
            files[name] = adapter.read_config_file(name)
        except Exception:  # noqa: BLE001 - older agents may not expose config files
            files[name] = None
    files[RESULT] = None
    if stats["result_route_ips_exists"]:
        try:
            files[RESULT] = adapter.get_route_result_content("route_ips")["content"]
        except Exception:  # noqa: BLE001 - missing result is not an empty result
            pass
    return files


def route_forecast(adapter: Any, node_id: int) -> dict:
    # Older agents have no version token. Counts alone miss equal-size replacements.
    before = adapter.get_routing_overview()
    files = _read_inputs(adapter, before)
    if files != _read_inputs(adapter, before) or before != adapter.get_routing_overview():
        raise HTTPException(409, "Файлы узла изменились во время проверки. Обновите обзор и повторите расчёт.")

    current: set[Block] = set()
    prepared: set[Block] = set()
    excluded: set[Block] = set()
    incomplete = set()
    for name, text in files.items():
        if not isinstance(text, str):
            incomplete.add(name)
            continue
        target = current if name == RESULT else excluded if name == EXCLUDE else prepared
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            # Match parse.sh input restrictions, not the editor's pre-save normalization.
            prefix = line.partition("/")[2]
            try:
                if not prefix.isascii() or not prefix.isdigit() or not 1 <= int(prefix) <= 32:
                    raise ValueError
                target.add(parse_ipv4_cidr(line))
            except ValueError:
                incomplete.add(name)
    # AntiZapret drops matching prefixes, not address ranges (see file_editor.excluded_inside_routes).
    prepared.difference_update(excluded)
    # A missing input could retain any current route; never report speculative removals.
    comparable = not incomplete
    return {
        "node_id": node_id,
        "limit": _get_openvpn_route_total_cidr_limit(),
        "incomplete": sorted(incomplete),
        "current_count": len(current) if RESULT not in incomplete else None,
        "prepared_count": len(prepared) if not incomplete - {RESULT} else None,
        "unchanged": [format_ipv4_cidr(*block) for block in sorted(current & prepared)] if comparable else None,
        "added": [format_ipv4_cidr(*block) for block in sorted(prepared - current)] if comparable else None,
        "removed": [format_ipv4_cidr(*block) for block in sorted(current - prepared)] if comparable else None,
    }
