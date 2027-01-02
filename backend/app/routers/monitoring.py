from datetime import datetime
import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.config import get_settings
from app.database import SessionLocal, get_db
from app.models import User
from app.schemas import (
    ConnectionHistoryPoint,
    ConnectionHistoryResponse,
    MonitoringOverview,
    PanelResourceCurrentResponse,
    PanelResourceHistoryPoint,
    PanelResourceHistoryResponse,
    ResourceHistoryPoint,
    ResourceHistoryResponse,
)
from app.services.connection_history import BUCKET_SECONDS as CONNECTION_BUCKET_SECONDS
from app.services.connection_history import query_connection_history
from app.services.monitoring_overview import (
    build_federated_monitoring_overview,
    build_monitoring_overview_for_node,
)
from app.services import monitoring_journal as journal
from app.services.noc_incidents import build_noc_incidents
from app.services.node_manager import get_active_node
from app.services.node_remote_cache import (
    FEDERATED_OVERVIEW_CACHE_KEY,
    get_cached_monitoring_overview,
)
from app.services.panel_resource_collector import collect_panel_metrics
from app.services.panel_resource_metrics import VALID_PERIODS as PANEL_VALID_PERIODS
from app.services.panel_resource_metrics import BUCKET_SECONDS as PANEL_BUCKET_SECONDS
from app.services.panel_resource_metrics import query_history as query_panel_history
from app.services.resource_metrics import BUCKET_SECONDS as RESOURCE_BUCKET_SECONDS
from app.services.resource_metrics import VALID_PERIODS, history_gaps, query_history
from app.services.stream_ticket import (
    admin_from_stream_ticket,
    stream_access_allowed,
    stream_ticket_context,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/monitoring", tags=["monitoring"])


def _monitoring_cache_ttl() -> int:
    return max(0, int(get_settings().monitoring_overview_cache_ttl_seconds))


def _stream_interval_seconds() -> int:
    return max(5, int(get_settings().monitoring_stream_interval_seconds))


def _stream_coalesce_ttl(interval: int) -> int:
    """Short TTL so concurrent SSE clients share one build without freezing Mbps rates.

    Keep strictly below the stream interval so each tick can miss the previous entry
    and still pick up fresh counters for client-side deltas.
    """
    cache_ttl = _monitoring_cache_ttl()
    if cache_ttl <= 0:
        return 0
    return min(cache_ttl, max(1, interval - 1))


def _mark_cache_hit(overview: MonitoringOverview, served_from_cache: bool) -> MonitoringOverview:
    if not served_from_cache:
        return overview.model_copy(update={"served_from_cache": False})
    return overview.model_copy(update={"served_from_cache": True})


def _federated_cache_key(ha_mode: str) -> str:
    if ha_mode == "raw":
        return f"{FEDERATED_OVERVIEW_CACHE_KEY}:raw"
    return FEDERATED_OVERVIEW_CACHE_KEY


def _node_overview_cache_key(node_id: int) -> str:
    return f"node:overview:{node_id}"


def _build_monitoring_overview(
    db: Session,
    scope: str = "node",
    *,
    ha_mode: str = "dedupe",
    bypass_cache: bool = False,
    cache_ttl: int | None = None,
    cache_key_prefix: str = "",
) -> MonitoringOverview:
    """Build overview; optional ``cache_key_prefix`` isolates SSE coalesce from REST TTL."""
    ttl = 0 if bypass_cache else (cache_ttl if cache_ttl is not None else _monitoring_cache_ttl())
    if scope == "all":
        overview, from_cache = get_cached_monitoring_overview(
            f"{cache_key_prefix}{_federated_cache_key(ha_mode)}",
            ttl,
            lambda: build_federated_monitoring_overview(db, ha_mode=ha_mode),  # type: ignore[arg-type]
            share_build=True,
        )
        return _mark_cache_hit(overview, from_cache and ttl > 0)
    node = get_active_node(db)
    overview, from_cache = get_cached_monitoring_overview(
        f"{cache_key_prefix}{_node_overview_cache_key(node.id)}",
        ttl,
        lambda: build_monitoring_overview_for_node(db, node),
        share_build=True,
    )
    return _mark_cache_hit(overview, from_cache and ttl > 0)


@router.get("/overview", response_model=MonitoringOverview)
def monitoring_overview(
    scope: str = Query(default="node", pattern="^(node|all)$"),
    ha_mode: str = Query(default="dedupe", pattern="^(dedupe|raw)$"),
    bypass_cache: bool = Query(default=False),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        return _build_monitoring_overview(
            db, scope=scope, ha_mode=ha_mode, bypass_cache=bypass_cache
        )
    except HTTPException:
        # Ошибка узла (502/503/504/401 + {code,message,hint}) должна дойти до фронта как есть.
        raise
    except Exception:
        logger.exception("monitoring overview build failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Ошибка сборки мониторинга",
        )


@router.get("/incidents", response_model=journal.Feed)
def monitoring_incidents(
    limit: int = Query(default=20, ge=1, le=100),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        return build_noc_incidents(db, limit=limit)
    except HTTPException:
        raise
    except Exception:
        logger.exception("monitoring incidents build failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Ошибка сборки инцидентов",
        )


@router.get("/incidents/history", response_model=journal.TicketPage)
def incident_history(
    q: str = Query("", max_length=128),
    state: str = Query("all", pattern="^(all|open|new|assigned|resolved)$"),
    offset: int = Query(0, ge=0),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return journal.journal(db, q, state, offset)


@router.get("/incidents/{number}", response_model=journal.TicketDetails)
def incident_details(number: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    return journal.ticket_details(db, number)


@router.patch("/incidents/{number}", response_model=journal.TicketDetails)
def update_incident(
    number: int,
    change: journal.TicketChange,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return journal.change_ticket(db, number, change, user)


@router.get("/stream")
def monitoring_stream(
    request: Request,
    ticket: str = Query(..., description="One-time ticket from POST /api/stream-ticket"),
    scope: str = Query(default="node", pattern="^(node|all)$"),
    ha_mode: str = Query(default="dedupe", pattern="^(dedupe|raw)$"),
):
    db = SessionLocal()
    try:
        stream_admin = admin_from_stream_ticket(db, ticket, "monitoring")
        stream_ctx = stream_ticket_context(stream_admin)
    finally:
        db.close()

    def _stream_access_ok() -> bool:
        check_db = SessionLocal()
        try:
            return stream_access_allowed(check_db, stream_ctx, require_admin=True)
        finally:
            check_db.close()

    def _overview_payload(coalesce_ttl: float) -> dict:
        db = SessionLocal()
        try:
            # Coalesce concurrent SSE clients on a dedicated key (not REST 45s TTL).
            overview = _build_monitoring_overview(
                db,
                scope=scope,
                ha_mode=ha_mode,
                cache_ttl=coalesce_ttl,
                cache_key_prefix="sse:",
            )
            return overview.model_dump(mode="json")
        finally:
            db.close()

    async def event_generator():
        while True:
            if await request.is_disconnected():
                break
            if stream_ctx is not None and not await asyncio.to_thread(_stream_access_ok):
                break
            # Re-read each tick so env/settings changes apply without reconnect.
            tick_interval = _stream_interval_seconds()
            coalesce_ttl = _stream_coalesce_ttl(tick_interval)
            try:
                # Polls every node of the scope over the agent API.
                payload = await asyncio.to_thread(_overview_payload, coalesce_ttl)
                yield f"data: {json.dumps(payload, default=str)}\n\n"
            except Exception as exc:
                yield f"event: error\ndata: {json.dumps({'detail': str(exc)}, default=str)}\n\n"
            await asyncio.sleep(tick_interval)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _gaps(points: list[dict], bucket_seconds: int, interval_seconds: int | None = None) -> list[datetime]:
    return history_gaps(
        [point["timestamp"] for point in points],
        bucket_seconds,
        interval_seconds=int(interval_seconds or get_settings().resource_metrics_interval_seconds or 60),
    )


@router.get("/resource-history", response_model=ResourceHistoryResponse)
def resource_history(
    period: str = "1d",
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if period not in VALID_PERIODS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="period должен быть 1d, 7d или 30d",
        )
    node = get_active_node(db)
    points, sample_count = query_history(db, node.id, period)
    return ResourceHistoryResponse(
        node_id=node.id,
        node_name=node.name,
        period=period,
        sample_count=sample_count,
        points=[ResourceHistoryPoint(**p) for p in points],
        gaps=_gaps(points, RESOURCE_BUCKET_SECONDS[period]),
    )


@router.get("/connection-history", response_model=ConnectionHistoryResponse)
def connection_history(
    period: str = Query(default="1h", pattern="^(1h|6h|24h)$"),
    scope: str = Query(default="node", pattern="^(node|all)$"),
    ha_mode: str = Query(default="dedupe", pattern="^(dedupe|raw)$"),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        points, sample_count = query_connection_history(
            db, period=period, scope=scope, ha_mode=ha_mode
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("monitoring connection history failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Ошибка истории подключений",
        )
    return ConnectionHistoryResponse(
        period=period,
        sample_count=sample_count,
        scope=scope,
        ha_mode=ha_mode,
        points=[ConnectionHistoryPoint(**p) for p in points],
        gaps=_gaps(points, CONNECTION_BUCKET_SECONDS[period]),
    )


@router.get("/panel-resource-history", response_model=PanelResourceHistoryResponse)
def panel_resource_history(
    period: str = "1d",
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if period not in PANEL_VALID_PERIODS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="period должен быть 1d, 7d или 30d",
        )
    points, sample_count = query_panel_history(db, period)
    return PanelResourceHistoryResponse(
        period=period,
        sample_count=sample_count,
        points=[PanelResourceHistoryPoint(**p) for p in points],
        gaps=_gaps(points, PANEL_BUCKET_SECONDS[period], get_settings().panel_resource_metrics_interval_seconds),
    )


@router.get("/panel-resource-current", response_model=PanelResourceCurrentResponse)
def panel_resource_current(_: User = Depends(require_admin)):
    return PanelResourceCurrentResponse(**collect_panel_metrics())


