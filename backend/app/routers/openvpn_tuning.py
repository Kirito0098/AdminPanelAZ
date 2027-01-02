"""OpenVPN server tuning (duplicate-cn, detailed logs) and the install-state snapshot."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import get_db
from app.models import Node, User
from app.schemas import (
    OpenVpnDcoUpdate,
    OpenVpnMtuUpdate,
    OpenVpnPatchUpdate,
    OpenVpnProtocolsUpdate,
    OpenVpnTuningStateOut,
    OpenVpnTuningUpdate,
)
from app.services.action_log import log_action
from app.services import openvpn_comparison
from app.services.node_adapter import NodeAdapter
from app.services.node_manager import get_active_node, get_adapter_for_node
from app.services.node_sync.groups import (
    find_sync_group_for_primary,
    get_replica_nodes,
    is_auto_sync_enabled,
    require_ha_primary_for_config_ops,
)
from app.services.node_sync.replica_apply import enqueue_replica_apply, setup_tuning_updates

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/openvpn-tuning", tags=["openvpn-tuning"])


def _proxy_node_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Выберите VPN-узел: у прокси-узла нет OpenVPN",
    )


def _tuning_target(db: Session, *, write: bool) -> tuple[Node, int, NodeAdapter]:
    """Без заголовка выбора узла повторное чтение после сетевого вызова может вернуть другой сервер."""
    node = get_active_node(db)
    if write:
        require_ha_primary_for_config_ops(db, node=node)
    node_id = node.id
    adapter = get_adapter_for_node(node)
    db.commit()
    return node, node_id, adapter


def _write_setup_tuning(adapter, duplicate: bool, logs: bool) -> list[str]:
    """Best-effort: без записи setup следующий setup.sh вернёт значения по умолчанию."""
    try:
        adapter.update_antizapret_settings(setup_tuning_updates(duplicate, logs))
    except Exception as exc:  # noqa: BLE001 — конфиги уже изменены, это только страховка на переустановку
        logger.warning("openvpn tuning: setup keys not written: %s", exc)
        return [
            "Ключи OPENVPN_DUPLICATE / OPENVPN_LOG в setup не записаны — "
            "повторный setup.sh вернёт свои значения"
        ]
    return []


def _store_tuning_intent(db: Session, duplicate: bool, logs: bool, *, node: Node | None = None) -> None:
    """Запомнить выбор панели на исходном узле и репликах HA."""
    active = node if node is not None else get_active_node(db)
    active.openvpn_duplicate_cn = bool(duplicate)
    active.openvpn_detailed_logs = bool(logs)
    group = find_sync_group_for_primary(db, active.id)
    if group is not None and is_auto_sync_enabled(group):
        for replica in get_replica_nodes(db, group):
            replica.openvpn_duplicate_cn = bool(duplicate)
            replica.openvpn_detailed_logs = bool(logs)
    db.commit()


def _intent_fields(node, state: dict) -> dict:
    duplicate_desired = node.openvpn_duplicate_cn
    logs_desired = node.openvpn_detailed_logs
    in_sync = True
    if duplicate_desired is not None:
        in_sync = in_sync and state.get("duplicate_cn") == ("on" if duplicate_desired else "off")
    if logs_desired is not None:
        in_sync = in_sync and state.get("logs") == ("on" if logs_desired else "off")
    return {
        "duplicate_cn_desired": duplicate_desired,
        "logs_desired": logs_desired,
        "in_sync": in_sync,
    }


def _tuning_response(
    db: Session,
    state: dict,
    *,
    ha_task_id: str | None = None,
    node: Node | None = None,
) -> OpenVpnTuningStateOut:
    if node is None:
        node = get_active_node(db)
    intent = _intent_fields(node, state)
    warnings = list(state.get("warnings") or [])
    if not intent["in_sync"]:
        warnings.append(
            "Выбор панели расходится с конфигом на узле. Нажмите «Вернуть выбор панели»: "
            "конфиг будет перезаписан, службы OpenVPN перезапустятся."
        )
    return OpenVpnTuningStateOut(
        **{**state, **intent, "restore_needed": not intent["in_sync"], "warnings": warnings, "ha_task_id": ha_task_id}
    )


@router.get("", response_model=OpenVpnTuningStateOut)
def get_openvpn_tuning(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    node, node_id, adapter = _tuning_target(db, write=False)
    try:
        state = adapter.get_openvpn_tuning()
    except NotImplementedError as exc:
        raise _proxy_node_error() from exc
    openvpn_comparison.observe(db, node_id, state)
    return _tuning_response(db, state, node=node)


@router.put("", response_model=OpenVpnTuningStateOut)
def apply_openvpn_tuning(
    payload: OpenVpnTuningUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    node, node_id, adapter = _tuning_target(db, write=True)
    try:
        result = adapter.apply_openvpn_tuning(duplicate=payload.duplicate, logs=payload.logs)
    except NotImplementedError as exc:
        raise _proxy_node_error() from exc

    result["warnings"] = [
        *(result.get("warnings") or []),
        *_write_setup_tuning(adapter, payload.duplicate, payload.logs),
    ]
    replica_task_id = _enqueue_replica_apply(
        db,
        "openvpn_tuning",
        {"duplicate": payload.duplicate, "logs": payload.logs},
        current_user.username,
        node_id=node_id,
    )
    _store_tuning_intent(db, payload.duplicate, payload.logs, node=node)
    log_action(
        db,
        action="openvpn_tuning",
        user_id=current_user.id,
        username=current_user.username,
        details=(
            f"duplicate={payload.duplicate};logs={payload.logs};"
            f"restarted={','.join(result.get('restarted') or [])}"
        ),
    )
    return _tuning_response(db, result, ha_task_id=replica_task_id, node=node)


def _enqueue_replica_apply(
    db: Session, operation: str, params: dict, username: str | None, *, node_id: int | None = None
) -> str | None:
    """Реплики обходятся фоновой задачей: реплика за файрволом не держит HTTP-запрос."""
    if node_id is None:
        node_id = get_active_node(db).id
    return enqueue_replica_apply(db, node_id, operation, params, created_by_username=username)


@router.get("/comparison")
def comparison(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return openvpn_comparison.comparison(db)


@router.put("/snapshot")
def snapshot(
    payload: openvpn_comparison.SnapshotAction, db: Session = Depends(get_db), user: User = Depends(require_admin)
):
    return openvpn_comparison.restore(db, user, payload)


@router.put("/mtu", response_model=OpenVpnTuningStateOut)
def apply_mtu(
    payload: OpenVpnMtuUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    node, node_id, adapter = _tuning_target(db, write=True)
    try:
        openvpn_comparison.before_change(db, node_id, adapter)
        result = adapter.apply_mtu(
            openvpn_mtu=payload.openvpn, wireguard_mtu=payload.wireguard
        )
    except NotImplementedError as exc:
        raise _proxy_node_error() from exc

    replica_task_id = _enqueue_replica_apply(
        db,
        "openvpn_mtu",
        {"openvpn_mtu": payload.openvpn, "wireguard_mtu": payload.wireguard},
        current_user.username,
        node_id=node_id,
    )
    openvpn_comparison.remember(db, node_id, {"mtu_openvpn": payload.openvpn, "mtu_wireguard": payload.wireguard})
    log_action(
        db,
        action="openvpn_mtu",
        user_id=current_user.id,
        username=current_user.username,
        details=(
            f"openvpn={payload.openvpn or '—'};wireguard={payload.wireguard or '—'};"
            f"restarted={','.join(result.get('restarted') or [])}"
        ),
    )
    return _tuning_response(db, result, ha_task_id=replica_task_id, node=node)


@router.put("/dco", response_model=OpenVpnTuningStateOut)
def apply_dco(
    payload: OpenVpnDcoUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    node, node_id, adapter = _tuning_target(db, write=True)
    try:
        openvpn_comparison.before_change(db, node_id, adapter)
        result = adapter.apply_dco(payload.enabled)
    except NotImplementedError as exc:
        raise _proxy_node_error() from exc

    replica_task_id = _enqueue_replica_apply(
        db, "openvpn_dco", {"enabled": payload.enabled}, current_user.username, node_id=node_id
    )
    openvpn_comparison.remember(db, node_id, {"dco": "on" if payload.enabled else "off"})
    log_action(
        db,
        action="openvpn_dco",
        user_id=current_user.id,
        username=current_user.username,
        details=f"enabled={payload.enabled};restarted={','.join(result.get('restarted') or [])}",
    )
    return _tuning_response(db, result, ha_task_id=replica_task_id, node=node)


@router.put("/protocols", response_model=OpenVpnTuningStateOut)
def apply_protocols(
    payload: OpenVpnProtocolsUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    node, node_id, adapter = _tuning_target(db, write=True)
    try:
        result = adapter.apply_protocols(payload.units)
    except NotImplementedError as exc:
        raise _proxy_node_error() from exc

    replica_task_id = _enqueue_replica_apply(
        db, "openvpn_protocols", {"units": payload.units}, current_user.username, node_id=node_id
    )
    log_action(
        db,
        action="openvpn_protocols",
        user_id=current_user.id,
        username=current_user.username,
        details=";".join(f"{unit}={enabled}" for unit, enabled in payload.units.items()),
    )
    return _tuning_response(db, result, ha_task_id=replica_task_id, node=node)


@router.post("/patch", response_model=OpenVpnTuningStateOut)
def apply_openvpn_patch(
    payload: OpenVpnPatchUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    node, node_id, adapter = _tuning_target(db, write=True)
    try:
        result = adapter.apply_openvpn_patch(payload.algorithm)
    except NotImplementedError as exc:
        raise _proxy_node_error() from exc

    replica_task_id = _enqueue_replica_apply(
        db, "openvpn_patch", {"algorithm": payload.algorithm}, current_user.username, node_id=node_id
    )
    log_action(
        db,
        action="openvpn_patch",
        user_id=current_user.id,
        username=current_user.username,
        details=f"algorithm={payload.algorithm}",
    )
    return _tuning_response(db, result, ha_task_id=replica_task_id, node=node)
