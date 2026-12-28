from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Literal

from app.config import get_settings
from app.services.awg2 import Awg2NotInstalledError, Awg2Service
from app.services.backup_manager import BackupManager
from app.services.backup_nodes import save_node_layers
from app.services.node_manager import get_adapter_for_node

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
    node=None,
    backup_root: Path | None = None,
    config_root: Path | None = None,
) -> list[str]:
    """Apply backup overlays and return user-visible warnings for failed steps."""
    if mode == "local":
        return _apply_local(payload, config_root=config_root)
    if mode == "adapter":
        if db is None or node is None or backup_root is None:
            raise ValueError("adapter mode requires db, node and backup_root")
        return _apply_adapter(payload, db=db, node=node, backup_root=backup_root)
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


def _apply_adapter(payload: dict, *, db, node, backup_root: Path) -> list[str]:
    warnings: list[str] = []
    configs = payload.get("configs") or {}
    data = (payload.get("_files") or {}).get("awg2")
    if not configs and not data:
        return warnings
    node_id, node_name = node.id, node.name
    try:
        adapter = get_adapter_for_node(node)
        try:
            db.commit()
        except Exception:  # noqa: BLE001 - closing read tx before node calls is best-effort
            db.rollback()
        payload["node_copy"] = str(
            save_node_layers(adapter, node_id, backup_root, configs=list(configs), awg2=bool(data))
        )
    except Exception as exc:
        logger.warning("Could not save the current state of node %s before a restore: %s", node_id, exc)
        return [
            _with_detail(
                f"Списки AntiZapret и слой AWG 2.0 на узле «{node_name}» не изменены: "
                "не удалось сохранить их текущее состояние",
                getattr(exc, "detail", None) or exc,
            )
        ]
    try:
        for filename, content in configs.items():
            adapter.write_config_file(filename, content)
    except Exception as exc:
        logger.warning("Could not restore AntiZapret routing lists: %s", exc)
        warnings.append(_with_detail(f"Списки AntiZapret не восстановлены на узле «{node_name}»", exc))

    if not data:
        return warnings
    try:
        # HA replicas are left to a manual sync: a task queued here would be cut by the panel restart.
        runtime = adapter.restore_awg2_backup(data)
        if runtime.get("success") is False:
            logger.warning(
                "AZ-AWG2 runtime apply after panel restore failed: %s",
                runtime.get("errors") or [],
            )
            warnings.append(
                _with_detail(
                    f"Слой AWG 2.0 не применён на узле «{node_name}» после восстановления",
                    runtime.get("errors") or runtime.get("error"),
                )
            )
    except Exception as exc:
        logger.warning("Could not restore AZ-AWG2 overlay from panel backup: %s", exc)
        warnings.append(_with_detail(f"Слой AWG 2.0 не восстановлен на узле «{node_name}»", exc))
    return warnings
