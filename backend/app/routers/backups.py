import logging
import os
import tempfile
from pathlib import Path
from typing import BinaryIO

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import get_db
from app.models import User
from app.schemas import (
    BackupCreateRequest,
    BackupEntry,
    BackupLabel,
    BackupRestoreCounts,
    BackupRestoreRequest,
    BackupSettingsResponse,
    BackupSettingsUpdate,
    BackupTestTelegramRequest,
    MessageResponse,
    PreRestoreSnapshotEntry,
)
from app.services import backup_operations
from app.services.admin_action_context import actor_from_request, audit_admin_action
from app.services.admin_notify import admin_notify_service
from app.services.backup_manager import BackupManager
from app.services.backup_operations import (
    RESTORE_APPLY_HINT,
    RESTORE_BUSY_MESSAGE,
    RESTORE_PAUSE_TIMEOUT_SECONDS,
    RESTORE_PUSH_FULL_HINT,
    RESTORE_RESTART_MESSAGE,
    _apply_local_restore_and_restart,
    _backup_entry,
    _background_work_paused,
    _create_backup_with_optional_telegram,
    _dispose_db_engines,
    _get_backup_manager,
    _is_encrypted_name,
    _project_root,
    _record_backup_restore_side_effects,
    _restore_panel_and_restart,
    _restore_response,
    _rollback_and_restart,
    _schedule_panel_restart_after_restore,
    _telegram_credentials,
)

router = APIRouter(prefix="/backups", tags=["backups"])
logger = logging.getLogger(__name__)
MAX_BACKUP_UPLOAD_BYTES = 200 * 1024 * 1024
UPLOAD_CHUNK_BYTES = 1024 * 1024
UPLOAD_HEADER_OVERHEAD_BYTES = 1024 * 1024


def _too_large_detail() -> str:
    return f"Размер архива превышает {MAX_BACKUP_UPLOAD_BYTES // (1024 * 1024)} МБ"


def _reject_oversized_upload(request: Request, file: UploadFile) -> None:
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
def list_backups(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return backup_operations.list_backups(db)


@router.get("/settings", response_model=BackupSettingsResponse)
def get_backup_settings(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return backup_operations.get_backup_settings(db)


@router.patch("/settings", response_model=BackupSettingsResponse)
def update_backup_settings(
    payload: BackupSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return backup_operations.update_backup_settings(db, payload, actor_from_request(admin, request))


@router.post("/create", response_model=BackupEntry)
def create_backup(
    payload: BackupCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return backup_operations.create_backup(
        db,
        payload,
        actor_from_request(admin, request),
        create_fn=_create_backup_with_optional_telegram,
    )


@router.post("/upload", response_model=BackupEntry)
def upload_backup(
    request: Request,
    file: UploadFile = File(...),
    restore: bool = Form(False),
    password: str | None = Form(None),
    node_id: int | None = Form(None),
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

    actor = actor_from_request(admin, request)
    audit_admin_action(db, actor, "settings_backup_upload", f"file={result['file_name']}")
    if restore:
        restore_result = _restore_panel_and_restart(
            manager, result["file_name"], db, password=password, node_id=node_id
        )
        _record_backup_restore_side_effects(
            actor=actor,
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
        actor_username=actor.username or "",
        settings_key="settings_backup_upload",
        subject_name=result["file_name"],
        client_timezone=actor.client_timezone,
    )
    return _backup_entry(result, db)


@router.post("/restore/compare", response_model=BackupRestoreCounts)
def compare_restore_counts(payload: BackupRestoreRequest, _: User = Depends(require_admin)):
    return _get_backup_manager().compare_restore_counts(payload.file_name, payload.password)


@router.post("/restore", response_model=MessageResponse)
def restore_backup(
    payload: BackupRestoreRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return backup_operations.restore_backup(db, payload, actor_from_request(admin, request))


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
    return backup_operations.rollback_to_pre_restore_snapshot(snapshot_id, db, actor_from_request(admin, request))


@router.delete("/pre-restore/{snapshot_id}", response_model=MessageResponse)
def delete_pre_restore_snapshot(snapshot_id: str, _: User = Depends(require_admin)):
    _get_backup_manager().delete_pre_restore_snapshot(snapshot_id)
    return MessageResponse(message="Копия перед восстановлением удалена")


@router.patch("/{file_name}/label")
def label_archive(
    file_name: str, payload: BackupLabel, request: Request,
    db: Session = Depends(get_db), admin: User = Depends(require_admin),
):
    _get_backup_manager().label_archive(file_name, payload.comment, payload.pinned)
    audit_admin_action(db, actor_from_request(admin, request), "settings_backup_label", f"file={file_name}")
    return {"ok": True}


@router.delete("/{file_name}", response_model=MessageResponse)
def delete_backup(
    file_name: str,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    return backup_operations.delete_backup(file_name, actor_from_request(admin, request), db)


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
    return backup_operations.test_backup_telegram(
        db, payload, actor_from_request(admin, None)
    )


__all__ = [
    "router",
    "MAX_BACKUP_UPLOAD_BYTES",
    "RESTORE_APPLY_HINT",
    "RESTORE_BUSY_MESSAGE",
    "RESTORE_PAUSE_TIMEOUT_SECONDS",
    "RESTORE_PUSH_FULL_HINT",
    "RESTORE_RESTART_MESSAGE",
    "_apply_local_restore_and_restart",
    "_backup_entry",
    "_background_work_paused",
    "_create_backup_with_optional_telegram",
    "_dispose_db_engines",
    "_get_backup_manager",
    "_is_encrypted_name",
    "_project_root",
    "_record_backup_restore_side_effects",
    "_restore_panel_and_restart",
    "_restore_response",
    "_rollback_and_restart",
    "_schedule_panel_restart_after_restore",
    "_telegram_credentials",
]
