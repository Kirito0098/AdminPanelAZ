"""Full push: backup primary → restore all replicas."""

from __future__ import annotations

import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Node, NodeSyncGroup, ReplicaPendingChange, SyncStatus, User, UserRole
from app.services.config_import import import_clients_from_disk
from app.services.node_adapter import LocalNodeAdapter
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.client_sync import ha_group_lock
from app.services.node_sync.groups import (
    is_auto_sync_enabled,
    parse_replica_node_ids,
    validate_sync_group_payload,
)
from app.services.node_sync.manual_link import link_primary_configs_to_group
from app.services.node_sync.openvpn_restart import restart_all_openvpn_servers
from app.services.node_sync.shadow_link import format_shadow_link_warning, link_shadow_configs_for_group
from app.services.node_sync.verify import verify_sync_group
from app.services.node_sync.vpn_state_sync import (
    Awg2NotInstalledError,
    clear_openvpn_restart_pending,
    copy_openvpn_profiles_from_primary,
    prune_replica_vpn_clients,
    reapply_blocked_runtime_policies,
    sync_amneziawg2_state_from_primary,
)
from app.services.openvpn_pki import validate_all_openvpn_profiles
from app.services.policy_import import copy_access_policies_from_node
from app.services.traffic.collector import collect_traffic_snapshot_for_node

logger = logging.getLogger(__name__)

HOST_SETTING_KEYS = ("openvpn_host", "wireguard_host")

PUSH_FULL_STEP_LABELS = {
    "backup_primary": "бэкап primary",
    "host_copy": "копирование host-настроек",
    "restore_replica": "восстановление бэкапа на реплике",
    "profiles": "копирование OpenVPN-профилей",
    "prune": "очистка лишних клиентов",
    "restart_openvpn": "перезапуск OpenVPN",
    "apply_wireguard": "применение WireGuard",
    "sync_awg2": "синхронизация AWG 2.0",
    "access_policies": "копирование клиентов и политик доступа",
    "reblock": "возврат блокировок",
}


def _error_text(exc: Exception) -> str:
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict) and detail.get("message"):
        return str(detail["message"])
    if detail is not None:
        return str(detail)
    return str(exc)


def _busy_blocker(node_id: int, node_name: str) -> dict[str, Any]:
    """Node is up, another operation just holds its slot: retryable, unlike offline."""
    return {
        "node_id": node_id,
        "node_name": node_name,
        "code": "node_busy",
        "message": "Агент узла занят другой операцией",
        "hint": "Узел доступен, но занят другой операцией — повторите синхронизацию через несколько секунд.",
    }


def preflight_push_full_links(db: Session, group: NodeSyncGroup) -> list[dict[str, Any]]:
    """Health-check primary + replicas before wipe. Returns blocking issues.

    Offline always blocks (the restore is destructive); a busy agent is a separate
    blocker so the admin reads «повторите позже» instead of a raw exception.
    """
    from app.services.node_http_gate import NodeHttpBusy
    from app.services.node_link_errors import CODE_BUSY, parse_link_error_from_http_detail
    from app.services.node_manager import check_node_health

    blockers: list[dict[str, Any]] = []
    node_ids = [group.primary_node_id, *parse_replica_node_ids(group.replica_node_ids)]
    for node_id in node_ids:
        node = db.get(Node, node_id)
        name = node.name if node else str(node_id)
        if node is None:
            blockers.append(
                {
                    "node_id": node_id,
                    "node_name": name,
                    "code": "node_unreachable",
                    "message": "Узел не найден",
                    "hint": "Проверьте состав HA-группы.",
                }
            )
            continue
        try:
            health = check_node_health(node)
        except NodeHttpBusy:
            blockers.append(_busy_blocker(node_id, name))
            continue
        except HTTPException as exc:
            # check_node_health turns every other failure into the returned dict and re-raises
            # only a busy agent; anything else must keep aborting Push full as before.
            parsed = parse_link_error_from_http_detail(exc.detail)
            if not parsed or parsed.get("code") != CODE_BUSY:
                raise
            blockers.append(_busy_blocker(node_id, name))
            continue
        if health.get("status") == "online":
            continue
        link_error = health.get("link_error") if isinstance(health.get("link_error"), dict) else None
        code = str((link_error or {}).get("code") or health.get("error_code") or "node_unreachable")
        message = str((link_error or {}).get("message") or health.get("error") or "offline")
        hint = str((link_error or {}).get("hint") or "")
        # Not online means not blocking here would let a wipe run against a dead node.
        blockers.append(
            {
                "node_id": node_id,
                "node_name": name,
                "code": code,
                "message": message,
                "hint": hint,
            }
        )
    return blockers


def _refresh_group_node_health(db: Session, group: NodeSyncGroup) -> None:
    from app.services.node_manager import check_node_health, update_node_from_health

    for node_id in [group.primary_node_id, *parse_replica_node_ids(group.replica_node_ids)]:
        node = db.get(Node, node_id)
        if node is None:
            continue
        try:
            health = check_node_health(node)
            update_node_from_health(node, health, db)
        except Exception as exc:
            logger.debug("Push full post-health refresh failed for node %s: %s", node_id, exc)


def _primary_archive_path(
    primary_adapter, backup_info: dict[str, str]
) -> tuple[Path, tempfile.TemporaryDirectory | None]:
    """Archive on the panel host for the whole push.

    A local primary already has it as a file; a remote one is streamed into a temp dir
    instead of being held in panel memory. The returned temp dir owns the file.
    """
    if isinstance(primary_adapter, LocalNodeAdapter):
        return Path(backup_info["archive_path"]), None
    archive_name = backup_info.get("archive_name") or os.path.basename(backup_info.get("archive_path") or "")
    tmp_dir = tempfile.TemporaryDirectory(prefix="az-push-full-")
    path = Path(tmp_dir.name) / "archive.tar.gz"
    try:
        primary_adapter.download_antizapret_backup_to(path, archive_name)
    except Exception:
        tmp_dir.cleanup()
        raise
    return path, tmp_dir


def read_primary_host_settings(primary_adapter) -> dict[str, str]:
    try:
        settings = primary_adapter.get_antizapret_settings()
    except Exception as exc:
        logger.warning("Push full: failed to read primary host settings: %s", exc)
        raise RuntimeError(f"Не удалось прочитать host-настройки primary: {exc}") from exc
    if not isinstance(settings, dict):
        raise RuntimeError("Не удалось прочитать host-настройки primary: некорректный ответ узла")
    hosts: dict[str, str] = {}
    for key in HOST_SETTING_KEYS:
        value = str(settings.get(key, "") or "").strip()
        if value:
            hosts[key] = value
    return hosts


def _restore_ha_replica(replica_adapter, archive_path: Path, archive_name: str) -> dict[str, str]:
    return replica_adapter.restore_antizapret_backup(str(archive_path), archive_name, ha_replica=True)


def run_push_full(
    db: Session,
    group: NodeSyncGroup,
    *,
    progress_callback: Callable[[int, str, str | None], None] | None = None,
    auto_verify: bool = True,
) -> dict[str, Any]:
    with ha_group_lock(group.id):
        return _run_push_full_impl(
            db,
            group,
            progress_callback=progress_callback,
            auto_verify=auto_verify,
        )


def _run_push_full_impl(
    db: Session,
    group: NodeSyncGroup,
    *,
    progress_callback: Callable[[int, str, str | None], None] | None = None,
    auto_verify: bool = True,
) -> dict[str, Any]:
    def progress(percent: int, stage: str, message: str | None = None) -> None:
        if progress_callback:
            progress_callback(percent, stage, message)

    errors = validate_sync_group_payload(
        db,
        primary_node_id=group.primary_node_id,
        replica_node_ids=parse_replica_node_ids(group.replica_node_ids),
        exclude_group_id=group.id,
    )
    if errors:
        raise RuntimeError("; ".join(errors))

    progress(5, "Проверка связи primary и реплик…", "preflight")
    link_blockers = preflight_push_full_links(db, group)
    if link_blockers:
        parts = [
            f"{item.get('node_name')}: {item.get('code')} — {item.get('message')}"
            for item in link_blockers
        ]
        raise RuntimeError("Полная синхронизация прервана: проблемы связи. " + "; ".join(parts))

    group.sync_status = SyncStatus.pending
    group.last_sync_error = None
    db.commit()

    progress(10, "Создание бэкапа на primary…", "backup_primary")
    primary_node = db.get(Node, group.primary_node_id)
    primary_name = primary_node.name if primary_node else str(group.primary_node_id)
    try:
        primary_adapter = get_adapter_for_node(primary_node)
        backup_info = primary_adapter.create_antizapret_backup()

        progress(30, "Чтение архива…", "backup_primary")
        archive_path, archive_tmp = _primary_archive_path(primary_adapter, backup_info)
    except Exception as exc:
        raise RuntimeError(
            f"Полная синхронизация: ошибка на шаге «{PUSH_FULL_STEP_LABELS['backup_primary']}» ({primary_name}): "
            f"{_error_text(exc)}"
        ) from exc
    archive_name = backup_info.get("archive_name") or "backup.tar.gz"

    try:
        primary_host_settings = read_primary_host_settings(primary_adapter)
    except Exception as exc:
        if archive_tmp is not None:
            archive_tmp.cleanup()
        raise RuntimeError(
            f"Полная синхронизация: ошибка на шаге «{PUSH_FULL_STEP_LABELS['host_copy']}» ({primary_name}): "
            f"{_error_text(exc)}"
        ) from exc

    replica_ids = parse_replica_node_ids(group.replica_node_ids)
    restored: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    host_copy: list[dict[str, Any]] = []
    openvpn_restart: list[dict[str, Any]] = []
    openvpn_profile_copy: list[dict[str, Any]] = []
    replica_prune: list[dict[str, Any]] = []
    admin = db.query(User).filter(User.role == UserRole.admin).first()

    try:
        for index, replica_id in enumerate(replica_ids):
            percent = 40 + int((index / max(len(replica_ids), 1)) * 45)
            replica_node = db.get(Node, replica_id)
            replica_name = replica_node.name if replica_node else str(replica_id)
            current_step = "restore_replica"
            progress(percent, f"HA restore на {replica_name}…", current_step)

            replica_adapter = None
            reblock_attempted = False
            awg2_sync_started = False
            try:
                replica_adapter = get_adapter_for_node(replica_node)
                current_step = "host_copy"
                if primary_host_settings:
                    replica_adapter.update_antizapret_settings(dict(primary_host_settings))
                    host_copy.append(
                        {
                            "node_id": replica_id,
                            "node_name": replica_name,
                            "hosts": dict(primary_host_settings),
                        }
                    )

                current_step = "restore_replica"
                result = _restore_ha_replica(replica_adapter, archive_path, archive_name)

                current_step = "profiles"
                progress(percent, f"Копия OpenVPN-профилей primary → {replica_name}…", current_step)
                copy_openvpn_profiles_from_primary(primary_adapter, replica_adapter)
                replica_profile_validation = validate_all_openvpn_profiles(replica_adapter)
                if not replica_profile_validation.ready:
                    issue_parts = [
                        f"{issue.client_name}:{issue.status}"
                        for issue in replica_profile_validation.issues[:8]
                    ]
                    detail = "; ".join(issue_parts) or "недействительные сертификаты в .ovpn"
                    raise RuntimeError(
                        f"После копии .ovpn на реплике {replica_name}: {detail}"
                    )
                openvpn_profile_copy.append({"node_id": replica_id, "node_name": replica_name, "success": True})

                current_step = "prune"
                progress(percent, f"Очистка лишних VPN-клиентов на {replica_name}…", current_step)
                prune_result = prune_replica_vpn_clients(primary_adapter, replica_adapter)
                replica_prune.append({"node_id": replica_id, "node_name": replica_name, **prune_result})
                if not prune_result.get("success"):
                    raise RuntimeError(
                        "; ".join(str(item) for item in prune_result.get("errors") or [])
                        or "prune failed"
                    )

                current_step = "restart_openvpn"
                progress(percent, f"Перезапуск OpenVPN на {replica_name}…", current_step)
                # Read before the restart: a PKI sync marking the node meanwhile still owes its own.
                restart_owed = replica_node is not None and replica_node.openvpn_restart_pending is True
                if replica_node is not None and replica_node.openvpn_multihome:
                    from app.services.openvpn_multihome import maybe_ensure_node_openvpn_multihome

                    mh = maybe_ensure_node_openvpn_multihome(replica_adapter, replica_node) or {}
                    restart_result = mh.get("restart") or {
                        "restarted": [],
                        "skipped": [],
                        "failed": [],
                        "success": True,
                    }
                else:
                    restart_result = restart_all_openvpn_servers(replica_adapter)
                openvpn_restart.append(
                    {
                        "node_id": replica_id,
                        "node_name": replica_name,
                        **restart_result,
                    }
                )
                if not restart_result.get("success"):
                    failed_units = restart_result.get("failed") or []
                    raise RuntimeError(
                        "; ".join(
                            str(entry.get("error") or entry.get("unit") or entry)
                            for entry in failed_units
                        )
                        or "OpenVPN restart failed"
                    )
                if restart_owed:
                    clear_openvpn_restart_pending(db, replica_node)

                current_step = "apply_wireguard"
                progress(percent, f"Применение WireGuard на {replica_name}…", current_step)
                wg_runtime = replica_adapter.apply_wireguard_runtime()
                if not wg_runtime.get("success"):
                    wg_errors = wg_runtime.get("errors") or []
                    raise RuntimeError(
                        "; ".join(
                            str(entry.get("stderr") or entry.get("error") or entry)
                            for entry in wg_errors
                        )
                        or "WireGuard runtime apply failed"
                    )

                awg2_health = None
                getter = getattr(primary_adapter, "get_awg2_health", None)
                if callable(getter):
                    try:
                        awg2_health = getter()
                    except Exception as exc:
                        logger.warning("Push full: AWG2 health on primary failed: %s", exc)
                if isinstance(awg2_health, dict) and awg2_health.get("installed"):
                    current_step = "sync_awg2"
                    progress(percent, f"Синхронизация AWG 2.0 на {replica_name}…", current_step)
                    awg2_sync_started = True
                    sync_amneziawg2_state_from_primary(primary_adapter, replica_adapter)

                if admin and replica_node and primary_node:
                    current_step = "access_policies"
                    import_clients_from_disk(db, replica_node, admin.id)
                    copy_access_policies_from_node(db, primary_node, replica_node)
                if replica_node is not None:
                    current_step = "reblock"
                    reblock_attempted = True
                    reapply_blocked_runtime_policies(
                        db,
                        replica_node,
                        replica_adapter,
                        awg2=bool(isinstance(awg2_health, dict) and awg2_health.get("installed")),
                    )
                if admin and replica_node and primary_node:
                    try:
                        collect_traffic_snapshot_for_node(db, replica_node.id)
                    except Exception as exc:
                        logger.warning(
                            "Traffic snapshot after push full failed on %s: %s",
                            replica_name,
                            exc,
                        )
                # The restore brought these files and ran doall.sh, AWG 2.0 is copied above.
                db.query(ReplicaPendingChange).filter(
                    ReplicaPendingChange.group_id == group.id,
                    ReplicaPendingChange.node_id == replica_id,
                    ReplicaPendingChange.operation.in_(["awg2_state", "kresd_files", "routing_apply"]),
                ).delete(synchronize_session=False)
                restored.append({"node_id": replica_id, "node_name": replica_name, "result": result})
            except Exception as exc:
                failed.append(
                    {
                        "node_id": replica_id,
                        "node_name": replica_name,
                        "failed_step": current_step,
                        "failed_step_label": PUSH_FULL_STEP_LABELS[current_step],
                        "error": _error_text(exc),
                    }
                )
                logger.warning("Push full: replica sync failed on %s: %s", replica_name, exc)
                # The HA restore already reloaded WireGuard from primary configs, lifting runtime blocks;
                # the AWG2 state import does the same for AWG2.
                if replica_node is not None and replica_adapter is not None and not reblock_attempted:
                    awg2_reblock = awg2_sync_started and not isinstance(exc, Awg2NotInstalledError)
                    try:
                        reapply_blocked_runtime_policies(db, replica_node, replica_adapter, awg2=awg2_reblock)
                    except Exception as reblock_exc:
                        logger.warning(
                            "Push full: re-block after failure on %s also failed: %s",
                            replica_name,
                            reblock_exc,
                        )
                if openvpn_profile_copy and openvpn_profile_copy[-1].get("node_id") == replica_id:
                    if openvpn_profile_copy[-1].get("success"):
                        openvpn_profile_copy[-1] = {
                            "node_id": replica_id,
                            "node_name": replica_name,
                            "error": str(exc),
                        }

    finally:
        if archive_tmp is not None:
            archive_tmp.cleanup()

    group.last_sync_at = datetime.utcnow()
    shadow_link_result = None
    verify_result = None
    all_restored = not failed and len(restored) == len(replica_ids)
    restored_ids = {int(item["node_id"]) for item in restored if item.get("node_id") is not None}

    if all_restored:
        group.awaiting_first_sync = False
        if is_auto_sync_enabled(group):
            shadow_link_result = link_shadow_configs_for_group(db, group)
        else:
            link_primary_configs_to_group(db, group)
    elif restored_ids and is_auto_sync_enabled(group):
        # Успешно восстановленные реплики получают shadow-строки даже при падении другой.
        shadow_link_result = link_shadow_configs_for_group(
            db, group, only_replica_ids=restored_ids
        )
    db.commit()

    if auto_verify and all_restored:
        progress(90, "Verify после sync…", "verify")
        verify_result = verify_sync_group(db, group)

    shadow_warning = format_shadow_link_warning(shadow_link_result) if shadow_link_result else None
    verify_not_ready = isinstance(verify_result, dict) and verify_result.get("ready") is False

    if failed:
        group.sync_status = SyncStatus.failed
        error_parts = [
            f"{item['node_name']} (шаг «{item['failed_step_label']}»): {item['error']}" for item in failed
        ]
        group.last_sync_error = "; ".join(error_parts)
        success = False
        message = f"Полная синхронизация: ошибки на репликах, {len(failed)} из {len(replica_ids)}"
    elif shadow_warning or verify_not_ready:
        group.sync_status = SyncStatus.failed
        group.last_sync_error = shadow_warning or str(verify_result.get("summary") or "Сверка не закончена")
        success = False
        message = "Полная синхронизация завершена с предупреждениями: причина в карточке группы"
    else:
        group.sync_status = SyncStatus.synced
        group.last_sync_error = None
        success = True
        message = "Полная синхронизация завершена"

    db.commit()
    if success:
        progress(98, "Обновление статуса узлов…", "health_refresh")
        _refresh_group_node_health(db, group)
    progress(100, "Полная синхронизация завершена" if success else "Полная синхронизация завершилась с ошибкой", "done")
    restart_names = [item.get("node_name") for item in openvpn_restart if item.get("restarted")]
    if success and restart_names:
        message += f". OpenVPN перезапущен на: {', '.join(str(n) for n in restart_names if n)}"
    return {
        "success": success,
        "message": message,
        "backup": backup_info,
        "restored": restored,
        "failed": failed,
        "host_copy": host_copy,
        "openvpn_restart": openvpn_restart,
        "openvpn_profile_copy": openvpn_profile_copy,
        "replica_prune": replica_prune,
        "shadow_link": shadow_link_result,
        "verify": verify_result,
    }
