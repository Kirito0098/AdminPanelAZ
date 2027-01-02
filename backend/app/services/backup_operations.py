"""Backup operations shared by HTTP routers and the Telegram bot."""

from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.cidr_database import cidr_engine, resolve_cidr_db_path
from app.database import engine, resolve_main_db_path
from app.models import User
from app.schemas import (
    BackupCreateRequest,
    BackupEntry,
    BackupRestoreRequest,
    BackupSettingsResponse,
    BackupSettingsUpdate,
    BackupTestTelegramRequest,
    MessageResponse,
)
from app.services.action_log import log_action
from app.services.admin_action_context import (
    AdminActor,
    audit_admin_action,
    notify_admin_settings_change,
)
from app.services.admin_notify import admin_notify_service
from app.services.ip_restriction import ip_restriction_service
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.background_gate import pause_background_work, resume_background_work
from app.services.background_tasks import background_task_service
from app.services.backup_manager import BackupManager
from app.services.backup_overlays import apply_backup_overlays
from app.services.backup_nodes import (
    backup_source_node,
    describe_node,
    match_backup_node,
    nodes_left_out,
    resolve_restore_node,
)
from app.services.backup_scheduler import _LAST_ERROR_KEY, backup_node_line, collect_awg2_backup_archive, layer_failure
from app.services.backup_server_files import default_server_file_paths
from app.services.backup_telegram_privacy import (
    GROUP_PAUSE_MESSAGE,
    TelegramBackupRefused,
    backup_password_is_set,
    decrypted_backup_archive,
    set_backup_password,
    telegram_backup_payload,
)
from app.services.node_manager import get_active_node, get_adapter_for_node
from app.services.process_identity import is_owner_alive
from app.services.node_update import resolve_repo_root
from app.services.notify_time import get_client_timezone_from_request
from app.services.system_update import RESTART_DELAY_SECONDS, restart_controller
from app.services.task_conflicts import exclude_publication
from app.services.telegram import send_tg_document
from app.services.telegram_recipients import get_setting_chat_ids

settings = get_settings()
logger = logging.getLogger(__name__)

RESTORE_RESTART_MESSAGE = "Восстановление выполнено. Панель будет перезапущена через несколько секунд."
RESTORE_PAUSE_TIMEOUT_SECONDS = 30
RESTORE_BUSY_MESSAGE = (
    "Идёт фоновая задача (например, автобэкап или обновление CIDR). "
    "Повторите восстановление через несколько минут — данные не изменены."
)
RESTORE_APPLY_HINT = (
    "Если восстановлены списки AntiZapret, выполните Применение, "
    "иначе маршрутизация может остаться устаревшей."
)
RESTORE_PUSH_FULL_HINT = (
    "Если узел входит в HA-группу, нажмите «Синхронизировать»: "
    "восстановленные списки AntiZapret и слой AWG 2.0 сами на реплики не уйдут."
)
# A task stuck in a live process must not block a restore for good.
RESTORE_TASK_MAX_AGE = timedelta(hours=6)


def _project_root() -> Path:
    backend = Path(__file__).resolve().parents[2]
    return resolve_repo_root(backend.parent) or backend.parent


def _dispose_db_engines() -> None:
    engine.dispose()
    cidr_engine.dispose()


def _schedule_panel_restart_after_restore() -> None:
    project_root = _project_root()

    def _restart() -> None:
        try:
            _dispose_db_engines()
            result = restart_controller(project_root)
        except Exception:  # noqa: BLE001 — сбой рестарта панели не должен оставлять фоновые задачи на паузе
            logger.exception("Restore: panel restart failed; resuming background work")
            resume_background_work()
            return
        if not result.get("success"):
            logger.error("Restore: panel restart failed (%s); resuming background work", result.get("error"))
            resume_background_work()

    timer = threading.Timer(RESTART_DELAY_SECONDS, _restart)
    timer.daemon = True
    timer.start()


def _restore_response(restore_result: dict) -> MessageResponse:
    from app.services.client_portal import PORTAL_RESTORE_HINT

    warnings = [str(item).strip() for item in (restore_result.get("warnings") or []) if str(item).strip()]
    detail = {**restore_result, "restart_scheduled": True, "warnings": warnings}
    restored = list(restore_result.get("restored") or [])
    hints: list[str] = []
    if "configs" in restored:
        hints.append(RESTORE_APPLY_HINT)
    if "configs" in restored or "awg2" in restored:
        hints.append(RESTORE_PUSH_FULL_HINT)
    if restore_result.get("node_copy"):
        hints.append(f"Прежние списки и слой AWG 2.0 узла сохранены: {restore_result['node_copy']}.")
    if restore_result.get("kept_env_keys"):
        hints.append(
            f"Настройки этого сервера оставлены прежними: {', '.join(restore_result['kept_env_keys'])}."
        )
    if restore_result.get("portal_reprovision_needed"):
        hints.append(str(restore_result.get("portal_hint") or PORTAL_RESTORE_HINT))
    if hints:
        detail["hint"] = " ".join(hints)
    return MessageResponse(
        message=RESTORE_RESTART_MESSAGE,
        detail=detail,
    )


def _get_backup_manager() -> BackupManager:
    app_root = Path(__file__).resolve().parents[2]
    db_path = resolve_main_db_path()
    cidr_db_path = resolve_cidr_db_path()
    return BackupManager(
        app_root=app_root,
        backup_root=Path(settings.backup_root),
        db_path=db_path,
        cidr_db_path=cidr_db_path,
        env_path=app_root / ".env",
        **default_server_file_paths(),
    )


def _is_encrypted_name(file_name: str) -> bool:
    return str(file_name).lower().endswith(".enc")


def _backup_entry(result: dict, db: Session | None = None) -> BackupEntry:
    data = dict(result)
    source = data.pop("node", None)
    data["node_name"] = source["name"] if source else None
    if db is not None:
        node = match_backup_node(db, source)
        data["restore_node_id"] = node.id if node is not None else None
    data["encrypted"] = _is_encrypted_name(data.get("file_name", ""))
    return BackupEntry(**data)


def _end_db_read(db: Session) -> None:
    try:
        db.commit()
    except Exception:  # noqa: BLE001 - closing a read transaction must not fail the operation
        db.rollback()


def _backup_settings_response(db: Session) -> BackupSettingsResponse:
    return BackupSettingsResponse(
        auto_backup_enabled=_get_setting(db, "backup_auto_enabled", "false") == "true",
        auto_backup_days=int(_get_setting(db, "backup_auto_days", "7") or "7"),
        telegram_on_backup=_get_setting(db, "backup_telegram_enabled", "false") == "true",
        backup_az_enabled=_get_setting(db, "backup_az_enabled", "true") == "true",
        backup_awg2_enabled=_get_setting(db, "backup_awg2_enabled", "true") == "true",
        retention_count=int(_get_setting(db, "backup_retention", "5") or "5"),
        backup_password_set=backup_password_is_set(db),
        last_auto_backup_at=_get_setting(db, "backup_auto_last_run", "") or None,
        last_auto_backup_error=_get_setting(db, _LAST_ERROR_KEY, "") or None,
    )


def get_backup_settings(db: Session) -> BackupSettingsResponse:
    return _backup_settings_response(db)


def update_backup_settings(
    db: Session,
    payload: BackupSettingsUpdate,
    actor: AdminActor,
) -> BackupSettingsResponse:
    changed: list[str] = []
    if payload.auto_backup_enabled is not None:
        _set_setting(db, "backup_auto_enabled", "true" if payload.auto_backup_enabled else "false")
        changed.append(f"auto_backup_enabled={payload.auto_backup_enabled}")
    if payload.auto_backup_days is not None:
        _set_setting(db, "backup_auto_days", str(payload.auto_backup_days))
        changed.append(f"auto_backup_days={payload.auto_backup_days}")
    if payload.telegram_on_backup is not None:
        _set_setting(db, "backup_telegram_enabled", "true" if payload.telegram_on_backup else "false")
        changed.append(f"telegram_on_backup={payload.telegram_on_backup}")
    if payload.backup_az_enabled is not None:
        _set_setting(db, "backup_az_enabled", "true" if payload.backup_az_enabled else "false")
        changed.append(f"backup_az_enabled={payload.backup_az_enabled}")
    if payload.backup_awg2_enabled is not None:
        _set_setting(db, "backup_awg2_enabled", "true" if payload.backup_awg2_enabled else "false")
        changed.append(f"backup_awg2_enabled={payload.backup_awg2_enabled}")
    if payload.retention_count is not None:
        _set_setting(db, "backup_retention", str(payload.retention_count))
        changed.append(f"retention_count={payload.retention_count}")
    if "backup_password" in payload.model_fields_set:
        set_backup_password(db, payload.backup_password)
        changed.append("backup_password_changed")
    db.commit()
    audit_admin_action(db, actor, "settings_backup_update", "; ".join(changed) or "no-op")
    return _backup_settings_response(db)


def list_backups(db: Session | None = None) -> list[BackupEntry]:
    return [_backup_entry(row, db) for row in _get_backup_manager().list_backups()]


def _telegram_credentials(db: Session) -> tuple[str, list[str]] | None:
    bot_token = _get_setting(db, "telegram_bot_token")
    chat_ids = get_setting_chat_ids(lambda key, default="": _get_setting(db, key, default))
    if bot_token and chat_ids:
        return bot_token, chat_ids
    return None


def _refuse_telegram_backup(exc: TelegramBackupRefused, warnings: list[str], *, send_to_telegram: bool) -> None:
    if send_to_telegram:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    logger.warning("Бэкап не отправлен в Telegram: %s", exc)
    warnings.append(str(exc))


def _create_backup_with_optional_telegram(
    db: Session,
    *,
    include_configs: bool,
    include_antizapret_backup: bool,
    include_awg2_backup: bool,
    send_to_telegram: bool,
    panel_caption_prefix: str,
    az_caption_prefix: str,
    comment: str = "",
    pinned: bool = False,
) -> dict:
    manager = _get_backup_manager()
    retention = int(_get_setting(db, "backup_retention", "5") or "5")
    config_contents: dict[str, str] | None = None
    needs_node = include_configs or include_awg2_backup or include_antizapret_backup
    node = get_active_node(db) if include_configs else backup_source_node(db) if needs_node else None
    node_line = backup_node_line(db, node) if needs_node else ""
    skipped_nodes = nodes_left_out(db, node) if needs_node else []
    if include_configs:
        adapter = get_adapter_for_node(node)
        _end_db_read(db)
        config_contents = {
            fname: adapter.read_config_file(fname)
            for fname in BackupManager.CONFIG_FILES
        }

    warnings: list[str] = []
    awg2_archive = collect_awg2_backup_archive(db, node, warnings) if include_awg2_backup else None

    source = describe_node(node) if node is not None else None
    _end_db_read(db)
    result = manager.create_backup(
        include_configs=include_configs,
        config_contents=config_contents,
        retention=retention,
        awg2_archive=awg2_archive,
        node=source,
        **({"comment": comment, "pinned": pinned} if comment or pinned else {}),
    )

    send_tg = send_to_telegram or _get_setting(db, "backup_telegram_enabled", "false") == "true"

    tg: tuple[str, str] | None = None
    if send_tg:
        tg = _telegram_credentials(db)
        if send_to_telegram and not tg:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Укажите токен бота и chat_id в настройках Telegram",
            )
        if not tg:
            warnings.append("В Telegram не отправлено: не заданы токен бота или получатели")

    _end_db_read(db)
    if tg:
        bot_token, chat_ids = tg
        archive_path = manager.get_backup_path(result["file_name"])
        try:
            with telegram_backup_payload(db, chat_ids, archive_path, original_filename=result["file_name"]) as (
                recipients,
                send_path,
                send_name,
            ):
                _end_db_read(db)
                if send_to_telegram and not recipients:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=GROUP_PAUSE_MESSAGE,
                    )
                if not recipients:
                    warnings.append(GROUP_PAUSE_MESSAGE)
                for chat_id in recipients:
                    sent = send_tg_document(
                        bot_token,
                        chat_id,
                        str(send_path),
                        caption=f"{panel_caption_prefix}: {result['file_name']}{node_line}",
                        run_async=False,
                        filename=send_name,
                    )
                    if not sent:
                        if send_to_telegram:
                            raise HTTPException(
                                status_code=status.HTTP_502_BAD_GATEWAY,
                                detail="Не удалось отправить архив в Telegram",
                            )
                        logger.warning(
                            "Не удалось отправить архив в Telegram: chat_id=%s file=%s",
                            chat_id,
                            send_path,
                        )
                        warnings.append(f"Telegram: архив не доставлен в чат {chat_id}")
        except TelegramBackupRefused as exc:
            _refuse_telegram_backup(exc, warnings, send_to_telegram=send_to_telegram)

    if include_antizapret_backup and node is None:
        warnings.append("бэкап AntiZapret: активный узел не выбран")
    elif include_antizapret_backup:
        try:
            adapter = get_adapter_for_node(node)
            _end_db_read(db)
            az_result = adapter.create_antizapret_backup()
            if tg and az_result.get("archive_path"):
                archive_name = az_result.get("archive_name") or Path(az_result["archive_path"]).name
                with adapter.antizapret_backup_file(az_result) as local_archive:
                    try:
                        with telegram_backup_payload(
                            db, tg[1], Path(local_archive), original_filename=archive_name
                        ) as (recipients, send_path, send_name):
                            _end_db_read(db)
                            for chat_id in recipients:
                                sent = send_tg_document(
                                    tg[0],
                                    chat_id,
                                    str(send_path),
                                    caption=f"{az_caption_prefix}: {archive_name}{node_line}",
                                    run_async=False,
                                    filename=send_name,
                                )
                                if not sent:
                                    if send_to_telegram:
                                        raise HTTPException(
                                            status_code=status.HTTP_502_BAD_GATEWAY,
                                            detail="Не удалось отправить архив AntiZapret в Telegram",
                                        )
                                    logger.warning(
                                        "Не удалось отправить архив AntiZapret в Telegram: chat_id=%s file=%s",
                                        chat_id,
                                        archive_name,
                                    )
                                    warnings.append(f"Telegram: архив AntiZapret не доставлен в чат {chat_id}")
                    except TelegramBackupRefused as exc:
                        _refuse_telegram_backup(exc, warnings, send_to_telegram=send_to_telegram)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 — без отправки в Telegram сбой оверлея AntiZapret не валит бэкап
            if send_to_telegram:
                raise
            logger.warning("AntiZapret backup (client.sh 8) failed: %s", exc)
            warnings.append(layer_failure("бэкап AntiZapret", exc))

    return {**result, "warnings": warnings, "skipped_nodes": skipped_nodes}


def create_backup(
    db: Session,
    payload: BackupCreateRequest,
    actor: AdminActor,
    *,
    create_fn=None,
) -> BackupEntry:
    result = (create_fn or _create_backup_with_optional_telegram)(
        db,
        include_configs=payload.include_configs,
        include_antizapret_backup=payload.include_antizapret_backup,
        include_awg2_backup=payload.include_awg2_backup,
        send_to_telegram=payload.send_to_telegram,
        **({"comment": payload.comment, "pinned": payload.pinned} if payload.comment or payload.pinned else {}),
        panel_caption_prefix="Бэкап AdminPanelAZ",
        az_caption_prefix="Бэкап AntiZapret",
    )
    audit_admin_action(db, actor, "settings_backup_create", f"file={result['file_name']}")
    notify_admin_settings_change(
        db,
        actor,
        "settings_backup_create",
        subject_name=result["file_name"],
    )
    return _backup_entry(result)


def create_update_backup() -> str:
    """Database and .env before a panel update: its migrations cannot be undone."""
    from app.database import SessionLocal

    with closing(SessionLocal()) as db:
        retention = int(_get_setting(db, "backup_retention", "5") or "5")
    return _get_backup_manager().create_backup(
        retention=retention, pinned=True, comment="Перед обновлением панели"
    )["file_name"]


def delete_backup(file_name: str, actor: AdminActor, db: Session | None = None) -> MessageResponse:
    _get_backup_manager().delete_backup(file_name)
    if db is not None:
        audit_admin_action(db, actor, "settings_backup_delete", f"file={file_name}")
    return MessageResponse(message=f"Архив {file_name} удалён")


def _has_running_tasks(db_path: Path) -> bool:
    """A running task would write into the database file that is being replaced."""
    since = (datetime.utcnow() - RESTORE_TASK_MAX_AGE).strftime("%Y-%m-%d %H:%M:%S")
    try:
        with closing(sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=10)) as conn:
            owners = conn.execute(
                "SELECT owner FROM background_task WHERE status IN ('queued', 'running') AND created_at > ?",
                (since,),
            ).fetchall()
    except sqlite3.Error:
        # A damaged database is a reason to restore, not to refuse.
        return False
    return any(is_owner_alive(owner) for (owner,) in owners)


@contextmanager
def _background_work_paused(manager: BackupManager):
    if _has_running_tasks(manager.db_path):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=RESTORE_BUSY_MESSAGE)
    try:
        pause_background_work(manager.db_path, timeout=RESTORE_PAUSE_TIMEOUT_SECONDS)
    except TimeoutError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=RESTORE_BUSY_MESSAGE) from None
    try:
        yield
    except BaseException:
        resume_background_work()
        raise


def _restore_panel_and_restart(
    manager: BackupManager,
    file_name: str,
    db: Session,
    *,
    password: str | None = None,
    node_id: int | None = None,
    skip_node_layers: bool = False,
) -> dict:
    archive_path = manager.get_backup_path(file_name)
    try:
        with decrypted_backup_archive(archive_path, password) as source:
            decrypted_copy = source != archive_path
            payload = (
                manager.load_restore_payload(str(source), allow_absolute_path=True)
                if decrypted_copy
                else manager.load_restore_payload(file_name)
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    payload["file_name"] = file_name
    if skip_node_layers:
        payload["configs"] = {}
        payload["_files"].pop("awg2", None)
        payload["restored"] = [item for item in payload["restored"] if item not in ("configs", "awg2")]
        if not payload["restored"] and not payload.get("_server_files"):
            raise HTTPException(status_code=400, detail="В архиве только данные VPN. Выберите узел для восстановления.")
    node = None
    if payload.get("configs") or (payload.get("_files") or {}).get("awg2"):
        node = resolve_restore_node(db, payload.get("node"), node_id)
    with _background_work_paused(manager):
        overlay_warnings = (
            apply_backup_overlays(payload, mode="adapter", db=db, node=node, backup_root=manager.backup_root) or []
            if node is not None
            else []
        )
        result = _apply_local_restore_and_restart(manager, payload)
        if overlay_warnings:
            result["warnings"] = [*(result.get("warnings") or []), *overlay_warnings]
        if payload.get("node_copy"):
            result["node_copy"] = payload["node_copy"]
        return result


def _rollback_and_restart(manager: BackupManager, snapshot_id: str) -> dict:
    payload = manager.load_pre_restore_payload(snapshot_id)
    with _background_work_paused(manager):
        return _apply_local_restore_and_restart(manager, payload)


def _apply_local_restore_and_restart(manager: BackupManager, payload: dict) -> dict:
    from app.services.client_portal import sync_portal_domain_after_restore

    _dispose_db_engines()
    result = manager.apply_restore_payload(payload)
    result.update(
        sync_portal_domain_after_restore(db_path=manager.db_path, env_path=manager.env_path)
    )
    _schedule_panel_restart_after_restore()
    return result


def _record_backup_restore_side_effects(
    *,
    actor: AdminActor | None = None,
    admin: User | None = None,
    request=None,
    file_name: str,
    details: str,
) -> None:
    if actor is None:
        remote_addr = None
        if request is not None:
            remote_addr = ip_restriction_service.get_client_ip(request)
        actor = AdminActor(
            user_id=getattr(admin, "id", None),
            username=getattr(admin, "username", None),
            source="web",
            remote_addr=remote_addr,
            client_timezone=get_client_timezone_from_request(request),
        )
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        if settings.audit_log_enabled:
            log_action(
                db,
                action="backup_restore",
                user_id=actor.user_id,
                username=actor.username,
                remote_addr=actor.remote_addr,
                details=details,
            )
        admin_notify_service.send_settings_change(
            db,
            actor_username=actor.username or "",
            settings_key="settings_backup_restore",
            subject_name=file_name,
            client_timezone=actor.client_timezone,
        )
    except Exception:  # noqa: BLE001 — аудит/уведомление о восстановлении не должны ломать восстановление
        logger.exception("Failed to record backup restore audit/notify for %s", file_name)
    finally:
        db.close()


def restore_backup(db: Session, payload: BackupRestoreRequest, actor: AdminActor) -> MessageResponse:
    manager = _get_backup_manager()
    _end_db_read(db)
    # После перезапуска задача публикации уже завершена, но служба ещё может вернуть прежний .env.
    with exclude_publication(db):
        result = _restore_panel_and_restart(
            manager,
            payload.file_name,
            db,
            password=payload.password,
            node_id=payload.node_id,
            skip_node_layers=payload.skip_node_layers,
        )
    _record_backup_restore_side_effects(actor=actor, file_name=payload.file_name, details=payload.file_name)
    result.pop("configs", None)
    return _restore_response(result)


def rollback_to_pre_restore_snapshot(
    snapshot_id: str,
    db: Session,
    actor: AdminActor,
) -> MessageResponse:
    manager = _get_backup_manager()
    _end_db_read(db)
    with exclude_publication(db):
        result = _rollback_and_restart(manager, snapshot_id)
    _record_backup_restore_side_effects(
        actor=actor,
        file_name=f"копия перед восстановлением {snapshot_id}",
        details=f"pre-restore:{snapshot_id}",
    )
    result.pop("configs", None)
    return _restore_response(result)


def test_backup_telegram(
    db: Session,
    payload: BackupTestTelegramRequest,
    actor: AdminActor,
) -> dict:
    bot_token = _get_setting(db, "telegram_bot_token")
    chat_ids = get_setting_chat_ids(lambda key, default="": _get_setting(db, key, default))
    if not bot_token or not chat_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Укажите токен бота и получателей бэкапов в настройках Telegram",
        )

    active = background_task_service.find_active_task("app_backup_test_tg")
    if active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Тестовая отправка бэкапа уже выполняется",
        )

    include_az = payload.include_antizapret_backup
    include_awg2 = payload.include_awg2_backup
    include_configs = payload.include_configs

    def _task(progress_updater=None):
        from app.database import SessionLocal

        task_db = SessionLocal()
        try:
            if progress_updater:
                progress_updater(10, "Создание архива панели…")
            result = _create_backup_with_optional_telegram(
                task_db,
                include_configs=include_configs,
                include_antizapret_backup=include_az,
                include_awg2_backup=include_awg2,
                send_to_telegram=True,
                panel_caption_prefix="Тест бэкапа AdminPanelAZ",
                az_caption_prefix="Тест бэкапа AntiZapret",
            )
            if progress_updater:
                progress_updater(100, "Готово")
            az_summary = ""
            if include_az:
                az_summary = "; AZ: включён"
            if result["warnings"]:
                az_summary += f". Не всё вошло в бэкап: {'; '.join(result['warnings'])}"
            return {
                "message": f"Бэкап отправлен в Telegram: {result['file_name']}{az_summary}",
                "file_name": result["file_name"],
            }
        finally:
            task_db.close()

    task = background_task_service.enqueue_background_task(
        "app_backup_test_tg",
        _task,
        created_by_username=actor.username or "admin",
        queued_message="Создание бэкапа и отправка в Telegram поставлены в очередь",
    )
    audit_admin_action(db, actor, "settings_backup_test_telegram", "action=test")
    notify_admin_settings_change(
        db,
        actor,
        "settings_backup_test_telegram",
        subject_name="test_telegram",
    )
    return background_task_service.build_accepted_payload(
        task,
        "Создание бэкапа и отправка в Telegram запущены в фоне.",
    )
