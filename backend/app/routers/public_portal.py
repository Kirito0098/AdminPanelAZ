"""Public client portal meta + raw profile download (no auth, Host = portal_domain)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import User
from app.services.action_log import log_action
from app.services.bulk_user_nodes_notify import clear_portal_banner
from app.services.client_portal import (
    assert_portal_action_origin,
    assert_portal_host,
    build_public_portal_payload,
    get_valid_portal_token,
    redeem_public_portal_code,
    read_portal_profile,
)
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.file_download import attachment_response
from app.services.ip_restriction import ip_restriction_service
from app.services.portal_redeem_lockout import portal_redeem_lockout_service
from app.services.public_download_rate_limit import public_download_rate_limit_service
from app.services.unlock_codes import public_redeem_warnings

router = APIRouter(prefix="/public/portal", tags=["public-portal"])
settings = get_settings()


def _audit_scope(row) -> str:
    if getattr(row, "kind", "") == "client" and getattr(row, "client_row", None) is not None:
        return f"kind=client node_id={row.client_row.node_id} client_name={row.client_row.client_name}"
    if getattr(row, "kind", "") == "user" and getattr(row, "user_row", None) is not None:
        return f"kind=user user_id={row.user_row.user_id}"
    return f"kind={getattr(row, 'kind', '')}"


def _require_portal_enabled() -> None:
    service = get_feature_service()
    if not service.is_enabled("client_portal"):
        raise HTTPException(status_code=403, detail=module_disabled_message("client_portal"))


class PublicPortalRedeemRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)


@router.get("/{token}")
def portal_meta(token: str, request: Request, db: Session = Depends(get_db)):
    _require_portal_enabled()
    assert_portal_host(db, request.headers.get("host"))
    client_ip = ip_restriction_service.get_client_ip(request)
    public_download_rate_limit_service.consume(client_ip)
    row = get_valid_portal_token(db, token)
    return build_public_portal_payload(db, row)


@router.get("/{token}/download")
def portal_download(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
    path: str | None = None,
    file_id: str | None = None,
    node_id: int | None = None,
    client_name: str | None = None,
):
    _require_portal_enabled()
    assert_portal_host(db, request.headers.get("host"))
    client_ip = ip_restriction_service.get_client_ip(request)
    public_download_rate_limit_service.consume(client_ip)
    row = get_valid_portal_token(db, token)
    filename, content = read_portal_profile(
        db,
        row,
        path,
        file_id=file_id,
        node_id=node_id,
        client_name=client_name,
    )
    if settings.audit_log_enabled:
        log_action(
            db,
            action="config_download",
            username="public",
            remote_addr=client_ip,
            details=f"{_audit_scope(row)} file={filename}",
        )
    return attachment_response(content, filename)


@router.post("/{token}/banner/dismiss", status_code=status.HTTP_204_NO_CONTENT)
def portal_banner_dismiss(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Скрыть баннер портала (уведомление о массовой операции с серверами)."""
    _require_portal_enabled()
    assert_portal_host(db, request.headers.get("host"))
    assert_portal_action_origin(request)
    client_ip = ip_restriction_service.get_client_ip(request)
    public_download_rate_limit_service.consume(client_ip)
    row = get_valid_portal_token(db, token)
    if row.kind != "user" or row.user_row is None:
        raise HTTPException(status_code=404, detail="Баннер недоступен")
    user = db.get(User, row.user_row.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    clear_portal_banner(db, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{token}/redeem")
def portal_redeem(
    token: str,
    payload: PublicPortalRedeemRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    assert_portal_host(db, request.headers.get("host"))
    assert_portal_action_origin(request)
    client_ip = ip_restriction_service.get_client_ip(request)
    public_download_rate_limit_service.consume(client_ip)
    _require_portal_enabled()
    if not get_feature_service().is_enabled("unlock_codes"):
        raise HTTPException(status_code=403, detail=module_disabled_message("unlock_codes"))
    row = get_valid_portal_token(db, token)
    portal_redeem_lockout_service.check(token)
    try:
        result = redeem_public_portal_code(db, row, code=payload.code)
    except ValueError as exc:
        portal_redeem_lockout_service.record_failure(token)
        if settings.audit_log_enabled:
            log_action(
                db,
                action="portal_unlock_redeem",
                username="public",
                remote_addr=client_ip,
                details=f"{_audit_scope(row)} result=error",
            )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    portal_redeem_lockout_service.record_success(token)
    if settings.audit_log_enabled:
        log_action(
            db,
            action="portal_unlock_redeem",
            username="public",
            remote_addr=client_ip,
            details=f"{_audit_scope(row)} result=ok grant_days={result.get('grant_days')}",
        )
    response = {
        "ok": True,
        "grant_days": result["grant_days"],
        "protocols_applied": result["protocols_applied"],
        "access_until_by_protocol": result.get("access_until_by_protocol") or {},
        "access_until": result.get("access_until"),
    }
    raw_warnings = result.get("warnings") or []
    warnings = public_redeem_warnings(raw_warnings)
    if warnings:
        response["warnings"] = warnings
        if settings.audit_log_enabled:
            protocols = ",".join(str(protocol) for protocol in (result.get("protocols_applied") or []))
            log_action(
                db,
                action="portal_unlock_redeem_warning",
                username="public",
                remote_addr=client_ip,
                details=f"{_audit_scope(row)} warnings={len(raw_warnings)} protocols={protocols}",
            )
    return response
