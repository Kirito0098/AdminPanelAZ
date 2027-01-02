from datetime import datetime
from typing import cast

from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_admin
from app.config import get_settings
from app.database import get_db
from app.models import User, UserRole
from app.schemas import (
    MessageResponse,
    TrafficClientSessionsResponse,
    TrafficHaContext,
    TrafficNeverConnectedResponse,
    TrafficNeverConnectedRow,
    TrafficNeverConnectedSummary,
    TrafficOverview,
)
from app.services.chart_timezone import resolve_chart_timezone
from app.services.client_owners import find_client_owner, load_client_owners, owner_fields_for_viewer
from app.services.node_manager import get_active_node, get_adapter_for_node
from app.models import Node
from app.services.action_log import log_action
from app.services.config_access import accessible_client_names
from app.services.node_sync.groups import require_ha_primary_for_client_ops
from app.services.traffic.active_clients import (
    PROTOCOL_KEYS,
    db_active_names_by_protocol,
    live_active_names_by_protocol_for_node,
    union_active_names,
)
from app.services.traffic.chart import fetch_traffic_chart
from app.services.traffic.collector import TrafficCollectorService
from app.services.traffic.period import TrafficPeriodError, resolve_traffic_period
from app.services.traffic.ha_aggregate import resolve_traffic_scope
from app.services.traffic.sessions import fetch_client_sessions
from app.services.traffic.maintenance import (
    TrafficMaintenanceService,
    normalize_traffic_client_identity,
    normalize_traffic_protocol_scope,
)

router = APIRouter(prefix="/traffic", tags=["traffic"])
settings = get_settings()


class TrafficResetRequest(BaseModel):
    scope: str = "all"


class TrafficDeleteClientRequest(BaseModel):
    client_name: str = Field(..., min_length=1)


def _reset_node_traffic(db: Session, node_id: int, scope: str) -> tuple[bool, str, dict]:
    node = db.get(Node, node_id)
    adapter = None
    if node is not None:
        try:
            adapter = get_adapter_for_node(node)
        except Exception:  # noqa: BLE001 - без адаптера статистику всё равно очищаем
            adapter = None
    return TrafficMaintenanceService(db, node_id).reset_persisted_traffic_data(scope, adapter)


def _active_names_by_node_protocol(
    db: Session, node_ids: list[int], *, live: bool
) -> dict[int, dict[str, set[str]]]:
    """Resolve active client names per node and protocol for an aggregation scope."""
    result: dict[int, dict[str, set[str]]] = {}
    for node_id in node_ids:
        node = db.get(Node, node_id) if live else None
        result[node_id] = (
            live_active_names_by_protocol_for_node(db, node)
            if node
            else db_active_names_by_protocol(db, node_id)
        )
    return result


def _scoped_client_names(db: Session, user: User, node_id: int) -> set[str] | None:
    return accessible_client_names(db, user, node_id=node_id)


def _casefold_names(names: set[str]) -> set[str]:
    return {name.lower() for name in names}


def _filter_client_names(names: set[str], allowed: set[str] | None) -> set[str]:
    if allowed is None:
        return names
    allowed_folded = _casefold_names(allowed)
    return {name for name in names if name.lower() in allowed_folded}


def _is_client_allowed(client: str, allowed: set[str] | None) -> bool:
    return allowed is None or client.lower() in _casefold_names(allowed)


@router.get("/active-clients")
def traffic_active_clients(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    node = get_active_node(db)
    allowed = _scoped_client_names(db, current_user, node.id)
    scope = resolve_traffic_scope(db, node.id)
    by_node = _active_names_by_node_protocol(db, scope.node_ids, live=True)
    by_protocol = {
        protocol: _filter_client_names(set().union(*(names[protocol] for names in by_node.values())), allowed)
        for protocol in PROTOCOL_KEYS
    }
    return {
        "active_clients": sorted(set().union(*by_protocol.values())),
        "active_clients_by_protocol": {protocol: sorted(names) for protocol, names in by_protocol.items()},
        "timestamp": datetime.utcnow(),
        "node_id": node.id,
        "node_name": node.name,
    }


@router.get("/overview", response_model=TrafficOverview)
def traffic_overview(
    request: Request,
    live: bool = Query(True, description="Запрашивать live-статус онлайн с узла"),
    period: str = Query(default="30d", description="Период: 1d, 7d, 30d, 90d, retained"),
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tz = resolve_chart_timezone(user=current_user, request=request)
    try:
        period_window = resolve_traffic_period(
            period=period,
            from_s=from_date,
            to_s=to_date,
            retention_days=settings.traffic_sample_retention_days,
            tz_name=tz,
        )
    except TrafficPeriodError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    node = get_active_node(db)
    allowed = _scoped_client_names(db, current_user, node.id)
    scope = resolve_traffic_scope(db, node.id)

    active_by_node_protocol = _active_names_by_node_protocol(db, scope.node_ids, live=live)
    merged_active: set[str] = set()
    for by_protocol in active_by_node_protocol.values():
        merged_active.update(union_active_names(by_protocol))
    merged_active = _filter_client_names(merged_active, allowed)

    collector = TrafficCollectorService(db, node.id)
    rows, summary = collector.get_summary(
        merged_active,
        settings.traffic_db_stale_seconds,
        node_ids=scope.node_ids,
        ha_info=scope.ha_info,
        node_names=scope.node_names,
        active_by_node_protocol=active_by_node_protocol,
        period_window=period_window,
    )
    if allowed is not None:
        allowed_folded = _casefold_names(allowed)
        rows = [row for row in rows if row.common_name.lower() in allowed_folded]
        summary.users_count = len(rows)
        summary.active_users_count = sum(1 for row in rows if row.is_active)
        summary.total_received = sum(row.total_received for row in rows)
        summary.total_sent = sum(row.total_sent for row in rows)
        summary.total_received_vpn = sum(row.total_received_vpn for row in rows)
        summary.total_sent_vpn = sum(row.total_sent_vpn for row in rows)
        summary.total_received_antizapret = sum(row.total_received_antizapret for row in rows)
        summary.total_sent_antizapret = sum(row.total_sent_antizapret for row in rows)
        summary.period_received = sum(row.period_received for row in rows)
        summary.period_sent = sum(row.period_sent for row in rows)

    # Attribute every config to its owner so the UI can group by user. Rows for
    # clients without a panel config (deleted/orphan names) keep owner = None.
    # Owner identity follows the config ACL: grantees must not learn it.
    owner_map = load_client_owners(db, scope.node_ids)
    is_admin = current_user.role == UserRole.admin
    for row in rows:
        owner = find_client_owner(owner_map, scope.node_ids, row.common_name)
        fields = owner_fields_for_viewer(
            owner,
            viewer_id=current_user.id,
            is_admin=is_admin,
        )
        row.owner_id = cast("int | None", fields["owner_id"])
        row.owner_username = cast("str | None", fields["owner_username"])

    ha_context = None
    if scope.is_ha and scope.ha_info is not None:
        ha_context = TrafficHaContext(
            sync_group_id=scope.ha_info.sync_group_id,
            group_name=scope.group_name or scope.ha_info.shared_domain,
            shared_domain=scope.ha_info.shared_domain,
            node_count=scope.ha_info.node_count,
            member_node_ids=scope.node_ids,
        )

    return TrafficOverview(
        rows=rows,
        summary=summary,
        timestamp=datetime.utcnow(),
        node_id=node.id,
        node_name=node.name,
        ha_context=ha_context,
        period_mode=period_window.mode,
        period=period_window.period,
        from_date=period_window.from_date.isoformat() if period_window.from_date else None,
        to_date=period_window.to_date.isoformat() if period_window.to_date else None,
        retention_days=period_window.retention_days,
    )


@router.get("/deleted-clients")
def deleted_client_traffic(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    node = get_active_node(db)
    service = TrafficMaintenanceService(db, node.id)
    rows, summary = service.get_deleted_persisted_traffic_rows()
    return {"rows": rows, "summary": summary, "node_id": node.id, "node_name": node.name}


@router.get("/never-connected-clients", response_model=TrafficNeverConnectedResponse)
def never_connected_client_traffic(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    node = get_active_node(db)
    allowed = _scoped_client_names(db, current_user, node.id)
    service = TrafficMaintenanceService(db, node.id)
    rows, summary = service.get_never_connected_config_rows(allowed)
    # Same ACL privacy as /overview: a grantee keeps the row but not the owner.
    is_admin = current_user.role == UserRole.admin
    for row in rows:
        if not is_admin and row.get("owner_id") != current_user.id:
            row["owner_id"] = None
            row["owner_username"] = None
    return TrafficNeverConnectedResponse(
        rows=[TrafficNeverConnectedRow(**row) for row in rows],
        summary=TrafficNeverConnectedSummary(**summary),
        timestamp=datetime.utcnow(),
        node_id=node.id,
        node_name=node.name,
    )


@router.get("/chart")
def traffic_chart(
    request: Request,
    client: str = Query(...),
    range: str = Query(default="7d", alias="range"),
    protocol: str = Query(default="all"),
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tz = resolve_chart_timezone(user=current_user, request=request)
    period_window = None
    if (from_date or "").strip() or (to_date or "").strip():
        try:
            period_window = resolve_traffic_period(
                period=None,
                from_s=from_date,
                to_s=to_date,
                retention_days=settings.traffic_sample_retention_days,
                tz_name=tz,
            )
        except TrafficPeriodError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    node = get_active_node(db)
    allowed = _scoped_client_names(db, current_user, node.id)
    if not _is_client_allowed(client, allowed):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав")
    scope = resolve_traffic_scope(db, node.id)
    result = fetch_traffic_chart(
        db,
        scope.node_ids,
        client,
        range,
        protocol,
        tz_name=tz,
        period_window=period_window,
    )
    if "error" in result:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=result["error"])
    return {**result, "node_id": node.id, "ha_aggregated": scope.is_ha}


@router.get("/client-sessions", response_model=TrafficClientSessionsResponse)
def traffic_client_sessions(
    client: str = Query(..., min_length=1),
    protocol: Literal["all", "openvpn", "wireguard", "amneziawg2"] = "all",
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    node = get_active_node(db)
    allowed = _scoped_client_names(db, current_user, node.id)
    if not _is_client_allowed(client, allowed):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Недостаточно прав")
    scope = resolve_traffic_scope(db, node.id)
    result = fetch_client_sessions(db, scope.node_ids, client, node_names=scope.node_names, protocol=protocol)
    if "error" in result:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=result["error"])
    return TrafficClientSessionsResponse(
        **result,
        protocol_filter=protocol,
        node_id=node.id,
        node_name=node.name,
    )


@router.post("/reset", response_model=MessageResponse)
def reset_traffic(
    payload: TrafficResetRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    protocol_scope = normalize_traffic_protocol_scope(payload.scope)
    node = get_active_node(db)
    require_ha_primary_for_client_ops(db, node=node)
    node_scope = resolve_traffic_scope(db, node.id)
    messages: list[str] = []
    warnings: list[str] = []
    node_details: dict[str, dict] = {}
    for node_id in node_scope.node_ids:
        ok, message, detail = _reset_node_traffic(db, node_id, protocol_scope)
        node_name = node_scope.node_name(node_id)
        if not ok:
            warnings.append(f"{node_name}: {message}")
            continue
        messages.append(message)
        node_details[str(node_id)] = detail
        if detail.get("baseline_warning"):
            warnings.append(f"{node_name}: {detail['baseline_warning']}")
    if not messages:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="; ".join(warnings) or "Не удалось сбросить статистику трафика",
        )
    message = messages[0] if len(messages) == 1 else f"Статистика трафика очищена на узлах: {len(messages)}"
    log_action(
        db,
        action="traffic_reset",
        user_id=current_user.id,
        username=current_user.username,
        details=f"scope={protocol_scope}",
        remote_addr=request.client.host,
    )
    return MessageResponse(
        message=message,
        detail={"nodes": node_details, "warnings": warnings},
    )


@router.post("/delete-deleted-client", response_model=MessageResponse)
def delete_deleted_client_traffic(
    payload: TrafficDeleteClientRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    node = get_active_node(db)
    require_ha_primary_for_client_ops(db, node=node)
    node_scope = resolve_traffic_scope(db, node.id)
    client_identity = normalize_traffic_client_identity(payload.client_name)
    existing: set[str] = set()
    for node_id in node_scope.node_ids:
        existing |= TrafficMaintenanceService(db, node_id).collect_existing_config_client_names()
    if client_identity in existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"У клиента '{payload.client_name}' есть актуальный конфиг. Удаление статистики отменено.",
        )

    messages: list[str] = []
    warnings: list[str] = []
    for node_id in node_scope.node_ids:
        ok, message = TrafficMaintenanceService(db, node_id).delete_client_traffic_stats(
            payload.client_name
        )
        if ok:
            messages.append(message)
        else:
            warnings.append(f"{node_scope.node_name(node_id)}: {message}")
    if not messages:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="; ".join(warnings)
            or f"Для клиента '{payload.client_name}' статистика не найдена.",
        )
    message = (
        messages[0]
        if len(messages) == 1
        else f"Статистика клиента '{payload.client_name}' удалена на узлах: {len(messages)}"
    )
    log_action(
        db,
        action="traffic_delete_client",
        user_id=current_user.id,
        username=current_user.username,
        details=payload.client_name,
        remote_addr=request.client.host,
    )
    return MessageResponse(message=message, detail={"nodes": messages, "warnings": warnings})
