"""AZ-AWG2 (AmneziaWG 2.0 parallel layer) admin API."""

from __future__ import annotations

import asyncio
import io
import json
import logging
from collections.abc import Iterator
from time import monotonic
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import SessionLocal, get_db
from app.models import User
from app.schemas import Awg2ObfuscationApply, Awg2RoutesRefresh
from app.services.action_log import log_action
from app.services.awg2_traffic import hourly_traffic
from app.services.feature_guards import get_feature_service
from app.services.async_iter import iterate_in_thread
from app.services.awg2 import Awg2ClientNotFoundError, Awg2NotInstalledError
from app.services.config_apply_queue import enqueue_ha_awg2_sync
from app.services.ip_restriction import ip_restriction_service
from app.services.node_manager import get_active_adapter, get_active_node
from app.services.node_sync.groups import require_ha_primary_for_config_ops
from app.services.stream_ticket import (
    admin_from_stream_ticket,
    stream_access_allowed,
    stream_ticket_context,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/awg2", tags=["awg2"])
MAX_AWG2_RESTORE_BYTES = 200 * 1024 * 1024


def _read_limited_archive(archive: UploadFile, limit: int) -> bytes:
    limit_mb = max(1, limit // (1024 * 1024))
    size = getattr(archive, "size", None)
    if size is not None and int(size) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"Размер архива превышает {limit_mb} МБ",
        )
    archive.file.seek(0)
    data = archive.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"Размер архива превышает {limit_mb} МБ",
        )
    return data


def _node_meta(node) -> dict:
    return {"node_id": node.id, "node_name": node.name, "node_host": node.host}


def _install_event_outcome(event: Any) -> tuple[str, str] | None:
    """Audit outcome and whether the operation continues; EOF alone proves neither."""
    if not isinstance(event, dict):
        return None
    if event.get("event") == "error":
        # The remote adapter attaches a link error code when it loses contact with the agent.
        return "error", "unknown" if event.get("code") else "false"
    if event.get("event") != "done":
        return None
    # Accept either result field alone, but never let a positive flag mask a failing exit code.
    success = event.get("success")
    rc = event.get("return_code")
    valid_code = isinstance(rc, int) and not isinstance(rc, bool)
    if success is False or (valid_code and rc != 0):
        return "error", "false"
    if ("success" in event and success is not True) or ("return_code" in event and not valid_code):
        return "unknown", "unknown"
    return ("completed", "false") if success is True or valid_code else ("unknown", "unknown")


def _iter_awg2_install_sse(
    adapter,
    mode: str,
    *,
    preset: str | None = None,
    template: str | None = None,
    mtu: int | None = None,
    az_port: int | None = None,
    vpn_port: int | None = None,
) -> Iterator[tuple[str, tuple[str, str] | None]]:
    for event in adapter.awg2_iter_install_stream(
        mode,
        az_port=az_port,
        vpn_port=vpn_port,
        preset=preset,
        template=template,
        mtu=mtu,
    ):
        yield f"data: {json.dumps(event, default=str)}\n\n", _install_event_outcome(event)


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
    # Ошибки узла уже типизированы node_link_errors (502/503/504/401 + {code,message,hint}).
    if isinstance(exc, HTTPException):
        return exc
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


@router.get("/traffic")
def awg2_traffic(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    if not get_feature_service().is_enabled("traffic_sync"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Сбор трафика отключён")
    return hourly_traffic(db, get_active_node(db).id)


@router.post("/clients/routes/refresh")
def awg2_refresh_client_routes(
    payload: Awg2RoutesRefresh,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    request: Request = None,
):
    node = get_active_node(db)
    if not payload.dry_run:
        require_ha_primary_for_config_ops(db, node=node)
    try:
        result = get_active_adapter(db).awg2_refresh_client_routes(dry_run=payload.dry_run)
    except Exception as exc:  # noqa: BLE001
        raise _map_awg2_exc(exc) from exc
    ha = None if payload.dry_run else _enqueue_ha_awg2_from_active(db, username=admin.username)
    if not payload.dry_run:
        summary = result.get("summary") if isinstance(result, dict) else None
        summary = summary if isinstance(summary, dict) else {}
        log_action(
            db,
            action="awg2_routes_refresh",
            user_id=getattr(admin, "id", None),
            username=getattr(admin, "username", None),
            remote_addr=ip_restriction_service.get_client_ip(request) if request is not None else None,
            details=(
                f"node_id={node.id};updated={summary.get('updated', 0)};"
                f"total={summary.get('total', 0)};failed={summary.get('failed', 0)};"
                f"ha_queued={bool(isinstance(ha, dict) and ha.get('queued'))}"
            ),
        )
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
    request: Request = None,
):
    node = get_active_node(db)
    require_ha_primary_for_config_ops(db, node=node)
    content = _read_limited_archive(archive, MAX_AWG2_RESTORE_BYTES)
    try:
        runtime = get_active_adapter(db).restore_awg2_backup(
            content,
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
    log_action(
        db,
        action="awg2_restore",
        user_id=getattr(admin, "id", None),
        username=getattr(admin, "username", None),
        remote_addr=ip_restriction_service.get_client_ip(request) if request is not None else None,
        details=f"node_id={node.id};bytes={len(content)};ha_queued={bool(ha.get('queued'))}",
    )
    return {
        "message": "AZ-AWG2 восстановлен из бэкапа",
        "runtime": runtime,
        "ha": ha,
        **_node_meta(node),
    }


def _refuse_obfuscation_change() -> None:
    # shortcut: awg-obfuscation без путей к *-awg.conf меняет профили, но не сервер, и гасит обычный
    # WireGuard; открыть, когда Awg2Service передаст пути и сверит конфиг сервера после запуска.
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            "Смена обфускации AWG 2.0 временно закрыта: сервер остался бы со старыми параметрами, "
            "и клиенты AWG 2.0 отключились бы. Ничего не изменено"
        ),
    )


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
    request: Request = None,
):
    node = get_active_node(db)
    require_ha_primary_for_config_ops(db, node=node)
    _refuse_obfuscation_change()
    try:
        result = get_active_adapter(db).awg2_obfuscation_regenerate()
    except Exception as exc:  # noqa: BLE001
        raise _map_awg2_exc(exc) from exc
    ha = _enqueue_ha_awg2_from_active(db, username=admin.username)
    log_action(
        db,
        action="awg2_obfuscation_regenerate",
        user_id=getattr(admin, "id", None),
        username=getattr(admin, "username", None),
        remote_addr=ip_restriction_service.get_client_ip(request) if request is not None else None,
        details=(
            f"node_id={node.id};preset={result.get('preset') or '—'};"
            f"template={result.get('template') or '—'};fp={result.get('fp') or '—'};"
            f"ha_queued={bool(ha.get('queued'))}"
        ),
    )
    return {**result, **_node_meta(node), "ha": ha, "reimport_required": True}


@router.post("/obfuscation/apply")
def apply_obfuscation(
    payload: Awg2ObfuscationApply,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    request: Request = None,
):
    node = get_active_node(db)
    require_ha_primary_for_config_ops(db, node=node)
    _refuse_obfuscation_change()
    try:
        result = get_active_adapter(db).awg2_obfuscation_apply(**payload.model_dump())
    except Exception as exc:  # noqa: BLE001
        raise _map_awg2_exc(exc) from exc
    ha = _enqueue_ha_awg2_from_active(db, username=admin.username)
    log_action(
        db,
        action="awg2_obfuscation_apply",
        user_id=getattr(admin, "id", None),
        username=getattr(admin, "username", None),
        remote_addr=ip_restriction_service.get_client_ip(request) if request is not None else None,
        details=(
            f"node_id={node.id};preset={payload.preset};template={payload.template};"
            f"fp={payload.fp or '—'};mtu={payload.mtu if payload.mtu is not None else '—'};"
            f"host={payload.host or '—'};ha_queued={bool(ha.get('queued'))}"
        ),
    )
    return {**result, **_node_meta(node), "ha": ha, "reimport_required": True}


@router.get("/install/stream")
def awg2_install_stream(
    request: Request,
    ticket: str = Query(..., description="One-time ticket from POST /api/stream-ticket"),
    mode: str = Query(..., pattern="^(install|update)$"),
    preset: str | None = Query(None),
    template: str | None = Query(None),
    mtu: int | None = Query(None),
    az_port: int | None = None,
    vpn_port: int | None = None,
    expected_node_id: int | None = None,
):
    db = SessionLocal()
    try:
        stream_admin = admin_from_stream_ticket(db, ticket, "awg2_install")
        stream_ctx = stream_ticket_context(stream_admin)
        stream_user_id = getattr(stream_admin, "id", None)
        stream_username = getattr(stream_admin, "username", None)
        node = get_active_node(db)
        require_ha_primary_for_config_ops(db, node=node)
        node_id = node.id
        if expected_node_id is not None and node_id != expected_node_id:
            raise HTTPException(status_code=409, detail="Выбран другой узел. Обновите данные AWG 2.0")
        adapter = get_active_adapter(db)
        remote_addr = (
            ip_restriction_service.get_client_ip(request) if request is not None else None
        )
        log_action(
            db,
            action="awg2_install",
            user_id=getattr(stream_admin, "id", None),
            username=getattr(stream_admin, "username", None),
            remote_addr=remote_addr,
            details=(
                f"mode={mode};node_id={node_id};preset={preset or '—'};"
                f"az_port={az_port};vpn_port={vpn_port};"
                f"template={template or '—'};mtu={mtu if mtu is not None else '—'}"
            ),
        )
    finally:
        db.close()

    def _stream_access_ok() -> bool:
        check_db = SessionLocal()
        try:
            return stream_access_allowed(check_db, stream_ctx, require_admin=True)
        finally:
            check_db.close()

    def _log_stream_complete(outcome: str, continues: str) -> None:
        log_db = SessionLocal()
        try:
            log_action(
                log_db,
                action="awg2_install_complete",
                user_id=stream_user_id,
                username=stream_username,
                remote_addr=remote_addr,
                details=(
                    f"mode={mode};node_id={node_id};outcome={outcome};"
                    f"operation_continues={continues}"
                ),
            )
        except Exception as exc:  # noqa: BLE001 — журнал не должен ломать закрытие потока
            logger.warning("awg2 install: completion log failed: %s", exc)
        finally:
            log_db.close()

    async def event_generator():
        last_auth_check = 0.0
        outcome, continues = "cancelled", "true"
        try:
            chunks = iterate_in_thread(
                _iter_awg2_install_sse(
                    adapter,
                    mode,
                    az_port=az_port,
                    vpn_port=vpn_port,
                    preset=preset,
                    template=template,
                    mtu=mtu,
                )
            )
            try:
                async for chunk, result in chunks:
                    if await request.is_disconnected():
                        break
                    if stream_ctx is not None and monotonic() - last_auth_check >= 5.0:
                        last_auth_check = monotonic()
                        if not await asyncio.to_thread(_stream_access_ok):
                            outcome, continues = "access_revoked", "true"
                            break
                    # The client may close the stream immediately after receiving the terminal frame.
                    if result is not None and outcome != "error":
                        outcome, continues = result
                    yield chunk
                else:
                    if outcome == "cancelled":
                        outcome, continues = "unknown", "unknown"
            finally:
                await chunks.aclose()
        except Exception as exc:
            outcome, continues = "error", "unknown"
            yield f"data: {json.dumps({'event': 'error', 'detail': str(exc)}, default=str)}\n\n"
        finally:
            _log_stream_complete(outcome, continues)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
