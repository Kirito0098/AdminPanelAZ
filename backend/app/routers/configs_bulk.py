from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.config import get_settings
from app.database import get_db
from app.models import User
from app.schemas import BulkConfigOpQueuedResponse, BulkConfigOpRequest
from app.services.action_log import log_action
from app.services.background_tasks import background_task_service
from app.services.bulk_config_ops import enqueue_bulk_config_op
from app.services.ip_restriction import ip_restriction_service
from app.services.node_sync.groups import require_ha_primary_for_client_ops
from app.services.panel_paths import api_prefix

router = APIRouter(prefix="/configs/bulk", tags=["configs"])


@router.post("", response_model=BulkConfigOpQueuedResponse, status_code=status.HTTP_202_ACCEPTED)
def bulk_config_operation(
    payload: BulkConfigOpRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    request: Request = None,
):
    if not payload.config_ids and not payload.tag_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Укажите config_ids или tag_ids",
        )
    require_ha_primary_for_client_ops(db)
    try:
        task_id = enqueue_bulk_config_op(
            db,
            operation=payload.operation,
            config_ids=payload.config_ids,
            tag_ids=payload.tag_ids,
            block_days=payload.block_days if payload.block_days is not None else 7,
            renew_cert_days=payload.renew_cert_days if payload.renew_cert_days is not None else 3650,
            owner_id=payload.owner_id,
            actor=admin,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    log_action(
        db,
        action="config_bulk_op",
        user_id=admin.id,
        username=admin.username,
        remote_addr=ip_restriction_service.get_client_ip(request) if request is not None else None,
        details=(
            f"operation={payload.operation}, "
            f"configs={','.join(str(item) for item in payload.config_ids)}, "
            f"tags={','.join(str(item) for item in payload.tag_ids)}, task={task_id}"
        ),
    )
    return BulkConfigOpQueuedResponse(
        task_id=task_id,
        status_url=f"{api_prefix(get_settings())}/tasks/{task_id}",
    )
