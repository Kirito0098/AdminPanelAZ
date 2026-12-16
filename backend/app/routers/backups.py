import logging
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.config import get_settings
from app.cidr_database import cidr_engine, resolve_cidr_db_path
from app.database import engine, get_db, resolve_main_db_path
from app.models import User
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.action_log import log_action
from app.services.ip_restriction import ip_restriction_service
from app.schemas import (
    BackupCreateRequest,
    BackupEntry,
    BackupRestoreRequest,
    BackupSettingsResponse,
    BackupSettingsUpdate,
    BackupTestTelegramRequest,
    MessageResponse,
    PreRestoreSnapshotEntry,
)
from app.services.admin_notify import admin_notify_service
from app.services.background_gate import pause_background_work, resume_background_work
from app.services.background_tasks import background_task_service
from app.services.backup_manager import BackupManager
from app.services.backup_overlays import apply_backup_overlays
from app.services.backup_scheduler import collect_awg2_backup_archive
from app.services.backup_telegram_privacy import (
    GROUP_PAUSE_MESSAGE,
    TelegramBackupTooLarge,
    backup_password_is_set,
    decrypted_backup_archive,
    set_backup_password,
    telegram_backup_payload,
)
from app.services.node_manager import get_active_adapter
from app.services.node_update import resolve_repo_root
from app.services.notify_time import get_client_timezone_from_request
from app.services.system_update import RESTART_DELAY_SECONDS, restart_controller
from app.services.telegram import send_tg_document
from app.services.telegram_recipients import get_setting_chat_ids

router = APIRouter(prefix="/backups", tags=["backups"])
settings = get_settings()
logger = logging.getLogger(__name__)
MAX_BACKUP_UPLOAD_BYTES = 200 * 1024 * 1024
UPLOAD_CHUNK_BYTES = 1024 * 1024
# Content-Length counts the multipart boundary and form fields on top of the file itself.
UPLOAD_HEADER_OVERHEAD_BYTES = 1024 * 1024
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
    "Если есть HA-реплики, выполните Push full "
    "(списки AntiZapret и/или слой AZ-AWG2 восстановлены на активном узле)."
)


def _project_root() -> Path:
    backend = Path(__file__).resolve().parents[2]
    return resolve_repo_root(backend.parent) or backend.parent


def _dispose_db_engines() -> None:
    engine.dispose()
    cidr_engine.dispose()


def _schedule_panel_restart_after_restore() -> None:
    project_root = _project_root()

    def _restart() -> None:
        # Пауза держится до перезапуска процесса; если он не случился, планировщики иначе стоят до ручного рестарта.
        try:
            _dispose_db_engines()
            result = restart_controller(project_root)
        except Exception:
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

    detail = {**restore_result, "restart_scheduled": True}
    restored = list(restore_result.get("restored") or [])
    hints: list[str] = []
    if "configs" in restored:
        hints.append(RESTORE_APPLY_HINT)
    if "configs" in restored or "awg2" in restored:
        hints.append(RESTORE_PUSH_FULL_HINT)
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
    )


def _too_large_detail() -> str:
    return f"Размер архива превышает {MAX_BACKUP_UPLOAD_BYTES // (1024 * 1024)} МБ"


def _is_encrypted_name(file_name: str) -> bool:
    return str(file_name).lower().endswith(".enc")


def _backup_entry(result: dict) -> BackupEntry:
    data = dict(result)
    data["encrypted"] = _is_encrypted_name(data.get("file_name", ""))
    return BackupEntry(**data)


def _reject_oversized_upload(request: Request, file: UploadFile) -> None:
    """Refuse by the declared size so a huge body is never pulled into memory to be rejected."""
    declared = file.size
    if declared is None:
        raw = request.headers.get("content-length")
        try:
            total = int(raw) if raw else None
        except (TypeError, ValueError):
            total = None
        declared = total - UPLOAD_HEADER_OVERHEAD_BYTES if total is not None else None
    if declared is not None and declared > MAX_BACKUP_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=_too_large_detail(),
        )


def _stream_upload(source: BinaryIO, destination: Path, limit: int) -> int:
    """Spool the upload to disk in bounded chunks; stop as soon as it outgrows the limit."""
    written = 0
    with destination.open("wb") as dst:
        while True:
            chunk = source.read(UPLOAD_CHUNK_BYTES)
            if not chunk:
                return written
            written += len(chunk)
            if written > limit:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=_too_large_detail(),
                )
            dst.write(chunk)


@router.get("", response_model=list[BackupEntry])
def list_backups(_: User = Depends(require_admin)):
    return [_backup_entry(row) for row in _get_backup_manager().list_backups()]


def _backup_settings_response(db: Session) -> BackupSettingsResponse:
    return BackupSettingsResponse(
        auto_backup_enabled=_get_setting(db, "backup_auto_enabled", "false") == "true",
        auto_backup_days=int(_get_setting(db, "backup_auto_days", "7") or "7"),
        telegram_on_backup=_get_setting(db, "backup_telegram_enabled", "false") == "true",
        backup_az_enabled=_get_setting(db, "backup_az_enabled", "true") == "true",
        backup_awg2_enabled=_get_setting(db, "backup_awg2_enabled", "true") == "true",
        retention_count=int(_get_setting(db, "backup_retention", "5") or "5"),
        backup_password_set=backup_password_is_set(db),
    )


@router.get("/settings", response_model=BackupSettingsResponse)
def get_backup_settings(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return _backup_settings_response(db)


@router.patch("/settings", response_model=BackupSettingsResponse)
def update_backup_settings(
    payload: BackupSettingsUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    if payload.auto_backup_enabled is not None:
        _set_setting(db, "backup_auto_enabled", "true" if payload.auto_backup_enabled else "false")
    if payload.auto_backup_days is not None:
        _set_setting(db, "backup_auto_days", str(payload.auto_backup_days))
    if payload.telegram_on_backup is not None:
        _set_setting(db, "backup_telegram_enabled", "true" if payload.telegram_on_backup else "false")
    if payload.backup_az_enabled is not None:
        _set_setting(db, "backup_az_enabled", "true" if payload.backup_az_enabled else "false")
    if payload.backup_awg2_enabled is not None:
        _set_setting(db, "backup_awg2_enabled", "true" if payload.backup_awg2_enabled else "false")
    if payload.retention_count is not None:
        _set_setting(db, "backup_retention", str(payload.retention_count))
    if "backup_password" in payload.model_fields_set:
        set_backup_password(db, payload.backup_password)
    db.commit()
    return _backup_settings_response(db)


def _telegram_credentials(db: Session) -> tuple[str, list[str]] | None:
    bot_token = _get_setting(db, "telegram_bot_token")
    chat_ids = get_setting_chat_ids(lambda key, default="": _get_setting(db, key, default))
    if bot_token and chat_ids:
        return bot_token, chat_ids
    return None


def _reject_oversize_telegram_backup(exc: TelegramBackupTooLarge, *, send_to_telegram: bool) -> None:
    if send_to_telegram:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    logger.warning("Бэкап не отправлен в Telegram: %s", exc)


def _create_backup_with_optional_telegram(
    db: Session,
    *,
    include_configs: bool,
    include_antizapret_backup: bool,
    include_awg2_backup: bool,
    send_to_telegram: bool,
    panel_caption_prefix: str,
    az_caption_prefix: str,
) -> dict:
    manager = _get_backup_manager()
    config_contents: dict[str, str] | None = None
    if include_configs:
        adapter = get_active_adapter(db)
        config_contents = {
            fname: adapter.read_config_file(fname)
            for fname in BackupManager.CONFIG_FILES
        }

    awg2_archive = None
    if include_awg2_backup:
        try:
            awg2_archive = collect_awg2_backup_archive(db)
        except Exception as exc:
            if send_to_telegram:
                raise
            logger.warning("AZ-AWG2 overlay backup failed: %s", exc)

    result = manager.create_backup(
        include_configs=include_configs,
        config_contents=config_contents,
        retention=int(_get_setting(db, "backup_retention", "5") or "5"),
        awg2_archive=awg2_archive,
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

    if tg:
        bot_token, chat_ids = tg
        archive_path = manager.get_backup_path(result["file_name"])
        try:
            with telegram_backup_payload(db, chat_ids, archive_path, original_filename=result["file_name"]) as (
                recipients,
                send_path,
                send_name,
            ):
                if send_to_telegram and not recipients:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=GROUP_PAUSE_MESSAGE,
                    )
                for chat_id in recipients:
                    sent = send_tg_document(
                        bot_token,
                        chat_id,
                        str(send_path),
                        caption=f"{panel_caption_prefix}: {result['file_name']}",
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
        except TelegramBackupTooLarge as exc:
            _reject_oversize_telegram_backup(exc, send_to_telegram=send_to_telegram)

    if include_antizapret_backup:
        try:
            adapter = get_active_adapter(db)
            az_result = adapter.create_antizapret_backup()
            if tg and az_result.get("archive_path"):
                archive_name = az_result.get("archive_name") or Path(az_result["archive_path"]).name
                with adapter.antizapret_backup_file(az_result) as local_archive:
                    try:
                        with telegram_backup_payload(
                            db, tg[1], Path(local_archive), original_filename=archive_name
                        ) as (recipients, send_path, send_name):
                            for chat_id in recipients:
                                sent = send_tg_document(
                                    tg[0],
                                    chat_id,
                                    str(send_path),
                                    caption=f"{az_caption_prefix}: {archive_name}",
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
                    except TelegramBackupTooLarge as exc:
                        _reject_oversize_telegram_backup(exc, send_to_telegram=send_to_telegram)
        except HTTPException:
            raise
        except Exception as exc:
            if send_to_telegram:
                raise
            logger.warning("AntiZapret backup (client.sh 8) failed: %s", exc)

    return result


@router.post("/create", response_model=BackupEntry)
def create_backup(
    payload: BackupCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    result = _create_backup_with_optional_telegram(
        db,
        include_configs=payload.include_configs,
        include_antizapret_backup=payload.include_antizapret_backup,
        include_awg2_backup=payload.include_awg2_backup,
        send_to_telegram=payload.send_to_telegram,
        panel_caption_prefix="Бэкап AdminPanelAZ",
        az_caption_prefix="Бэкап AntiZapret",
    )

    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="settings_backup_create",
        subject_name=result["file_name"],
        client_timezone=get_client_timezone_from_request(request),
    )
    return _backup_entry(result)


@router.post("/upload", response_model=BackupEntry)
def upload_backup(
    request: Request,
    file: UploadFile = File(...),
    restore: bool = Form(False),
    password: str | None = Form(None),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    original_name = os.path.basename(file.filename or "")
    lower_name = original_name.lower()
    if not (lower_name.endswith((".tar.gz", ".tgz")) or lower_name.endswith(".enc")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ожидается архив .tar.gz или зашифрованный .enc",
        )

    _reject_oversized_upload(request, file)
    suffix = ".enc" if lower_name.endswith(".enc") else ".tar.gz"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        written = _stream_upload(file.file, tmp_path, MAX_BACKUP_UPLOAD_BYTES)
        if not written:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Файл пуст")
        manager = _get_backup_manager()
        result = manager.import_uploaded_backup(tmp_path, original_name=original_name, password=password)
    finally:
        tmp_path.unlink(missing_ok=True)

    if restore:
        restore_result = _restore_panel_and_restart(manager, result["file_name"], db)
        _record_backup_restore_side_effects(
            admin=admin,
            request=request,
            file_name=result["file_name"],
            details=f"upload:{result['file_name']}",
        )
        restore_result.pop("configs", None)
        msg = _restore_response(restore_result)
        return BackupEntry(
            file_name=result["file_name"],
            size_bytes=result["size_bytes"],
            created_at=result["created_at"],
            components=result.get("components") or [],
            summary=result.get("summary") or "",
            encrypted=_is_encrypted_name(result["file_name"]),
            restore_message=msg.message,
            restore_detail=msg.detail,
        )

    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="settings_backup_upload",
        subject_name=result["file_name"],
        client_timezone=get_client_timezone_from_request(request),
    )

    return _backup_entry(result)


@contextmanager
def _background_work_paused(manager: BackupManager):
    """Scheduled jobs stay paused until the restart; a failed restore lets them run again."""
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
    with _background_work_paused(manager):
        apply_backup_overlays(payload, mode="adapter", db=db)
        return _apply_local_restore_and_restart(manager, payload)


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
    admin: User,
    request: Request,
    file_name: str,
    details: str,
) -> None:
    """Persist audit/notify into the restored DB (after file replace + engine dispose)."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        if settings.audit_log_enabled:
            log_action(
                db,
                action="backup_restore",
                user_id=admin.id,
                username=admin.username,
                remote_addr=ip_restriction_service.get_client_ip(request),
                details=details,
            )
        admin_notify_service.send_settings_change(
            db,
            actor_username=admin.username,
            settings_key="settings_backup_restore",
            subject_name=file_name,
            client_timezone=get_client_timezone_from_request(request),
        )
    except Exception:
        logger.exception("Failed to record backup restore audit/notify for %s", file_name)
    finally:
        db.close()


@router.post("/restore", response_model=MessageResponse)
def restore_backup(
    payload: BackupRestoreRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    manager = _get_backup_manager()
    result = _restore_panel_and_restart(manager, payload.file_name, db, password=payload.password)
    _record_backup_restore_side_effects(
        admin=admin,
        request=request,
        file_name=payload.file_name,
        details=payload.file_name,
    )
    result.pop("configs", None)
    return _restore_response(result)


@router.get("/pre-restore", response_model=list[PreRestoreSnapshotEntry])
def list_pre_restore_snapshots(_: User = Depends(require_admin)):
    return [PreRestoreSnapshotEntry(**entry) for entry in _get_backup_manager().list_pre_restore_snapshots()]


@router.post("/pre-restore/{snapshot_id}/restore", response_model=MessageResponse)
def rollback_to_pre_restore_snapshot(
    snapshot_id: str,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    manager = _get_backup_manager()
    result = _rollback_and_restart(manager, snapshot_id)
    _record_backup_restore_side_effects(
        admin=admin,
        request=request,
        file_name=f"копия перед восстановлением {snapshot_id}",
        details=f"pre-restore:{snapshot_id}",
    )
    result.pop("configs", None)
    return _restore_response(result)


@router.delete("/pre-restore/{snapshot_id}", response_model=MessageResponse)
def delete_pre_restore_snapshot(snapshot_id: str, _: User = Depends(require_admin)):
    _get_backup_manager().delete_pre_restore_snapshot(snapshot_id)
    return MessageResponse(message="Копия перед восстановлением удалена")


@router.delete("/{file_name}", response_model=MessageResponse)
def delete_backup(file_name: str, _: User = Depends(require_admin)):
    _get_backup_manager().delete_backup(file_name)
    return MessageResponse(message=f"Архив {file_name} удалён")


@router.get("/{file_name}/download")
def download_backup(file_name: str, _: User = Depends(require_admin)):
    path = _get_backup_manager().get_backup_path(file_name)
    media_type = (
        "application/octet-stream"
        if path.name.endswith(BackupManager.ENCRYPTED_ARCHIVE_SUFFIX)
        else "application/gzip"
    )
    return FileResponse(path, filename=file_name, media_type=media_type)


def test_backup_telegram(
    payload: BackupTestTelegramRequest = BackupTestTelegramRequest(),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Used by Telegram bot handlers; HTTP route removed (orphaned FE)."""
    bot_token = _get_setting(db, "telegram_bot_token")
    chat_ids = get_setting_chat_ids(lambda key, default="": _get_setting(db, key, default))
    if not bot_token or not chat_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Укажите токен бота и получателей бэкапов в настройках Telegram",
        )

    active = background_task_service.find_active_task("app_backup_test_tg")
    if active:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "Тестовая отправка бэкапа уже выполняется", "active_task_id": active.id},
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
            return {
                "message": f"Бэкап отправлен в Telegram: {result['file_name']}{az_summary}",
                "file_name": result["file_name"],
            }
        finally:
            task_db.close()

    task = background_task_service.enqueue_background_task(
        "app_backup_test_tg",
        _task,
        created_by_username=admin.username,
        queued_message="Создание бэкапа и отправка в Telegram поставлены в очередь",
    )
    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="settings_backup_test_telegram",
        subject_name="test_telegram",
    )
    return background_task_service.build_accepted_payload(
        task,
        "Создание бэкапа и отправка в Telegram запущены в фоне.",
    )
