from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.auth import get_current_user
from app.services.ip_restriction import ip_restriction_service
from app.services.public_download_rate_limit import public_download_rate_limit_service

LEGACY_UI_GONE_DETAIL = (
    "Интерфейс панели устарел: обновите страницу (Ctrl+F5). "
    "QR-коды убраны в версии 2.27.0, скачивайте профиль кнопкой «Скачать»."
)

configs_router = APIRouter(prefix="/configs", tags=["legacy"], dependencies=[Depends(get_current_user)])
public_router = APIRouter(prefix="/public", tags=["legacy"])


def _gone() -> HTTPException:
    return HTTPException(status_code=status.HTTP_410_GONE, detail=LEGACY_UI_GONE_DETAIL)


@configs_router.get("/{config_id}/download", include_in_schema=False)
@configs_router.get("/{config_id}/qr", include_in_schema=False)
def legacy_config_file_gone(config_id: int):
    raise _gone()


@public_router.get("/qr-download/{token}", include_in_schema=False)
@public_router.post("/qr-download/{token}", include_in_schema=False)
def legacy_public_qr_download_gone(token: str, request: Request):
    public_download_rate_limit_service.consume(ip_restriction_service.get_client_ip(request))
    raise _gone()
