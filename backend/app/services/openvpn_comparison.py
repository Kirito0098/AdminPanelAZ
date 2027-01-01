"""OpenVPN comparison and explicit, node-bound checkpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import ForeignKey, JSON
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.database import Base
from app.models import User
from app.services.action_log import log_action
from app.services.node_manager import get_active_node, get_adapter_for_node
from app.services.node_sync.groups import (
    find_sync_group_for_primary,
    get_replica_nodes,
    is_auto_sync_enabled,
    require_ha_primary_for_config_ops,
)
from app.services.node_sync.replica_apply import enqueue_replica_apply
from app.services.shared_helpers import utcnow_naive


class OpenVpnCheckpoint(Base):
    __tablename__ = "openvpn_checkpoints"
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True)
    desired: Mapped[dict | None] = mapped_column(JSON)
    snapshot: Mapped[dict | None] = mapped_column(JSON)
    captured_at: Mapped[datetime | None]


class Values(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mtu_openvpn: int | Literal["mixed"] | None = None
    mtu_wireguard: int | Literal["mixed"] | None = None
    dco: Literal["on", "off", "mixed", "unknown"] = "unknown"


class SnapshotAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["capture", "snapshot", "desired", "align"]
    node_id: int
    current: Values
    target: Values
    replicas: list[int]


def summary(state: dict) -> dict:
    return Values.model_validate({k: state[k] for k in Values.model_fields if k in state}).model_dump()


def valid(values: dict) -> dict:
    result = {}
    for key in ("mtu_openvpn", "mtu_wireguard"):
        value = values.get(key)
        if isinstance(value, int) and 1280 <= value <= 1420:
            result[key] = value
    if values.get("dco") in ("on", "off"):
        result["dco"] = values["dco"]
    return result


def remember(db: Session, node_id: int, state: dict) -> None:
    row = db.get(OpenVpnCheckpoint, node_id)
    if row is None:
        row = OpenVpnCheckpoint(node_id=node_id)
        db.add(row)
    row.desired = {**(row.desired or {}), **valid(state)}
    db.commit()


def comparison(db: Session) -> dict:
    node = get_active_node(db)
    node_id, name = node.id, node.name
    group = find_sync_group_for_primary(db, node_id)
    auto = bool(group and is_auto_sync_enabled(group))
    saved = db.get(OpenVpnCheckpoint, node_id)
    panel = saved.desired if saved else None
    checkpoint = saved.snapshot if saved else None
    captured = saved.captured_at if saved else None
    primary = get_adapter_for_node(node)
    peers = [(n.id, n.name, get_adapter_for_node(n)) for n in (get_replica_nodes(db, group) if group else [])]
    db.commit()
    current = summary(primary.get_openvpn_tuning())
    rows = []
    for replica_id, replica_name, adapter in peers:
        try:
            values = summary(adapter.get_openvpn_tuning())
        except Exception:  # noqa: BLE001 - offline or older agents do not invalidate healthy nodes.
            values = None
        rows.append({"id": replica_id, "name": replica_name, "values": values})
    return {
        "node_id": node_id,
        "name": name,
        "current": current,
        "replicas": rows,
        "auto": auto,
        "desired": panel,
        "snapshot": checkpoint,
        "captured_at": captured,
    }


def restore(db: Session, user: User, payload: SnapshotAction) -> dict:
    node = get_active_node(db)
    require_ha_primary_for_config_ops(db, node=node)
    node_id, actor, actor_id = node.id, user.username, user.id
    adapter = get_adapter_for_node(node)
    group = find_sync_group_for_primary(db, node_id)
    auto = bool(group and is_auto_sync_enabled(group))
    peers = sorted(n.id for n in get_replica_nodes(db, group)) if group else []
    if payload.node_id != node_id or peers != sorted(payload.replicas):
        raise HTTPException(409, "Состав узлов изменился. Обновите сравнение.")
    row = db.get(OpenVpnCheckpoint, node_id)
    source = payload.source
    expected = getattr(row, source, None) if source in ("snapshot", "desired") else payload.current.model_dump()
    if not expected or valid(expected) != valid(payload.target.model_dump()) or not valid(expected):
        raise HTTPException(409, "Сохранённые значения изменились или недоступны. Обновите сравнение.")
    target = valid(expected)
    db.commit()
    current = summary(adapter.get_openvpn_tuning())
    if current != payload.current.model_dump():
        raise HTTPException(409, "Значения на узле изменились. Обновите сравнение.")
    tasks = []
    if source == "capture":
        row = db.get(OpenVpnCheckpoint, node_id)
        if row is None:
            row = OpenVpnCheckpoint(node_id=node_id)
            db.add(row)
        row.snapshot = target
        row.captured_at = utcnow_naive()
        db.commit()
    else:
        if source == "align" and not (auto and peers):
            raise HTTPException(409, "Автосинхронизация реплик недоступна")
        changes = {key: value for key, value in target.items() if current.get(key) != value}
        mtu = {key: target.get(key) for key in ("mtu_openvpn", "mtu_wireguard")}
        if source != "align" and any(k in changes for k in mtu):
            adapter.apply_mtu(openvpn_mtu=changes.get("mtu_openvpn"), wireguard_mtu=changes.get("mtu_wireguard"))
        if source != "align" and "dco" in changes:
            try:
                adapter.apply_dco(changes["dco"] == "on")
            except Exception as exc:  # noqa: BLE001 - explicitly report a partial restore if MTU was saved.
                if any(k in changes for k in mtu):
                    raise HTTPException(502, "MTU применён, но DCO изменить не удалось. Проверьте узел.") from exc
                raise
        if source != "align":
            remember(db, node_id, target)
        if auto:
            if any(mtu.values()):
                tasks.append(
                    enqueue_replica_apply(
                        db,
                        node_id,
                        "openvpn_mtu",
                        {
                            "openvpn_mtu": mtu["mtu_openvpn"],
                            "wireguard_mtu": mtu["mtu_wireguard"],
                        },
                        created_by_username=actor,
                    )
                )
            if "dco" in target:
                tasks.append(
                    enqueue_replica_apply(
                        db,
                        node_id,
                        "openvpn_dco",
                        {
                            "enabled": target["dco"] == "on",
                        },
                        created_by_username=actor,
                    )
                )
    log_action(
        db, action="openvpn_snapshot", user_id=actor_id, username=actor, details=f"node_id={node_id} source={source}"
    )
    return {"tasks": [t for t in tasks if t]}
