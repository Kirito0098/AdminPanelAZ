"""Copy of a replica's own keys and clients, taken before its first full sync replaces them."""

from __future__ import annotations

import logging
import shutil
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import NodeSyncGroup
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.groups import get_replica_nodes

logger = logging.getLogger(__name__)

REPLICA_COPIES_DIR = "ha-replica-copies"

def _has_awg2(adapter) -> bool:
    try:
        return bool(adapter.get_awg2_health().get("installed"))
    except HTTPException as exc:
        if exc.status_code in (404, 405):  # an old agent knows nothing about AWG 2.0
            return False
        raise


def save_replica_copies(db: Session, group: NodeSyncGroup) -> list[str]:
    """Save every replica on the panel host; raises when one cannot be saved (nothing is changed yet)."""
    # shortcut: copies are never pruned (a retry must not push out the original one), prune by age if they pile up
    root = Path(get_settings().backup_root) / REPLICA_COPIES_DIR
    saved: list[str] = []
    for node in get_replica_nodes(db, group):
        node_id, node_name = node.id, node.name
        adapter = get_adapter_for_node(node)
        # The archive takes minutes: no SQLite transaction may stay open meanwhile.
        db.commit()
        target = root / f"node-{node_id}-{datetime.utcnow():%Y%m%d-%H%M%S}"
        try:
            target.mkdir(mode=0o700, parents=True)
            info = adapter.create_antizapret_backup()
            with adapter.antizapret_backup_file(info) as archive:
                shutil.copyfile(archive, target / "antizapret.tar.gz")
            if _has_awg2(adapter):
                (target / "az-awg2.tar.gz").write_bytes(adapter.export_awg2_backup())
            for path in target.iterdir():
                path.chmod(0o600)
        except Exception as exc:
            shutil.rmtree(target, ignore_errors=True)
            detail = getattr(exc, "detail", None) or exc
            raise RuntimeError(
                f"Не удалось сохранить копию реплики «{node_name}» перед первой синхронизацией, "
                f"реплика не изменена: {detail}"
            ) from exc
        saved.append(str(target))
    return saved
