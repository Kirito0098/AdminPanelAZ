"""Which VPN node the routing lists and the AWG 2.0 layer of a panel backup belong to."""

from __future__ import annotations

import json
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import Node
from app.services.node_manager import get_active_node, is_ha_replica_node, is_vpn_node

logger = logging.getLogger(__name__)

NODE_COPIES_DIR = "node-before-restore"
NODE_COPIES_KEEP = 3


def describe_node(node: Node) -> dict:
    return {
        "id": node.id,
        "name": node.name,
        "host": node.host,
        "port": node.port,
        "is_local": bool(node.is_local),
    }


def parse_node(raw: object) -> dict | None:
    """Node description from an uploaded archive or a sidecar file; anything unexpected means "unknown"."""
    if isinstance(raw, bytes):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), int) or not str(raw.get("name") or "").strip():
        return None
    return {
        "id": raw["id"],
        "name": str(raw["name"])[:255],
        "host": str(raw.get("host") or ""),
        "port": raw.get("port"),
        "is_local": raw.get("is_local") is True,
    }


def backup_source_node(db: Session) -> Node | None:
    """The node every layer of one backup is taken from; asked once, so a switch cannot mix two nodes."""
    try:
        return get_active_node(db)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_409_CONFLICT:  # the admin's tab shows another node
            raise
        logger.warning("Backup without node layers: %s", exc.detail)
        return None


def _restore_candidates(db: Session) -> list[Node]:
    """An HA replica gets its lists from the primary node."""
    return [
        node for node in db.query(Node).order_by(Node.id) if is_vpn_node(node) and not is_ha_replica_node(db, node)
    ]


def nodes_left_out(db: Session, source: Node | None) -> list[str]:
    source_id = source.id if source is not None else None
    return [node.name for node in _restore_candidates(db) if node.id != source_id]


def match_backup_node(db: Session, source: dict | None) -> Node | None:
    """The node of this panel the archive was taken from; ``None`` when the admin has to choose."""
    nodes = _restore_candidates(db)
    if source is None:
        return nodes[0] if len(nodes) == 1 else None
    if source["is_local"]:
        return next((node for node in nodes if node.is_local), None)
    remote = [node for node in nodes if not node.is_local]
    same_address = [node for node in remote if (node.host, node.port) == (source["host"], source["port"])]
    same_record = [node for node in remote if (node.id, node.name) == (source["id"], source["name"])]
    return next(iter(same_address or same_record), None)


def resolve_restore_node(db: Session, source: dict | None, node_id: int | None) -> Node:
    if node_id is not None:
        node = next((item for item in _restore_candidates(db) if item.id == node_id), None)
        if node is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="На этот узел восстановить нельзя: его нет в панели, это прокси или реплика HA-группы",
            )
        return node
    node = match_backup_node(db, source)
    if node is None:
        origin = f"снят с узла «{source['name']}», такого узла в панели нет" if source else "не хранит имя узла"
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Архив {origin}. В веб-панели выберите, на какой узел вернуть списки AntiZapret и слой AWG 2.0, "
                "или восстановите только данные панели. Ничего не изменено"
            ),
        )
    return node


def save_node_layers(adapter, node_id: int, backup_root: Path, *, configs: list[str], awg2: bool) -> Path:
    """Keep the node's current lists and AWG 2.0 layer: a restore replaces them for good."""
    from app.services.node_sync.replica_copy import _has_awg2

    root = backup_root / NODE_COPIES_DIR
    target = root / f"node-{node_id}-{datetime.utcnow():%Y%m%d-%H%M%S-%f}"
    target.mkdir(mode=0o700, parents=True)
    try:
        for name in configs:
            (target / name).write_text(adapter.read_config_file(name), encoding="utf-8")
        if awg2 and _has_awg2(adapter):
            (target / "az-awg2.tar.gz").write_bytes(adapter.export_awg2_backup())
        for path in target.iterdir():
            os.chmod(path, 0o600)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    for old in sorted(root.glob(f"node-{node_id}-*"), reverse=True)[NODE_COPIES_KEEP:]:
        shutil.rmtree(old, ignore_errors=True)
    return target
