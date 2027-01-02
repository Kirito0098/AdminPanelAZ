"""Maintenance and monitoring settings operations shared by routers and the bot."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.config import get_settings as load_app_config
from app.models import Node, NodeStatus, User, UserRole
from app.schemas import (
    MessageResponse,
    MonitorSettingsResponse,
    MonitorSettingsUpdate,
    ServerRebootRequest,
    ServerRebootScheduleResponse,
    ServiceRestartRequest,
    VpnUpdateRequest,
)
from app.services.admin_action_context import (
    AdminActor,
    audit_admin_action,
    notify_admin_settings_change,
)
from app.services.background_tasks import assert_heavy_apply_idle, background_task_service
from app.services.config_apply_queue import enqueue_recreate_profiles
from app.services.env_file import EnvFileService
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.node_manager import (
    get_active_adapter,
    get_active_node,
    get_adapter_for_node,
    is_vpn_node,
)
from app.services.node_sync.groups import require_ha_primary_for_config_ops
from app.services.profile_delivery import load_node_remote_hosts
from app.services.server_reboot import (
    CONFIRM_PHRASE,
    DELAY_SECONDS,
    PendingReboot,
    RebootError,
    cancel_reboot,
    reboot_imminent,
    schedule_reboot,
)

logger = logging.getLogger(__name__)

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def _reboot_node_warning(node: Node) -> str | None:
    if node.status in (NodeStatus.offline, NodeStatus.unknown):
        return "Узел недоступен — перезагрузка может не выполниться"
    return None


def _pending_reboot_item(pending: PendingReboot, *, warning: str | None = None) -> ServerRebootScheduleResponse:
    delay_seconds = max(0, int((pending.execute_at - pending.created_at).total_seconds()))
    return ServerRebootScheduleResponse(
        reboot_id=pending.reboot_id,
        node_id=pending.node_id,
        node_name=pending.node_name,
        scheduled_by=pending.scheduled_by,
        created_at=pending.created_at,
        execute_at=pending.execute_at,
        delay_seconds=delay_seconds or DELAY_SECONDS,
        warning=warning,
    )


def _target(node: Node) -> tuple:
    # SQLite can reuse a deleted node ID. A changed endpoint also needs fresh confirmation.
    return (node.created_at, node.node_kind, node.is_local, node.host, node.port, node.transport,
            node.ssh_host, node.ssh_port, node.ssh_remote_agent_host, node.ssh_remote_agent_port)


def _check_reboot_window(db: Session, node_id: int) -> None:
    if reboot_imminent(db, node_id):
        raise HTTPException(409, "Узел готовится к перезагрузке. Дождитесь запуска или отмените перезагрузку.")


def _backup_before_doall(db: Session, node: Node, adapter, actor: AdminActor) -> None:
    from app.services.app_setting_store import _get_setting
    from app.services.backup_nodes import describe_node
    from app.services.backup_operations import _get_backup_manager

    try:
        source = describe_node(node)
        retention = int(_get_setting(db, "backup_retention", "5") or "5")
        db.commit()
        manager = _get_backup_manager()
        contents = {name: adapter.read_config_file(name) for name in manager.CONFIG_FILES}
        result = manager.create_backup(
            include_configs=True, config_contents=contents, retention=retention, node=source,
            comment=f"Перед обновлением VPN · {source['name']}",
        )
        if not {"db", "configs"}.issubset(result["components"]):
            raise RuntimeError("Incomplete panel or routing lists archive")
        audit_admin_action(db, actor, "settings_backup_create", f"file={result['file_name']} node_id={source['id']}")
    except Exception as exc:  # noqa: BLE001 - all archive and adapter failures must abort before doall
        logger.exception("Pre-update VPN backup failed")
        raise RuntimeError("Не удалось создать копию панели и списков. Обновление VPN не началось.") from exc


def run_doall(db: Session, actor: AdminActor, payload: VpnUpdateRequest | None = None):
    active = background_task_service.find_active_task("run_doall")
    if active:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "doall.sh уже выполняется",
                "active_task_id": active.id,
            },
        )
    assert_heavy_apply_idle(db)
    require_ha_primary_for_config_ops(db)
    # The node is fixed now: a switch while the task waits in the queue must not redirect it.
    active_node = get_active_node(db)
    node_id, node_name = active_node.id, active_node.name
    if payload and payload.node_id != node_id:
        raise HTTPException(409, "Рабочий узел изменился. Подтвердите обновление заново.")
    backup = bool(payload and payload.backup_before_update)
    if backup and not get_feature_service().is_enabled("backups"):
        raise HTTPException(403, module_disabled_message("backups"))
    target = _target(active_node)
    _check_reboot_window(db, node_id)

    def _callable(progress_updater=None):
        from app.database import SessionLocal

        worker_db = SessionLocal()
        try:
            node = worker_db.get(Node, node_id)
            if node is None or not is_vpn_node(node) or _target(node) != target:
                raise ValueError(f"Узел «{node_name}» удалён или изменился")
            require_ha_primary_for_config_ops(worker_db, node=node)
            adapter = get_adapter_for_node(node)
            if backup:
                _backup_before_doall(worker_db, node, adapter, actor)
            _check_reboot_window(worker_db, node_id)
            hosts = load_node_remote_hosts(worker_db, node_id)
            ensure_openvpn_multihome = bool(node.openvpn_multihome)
            try:
                worker_db.commit()
            except Exception:  # noqa: BLE001 - closing read transaction before the node call is best-effort
                worker_db.rollback()
            result = background_task_service.task_run_doall(
                adapter,
                progress_updater,
                hosts=hosts,
                ensure_openvpn_multihome=ensure_openvpn_multihome,
            )
            notify_admin_settings_change(
                worker_db,
                actor,
                "settings_run_doall",
                node_id=node_id,
                node_name=node_name,
            )
            return result
        finally:
            worker_db.close()

    task = background_task_service.enqueue_background_task(
        "run_doall",
        _callable,
        created_by_username=actor.username,
        queued_message="Запуск doall поставлен в очередь",
        subject_key=f"node:{node_id}:lists",
    )
    audit_admin_action(db, actor, "settings_run_doall", "action=doall")
    return background_task_service.build_accepted_payload(task, "Скрипт doall запущен в фоне.")


def recreate_profiles(db: Session, actor: AdminActor):
    require_ha_primary_for_config_ops(db)
    assert_heavy_apply_idle(db)
    node = get_active_node(db)
    _check_reboot_window(db, node.id)
    task = enqueue_recreate_profiles(node_id=node.id, created_by_username=actor.username or "admin")
    audit_admin_action(db, actor, "settings_recreate_profiles", "action=recreate_profiles")
    notify_admin_settings_change(
        db,
        actor,
        "settings_run_doall",
        details=f"recreate_profiles queued:{task.id}",
        node_id=node.id,
        node_name=node.name,
    )
    return background_task_service.build_accepted_payload(
        task, "Пересоздание профилей запущено в фоне."
    )


def restart_service(
    db: Session,
    payload: ServiceRestartRequest,
    actor: AdminActor,
) -> MessageResponse:
    node = get_active_node(db)
    require_ha_primary_for_config_ops(db, node=node)
    _check_reboot_window(db, node.id)
    adapter = get_active_adapter(db)
    node_id, node_name = node.id, node.name
    try:
        db.commit()
    except Exception:  # noqa: BLE001 - closing read tx before the node call must not break restart
        db.rollback()
    output = adapter.restart_service(payload.service_name)
    audit_admin_action(db, actor, "settings_restart_service", f"service={payload.service_name} node_id={node_id}")
    notify_admin_settings_change(
        db,
        actor,
        "settings_restart_service",
        subject_name=payload.service_name,
        node_id=node_id,
        node_name=node_name,
    )
    return MessageResponse(message=f"Служба {payload.service_name} перезапущена", detail=output)


def schedule_server_reboot(
    db: Session,
    payload: ServerRebootRequest,
    actor: AdminActor,
    *,
    get_adapter_fn=None,
) -> ServerRebootScheduleResponse:
    if payload.confirm != CONFIRM_PHRASE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Введите REBOOT для подтверждения")

    node = db.query(Node).filter(Node.id == payload.node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")

    if not is_vpn_node(node):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Перезагрузка доступна только для VPN-узлов",
        )

    warning = _reboot_node_warning(node)
    target = _target(node)
    admin_id, admin_username = actor.user_id, actor.username

    def _execute(pending: PendingReboot) -> None:
        from app.database import SessionLocal

        worker_db = SessionLocal()
        output: str | None = None
        failure: str | None = None
        try:
            if admin_id is not None:
                author = worker_db.get(User, admin_id)
                if not author or not author.is_active or author.role != UserRole.admin or author.username != admin_username:
                    raise RuntimeError("У инициатора больше нет прав администратора")
            worker_node = worker_db.query(Node).filter(Node.id == pending.node_id).first()
            if not worker_node or not is_vpn_node(worker_node) or _target(worker_node) != target:
                raise RuntimeError("Узел удалён или изменился. Перезагрузка не выполнена.")
            assert_heavy_apply_idle(worker_db, node_id=pending.node_id)
            adapter = (get_adapter_fn or get_adapter_for_node)(worker_node)
            try:
                worker_db.commit()
            except Exception:  # noqa: BLE001 - closing read tx before the node reboot is best-effort
                worker_db.rollback()
            output = adapter.reboot()
        except Exception as exc:  # noqa: BLE001 — ошибка узла при перезагрузке сохраняется и перебрасывается выше
            failure = str(exc) or exc.__class__.__name__
            raise
        finally:
            try:
                if failure is not None:
                    details = (
                        f"node_id={pending.node_id} node={pending.node_name} "
                        f"status=failed error={failure}"
                    )
                    subject_name = f"{pending.node_name} (ошибка)"
                else:
                    details = (
                        f"node_id={pending.node_id} node={pending.node_name} "
                        f"status=success output={output}"
                    )
                    subject_name = pending.node_name
                worker_actor = AdminActor(
                    user_id=admin_id,
                    username=admin_username,
                    source=actor.source,
                    remote_addr=actor.remote_addr,
                    client_timezone=actor.client_timezone,
                )
                audit_admin_action(worker_db, worker_actor, "settings_reboot_execute", details)
                notify_admin_settings_change(
                    worker_db,
                    worker_actor,
                    "settings_reboot_execute",
                    subject_name=subject_name,
                    details=details,
                    node_id=pending.node_id,
                    node_name=pending.node_name,
                    read_for_author=False,
                )
            except Exception:  # noqa: BLE001 - audit/notification failure must not mark a completed reboot as failed
                logger.exception(
                    "Scheduled reboot result logging failed node_id=%s reboot_id=%s",
                    pending.node_id,
                    pending.reboot_id,
                )
            finally:
                worker_db.close()

    try:
        pending = schedule_reboot(
            node_id=node.id,
            node_name=node.name,
            scheduled_by=actor.username or "",
            execute_fn=_execute,
            execute_at=payload.execute_at,
        )
    except RebootError as exc:
        code = status.HTTP_409_CONFLICT if exc.code == "duplicate_pending" else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=code, detail=exc.message) from exc

    audit_admin_action(
        db,
        actor,
        "settings_reboot_schedule",
        f"node_id={node.id} node={node.name} reboot_id={pending.reboot_id} execute_at={pending.execute_at.isoformat()}",
    )
    notify_admin_settings_change(
        db,
        actor,
        "settings_reboot_schedule",
        subject_name=node.name,
        node_id=node.id,
        node_name=node.name,
    )
    return _pending_reboot_item(pending, warning=warning)


def cancel_server_reboot(
    db: Session,
    reboot_id: str,
    actor: AdminActor,
) -> ServerRebootScheduleResponse:
    try:
        pending = cancel_reboot(reboot_id)
    except RebootError as exc:
        if exc.code == "not_found":
            code = status.HTTP_404_NOT_FOUND
        elif exc.code == "not_cancellable":
            code = status.HTTP_409_CONFLICT
        else:
            code = status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=code, detail=exc.message) from exc

    audit_admin_action(
        db,
        actor,
        "settings_reboot_cancel",
        f"node_id={pending.node_id} node={pending.node_name} reboot_id={pending.reboot_id}",
    )
    notify_admin_settings_change(
        db,
        actor,
        "settings_reboot_cancel",
        subject_name=pending.node_name,
        node_id=pending.node_id,
        node_name=pending.node_name,
    )
    return _pending_reboot_item(pending)


def get_monitor_settings() -> MonitorSettingsResponse:
    cfg = load_app_config()
    return MonitorSettingsResponse(
        cpu_threshold=cfg.monitor_cpu_threshold,
        ram_threshold=cfg.monitor_ram_threshold,
        interval_seconds=cfg.monitor_check_interval_seconds,
        cooldown_minutes=cfg.monitor_cooldown_minutes,
        sustained_seconds=cfg.monitor_sustained_seconds,
    )


def update_monitor_settings(
    db: Session,
    payload: MonitorSettingsUpdate,
    actor: AdminActor,
) -> MonitorSettingsResponse:
    env_service = EnvFileService(ENV_FILE)
    cfg = load_app_config()
    cpu = payload.cpu_threshold if payload.cpu_threshold is not None else cfg.monitor_cpu_threshold
    ram = payload.ram_threshold if payload.ram_threshold is not None else cfg.monitor_ram_threshold
    interval = payload.interval_seconds if payload.interval_seconds is not None else cfg.monitor_check_interval_seconds
    cooldown = payload.cooldown_minutes if payload.cooldown_minutes is not None else cfg.monitor_cooldown_minutes
    sustained = (
        payload.sustained_seconds
        if payload.sustained_seconds is not None
        else cfg.monitor_sustained_seconds
    )

    env_values = {
        "MONITOR_CPU_THRESHOLD": str(cpu),
        "MONITOR_RAM_THRESHOLD": str(ram),
        "MONITOR_CHECK_INTERVAL_SECONDS": str(interval),
        "MONITOR_COOLDOWN_MINUTES": str(cooldown),
        "MONITOR_SUSTAINED_SECONDS": str(sustained),
    }
    for key, value in env_values.items():
        env_service.set_env_value(key, value)
    os.environ.update(env_values)
    load_app_config.cache_clear()

    details = f"cpu={cpu}% ram={ram}% interval={interval}s cooldown={cooldown}min sustained={sustained}s"
    audit_admin_action(db, actor, "settings_monitor_update", details)
    notify_admin_settings_change(
        db,
        actor,
        "settings_monitor_update",
        details=details,
    )
    updated = load_app_config()
    return MonitorSettingsResponse(
        cpu_threshold=updated.monitor_cpu_threshold,
        ram_threshold=updated.monitor_ram_threshold,
        interval_seconds=updated.monitor_check_interval_seconds,
        cooldown_minutes=updated.monitor_cooldown_minutes,
        sustained_seconds=updated.monitor_sustained_seconds,
    )


def maintenance_history(db: Session) -> list[dict]:
    from app.models import BackgroundTask, Node, ServerRebootRecord, UserActionLog

    names = dict(db.query(Node.id, Node.name).all())
    rows = []
    tasks = db.query(
        BackgroundTask.id, BackgroundTask.created_at, BackgroundTask.status, BackgroundTask.created_by_username,
        BackgroundTask.subject_key, BackgroundTask.task_type, BackgroundTask.finished_at, BackgroundTask.message,
    ).filter(BackgroundTask.task_type.in_(("run_doall", "recreate_profiles"))).order_by(
        BackgroundTask.created_at.desc()
    ).limit(100)
    for task in tasks:
        parts = (task.subject_key or "").split(":")
        node_id = int(parts[1]) if len(parts) > 1 and parts[0] == "node" and parts[1].isdigit() else None
        rows.append(dict(id=task.id, kind=task.task_type, node=names.get(node_id), actor=task.created_by_username,
                         at=task.created_at, finished=task.finished_at, state=task.status, detail=task.message))
    for job in db.query(ServerRebootRecord).order_by(ServerRebootRecord.created_at.desc()).limit(100):
        rows.append(dict(id=job.id, kind="reboot", node=job.node_name, actor=job.scheduled_by, at=job.created_at,
                         due=job.execute_at, state=job.status))
    logs = db.query(UserActionLog).filter(UserActionLog.action == "settings_restart_service").order_by(
        UserActionLog.created_at.desc()
    ).limit(100)
    for log in logs:
        fields = dict(piece.split("=", 1) for piece in (log.details or "").split() if "=" in piece)
        node_id = fields.get("node_id", "")
        rows.append(dict(id=str(log.id), kind="service", node=names.get(int(node_id)) if node_id.isdigit() else None,
                         actor=log.username, at=log.created_at, state="completed", detail=fields.get("service")))
    return sorted(rows, key=lambda row: row["at"], reverse=True)[:100]
