"""Mini App: собственная ссылка клиентского портала (без админа).

Абонент получает/перевыпускает ссылку со всеми своими профилями. Срока у неё нет.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_tg_mini_user
from app.database import get_db
from app.models import User, UserPortalToken, UserRole
from app.services.client_portal import (
    _active_user_token,
    get_or_create_user_portal_token,
    portal_page_url,
    resolve_portal_base_url,
    rotate_user_portal_token,
)
from app.services.feature_guards import get_feature_service, module_disabled_message

router = APIRouter()


def _require_portal(db: Session, user: User) -> None:
    if not get_feature_service().is_enabled("client_portal"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=module_disabled_message("client_portal"),
        )
    if not resolve_portal_base_url(db):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "portal_not_ready",
                "message": (
                    "Задайте поддомен и настройте публикацию в разделе «Абоненты → Портал и коды»."
                    if user.role == UserRole.admin
                    else "Клиентский портал пока недоступен. Обратитесь к администратору."
                ),
            },
        )


def _payload(db: Session, row: UserPortalToken | None) -> dict:
    return {
        "exists": row is not None,
        "url": portal_page_url(db, row.token) if row is not None else None,
        "created_at": row.created_at.isoformat() if row is not None and row.created_at else None,
    }


@router.get("/me/portal-link")
def get_my_portal_link(
    user: User = Depends(get_tg_mini_user), db: Session = Depends(get_db)
) -> dict:
    _require_portal(db, user)
    return _payload(db, _active_user_token(db, user_id=user.id))


@router.post("/me/portal-link")
def create_my_portal_link(
    user: User = Depends(get_tg_mini_user), db: Session = Depends(get_db)
) -> dict:
    _require_portal(db, user)
    return _payload(db, get_or_create_user_portal_token(db, user_id=user.id))


@router.post("/me/portal-link/rotate")
def rotate_my_portal_link(
    user: User = Depends(get_tg_mini_user), db: Session = Depends(get_db)
) -> dict:
    _require_portal(db, user)
    return _payload(db, rotate_user_portal_token(db, user_id=user.id))
