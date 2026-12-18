"""AAAA answer switch (:: / NODATA) for the AntiZapret resolvers of the active node."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import get_db
from app.models import User
from app.schemas import DnsAaaaStateOut, DnsAaaaUpdate
from app.services.action_log import log_action
from app.services.file_editor import EDITABLE_FILES
from app.services.kresd_aaaa import AAAA_TARGETS, aaaa_mode, with_aaaa_nodata
from app.services.node_manager import get_active_adapter, get_active_node
from app.services.node_sync.config_sync import maybe_replicate_config_files
from app.services.node_sync.groups import require_ha_primary_for_config_ops

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/dns-aaaa", tags=["dns-aaaa"])


def _state(adapter, warnings: list[str] | None = None) -> DnsAaaaStateOut:
    modes = {target: aaaa_mode(adapter.read_config_file(EDITABLE_FILES[key])) for target, key in AAAA_TARGETS.items()}
    return DnsAaaaStateOut(**modes, warnings=list(warnings or []))


def _replication_warnings(result: Any) -> list[str]:
    if not isinstance(result, dict):
        return []
    warnings: list[str] = []
    errors = result.get("errors") or []
    if isinstance(errors, list):
        for entry in errors:
            if isinstance(entry, dict):
                node_name = entry.get("node_name") or entry.get("node_id") or "реплика"
                error = entry.get("error") or entry.get("message") or "ошибка синхронизации"
                warnings.append(f"Реплика «{node_name}»: {error}")
            elif entry:
                warnings.append(f"Реплика: {entry}")
    if not warnings and result.get("success") is False and not result.get("skipped"):
        warnings.append("Не удалось синхронизировать файл на HA-реплики")
    return warnings


@router.get("", response_model=DnsAaaaStateOut)
def get_dns_aaaa(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return _state(get_active_adapter(db))


@router.put("", response_model=DnsAaaaStateOut)
def set_dns_aaaa(
    payload: DnsAaaaUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    require_ha_primary_for_config_ops(db)
    adapter = get_active_adapter(db)
    key = AAAA_TARGETS[payload.target]
    filename = EDITABLE_FILES[key]
    content = adapter.read_config_file(filename)
    try:
        updated = with_aaaa_nodata(content, payload.nodata)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Блок AAAA в {filename} изменён вручную — поправьте его в Редакторе файлов",
        ) from exc
    warnings: list[str] = []
    if updated != content:
        adapter.write_config_file(filename, updated)
        replication = maybe_replicate_config_files(
            db,
            node_id=get_active_node(db).id,
            file_keys=[key],
            run_doall=False,
            content_overrides={key: updated},
        )
        warnings = _replication_warnings(replication)
        for warning in warnings:
            logger.warning("dns aaaa replication: %s", warning)
        log_action(
            db,
            action="dns_aaaa_mode",
            user_id=current_user.id,
            username=current_user.username,
            details=f"target={payload.target};nodata={payload.nodata}",
        )
    return _state(adapter, warnings)
