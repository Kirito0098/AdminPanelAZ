"""File-based CIDR update pipeline (download providers)."""
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from app.services.plural import FILES, plural_ru
from app.services.cidr.constants import IP_FILES
from app.services.cidr.list_files import write_list_bytes
from app.services.cidr.pipeline.constants import RUNTIME_BACKUP_RETENTION_SECONDS
from app.services.cidr.pipeline import constants


def _make_runtime_backup(files):
    _prune_runtime_backups()

    backup_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = os.path.join(constants.RUNTIME_BACKUP_ROOT, backup_stamp)
    os.makedirs(backup_dir, exist_ok=True)

    copied = []
    for file_name in files:
        source_path = os.path.join(constants.LIST_DIR, file_name)
        if not os.path.exists(source_path):
            continue
        shutil.copyfile(source_path, os.path.join(backup_dir, file_name))
        copied.append(file_name)

    return backup_dir, copied

def _prune_runtime_backups(now_ts=None, retention_seconds=RUNTIME_BACKUP_RETENTION_SECONDS):
    if retention_seconds <= 0:
        return []

    os.makedirs(constants.RUNTIME_BACKUP_ROOT, exist_ok=True)

    current_ts = float(now_ts) if now_ts is not None else datetime.now(timezone.utc).timestamp()
    cutoff_ts = current_ts - float(retention_seconds)
    removed_dirs = []

    for entry_name in os.listdir(constants.RUNTIME_BACKUP_ROOT):
        entry_path = os.path.join(constants.RUNTIME_BACKUP_ROOT, entry_name)
        if not os.path.isdir(entry_path):
            continue

        try:
            if os.path.getmtime(entry_path) > cutoff_ts:
                continue
            shutil.rmtree(entry_path)
            removed_dirs.append(entry_name)
        except OSError:
            continue

    return removed_dirs

def _emit_progress(progress_callback, percent, stage):
    if progress_callback is None:
        return
    try:
        safe_percent = max(0, min(100, int(percent)))
    except (TypeError, ValueError):
        safe_percent = 0

    text = str(stage or "").strip() or "Выполняется операция"
    progress_callback(safe_percent, text)

def list_runtime_backups() -> list[dict]:
    """List available runtime backup stamps (newest first)."""
    root = constants.RUNTIME_BACKUP_ROOT
    if not os.path.isdir(root):
        return []

    backups: list[dict] = []
    for entry_name in os.listdir(root):
        entry_path = os.path.join(root, entry_name)
        if not os.path.isdir(entry_path):
            continue
        files = sorted(
            name
            for name in os.listdir(entry_path)
            if name in IP_FILES and os.path.isfile(os.path.join(entry_path, name))
        )
        if not files:
            continue
        try:
            mtime = os.path.getmtime(entry_path)
        except OSError:
            mtime = 0.0
        backups.append(
            {
                "stamp": entry_name,
                "files": files,
                "file_count": len(files),
                "mtime": mtime,
            }
        )

    backups.sort(key=lambda item: item["mtime"], reverse=True)
    return backups

def rollback_from_runtime_backup(
    backup_stamp: str,
    selected_files=None,
    progress_callback=None,
):
    """Restore controller LIST_DIR files from a runtime_backups stamp."""
    _emit_progress(progress_callback, 3, "Подготовка к откату из runtime_backups")

    if not backup_stamp or not str(backup_stamp).strip():
        _emit_progress(progress_callback, 100, "Откат завершен")
        return {
            "success": False,
            "message": "Не указан stamp резервной копии",
            "restored": [],
            "missing": [],
            "backup_stamp": backup_stamp,
        }

    safe_stamp = os.path.basename(str(backup_stamp).strip())
    backup_dir = os.path.join(constants.RUNTIME_BACKUP_ROOT, safe_stamp)
    if not os.path.isdir(backup_dir):
        _emit_progress(progress_callback, 100, "Откат завершен")
        return {
            "success": False,
            "message": f"Резервная копия {safe_stamp} не найдена",
            "restored": [],
            "missing": [],
            "backup_stamp": safe_stamp,
        }

    available = sorted(
        name
        for name in os.listdir(backup_dir)
        if name in IP_FILES and os.path.isfile(os.path.join(backup_dir, name))
    )
    if not available:
        _emit_progress(progress_callback, 100, "Откат завершен")
        return {
            "success": False,
            "message": f"В резервной копии {safe_stamp} нет CIDR-файлов",
            "restored": [],
            "missing": [],
            "backup_stamp": safe_stamp,
        }

    requested = list(selected_files) if selected_files else list(available)
    valid_requested = [name for name in requested if name in IP_FILES]
    if selected_files and not valid_requested:
        # Only unknown/traversal names were sent: keep the whole stamp as the safe fallback.
        valid_requested = list(available)
    normalized = [name for name in valid_requested if name in available]
    missing = [name for name in valid_requested if name not in available]
    if not normalized:
        _emit_progress(progress_callback, 100, "Откат завершен")
        return {
            "success": False,
            "message": (
                f"В резервной копии {safe_stamp} нет выбранных провайдеров: "
                + ", ".join(missing)
            ),
            "restored": [],
            "missing": missing,
            "backup_stamp": safe_stamp,
            "backup_dir": backup_dir,
            "backup_files": available,
        }

    restored = []
    total_files = len(normalized)
    for index, file_name in enumerate(normalized, start=1):
        progress_start = 8 + int(((index - 1) / max(total_files, 1)) * 90)
        _emit_progress(progress_callback, progress_start, f"Восстановление {file_name}")

        source_path = os.path.join(backup_dir, file_name)
        target_path = os.path.join(constants.LIST_DIR, file_name)
        if not os.path.isfile(source_path):
            missing.append(file_name)
            continue
        write_list_bytes(Path(target_path), Path(source_path).read_bytes())
        restored.append(file_name)

    success = bool(restored)
    if restored and missing:
        message = "Откат из runtime_backups выполнен частично"
    elif restored:
        message = f"Восстановлено из {safe_stamp}: {plural_ru(len(restored), FILES)}"
    else:
        message = "Не удалось восстановить файлы из runtime_backups"

    _emit_progress(progress_callback, 100, "Откат CIDR-файлов завершен")
    return {
        "success": success,
        "message": message,
        "restored": restored,
        "missing": missing,
        "backup_stamp": safe_stamp,
        "backup_dir": backup_dir,
        "backup_files": available,
    }

