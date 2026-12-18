from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Literal

from app.config import get_settings
from app.services.awg2 import Awg2NotInstalledError, Awg2Service
from app.services.backup_manager import BackupManager
from app.services.node_manager import get_active_adapter

logger = logging.getLogger(__name__)


def _error_text(errors: object) -> str:
    if not errors:
        return ""
    if isinstance(errors, bytes):
        return errors.decode("utf-8", errors="replace").strip()
    if isinstance(errors, str):
        return errors.strip()
    if not isinstance(errors, (list, tuple, set)):
        errors = [errors]
    parts: list[str] = []
    for item in errors:
        if isinstance(item, dict):
            label = item.get("node_name") or item.get("interface")
            text = item.get("error") or item.get("stderr") or item.get("message") or item.get("detail")
            if not text:
                text = "; ".join(f"{key}: {value}" for key, value in item.items() if value)
            text = str(text).strip() if text else ""
            if text and label:
                parts.append(f"{label}: {text}")
            elif text:
                parts.append(text)
        elif item:
            parts.append(str(item))
    return "; ".join(part for part in parts if part.strip())


def _with_detail(prefix: str, detail: object) -> str:
    text = _error_text(detail)
    return f"{prefix}: {text}" if text else prefix


def apply_backup_overlays(
    payload: dict,
    *,
    mode: Literal["adapter", "local"],
    db=None,
    config_root: Path | None = None,
) -> list[str]:
    """Apply backup overlays and return user-visible warnings for failed steps."""
    if mode == "local":
        return _apply_local(payload, config_root=config_root)
    if mode == "adapter":
        if db is None:
            raise ValueError("adapter mode requires db")
        return _apply_adapter(payload, db=db)
    raise ValueError(f"unknown overlay mode: {mode}")


def _apply_local(payload: dict, *, config_root: Path | None) -> list[str]:
    warnings: list[str] = []
    root = config_root or (
        Path(os.environ.get("ANTIZAPRET_PATH") or get_settings().antizapret_path) / "config"
    )
    configs = payload.get("configs") or {}
    try:
        root.mkdir(parents=True, exist_ok=True)
        for filename, content in configs.items():
            if filename not in BackupManager.CONFIG_FILES:
                continue
            (root / filename).write_text(content, encoding="utf-8")
    except Exception as exc:
        logger.warning("Could not restore AntiZapret routing lists: %s", exc)
        warnings.append(_with_detail("Списки AntiZapret не восстановлены на VPN-узле", exc))

    data = (payload.get("_files") or {}).get("awg2")
    if not data:
        return warnings
    try:
        service = Awg2Service()
        service.import_narrow_backup(data)
        runtime = service.apply_runtime()
        if runtime.get("success") is False:
            logger.warning(
                "AZ-AWG2 runtime apply after panel restore failed: %s",
                runtime.get("errors") or [],
            )
            warnings.append(
                _with_detail(
                    "Слой AWG 2.0 не применён после восстановления",
                    runtime.get("errors") or runtime.get("error"),
                )
            )
    except Awg2NotInstalledError as exc:
        logger.warning("AZ-AWG2 overlay skipped (not installed): %s", exc)
        warnings.append(_with_detail("Слой AWG 2.0 не восстановлен (слой не установлен)", exc))
    except Exception as exc:
        logger.warning("Could not restore AZ-AWG2 overlay from panel backup: %s", exc)
        warnings.append(_with_detail("Слой AWG 2.0 не восстановлен", exc))
    return warnings


def _apply_adapter(payload: dict, *, db) -> list[str]:
    warnings: list[str] = []
    configs = payload.get("configs") or {}
    if configs:
        try:
            adapter = get_active_adapter(db)
            try:
                db.commit()
            except Exception:  # noqa: BLE001 - closing read tx before node calls is best-effort
                db.rollback()
            for filename, content in configs.items():
                adapter.write_config_file(filename, content)
        except Exception as exc:
            logger.warning("Could not restore AntiZapret routing lists: %s", exc)
            warnings.append(_with_detail("Списки AntiZapret не восстановлены на VPN-узле", exc))

    data = (payload.get("_files") or {}).get("awg2")
    if not data:
        return warnings
    try:
        adapter = get_active_adapter(db)
        try:
            db.commit()
        except Exception:  # noqa: BLE001 - closing read tx before node calls is best-effort
            db.rollback()
        runtime = adapter.restore_awg2_backup(data)
        if runtime.get("success") is False:
            logger.warning(
                "AZ-AWG2 runtime apply after panel restore failed: %s",
                runtime.get("errors") or [],
            )
            warnings.append(
                _with_detail(
                    "Слой AWG 2.0 не применён после восстановления",
                    runtime.get("errors") or runtime.get("error"),
                )
            )
            return warnings
        from app.routers.awg2 import _enqueue_ha_awg2_from_active

        # Queue HA push so panel restore HTTP does not wait on replica AWG2 copy.
        ha = _enqueue_ha_awg2_from_active(db)
        if ha.get("errors"):
            logger.warning("AZ-AWG2 HA sync after panel restore: %s", ha["errors"])
            warnings.append(
                _with_detail("Не удалось запустить HA-синхронизацию слоя AWG 2.0", ha.get("errors"))
            )
        elif ha.get("queued"):
            logger.info("AZ-AWG2 HA sync queued after panel restore: %s", ha.get("task_id"))
    except Exception as exc:
        logger.warning("Could not restore AZ-AWG2 overlay from panel backup: %s", exc)
        warnings.append(_with_detail("Слой AWG 2.0 не восстановлен", exc))
    return warnings
