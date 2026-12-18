from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import get_db
from app.models import Node, User
from app.schemas import (
    ServerRebootPendingItem,
    ServerRebootPendingResponse,
    ServerRebootRequest,
    ServerRebootScheduleResponse,
)
from app.services import admin_maintenance_operations
from app.services.admin_action_context import actor_from_request
from app.services.admin_notify import admin_notify_service
from app.services.node_manager import get_adapter_for_node
from app.services.server_reboot import list_pending

router = APIRouter(tags=["maintenance"])


def _pending_reboot_item(pending, *, warning: str | None = None) -> ServerRebootScheduleResponse:
    return admin_maintenance_operations._pending_reboot_item(pending, warning=warning)


@router.post("/settings/reboot", response_model=ServerRebootScheduleResponse)
def schedule_server_reboot(
    payload: ServerRebootRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return admin_maintenance_operations.schedule_server_reboot(
        db,
        payload,
        actor_from_request(admin, request),
        get_adapter_fn=get_adapter_for_node,
    )


@router.get("/settings/reboot/pending", response_model=ServerRebootPendingResponse)
def list_server_reboots_pending(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    items = []
    for pending in list_pending():
        node = db.query(Node).filter(Node.id == pending.node_id).first()
        warning = admin_maintenance_operations._reboot_node_warning(node) if node else None
        items.append(admin_maintenance_operations._pending_reboot_item(pending, warning=warning))
    return ServerRebootPendingResponse(items=items)


@router.post("/settings/reboot/{reboot_id}/cancel", response_model=ServerRebootPendingItem)
def cancel_server_reboot(
    reboot_id: str,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return admin_maintenance_operations.cancel_server_reboot(
        db, reboot_id, actor_from_request(admin, request)
    )
