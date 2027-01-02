"""OpenVPN comparison and explicit, node-bound checkpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ForeignKey, JSON
from sqlalchemy.dialects.sqlite import insert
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


class OpenVpnBaseline(Base):
    __tablename__ = "openvpn_baselines"
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True)
    values: Mapped[dict] = mapped_column(JSON)
    captured_at: Mapped[datetime]
    installed: Mapped[bool]


class Values(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mtu_openvpn: int | Literal["mixed"] | None = None
    mtu_wireguard: int | Literal["mixed"] | None = None
    dco: Literal["on", "off", "mixed", "unknown"] = "unknown"


class SnapshotAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["capture", "snapshot", "desired", "align", "baseline"]
    node_id: int
    current: Values
    target: Values
    replicas: list[int]
    auto: bool = False
    replica_values: dict[int, Values | None] = Field(default_factory=dict)
    captured_at: datetime | None = None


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


def observe(db: Session, node_id: int, state: dict) -> OpenVpnBaseline | None:
    """First successful observation wins, including concurrent reads by different workers."""
    row = db.get(OpenVpnBaseline, node_id)
    if row:
        return row
    installed = False
    values, captured_at = valid(state), utcnow_naive()
    record = state.get("openvpn_install")
    if isinstance(record, dict):
        try:
            original = valid(Values.model_validate(record.get("values"), strict=True).model_dump())
            when = datetime.fromisoformat(record["captured_at"])
            if original and when.tzinfo is None:
                values, captured_at, installed = original, when, True
        except (KeyError, TypeError, ValueError):
            pass  # An unreadable installation record is not proof of installation values.
    if not values:
        return None
    db.execute(
        insert(OpenVpnBaseline)
        .values(node_id=node_id, values=values, captured_at=captured_at, installed=installed)
        .on_conflict_do_nothing(index_elements=["node_id"])
    )
    db.commit()
    return db.get(OpenVpnBaseline, node_id)


def before_change(db: Session, node_id: int, adapter) -> bool:
    baseline = db.get(OpenVpnBaseline, node_id)
    db.commit()
    if baseline is None:
        baseline = observe(db, node_id, adapter.get_openvpn_tuning())
        db.commit()
    return baseline is not None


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
    state = primary.get_openvpn_tuning()
    current = summary(state)
    observed = [(node_id, state)]
    rows = []
    for replica_id, replica_name, adapter in peers:
        try:
            peer_state = adapter.get_openvpn_tuning()
            values = summary(peer_state)
            observed.append((replica_id, peer_state))
        except Exception:  # noqa: BLE001 - offline or older agents do not invalidate healthy nodes.
            values = None
        rows.append({"id": replica_id, "name": replica_name, "values": values})
    for observed_id, observed_state in observed:
        observe(db, observed_id, observed_state)
    baseline = db.get(OpenVpnBaseline, node_id)
    return {
        "node_id": node_id,
        "name": name,
        "current": current,
        "replicas": rows,
        "auto": auto,
        "desired": panel,
        "snapshot": checkpoint,
        "captured_at": captured,
        "baseline": baseline.values if baseline else None,
        "baseline_at": baseline.captured_at if baseline else None,
        "baseline_source": ("install" if baseline.installed else "observed") if baseline else None,
    }


def restore(db: Session, user: User, payload: SnapshotAction) -> dict:
    node = get_active_node(db)
    require_ha_primary_for_config_ops(db, node=node)
    node_id, actor, actor_id = node.id, user.username, user.id
    adapter = get_adapter_for_node(node)
    group = find_sync_group_for_primary(db, node_id)
    auto = bool(group and is_auto_sync_enabled(group))
    replicas = get_replica_nodes(db, group) if group else []
    peers = sorted(n.id for n in replicas)
    if payload.node_id != node_id or peers != sorted(payload.replicas) or auto != payload.auto:
        raise HTTPException(409, "Состав узлов изменился. Обновите сравнение.")
    source = payload.source
    check_peers = auto and source != "capture"
    adapters = {n.id: get_adapter_for_node(n) for n in replicas} if check_peers else {}
    db.commit()
    observed = []
    for peer_id, peer in adapters.items():
        preview = payload.replica_values.get(peer_id)
        if not preview:
            raise HTTPException(409, "Реплика недоступна. Обновите сравнение.")
        try:
            peer_state = peer.get_openvpn_tuning()
        except Exception as exc:  # noqa: BLE001 - reject before mutating the primary.
            raise HTTPException(409, "Реплика недоступна. Обновите сравнение.") from exc
        if summary(peer_state) != preview.model_dump():
            raise HTTPException(409, "Значения на реплике изменились. Обновите сравнение.")
        observed.append((peer_id, peer_state))
    state = adapter.get_openvpn_tuning()
    current = summary(state)
    if current != payload.current.model_dump():
        raise HTTPException(409, "Значения на узле изменились. Обновите сравнение.")
    for observed_id, observed_state in [*observed, (node_id, state)]:
        observe(db, observed_id, observed_state)
    db.expire_all()
    node = get_active_node(db)
    require_ha_primary_for_config_ops(db, node=node)
    group = find_sync_group_for_primary(db, node_id)
    latest = sorted(n.id for n in get_replica_nodes(db, group)) if group else []
    if node.id != node_id or latest != peers or bool(group and is_auto_sync_enabled(group)) != auto:
        raise HTTPException(409, "Состав узлов изменился. Обновите сравнение.")
    row = db.get(OpenVpnCheckpoint, node_id)
    if source in ("capture", "snapshot") and payload.captured_at != (row.captured_at if row else None):
        raise HTTPException(409, "Контрольная точка изменилась. Обновите сравнение.")
    expected = getattr(row, source, None) if source in ("snapshot", "desired") else payload.current.model_dump()
    if source == "baseline":
        baseline = db.get(OpenVpnBaseline, node_id)
        expected = baseline.values if baseline else None
    if not expected or valid(expected) != valid(payload.target.model_dump()) or not valid(expected):
        raise HTTPException(409, "Сохранённые значения изменились или недоступны. Обновите сравнение.")
    target = valid(expected)
    db.commit()
    tasks = []
    if source == "capture":
        # Compare and swap in one statement: a concurrent capture must not overwrite a newer point.
        point = {"snapshot": target, "captured_at": utcnow_naive()}
        result = db.execute(
            insert(OpenVpnCheckpoint)
            .values(node_id=node_id, **point)
            .on_conflict_do_update(
                index_elements=["node_id"], set_=point, where=OpenVpnCheckpoint.captured_at == payload.captured_at
            )
        )
        if not result.rowcount:
            db.rollback()
            raise HTTPException(409, "Контрольная точка изменилась. Обновите сравнение.")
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
            if changes:
                actual = summary(adapter.get_openvpn_tuning())
                if any(actual[key] != value for key, value in target.items()):
                    raise HTTPException(502, "Узел не подтвердил все изменения. Проверьте конфигурацию.")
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
