"""Node Sync Group API — HA failover pairs."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.config import get_settings
from app.database import get_db
from app.models import NodeSyncGroup, SyncStatus, User, UserNodeAssignment
from app.schemas import (
    MessageResponse,
    NodeSyncGroupCreate,
    NodeSyncGroupResponse,
    NodeSyncGroupStatusResponse,
    NodeSyncGroupUpdate,
    NodeSyncPushFullResponse,
    NodeSyncVerifyResponse,
    normalize_sync_mode,
)
from app.services.action_log import log_action
from app.services.antizapret_settings import shared_domain_conflicts_with_panel_domain
from app.services.background_tasks import background_task_service
from app.services.env_file import EnvFileService
from app.services.feature_guards import module_disabled_message
from app.services.feature_toggles import is_nodes_enabled
from app.services.ip_restriction import ip_restriction_service
from app.services.node_sync.groups import (
    AWAITING_FIRST_SYNC_TEXT,
    apply_group_fields,
    awaits_first_sync,
    effective_openvpn_domain,
    effective_wireguard_domain,
    format_shared_domains_label,
    group_to_dict,
    is_auto_sync_enabled,
    optional_wireguard_domain,
    parse_replica_node_ids,
    raise_if_preflight_errors,
    reset_sync_group_verify_state,
    validate_sync_group_payload,
)
from app.services.node_sync.dissolve import clear_shadow_links_for_group, dissolve_sync_group
from app.services.node_sync.group_status import mark_group_sync_failed, try_claim_pending
from app.services.node_sync.manual_link import link_primary_configs_to_group
from app.services.node_sync.client_sync import ha_group_subject_key, replica_sync_in_progress
from app.services.node_sync.primary_switch import carry_client_data_to_new_primary
from app.services.node_sync.replica_apply import RETRY_SETTINGS_TASK, make_retry_settings_callable
from app.services.node_sync.setup import make_group_setup_callable
from app.services.node_sync.shadow_link import link_shadow_configs_for_group
from app.services.node_sync.shared_domain import make_shared_domain_callable
from app.services.node_sync.verify import verify_sync_group
from app.services.user_provisioning import move_user_node_assignments

_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
settings = get_settings()

router = APIRouter(prefix="/nodes/sync-groups", tags=["node-sync"])


def _require_nodes_module(db: Session) -> None:
    if not is_nodes_enabled(db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=module_disabled_message("nodes"),
        )


def _remote_addr(request: Request | None) -> str | None:
    if request is None:
        return None
    return ip_restriction_service.get_client_ip(request)


def _log_group_action(
    db: Session,
    *,
    action: str,
    admin: User | None,
    details: str,
    request: Request | None = None,
) -> None:
    if admin is None or not settings.audit_log_enabled:
        return
    log_action(
        db,
        action=action,
        user_id=getattr(admin, "id", None),
        username=getattr(admin, "username", None),
        remote_addr=_remote_addr(request),
        details=details,
    )


def _to_response(group: NodeSyncGroup, db: Session) -> NodeSyncGroupResponse:
    data = group_to_dict(group, db)
    if data.get("last_verify_result") is not None:
        try:
            NodeSyncVerifyResponse.model_validate(data["last_verify_result"])
        except ValidationError:
            # A stored payload from an older panel must not break the whole HA page.
            data["last_verify_result"] = None
    return NodeSyncGroupResponse(**data)


def _reject_shared_domains_panel_conflict(*domains: str | None) -> None:
    panel_domain = EnvFileService(_ENV_FILE).get_env_value("DOMAIN", "")
    for domain in domains:
        if domain is None:
            continue
        conflict = shared_domain_conflicts_with_panel_domain(domain, panel_domain)
        if conflict:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=conflict)


def _normalize_wireguard_domain(raw: str | None) -> str | None:
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


def _is_bare_host(value: str) -> bool:
    host = value.strip()
    if not host or len(host) > 253 or host.startswith(".") or host.endswith(".") or ".." in host:
        return False
    if any(ch.isspace() for ch in host) or any(ch in host for ch in "/:@?#"):
        return False
    return all(label and not label.startswith("-") and not label.endswith("-") for label in host.split("."))


def _validate_shared_domain_input(value: str | None, *, previous: str | None = None) -> None:
    """Shared domain goes to OPENVPN_HOST/WIREGUARD_HOST on every node of the group.

    A copied browser URL (`https://host/`) produced client configs with a broken remote.
    A value already stored as-is stays editable — otherwise a dirty legacy group could
    never be renamed again.
    """
    if value is None:
        return
    stripped = value.strip()
    if previous is not None and stripped == previous.strip():
        return
    if not _is_bare_host(stripped):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Домен должен быть именем хоста или IPv4 без схемы, порта и пути "
                "(например ovpn.example.com или 10.0.0.5)"
            ),
        )


def _sync_mode_or_400(raw: str) -> str:
    try:
        return normalize_sync_mode(raw)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _reject_if_awaiting_first_sync(group: NodeSyncGroup) -> None:
    if awaits_first_sync(group):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=AWAITING_FIRST_SYNC_TEXT)


def _reject_if_changes_on_the_way(group: NodeSyncGroup) -> None:
    """The queued task would read the new primary and wipe the client it was started for."""
    if replica_sync_in_progress(group.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Изменения ещё передаются на реплики, повторите через минуту",
        )


def _reject_if_pending(group: NodeSyncGroup) -> None:
    if group.sync_status == SyncStatus.pending:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Идёт синхронизация, повторите после её окончания",
        )


def _move_active_off_group_replicas(db: Session, group: NodeSyncGroup) -> None:
    """An active VPN node can never be a replica: switch it to the group primary."""
    from app.services.node_manager import get_active_node_id, set_active_node_id

    active_id = get_active_node_id(db)
    replica_ids = set(parse_replica_node_ids(group.replica_node_ids))
    if active_id is not None and active_id in replica_ids and active_id != group.primary_node_id:
        set_active_node_id(db, group.primary_node_id)
        db.commit()


def _enqueue_pending_group_task(
    db: Session,
    group: NodeSyncGroup,
    *,
    admin: User,
    task_type: str,
    task_callable_factory,
    queued_message: str,
    accepted_message: str,
) -> NodeSyncPushFullResponse:
    try:
        task = background_task_service.enqueue_background_task(
            task_type,
            task_callable_factory(group.id),
            created_by_username=admin.username,
            queued_message=queued_message,
        )
    except Exception as exc:  # noqa: BLE001 - never leave the group pending without a task
        mark_group_sync_failed(
            db, group.id, f"Не удалось поставить синхронизацию в очередь: {exc}"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Не удалось поставить синхронизацию в очередь: {exc}",
        ) from exc
    group.last_sync_task_id = task.id
    db.commit()
    payload = background_task_service.build_accepted_payload(task, accepted_message)
    return NodeSyncPushFullResponse(
        task_id=task.id,
        group_id=group.id,
        message=payload["message"],
        queued=payload["queued"],
        status_url=payload["status_url"],
    )


@router.get("", response_model=list[NodeSyncGroupResponse])
def list_sync_groups(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    _require_nodes_module(db)
    groups = db.query(NodeSyncGroup).order_by(NodeSyncGroup.name).all()
    return [_to_response(group, db) for group in groups]


@router.post("", response_model=NodeSyncGroupResponse, status_code=status.HTTP_201_CREATED)
def create_sync_group(
    payload: NodeSyncGroupCreate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    _require_nodes_module(db)
    openvpn_domain = payload.shared_domain.strip()
    wireguard_domain = _normalize_wireguard_domain(payload.shared_domain_wireguard)
    _validate_shared_domain_input(openvpn_domain)
    _validate_shared_domain_input(wireguard_domain)
    errors = validate_sync_group_payload(
        db,
        primary_node_id=payload.primary_node_id,
        replica_node_ids=payload.replica_node_ids,
    )
    raise_if_preflight_errors(errors)
    _reject_shared_domains_panel_conflict(openvpn_domain, wireguard_domain or openvpn_domain)
    group = NodeSyncGroup(
        name=payload.name.strip(),
        shared_domain=openvpn_domain,
        shared_domain_wireguard=wireguard_domain or openvpn_domain,
        primary_node_id=payload.primary_node_id,
        replica_node_ids=json.dumps(sorted(set(payload.replica_node_ids))),
        sync_mode=_sync_mode_or_400(payload.sync_mode or "manual_full"),
        sync_status=SyncStatus.unknown,
        awaiting_first_sync=True,
    )
    db.add(group)
    db.commit()
    db.refresh(group)
    _move_active_off_group_replicas(db, group)
    link_primary_configs_to_group(db, group)
    _log_group_action(
        db,
        action="node_sync_group_create",
        admin=admin,
        details=(
            f"group_id={group.id}, name={group.name}, primary_node_id={group.primary_node_id}, "
            f"replica_node_ids={group.replica_node_ids}"
        ),
        request=request,
    )
    return _to_response(group, db)


@router.get("/{group_id}", response_model=NodeSyncGroupResponse)
def get_sync_group(
    group_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_nodes_module(db)
    group = db.get(NodeSyncGroup, group_id)
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Группа синхронизации не найдена")
    return _to_response(group, db)


@router.put("/{group_id}", response_model=NodeSyncGroupResponse)
def update_sync_group(
    group_id: int,
    payload: NodeSyncGroupUpdate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    _require_nodes_module(db)
    group = db.get(NodeSyncGroup, group_id)
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Группа синхронизации не найдена")
    _reject_if_pending(group)

    primary_id = payload.primary_node_id if payload.primary_node_id is not None else group.primary_node_id
    replica_ids = payload.replica_node_ids
    if replica_ids is None:
        replica_ids = parse_replica_node_ids(group.replica_node_ids)

    if payload.shared_domain is not None:
        _validate_shared_domain_input(payload.shared_domain, previous=group.shared_domain)
    if payload.shared_domain_wireguard is not None:
        _validate_shared_domain_input(
            _normalize_wireguard_domain(payload.shared_domain_wireguard),
            previous=group.shared_domain_wireguard,
        )

    errors = validate_sync_group_payload(
        db,
        primary_node_id=primary_id,
        replica_node_ids=replica_ids,
        exclude_group_id=group.id,
        existing_group=group,
    )
    raise_if_preflight_errors(errors)
    if payload.shared_domain is not None:
        _reject_shared_domains_panel_conflict(payload.shared_domain)
    if payload.shared_domain_wireguard is not None:
        wg = _normalize_wireguard_domain(payload.shared_domain_wireguard)
        ovpn = (
            payload.shared_domain.strip()
            if payload.shared_domain is not None
            else effective_openvpn_domain(group)
        )
        _reject_shared_domains_panel_conflict(wg or ovpn)

    previous_sync_mode = group.sync_mode
    old_primary_id = group.primary_node_id
    old_replica_ids = set(parse_replica_node_ids(group.replica_node_ids))
    new_replica_ids = set(replica_ids)
    membership_changed = primary_id != group.primary_node_id or sorted(new_replica_ids) != sorted(
        old_replica_ids
    )
    new_sync_mode = None if payload.sync_mode is None else _sync_mode_or_400(payload.sync_mode)
    old_openvpn_domain = effective_openvpn_domain(group)
    old_wireguard_domain = effective_wireguard_domain(group)
    new_openvpn_domain = (
        payload.shared_domain.strip() if payload.shared_domain is not None else old_openvpn_domain
    )
    if payload.shared_domain_wireguard is not None:
        new_wg_override = _normalize_wireguard_domain(payload.shared_domain_wireguard)
    else:
        new_wg_override = optional_wireguard_domain(group)
    new_wireguard_domain = new_wg_override or new_openvpn_domain
    domain_changed = (
        new_openvpn_domain != old_openvpn_domain or new_wireguard_domain != old_wireguard_domain
    )
    new_mode_value = new_sync_mode if new_sync_mode is not None else group.sync_mode
    mode_changed = new_mode_value.strip().lower() != previous_sync_mode.strip().lower()

    if membership_changed or mode_changed:
        _reject_if_changes_on_the_way(group)
    if membership_changed:
        if (
            primary_id != old_primary_id
            and primary_id in old_replica_ids
            and not awaits_first_sync(group)
        ):
            carry_client_data_to_new_primary(db, old_primary_id, primary_id)
        dissolve_sync_group(db, group)
        group.awaiting_first_sync = True
    apply_group_fields(
        group,
        name=payload.name,
        shared_domain=payload.shared_domain,
        shared_domain_wireguard=payload.shared_domain_wireguard,
        primary_node_id=payload.primary_node_id,
        replica_node_ids=payload.replica_node_ids,
        sync_mode=new_sync_mode,
    )
    if membership_changed or domain_changed or mode_changed:
        reset_sync_group_verify_state(group)
    db.commit()
    db.refresh(group)
    _move_active_off_group_replicas(db, group)
    if membership_changed:
        link_primary_configs_to_group(db, group)
        # Primary swap: assignments on old primary → new primary.
        if primary_id != old_primary_id:
            user_ids = [
                row[0]
                for row in db.query(UserNodeAssignment.user_id).filter_by(
                    node_id=old_primary_id
                ).all()
            ]
            for user_id in user_ids:
                move_user_node_assignments(db, user_id, old_primary_id, primary_id)
        # Standalone (or other) node joined as replica → move its assignments to primary.
        for node_id in new_replica_ids - old_replica_ids:
            if node_id == primary_id:
                continue
            user_ids = [
                row[0]
                for row in db.query(UserNodeAssignment.user_id).filter_by(node_id=node_id).all()
            ]
            for user_id in user_ids:
                move_user_node_assignments(db, user_id, node_id, primary_id)
        db.commit()
        _log_group_action(
            db,
            action="node_sync_group_update",
            admin=admin,
            details=(
                f"group_id={group.id}, name={group.name}, primary_node_id={group.primary_node_id}, "
                f"replica_node_ids={group.replica_node_ids}, sync_mode={group.sync_mode}"
            ),
            request=request,
        )
        return _to_response(group, db)
    new_mode = group.sync_mode.strip().lower()
    prev_mode = previous_sync_mode.strip().lower()
    if prev_mode == "auto" and new_mode == "manual_full":
        clear_shadow_links_for_group(db, group)
        db.commit()
    if is_auto_sync_enabled(group) and prev_mode != "auto":
        link_shadow_configs_for_group(db, group)
        db.commit()
    _log_group_action(
        db,
        action="node_sync_group_update",
        admin=admin,
        details=(
            f"group_id={group.id}, name={group.name}, primary_node_id={group.primary_node_id}, "
            f"replica_node_ids={group.replica_node_ids}, sync_mode={group.sync_mode}"
        ),
        request=request,
    )
    return _to_response(group, db)


@router.delete("/{group_id}", response_model=MessageResponse)
def delete_sync_group(
    group_id: int,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    _require_nodes_module(db)
    group = db.get(NodeSyncGroup, group_id)
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Группа синхронизации не найдена")
    _reject_if_pending(group)
    _reject_if_changes_on_the_way(group)
    details = (
        f"group_id={group.id}, name={group.name}, primary_node_id={group.primary_node_id}, "
        f"replica_node_ids={group.replica_node_ids}"
    )
    dissolve_sync_group(db, group)
    db.delete(group)
    db.commit()
    _log_group_action(
        db,
        action="node_sync_group_delete",
        admin=admin,
        details=details,
        request=request,
    )
    return MessageResponse(
        message=(
            "Группа расформирована: файлы на каждом сервере сохранены. Ключи клиентов на узлах одинаковые: "
            "удаление или блокировка на одном узле больше не действует на другом"
        )
    )


@router.get("/{group_id}/status", response_model=NodeSyncGroupStatusResponse)
def sync_group_status(
    group_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    _require_nodes_module(db)
    group = db.get(NodeSyncGroup, group_id)
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Группа синхронизации не найдена")

    progress_percent = None
    progress_stage = None
    if group.last_sync_task_id and group.sync_status == SyncStatus.pending:
        task = background_task_service.get_task(group.last_sync_task_id)
        if task:
            progress_percent = task.progress_percent
            progress_stage = task.progress_stage

    return NodeSyncGroupStatusResponse(
        group_id=group.id,
        sync_status=group.sync_status,
        last_sync_at=group.last_sync_at,
        last_verify_at=group.last_verify_at,
        last_sync_task_id=group.last_sync_task_id,
        last_sync_error=group.last_sync_error,
        progress_percent=progress_percent,
        progress_stage=progress_stage,
    )


@router.post(
    "/{group_id}/setup",
    response_model=NodeSyncPushFullResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def setup_sync_group(
    group_id: int,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    """One-shot HA bring-up: shared domain → full push to replicas → verify (single task)."""
    _require_nodes_module(db)
    group = db.get(NodeSyncGroup, group_id)
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Группа синхронизации не найдена")
    if group.sync_status == SyncStatus.pending:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "Синхронизация уже выполняется",
                "last_sync_task_id": group.last_sync_task_id,
            },
        )

    errors = validate_sync_group_payload(
        db,
        primary_node_id=group.primary_node_id,
        replica_node_ids=parse_replica_node_ids(group.replica_node_ids),
        exclude_group_id=group.id,
    )
    raise_if_preflight_errors(errors)

    if not try_claim_pending(db, group.id):
        db.rollback()
        pending_task_id = (
            db.query(NodeSyncGroup.last_sync_task_id)
            .filter(NodeSyncGroup.id == group.id)
            .scalar()
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "Синхронизация уже выполняется",
                "last_sync_task_id": pending_task_id,
            },
        )

    response = _enqueue_pending_group_task(
        db,
        group,
        admin=admin,
        task_type="node_sync_setup",
        task_callable_factory=make_group_setup_callable,
        queued_message="Настройка HA-группы поставлена в очередь",
        accepted_message="Настройка HA запущена в фоне (домен → полная синхронизация → проверка)",
    )
    _log_group_action(
        db,
        action="node_sync_group_setup",
        admin=admin,
        details=f"task_id={response.task_id}, group_id={group.id}, name={group.name}",
        request=request,
    )
    return response


@router.post(
    "/{group_id}/apply-shared-domain",
    response_model=NodeSyncPushFullResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def apply_shared_domain_endpoint(
    group_id: int,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    """Write shared_domain → OPENVPN_HOST/WIREGUARD_HOST on all members, then doall.sh + client.sh 7."""
    _require_nodes_module(db)
    group = db.get(NodeSyncGroup, group_id)
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Группа синхронизации не найдена")
    if group.sync_status == SyncStatus.pending:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "Синхронизация уже выполняется",
                "last_sync_task_id": group.last_sync_task_id,
            },
        )

    errors = validate_sync_group_payload(
        db,
        primary_node_id=group.primary_node_id,
        replica_node_ids=parse_replica_node_ids(group.replica_node_ids),
        exclude_group_id=group.id,
    )
    raise_if_preflight_errors(errors)
    _reject_if_awaiting_first_sync(group)
    _reject_shared_domains_panel_conflict(
        effective_openvpn_domain(group),
        effective_wireguard_domain(group),
    )

    if not try_claim_pending(db, group.id):
        db.rollback()
        pending_task_id = (
            db.query(NodeSyncGroup.last_sync_task_id)
            .filter(NodeSyncGroup.id == group.id)
            .scalar()
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "Синхронизация уже выполняется",
                "last_sync_task_id": pending_task_id,
            },
        )

    response = _enqueue_pending_group_task(
        db,
        group,
        admin=admin,
        task_type="node_sync_shared_domain",
        task_callable_factory=make_shared_domain_callable,
        queued_message="Применение общего домена поставлено в очередь",
        accepted_message="Применение общего домена запущено в фоне",
    )
    _log_group_action(
        db,
        action="node_sync_group_apply_shared_domain",
        admin=admin,
        details=(
            f"task_id={response.task_id}, group_id={group.id}, name={group.name}, "
            f"domains={format_shared_domains_label(group)}"
        ),
        request=request,
    )
    return response


@router.post("/{group_id}/verify", response_model=NodeSyncVerifyResponse)
def verify_sync_group_endpoint(
    group_id: int,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    _require_nodes_module(db)
    group = db.get(NodeSyncGroup, group_id)
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Группа синхронизации не найдена")
    result = NodeSyncVerifyResponse(**verify_sync_group(db, group))
    offline = [replica.node_id for replica in result.replicas if not replica.online]
    differences = sum(len(replica.mismatches) for replica in result.replicas if replica.online)
    _log_group_action(
        db,
        action="node_sync_group_verify",
        admin=admin,
        details=(
            f"outcome={'ok' if result.ready else 'error'}, group_id={group.id}, name={group.name}, "
            f"offline={offline}, differences={differences}"
        ),
        request=request,
    )
    return result


@router.post(
    "/{group_id}/retry-settings",
    response_model=NodeSyncPushFullResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_replica_settings_endpoint(
    group_id: int,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    """Send the settings that did not reach the replicas once more, then verify."""
    _require_nodes_module(db)
    group = db.get(NodeSyncGroup, group_id)
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Группа синхронизации не найдена")
    _reject_if_pending(group)
    _reject_if_awaiting_first_sync(group)
    subject_key = ha_group_subject_key(group.id)
    task = background_task_service.find_active_task(RETRY_SETTINGS_TASK, subject_key=subject_key)
    if task is None:
        task = background_task_service.enqueue_background_task(
            RETRY_SETTINGS_TASK,
            make_retry_settings_callable(group.id),
            created_by_username=admin.username,
            queued_message="Повтор настроек на репликах поставлен в очередь",
            subject_key=subject_key,
        )
        _log_group_action(
            db,
            action="node_sync_group_retry_settings",
            admin=admin,
            details=f"task_id={task.id}, group_id={group.id}, name={group.name}",
            request=request,
        )
    payload = background_task_service.build_accepted_payload(task, "Отправляем настройки на реплики")
    return NodeSyncPushFullResponse(
        task_id=task.id,
        group_id=group.id,
        message=payload["message"],
        queued=payload["queued"],
        status_url=payload["status_url"],
    )
