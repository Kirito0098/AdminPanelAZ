"""Access control for FastAPI OpenAPI /docs, /redoc, /openapi.json."""

from __future__ import annotations

import ipaddress

from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session


from app.auth import get_active_user_from_access_token
from app.config import get_settings
from app.database import SessionLocal
from app.models import UserRole
from app.services.ip_restriction import ip_restriction_service


def _ip_matches_allowlist(client_ip: str, entries: list[str]) -> bool:
    if not entries:
        return False
    try:
        addr = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    for entry in entries:
        entry = (entry or "").strip()
        if not entry:
            continue
        try:
            if "/" in entry:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return True
            elif addr == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def _is_admin_token(token: str, db: Session) -> bool:
    user = get_active_user_from_access_token(db, token)
    return bool(
        user
        and user.role == UserRole.admin
        and not getattr(user, "must_change_password", False)
    )


def has_admin_bearer(request: Request) -> bool:
    auth_header = (request.headers.get("authorization") or "").strip()
    if not auth_header.lower().startswith("bearer "):
        return False
    token = auth_header[7:].strip()
    if not token:
        return False
    db = SessionLocal()
    try:
        return _is_admin_token(token, db)
    finally:
        db.close()


def assert_openapi_docs_access(request: Request) -> None:
    """Raise HTTPException when OpenAPI docs must not be served."""
    settings = get_settings()
    if not settings.openapi_docs_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    client_ip = ip_restriction_service.get_client_ip(request)
    if _ip_matches_allowlist(client_ip, settings.openapi_docs_allowed_ip_list):
        return

    if has_admin_bearer(request):
        return

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="OpenAPI documentation requires admin JWT or allowed IP",
        headers={"WWW-Authenticate": "Bearer"},
    )
