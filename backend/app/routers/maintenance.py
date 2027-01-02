import logging
from typing import Literal

from pydantic import BaseModel

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import get_db
from app.models import User
from app.schemas import GeoIpStatusResponse, MessageResponse, ServiceRestartRequest, VpnUpdateRequest
from app.services import admin_maintenance_operations, geoip_updates
from app.services.admin_action_context import actor_from_request, audit_admin_action

# Shared setting helpers (canonical location: app.services.app_setting_store)
from app.services.app_setting_store import _get_setting, _set_setting

# Re-exports for telegram bot handlers / tests that still import from this module
from app.routers.settings_reboot import cancel_server_reboot, schedule_server_reboot
from app.routers.settings_telegram import (
    _admin_notify_settings_response,
    _send_test_message_to_recipients,
    _telegram_settings_response,
    register_telegram_webhook,
    test_admin_notify,
    test_telegram,
    unregister_telegram_webhook,
    update_admin_notify_settings,
    update_telegram_settings,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["maintenance"])


@router.post("/settings/run-doall", status_code=status.HTTP_202_ACCEPTED)
def run_doall(
    request: Request = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    payload: VpnUpdateRequest | None = None,
):
    return admin_maintenance_operations.run_doall(db, actor_from_request(admin, request), payload)


@router.post("/settings/restart-service", response_model=MessageResponse)
def restart_service(
    payload: ServiceRestartRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return admin_maintenance_operations.restart_service(
        db, payload, actor_from_request(admin, request)
    )


@router.post("/maintenance/chat-attachments/purge", response_model=MessageResponse)
def purge_chat_attachments(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Убрать ссылки на фото из переписок и очистить кэш превью.

    Сами картинки лежат в Telegram: на сервере хранится только file_id, байты
    скачиваются на просмотр и живут в памяти не дольше минуты.
    """
    from app.models import UserMessage
    from app.services.request_receipt_preview import clear_preview_cache

    cleared = (
        db.query(UserMessage)
        .filter(UserMessage.attachment_file_id.isnot(None))
        .update({UserMessage.attachment_file_id: None}, synchronize_session=False)
    )
    db.commit()
    cached = clear_preview_cache()
    audit_admin_action(
        db,
        actor_from_request(admin, request),
        "settings_chat_attachments_purge",
        f"messages={cleared}",
    )
    logger.info(
        "chat attachments purged by %s: %s messages, %s cached previews",
        admin.username,
        cleared,
        cached,
    )
    return MessageResponse(message=f"Удалено фото из переписок: {cleared}")


@router.get("/maintenance/geoip-status", response_model=GeoIpStatusResponse)
def geoip_status(_: User = Depends(require_admin)):
    from app.services.ip_geo import get_geoip_status

    return get_geoip_status()


class GeoIpSchedule(BaseModel):
    period: Literal[0, 1, 7, 30]


class GeoIpUpdateState(GeoIpSchedule):
    incoming: str
    next_check: int | None
    last_check: int | None
    result: str | None
    failed: bool = False
    available: bool = False


@router.get("/maintenance/geoip-updates", response_model=GeoIpUpdateState)
def geoip_updates_status(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return geoip_updates.schedule(db)


@router.put("/maintenance/geoip-updates", response_model=GeoIpUpdateState)
def geoip_updates_schedule(
    body: GeoIpSchedule, request: Request,
    db: Session = Depends(get_db), admin: User = Depends(require_admin),
):
    return geoip_updates.change_schedule(db, actor_from_request(admin, request), body.period)


@router.post("/maintenance/geoip-updates/{operation}", response_model=GeoIpUpdateState)
def check_geoip_updates(
    operation: Literal["check", "apply"], request: Request,
    db: Session = Depends(get_db), admin: User = Depends(require_admin),
):
    actor = actor_from_request(admin, request)
    db.rollback()
    return geoip_updates.check(db, actor, operation == "apply")


# Backward-compatible public names for bot handlers / older imports.
__all__ = [
    "router",
    "_get_setting",
    "_set_setting",
    "run_doall",
    "restart_service",
    "cancel_server_reboot",
    "schedule_server_reboot",
    "_admin_notify_settings_response",
    "_send_test_message_to_recipients",
    "_telegram_settings_response",
    "update_admin_notify_settings",
    "test_admin_notify",
    "update_telegram_settings",
    "test_telegram",
    "register_telegram_webhook",
    "unregister_telegram_webhook",
    "geoip_status",
]
