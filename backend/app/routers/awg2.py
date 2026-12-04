"""AZ-AWG2 (AmneziaWG 2.0 parallel layer) admin API."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import SessionLocal, get_db
from app.models import User
from app.schemas import Awg2ObfuscationApply, Awg2RoutesRefresh
from app.services.async_iter import iterate_in_thread
from app.services.awg2 import Awg2ClientNotFoundError, Awg2NotInstalledError
from app.services.config_apply_queue import enqueue_ha_awg2_sync, run_ha_awg2_sync
from app.services.node_manager import get_active_adapter, get_active_node
from app.services.stream_ticket import admin_from_stream_ticket

router = APIRouter(prefix="/awg2", tags=["awg2"])


def _node_meta(node) -> dict:
    return {"node_id": node.id, "node_name": node.name, "node_host": node.host}


def _iter_awg2_install_sse(
    adapter,
    mode: str,
    *,
    preset: str | None = None,
    template: str | None = None,
    mtu: int | None = None,
) -> Iterator[str]:
    for event in adapter.awg2_iter_install_stream(
        mode,
        preset=preset,
        template=template,
        mtu=mtu,
    ):
        yield f"data: {json.dumps(event, default=str)}\n\n"


def _ha_sync_awg2_from_active(db: Session) -> dict[str, Any]:
    """Sync AWG2 HA push (used by backup overlays / tests). Prefer enqueue in HTTP handlers."""
    try:
        node = get_active_node(db)
        return run_ha_awg2_sync(db, primary_node_id=node.id)
    except Exception as exc:  # noqa: BLE001
        return {"attempted": True, "errors": [{"node_name": None, "error": str(exc)}]}


def _enqueue_ha_awg2_from_active(db: Session, *, username: str | None = None) -> dict[str, Any]:
    """Queue HA AWG2 sync; returns ha payload with optional task_id (never raises)."""
    try:
        node = get_active_node(db)
        task = enqueue_ha_awg2_sync(primary_node_id=node.id, created_by_username=username)
        if task is None:
            return {"attempted": False, "errors": [], "queued": False}
        return {"attempted": True, "errors": [], "queued": True, "task_id": task.id}
    except Exception as exc:  # noqa: BLE001
        return {"attempted": True, "errors": [{"node_name": None, "error": str(exc)}], "queued": False}


def _map_awg2_exc(exc: Exception) -> HTTPException:
    if isinstance(exc, Awg2NotInstalledError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, Awg2ClientNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.get("/health")
def awg2_health(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    node = get_active_node(db)
    data = get_active_adapter(db).get_awg2_health()
    return {**data, **_node_meta(node)}


@router.get("/status")
def awg2_status(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    node = get_active_node(db)
    try:
        data = get_active_adapter(db).get_awg2_status()
    except Awg2NotInstalledError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return {**data, **_node_meta(node)}


@router.post("/clients/routes/refresh")
def awg2_refresh_client_routes(
    payload: Awg2RoutesRefresh,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    node = get_active_node(db)
    if not getattr(node, "is_local", False):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Обновление маршрутов AWG2 доступно только на локальном узле",
        )
    try:
        result = get_active_adapter(db).awg2_refresh_client_routes(dry_run=payload.dry_run)
    except Exception as exc:  # noqa: BLE001
        raise _map_awg2_exc(exc) from exc
    ha = None if payload.dry_run else _enqueue_ha_awg2_from_active(db, username=admin.username)
    return {**result, **_node_meta(node), "ha": ha}


@router.post("/backup")
def awg2_backup(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    try:
        data = get_active_adapter(db).export_awg2_backup()
    except Exception as exc:  # noqa: BLE001
        raise _map_awg2_exc(exc) from exc
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/gzip",
        headers={"Content-Disposition": 'attachment; filename="az-awg2-backup.tar.gz"'},
    )


@router.post("/restore")
def awg2_restore(
    archive: UploadFile = File(...),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    node = get_active_node(db)
    try:
        runtime = get_active_adapter(db).restore_awg2_backup(
            archive.file.read(),
            archive.filename or "az-awg2-backup.tar.gz",
        )
    except Exception as exc:  # noqa: BLE001
        raise _map_awg2_exc(exc) from exc
    if runtime.get("success") is False:
        errors = runtime.get("errors") or []
        detail = "; ".join(
            str(entry.get("stderr") or entry.get("error") or entry)
            for entry in errors
        ) or "AZ-AWG2 runtime apply failed"
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail)
    ha = _enqueue_ha_awg2_from_active(db, username=admin.username)
    return {
        "message": "AZ-AWG2 восстановлен из бэкапа",
        "runtime": runtime,
        "ha": ha,
        **_node_meta(node),
    }


@router.get("/obfuscation")
def get_obfuscation(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    node = get_active_node(db)
    try:
        data = get_active_adapter(db).get_awg2_obfuscation()
    except Exception as exc:  # noqa: BLE001
        raise _map_awg2_exc(exc) from exc
    return {**data, **_node_meta(node)}


@router.post("/obfuscation/regenerate")
def regenerate_obfuscation(
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    node = get_active_node(db)
    try:
        result = get_active_adapter(db).awg2_obfuscation_regenerate()
    except Exception as exc:  # noqa: BLE001
        raise _map_awg2_exc(exc) from exc
    ha = _enqueue_ha_awg2_from_active(db, username=admin.username)
    return {**result, **_node_meta(node), "ha": ha, "reimport_required": True}


@router.post("/obfuscation/apply")
def apply_obfuscation(
    payload: Awg2ObfuscationApply,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    node = get_active_node(db)
    try:
        result = get_active_adapter(db).awg2_obfuscation_apply(**payload.model_dump())
    except Exception as exc:  # noqa: BLE001
        raise _map_awg2_exc(exc) from exc
    ha = _enqueue_ha_awg2_from_active(db, username=admin.username)
    return {**result, **_node_meta(node), "ha": ha, "reimport_required": True}


@router.get("/install/stream")
async def awg2_install_stream(
    request: Request,
    ticket: str = Query(..., description="One-time ticket from POST /api/stream-ticket"),
    mode: str = Query(..., pattern="^(install|update)$"),
    preset: str | None = Query(None),
    template: str | None = Query(None),
    mtu: int | None = Query(None),
):
    db = SessionLocal()
    try:
        admin_from_stream_ticket(db, ticket, "awg2_install")
    finally:
        db.close()

    async def event_generator():
        db = SessionLocal()
        try:
            adapter = get_active_adapter(db)
            chunks = iterate_in_thread(
                _iter_awg2_install_sse(
                    adapter,
                    mode,
                    preset=preset,
                    template=template,
                    mtu=mtu,
                )
            )
            try:
                async for chunk in chunks:
                    if await request.is_disconnected():
                        break
                    yield chunk
            finally:
                await chunks.aclose()
        except Exception as exc:
            yield f"data: {json.dumps({'event': 'error', 'detail': str(exc)}, default=str)}\n\n"
        finally:
            db.close()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
