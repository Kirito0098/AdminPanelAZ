"""Bulk config operations via background tasks."""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import Node, User, VpnConfig, VpnType
from app.schemas import BulkConfigSelection, BulkConfigTarget
from app.services.access_policy import policy_service_for_node, reapply_wireguard_blocks
from app.services.admin_notify import admin_notify_service
from app.services.background_tasks import background_task_service
from app.services.config_ownership import hand_over_client
from app.services.config_provisioning import deprovision_config
from app.services.config_tags import resolve_config_ids_by_tags
from app.services.node_manager import get_active_node, get_adapter_for_node
from app.services.node_sync.client_sync import (
    enqueue_maybe_replicate_cert_renew,
)
from app.services.node_sync.policy_sync import maybe_replicate_policy_op
from app.services.node_sync.groups import require_ha_primary_for_client_ops
from app.services.openvpn_cert import refresh_config_cert_expiry, revoke_superseded_client_certs
from app.services.openvpn_profile_repair import finalize_openvpn_profiles_after_add
from app.services.profile_delivery import load_node_remote_hosts

logger = logging.getLogger(__name__)

_BULK_POLICY_OPS = {
    "block_temp": "block_temp",
    "block_perm": "block_permanent",
    "unblock": "unblock",
}


def _maybe_replicate_bulk_policy(
    db: Session,
    *,
    node_id: int,
    config: VpnConfig,
    operation: str,
    block_days: int,
    actor_username: str,
) -> None:
    policy_op = _BULK_POLICY_OPS.get(operation)
    if policy_op is None:
        return
    kwargs: dict[str, Any] = {"actor": actor_username}
    if operation == "block_temp":
        kwargs["days"] = block_days
    maybe_replicate_policy_op(
        db,
        node_id=node_id,
        client_name=config.client_name,
        vpn_type=config.vpn_type,
        op=policy_op,
        **kwargs,
    )


_BULK_DELETE_NAMES_SHOWN = 10


def _notify_bulk_delete(node_id: int, names: list[str], *, actor_username: str) -> None:
    """Одно уведомление на всю операцию вместо сообщения о каждом клиенте."""
    target = ", ".join(names[:_BULK_DELETE_NAMES_SHOWN])
    if len(names) > _BULK_DELETE_NAMES_SHOWN:
        target += f" и ещё {len(names) - _BULK_DELETE_NAMES_SHOWN}"
    if len(names) > 1:
        target = f"{len(names)} шт.: {target}"
    db = SessionLocal()
    try:
        node = db.get(Node, node_id)
        admin_notify_service.send_config_delete(
            db,
            actor_username=actor_username,
            target_name=target,
            target_type="",
            node_id=node_id,
            node_name=node.name if node is not None else None,
        )
    except Exception as exc:  # noqa: BLE001 - клиенты уже удалены, сбой уведомления не меняет итог
        logger.warning("bulk delete notification failed: %s", exc)
    finally:
        db.close()


def _selection_matches(
    db: Session, node_id: int, targets: list[BulkConfigTarget], *, whole_clients: bool,
) -> bool:
    query = db.query(VpnConfig).filter(VpnConfig.node_id == node_id, VpnConfig.ha_primary_config_id.is_(None))
    if whole_clients:
        query = query.filter(func.lower(VpnConfig.client_name).in_({t.client_name.lower() for t in targets}))
    else:
        query = query.filter(VpnConfig.id.in_([t.id for t in targets]))
    return {BulkConfigTarget.model_validate(config) for config in query.populate_existing()} == set(targets)


def _run_single_op(
    *,
    operation: str,
    config_id: int,
    node_id: int,
    block_days: int,
    renew_cert_days: int,
    owner_id: int | None,
    actor_username: str,
    expected: list[BulkConfigTarget] | None = None,
) -> dict[str, Any]:
    db = SessionLocal()
    dispatched = False
    try:
        config = (
            db.query(VpnConfig)
            .filter(VpnConfig.id == config_id, VpnConfig.node_id == node_id)
            .first()
        )
        if not config:
            return {"config_id": config_id, "ok": False, "error": "Профиль не найден", "retryable": False}
        if expected and not _selection_matches(db, node_id, expected, whole_clients=operation == "change_owner"):
            return {"config_id": config_id, "ok": False, "error": "Выбор устарел", "retryable": False}
        node = db.get(Node, node_id)
        if node is None:
            return {"config_id": config_id, "ok": False, "error": "узел конфигурации не найден"}

        name = config.client_name

        if operation == "change_owner":
            if owner_id is None:
                return {"config_id": config_id, "ok": False, "error": "owner_id required"}
            owner = db.query(User).filter(User.id == owner_id).first()
            if not owner:
                return {"config_id": config_id, "ok": False, "error": "владелец не найден"}
            dispatched = True
            hand_over_client(db, config=config, new_owner=owner, actor=actor_username)
            return {"config_id": config_id, "client_name": name, "ok": True}

        adapter = get_adapter_for_node(node)

        if operation in _BULK_POLICY_OPS:
            svc = policy_service_for_node(db, node, adapter=adapter)
            dispatched = True
            if operation == "block_temp":
                if config.vpn_type == VpnType.openvpn:
                    svc.openvpn_temp_block(name, block_days, actor=actor_username)
                elif config.vpn_type == VpnType.amneziawg2:
                    svc.awg2_temp_block(name, block_days, actor=actor_username)
                else:
                    svc.wg_temp_block(name, block_days, actor=actor_username)
            elif operation == "block_perm":
                if config.vpn_type == VpnType.openvpn:
                    svc.openvpn_permanent_block(name, actor=actor_username)
                elif config.vpn_type == VpnType.amneziawg2:
                    svc.awg2_permanent_block(name, actor=actor_username)
                else:
                    svc.wg_permanent_block(name, actor=actor_username)
            else:
                if config.vpn_type == VpnType.openvpn:
                    svc.openvpn_unblock(name, actor=actor_username)
                elif config.vpn_type == VpnType.amneziawg2:
                    svc.awg2_unblock(name, actor=actor_username)
                else:
                    svc.wg_unblock(name, actor=actor_username)
            _maybe_replicate_bulk_policy(
                db,
                node_id=node_id,
                config=config,
                operation=operation,
                block_days=block_days,
                actor_username=actor_username,
            )
        elif operation == "renew_cert":
            if config.vpn_type != VpnType.openvpn:
                return {"config_id": config_id, "ok": False, "error": "not openvpn"}
            dispatched = True
            adapter.add_openvpn_client(name, renew_cert_days)
            finalize_openvpn_profiles_after_add(
                adapter,
                client_names=[name],
                hosts=load_node_remote_hosts(db, node_id),
            )
            config.cert_expire_days = renew_cert_days
            refresh_config_cert_expiry(config, adapter)
            db.commit()
            # Before replication: HA replicas copy the primary PKI, CRL included.
            renew_warning = revoke_superseded_client_certs(adapter, name)
            enqueue_maybe_replicate_cert_renew(
                db,
                node_id=node_id,
                primary_config=config,
                cert_expire_days=renew_cert_days,
                created_by_username=actor_username,
            )
            if renew_warning:
                return {"config_id": config_id, "client_name": name, "ok": True, "warning": renew_warning}
        elif operation == "delete":
            dispatched = True
            deprovision_config(
                db,
                config=config,
                actor_username=actor_username,
                notify=False,
                reapply_blocks=False,
            )
        else:
            return {"config_id": config_id, "ok": False, "error": f"unknown op {operation}"}

        return {"config_id": config_id, "client_name": name, "ok": True}
    except Exception as exc:  # noqa: BLE001 - один отказ не останавливает остальные профили
        db.rollback()
        logger.exception("Bulk op failed for config %s: %s", config_id, exc)
        # A local rollback cannot undo a write already sent to a node or committed by hand_over_client.
        return {"config_id": config_id, "ok": False, "error": str(exc), "retryable": not dispatched}
    finally:
        db.close()


def _reapply_blocks_after_bulk(node_id: int) -> None:
    """One re-block per operation: deleting WireGuard clients returns blocked peers to the interface."""
    db = SessionLocal()
    try:
        node = db.get(Node, node_id)
        if node is not None:
            reapply_wireguard_blocks(db, node, get_adapter_for_node(node))
    except Exception as exc:  # noqa: BLE001 - the operation itself is done; the periodic policy sync retries
        logger.warning("WireGuard blocks were not re-applied on node %s: %s", node_id, exc)
    finally:
        db.close()


def run_bulk_config_op(
    *,
    operation: str,
    config_ids: list[int],
    tag_ids: list[int],
    node_id: int,
    block_days: int,
    renew_cert_days: int,
    owner_id: int | None,
    actor_username: str,
    expected: BulkConfigSelection | None = None,
    progress_updater: Callable[[int, str, str | None], None] | None = None,
) -> dict[str, Any]:
    db = SessionLocal()
    try:
        targets = resolve_config_ids_by_tags(db, node_id, tag_ids, base_config_ids=config_ids)
    finally:
        db.close()

    if not targets:
        return {
            "message": "Нет конфигураций для обработки",
            "output": json.dumps({"succeeded": [], "failed": [], "operation": operation}, ensure_ascii=False),
        }

    total = len(targets)
    max_workers = max(1, int(get_settings().bulk_config_op_max_workers))
    succeeded: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    done = 0
    # hand_over_client applies every protocol of a name in one transaction. Do not race
    # several workers or report a later protocol as stale because the first one moved it.
    groups: dict[int | str, list[int]] = {}
    versions = {t.id: t for t in expected.targets} if expected else {}
    for cid in targets:
        key = versions[cid].client_name.lower() if expected and operation == "change_owner" else cid
        groups.setdefault(key, []).append(cid)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(
                _run_single_op,
                operation=operation,
                config_id=ids[0],
                expected=[versions[cid] for cid in ids] if expected else None,
                node_id=node_id,
                block_days=block_days,
                renew_cert_days=renew_cert_days,
                owner_id=owner_id,
                actor_username=actor_username,
            ): ids
            for ids in groups.values()
        }
        for future in as_completed(futures):
            ids = futures[future]
            try:
                result = future.result()
            except Exception as exc:  # noqa: BLE001 - исход этой группы неизвестен
                result = {"ok": False, "error": str(exc), "retryable": False}
            done += len(ids)
            rows = succeeded if result.get("ok") else failed
            for cid in ids:
                row = {**result, "config_id": cid}
                if expected:
                    row["client_name"] = versions[cid].client_name
                rows.append(row)
            if progress_updater:
                label = result.get("client_name") or str(ids[0])
                pct = int(done * 100 / total)
                progress_updater(pct, f"{label} ({done}/{total})")

    if operation == "delete":
        _reapply_blocks_after_bulk(node_id)
        deleted = sorted(str(item["client_name"]) for item in succeeded)
        if deleted:
            _notify_bulk_delete(node_id, deleted, actor_username=actor_username)

    summary = {
        "operation": operation,
        "node_id": node_id,
        "total": total,
        "succeeded": succeeded,
        "failed": failed,
    }
    msg = f"Обработано {len(succeeded)}/{total}, ошибок: {len(failed)}"
    warnings = [result["warning"] for result in succeeded if result.get("warning")]
    if warnings:
        msg += f"; предупреждений: {len(warnings)} ({warnings[0]})"
    return {
        "message": msg,
        "output": json.dumps(summary, ensure_ascii=False),
    }


def enqueue_bulk_config_op(
    db: Session,
    *,
    operation: str,
    config_ids: list[int],
    tag_ids: list[int],
    block_days: int,
    renew_cert_days: int,
    owner_id: int | None,
    actor: User,
    expected: BulkConfigSelection | None = None,
) -> str:
    node = get_active_node(db)
    require_ha_primary_for_client_ops(db, node=node)
    targets = resolve_config_ids_by_tags(db, node.id, tag_ids, base_config_ids=config_ids)
    if expected is not None and (
        expected.node_id != node.id
        or tag_ids
        or sorted(t.id for t in expected.targets) != sorted(targets)
        or not _selection_matches(db, node.id, expected.targets, whole_clients=operation == "change_owner")
    ):
        raise HTTPException(409, "Узел или состав профилей изменился. Обновите список и подтвердите выбор заново.")
    if not targets:
        raise ValueError("Нет конфигураций для обработки")

    if operation == "change_owner" and owner_id is None:
        raise ValueError("Для смены владельца укажите owner_id")

    op_labels = {
        "block_temp": "Массовая временная блокировка",
        "block_perm": "Массовая постоянная блокировка",
        "unblock": "Массовая разблокировка",
        "delete": "Массовое удаление",
        "renew_cert": "Массовое продление сертификатов",
        "change_owner": "Массовая смена владельца",
    }

    # The task outlives the request session, so it must not touch ORM objects.
    node_id = node.id
    actor_username = actor.username

    def task_callable(progress_updater=None):
        return run_bulk_config_op(
            operation=operation,
            config_ids=targets,
            tag_ids=[],
            expected=expected,
            node_id=node_id,
            block_days=block_days,
            renew_cert_days=renew_cert_days,
            owner_id=owner_id,
            actor_username=actor_username,
            progress_updater=progress_updater,
        )

    task = background_task_service.enqueue_background_task(
        "config_bulk_op",
        task_callable,
        created_by_username=actor_username,
        queued_message=f"{op_labels.get(operation, operation)}: {len(targets)} конфиг.",
    )
    return task.id
