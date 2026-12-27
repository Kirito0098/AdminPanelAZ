"""AZ-WARP (WARPER) management API."""

import asyncio
import json
from collections.abc import Iterator
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal, get_db
from app.auth import require_admin
from app.models import User
from app.schemas import (
    WarperActionResponse,
    WarperAutoResolveResponse,
    WarperCatalogInstalledResponse,
    WarperCatalogNameRequest,
    WarperCatalogSearchResponse,
    WarperCatalogShowResponse,
    WarperDoctorResponse,
    WarperDomainCreate,
    WarperDomainListsStatus,
    WarperDomainListToggle,
    WarperDomainsResponse,
    WarperEnableUpdate,
    WarperFullVpnUpdate,
    WarperHealthResponse,
    WarperIpExportUpdate,
    WarperIpRangeCreate,
    WarperIpRangeModeUpdate,
    WarperIpRangesResponse,
    WarperIpRoutesResponse,
    WarperLogLevelUpdate,
    WarperLogsResponse,
    WarperModeLinkUpdate,
    WarperModeOpenVpnUpdate,
    WarperModeResponse,
    WarperModeSlaveUpdate,
    WarperModeWarpUpdate,
    WarperModeWgUpdate,
    WarperMtuUpdate,
    WarperOvpnConfigRequest,
    WarperResolveCleanRequest,
    WarperSettingsOptionsResponse,
    WarperSingboxStatusResponse,
    WarperStatusResponse,
    WarperSubnetsResponse,
    WarperSubnetUpdate,
    WarperTextContentResponse,
    WarperTextSaveRequest,
    WarperToggleRequest,
    WarperTrafficResponse,
    WarperUpdatesCheckResponse,
)
from app.services.action_log import log_action
from app.services.async_iter import iterate_in_thread
from app.services.node_manager import get_active_adapter, get_active_node
from app.services.node_sync.groups import require_ha_primary_for_config_ops
from app.services.chart_timezone import resolve_chart_timezone
from app.services.stream_ticket import (
    admin_from_stream_ticket,
    stream_access_allowed,
    stream_ticket_context,
)
from app.services.warper import SINGBOX_ACTIONS, enrich_warper_traffic_payload, extract_proxy_link

router = APIRouter(prefix="/warper", tags=["warper"])
settings = get_settings()


def _require_ha_primary_dependency(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> None:
    require_ha_primary_for_config_ops(db, node=get_active_node(db))


def _node_meta(node) -> dict:
    return {"node_id": node.id, "node_name": node.name, "node_host": node.host}


def _log_warper_action(db: Session, user: User, node, action: str, details: str = "") -> None:
    if not settings.audit_log_enabled:
        return
    node_details = f"node={node.name};node_id={node.id}"
    log_action(
        db,
        action=action,
        user_id=user.id,
        username=user.username,
        details=f"{node_details};{details}" if details else node_details,
    )


def _action_response(result, node) -> WarperActionResponse:
    if isinstance(result, dict):
        return WarperActionResponse(**result, **_node_meta(node))
    return WarperActionResponse(message=str(result), **_node_meta(node))


@router.get("/health", response_model=WarperHealthResponse)
def warper_health(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    data = adapter.get_warper_health()
    return WarperHealthResponse(**data, **_node_meta(node))


@router.get("/status", response_model=WarperStatusResponse)
def warper_status(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    return WarperStatusResponse(status=adapter.get_warper_status(), **_node_meta(node))


@router.get("/doctor", response_model=WarperDoctorResponse)
def warper_doctor(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    items = adapter.get_warper_doctor()
    summary = {"ok": 0, "warn": 0, "error": 0, "info": 0}
    for item in items:
        status_key = str(item.get("status") or "info")
        if status_key not in summary:
            status_key = "info"
        summary[status_key] += 1
    passed = not summary["error"] if items else None
    return WarperDoctorResponse(
        items=items,
        passed=passed,
        summary=summary if items else None,
        **_node_meta(node),
    )


@router.post("/toggle", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_toggle(
    payload: WarperToggleRequest | None = None,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    desired = payload.enable if payload is not None else None
    if desired is not None:
        current = bool(adapter.get_warper_health().get("active"))
        if current == desired:
            return _action_response(
                {"message": "AZ-WARP уже включён" if desired else "AZ-WARP уже выключен"}, node
            )
    result = adapter.warper_toggle()
    details = "" if desired is None else f"enabled={desired}"
    _log_warper_action(db, current_user, node, "warper_toggle", details)
    return _action_response(result, node)


@router.get("/domains", response_model=WarperDomainsResponse)
def warper_domains_list(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    payload = adapter.get_warper_domains_bundle()
    if not isinstance(payload, dict):
        payload = {"raw": payload}
    lists = payload.get("lists") or {}
    if not isinstance(lists, dict):
        lists = {}
    return WarperDomainsResponse(
        domains=payload.get("domains") or [],
        lists=WarperDomainListsStatus(**{key: bool(value) for key, value in lists.items()}),
        user_text=payload.get("user_text"),
        **_node_meta(node),
    )


@router.post("/domains", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_domains_add(
    payload: WarperDomainCreate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.add_warper_domain(payload.domain)
    _log_warper_action(db, current_user, node, "warper_domain_add", f"domain={payload.domain}")
    return _action_response(result, node)


@router.post("/domains/lists/{name}", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_domains_list_toggle(
    name: str,
    payload: WarperDomainListToggle,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_domain_list(name, enable=payload.enable)
    _log_warper_action(
        db,
        current_user,
        node,
        "warper_domain_list_toggle",
        f"list={name};enabled={payload.enable}",
    )
    return _action_response(result, node)


@router.get("/domains/text", response_model=WarperTextContentResponse)
def warper_domains_text_get(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    return WarperTextContentResponse(content=adapter.get_warper_user_domains_text(), **_node_meta(node))


@router.put("/domains/text", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_domains_text_save(
    payload: WarperTextSaveRequest,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.save_warper_user_domains_text(payload.text)
    lines = sum(1 for line in payload.text.splitlines() if line.strip())
    _log_warper_action(db, current_user, node, "warper_domains_text_save", f"lines={lines}")
    return _action_response(result, node)


@router.delete("/domains/{domain:path}", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_domains_remove(
    domain: str,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.remove_warper_domain(domain)
    _log_warper_action(db, current_user, node, "warper_domain_remove", f"domain={domain}")
    return _action_response(result, node)


@router.get("/ip-ranges", response_model=WarperIpRangesResponse)
def warper_ip_ranges_list(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    return WarperIpRangesResponse(
        ranges=adapter.get_warper_ip_ranges(),
        content=adapter.get_warper_ip_ranges_text(),
        **_node_meta(node),
    )


@router.post("/ip-ranges", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_ip_ranges_add(
    payload: WarperIpRangeCreate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.add_warper_ip_range(payload.cidr)
    _log_warper_action(db, current_user, node, "warper_ip_range_add", f"cidr={payload.cidr}")
    return _action_response(result, node)


@router.get("/ip-ranges/text", response_model=WarperTextContentResponse)
def warper_ip_ranges_text_get(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    return WarperTextContentResponse(content=adapter.get_warper_ip_ranges_text(), **_node_meta(node))


@router.put("/ip-ranges/text", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_ip_ranges_text_save(
    payload: WarperTextSaveRequest,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.save_warper_ip_ranges_text(payload.text)
    lines = sum(1 for line in payload.text.splitlines() if line.strip())
    _log_warper_action(db, current_user, node, "warper_ip_ranges_text_save", f"lines={lines}")
    return _action_response(result, node)


@router.delete("/ip-ranges/{cidr:path}", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_ip_ranges_remove(
    cidr: str,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.remove_warper_ip_range(cidr)
    _log_warper_action(db, current_user, node, "warper_ip_range_remove", f"cidr={cidr}")
    return _action_response(result, node)


@router.post("/ip-ranges/mode", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_ip_ranges_mode(
    payload: WarperIpRangeModeUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_ip_route_mode(payload.mode)
    _log_warper_action(db, current_user, node, "warper_ip_route_mode", f"mode={payload.mode}")
    return _action_response(result, node)


@router.post("/ip-ranges/export", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_ip_ranges_export(
    payload: WarperIpExportUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_ip_export(enable=payload.enable)
    _log_warper_action(db, current_user, node, "warper_ip_export", f"enabled={payload.enable}")
    return _action_response(result, node)


@router.get("/traffic", response_model=WarperTrafficResponse)
def warper_traffic(
    request: Request,
    period: str = Query("today", pattern="^(today|week|month|all)$"),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    data = adapter.get_warper_traffic(period)
    if isinstance(data, dict):
        tz = resolve_chart_timezone(user=current_user, request=request)
        data = enrich_warper_traffic_payload(data, period, tz_name=tz)
    else:
        data = {"raw": data}
    return WarperTrafficResponse(data=data, **_node_meta(node))


@router.get("/logs", response_model=WarperLogsResponse)
def warper_logs(
    lines: int = Query(200, ge=1, le=2000),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    return WarperLogsResponse(lines=adapter.get_warper_logs(lines), **_node_meta(node))


@router.get("/settings/mode", response_model=WarperModeResponse)
def warper_settings_mode(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    mode = adapter.get_warper_mode()
    return WarperModeResponse(mode=mode if isinstance(mode, dict) else {}, **_node_meta(node))


@router.get("/settings/options", response_model=WarperSettingsOptionsResponse)
def warper_settings_options(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    options = adapter.get_warper_settings_options()
    if not isinstance(options, dict):
        options = {}
    return WarperSettingsOptionsResponse(
        warp_keys=options.get("warp_keys") or [],
        warp_key_items=options.get("warp_key_items") or [],
        wg_configs=options.get("wg_configs") or [],
        ovpn_configs=options.get("ovpn_configs") or [],
        **_node_meta(node),
    )


@router.post("/settings/mode/warp", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_mode_warp(
    payload: WarperModeWarpUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_mode_warp(payload.key_source)
    _log_warper_action(
        db,
        current_user,
        node,
        "warper_mode_warp",
        f"key_source={payload.key_source or 'auto'}",
    )
    return _action_response(result, node)


@router.post("/settings/mode/slave", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_mode_slave(
    payload: WarperModeSlaveUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    link = extract_proxy_link(payload.link)
    # A donor on VLESS/Hysteria2 hands out its own link; AZ-WARP 1.5.1 switches mode by it as well.
    if link.startswith("vless://"):
        result = adapter.set_warper_mode_vless(link)
        mode, target = "vless", "link=vless"
    elif link.startswith(("hy2://", "hysteria2://")):
        result = adapter.set_warper_mode_hy2(link)
        mode, target = "hy2", "link=hy2"
    elif link:
        result = adapter.set_warper_mode_slave(link=link)
        mode, target = "ss-link", "link=ss"
    else:
        result = adapter.set_warper_mode_slave(payload.host, payload.port, payload.key)
        mode, target = "ss-manual", f"host={payload.host};port={payload.port}"
    _log_warper_action(
        db, current_user, node, "warper_mode_slave", f"mode={mode};{target}"
    )
    return _action_response(result, node)


@router.post("/settings/mode/wg", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_mode_wg(
    payload: WarperModeWgUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_mode_wg(payload.config_path)
    _log_warper_action(
        db, current_user, node, "warper_mode_wg", f"config_path={payload.config_path}"
    )
    return _action_response(result, node)


@router.post("/settings/mode/vless", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_mode_vless(
    payload: WarperModeLinkUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_mode_vless(extract_proxy_link(payload.link))
    _log_warper_action(db, current_user, node, "warper_mode_vless", "link=vless")
    return _action_response(result, node)


@router.post("/settings/mode/hy2", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_mode_hy2(
    payload: WarperModeLinkUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_mode_hy2(extract_proxy_link(payload.link))
    _log_warper_action(db, current_user, node, "warper_mode_hy2", "link=hy2")
    return _action_response(result, node)


@router.post("/settings/mode/openvpn", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_mode_openvpn(
    payload: WarperModeOpenVpnUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_mode_openvpn(payload.config_path, payload.username, payload.password)
    _log_warper_action(
        db,
        current_user,
        node,
        "warper_mode_openvpn",
        f"config_path={payload.config_path};username={payload.username or '—'}",
    )
    return _action_response(result, node)


@router.post("/settings/ovpn/forget", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_ovpn_forget(
    payload: WarperOvpnConfigRequest,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_forget_ovpn_credentials(payload.config_path)
    _log_warper_action(
        db, current_user, node, "warper_ovpn_forget", f"config_path={payload.config_path}"
    )
    return _action_response(result, node)


@router.put("/settings/autopatch", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_autopatch(
    payload: WarperEnableUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_autopatch(enable=payload.enable)
    _log_warper_action(db, current_user, node, "warper_autopatch", f"enabled={payload.enable}")
    return _action_response(result, node)


@router.post("/resync", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_resync(
    current_user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_resync()
    _log_warper_action(db, current_user, node, "warper_resync")
    return _action_response(result, node)


@router.post("/kresd/restart", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_kresd_restart(
    current_user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_restart_kresd()
    _log_warper_action(db, current_user, node, "warper_kresd_restart")
    return _action_response(result, node)


@router.post("/domains/update-lists", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_domains_update_lists(
    current_user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_update_lists()
    _log_warper_action(db, current_user, node, "warper_domains_update_lists")
    return _action_response(result, node)


@router.get("/resolve", response_model=WarperAutoResolveResponse)
def warper_resolve_get(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    data = adapter.get_warper_auto_resolve()
    enabled = bool(data.get("enabled")) if isinstance(data, dict) else False
    return WarperAutoResolveResponse(enabled=enabled, **_node_meta(node))


@router.put("/resolve", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_resolve_set(
    payload: WarperEnableUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_auto_resolve(enable=payload.enable)
    _log_warper_action(db, current_user, node, "warper_resolve_set", f"enabled={payload.enable}")
    return _action_response(result, node)


@router.post("/resolve/sync", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_resolve_sync(
    force: bool = Query(False),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_resolve_sync(force=force)
    _log_warper_action(db, current_user, node, "warper_resolve_sync", f"force={force}")
    return _action_response(result, node)


@router.post("/resolve/clean", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_resolve_clean(
    payload: WarperResolveCleanRequest,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    domain = (payload.domain or "").strip() or None
    result = adapter.warper_resolve_clean(domain)
    _log_warper_action(
        db, current_user, node, "warper_resolve_clean", f"domain={domain or '—'}"
    )
    return _action_response(result, node)


@router.get("/ip-routes", response_model=WarperIpRoutesResponse)
def warper_ip_routes(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    return WarperIpRoutesResponse(routes=adapter.get_warper_ip_routes(), **_node_meta(node))


@router.post("/ip-routes/clear", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_ip_routes_clear(
    current_user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_clear_ip_routes()
    _log_warper_action(db, current_user, node, "warper_ip_routes_clear")
    return _action_response(result, node)


@router.get("/subnets", response_model=WarperSubnetsResponse)
def warper_subnets(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    return WarperSubnetsResponse(subnets=adapter.get_warper_subnets(), **_node_meta(node))


@router.get("/singbox/status", response_model=WarperSingboxStatusResponse)
def warper_singbox_status(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    data = adapter.get_warper_singbox_status()
    payload = {k: v for k, v in data.items() if k not in {"node_id", "node_name"}} if isinstance(data, dict) else {}
    return WarperSingboxStatusResponse(**payload, **_node_meta(node))


@router.put("/settings/fullvpn", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_fullvpn(
    payload: WarperFullVpnUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_fullvpn(enable=payload.enable)
    _log_warper_action(db, current_user, node, "warper_fullvpn", f"enabled={payload.enable}")
    return _action_response(result, node)


@router.put("/settings/subnet", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_subnet(
    payload: WarperSubnetUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_subnet(payload.subnet)
    _log_warper_action(db, current_user, node, "warper_subnet", f"subnet={payload.subnet}")
    return _action_response(result, node)


@router.put("/settings/mtu", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_mtu(
    payload: WarperMtuUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_mtu(payload.mtu)
    _log_warper_action(db, current_user, node, "warper_mtu", f"mtu={payload.mtu}")
    return _action_response(result, node)


@router.put("/settings/log-level", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_settings_log_level(
    payload: WarperLogLevelUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.set_warper_log_level(payload.level)
    _log_warper_action(db, current_user, node, "warper_log_level", f"level={payload.level}")
    return _action_response(result, node)


@router.post("/singbox/{action}", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_singbox_action(
    action: str,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if action not in SINGBOX_ACTIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Допустимо: {', '.join(SINGBOX_ACTIONS)}")
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_singbox_action(action)
    _log_warper_action(
        db, current_user, node, "warper_singbox_action", f"action={action}"
    )
    return _action_response(result, node)


@router.get("/catalog/search", response_model=WarperCatalogSearchResponse)
def warper_catalog_search(
    query: str = Query("", max_length=128),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    return WarperCatalogSearchResponse(items=adapter.warper_catalog_search(query), **_node_meta(node))


@router.get("/catalog/installed", response_model=WarperCatalogInstalledResponse)
def warper_catalog_installed(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    return WarperCatalogInstalledResponse(items=adapter.warper_catalog_list_installed(), **_node_meta(node))


@router.get("/catalog/show/{name}", response_model=WarperCatalogShowResponse)
def warper_catalog_show(
    name: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    data = adapter.warper_catalog_show(name)
    payload = data if isinstance(data, dict) else {}
    return WarperCatalogShowResponse(**payload, **_node_meta(node))


@router.post("/catalog/add", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_catalog_add(
    payload: WarperCatalogNameRequest,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_catalog_add(payload.name)
    _log_warper_action(db, current_user, node, "warper_catalog_add", f"name={payload.name}")
    return _action_response(result, node)


@router.post("/catalog/remove", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_catalog_remove(
    payload: WarperCatalogNameRequest,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_catalog_remove(payload.name)
    _log_warper_action(db, current_user, node, "warper_catalog_remove", f"name={payload.name}")
    return _action_response(result, node)


@router.post("/catalog/update", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_catalog_update(
    name: str = Query("", max_length=128),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_catalog_update(name)
    _log_warper_action(
        db, current_user, node, "warper_catalog_update", f"name={name or '—'}"
    )
    return _action_response(result, node)


@router.post("/catalog/refresh", response_model=WarperActionResponse, dependencies=[Depends(_require_ha_primary_dependency)])
def warper_catalog_refresh(
    current_user: User = Depends(require_admin), db: Session = Depends(get_db)
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    result = adapter.warper_catalog_refresh_cache()
    _log_warper_action(db, current_user, node, "warper_catalog_refresh")
    return _action_response(result, node)


@router.get("/updates/check", response_model=WarperUpdatesCheckResponse)
def warper_updates_check(
    force: bool = Query(False),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    data = adapter.warper_check_for_updates(force=force)
    if not isinstance(data, dict):
        data = {"raw": data}
    return WarperUpdatesCheckResponse(**{**data, **_node_meta(node)})


def _iter_warper_update_sse(adapter) -> Iterator[str]:
    for event in adapter.warper_iter_update_stream():
        yield f"data: {json.dumps(event, default=str)}\n\n"


@router.get("/updates/stream")
def warper_updates_stream(
    request: Request,
    ticket: str = Query(..., description="One-time ticket from POST /api/stream-ticket"),
):
    db = SessionLocal()
    try:
        stream_admin = admin_from_stream_ticket(db, ticket, "warper_update")
        stream_ctx = stream_ticket_context(stream_admin)
        node = get_active_node(db)
        require_ha_primary_for_config_ops(db, node=node)
        _log_warper_action(db, stream_admin, node, "warper_update_start")
    finally:
        db.close()

    def _stream_access_ok() -> bool:
        check_db = SessionLocal()
        try:
            return stream_access_allowed(check_db, stream_ctx, require_admin=True)
        finally:
            check_db.close()

    def _open_adapter():
        adapter_db = SessionLocal()
        try:
            return get_active_adapter(adapter_db)
        finally:
            adapter_db.close()

    async def event_generator():
        last_auth_check = 0.0
        try:
            adapter = await asyncio.to_thread(_open_adapter)
            chunks = iterate_in_thread(_iter_warper_update_sse(adapter))
            try:
                async for chunk in chunks:
                    if await request.is_disconnected():
                        break
                    if stream_ctx is not None and monotonic() - last_auth_check >= 5.0:
                        last_auth_check = monotonic()
                        if not await asyncio.to_thread(_stream_access_ok):
                            break
                    yield chunk
            finally:
                await chunks.aclose()
        except Exception as exc:
            yield f"data: {json.dumps({'event': 'error', 'detail': str(exc)}, default=str)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
