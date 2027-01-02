"""Confirmed custom DNS is controller state, independent of files replaced by setup.sh."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import nullcontext
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import AppSetting, Node, NodeStatus, ReplicaPendingChange, SyncStatus
from app.services.admin_panel_notifications import write_admin_panel_notification
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.background_gate import background_pause_requested, run_background_step
from app.services.feature_toggles import is_nodes_enabled, is_openvpn_enabled
from app.services.kresd_dns_choice import ANTIZAPRET_DNS_OPTIONS, ResolverChoice
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.client_sync import ha_group_lock
from app.services.node_sync.group_status import mark_group_sync_failed
from app.services.node_sync.groups import find_sync_group_containing_node, is_auto_sync_enabled

logger = logging.getLogger(__name__)
PREFIX = "dns.restore.v1:"
_PRESETS = dict(ANTIZAPRET_DNS_OPTIONS)


def _key(node: Node) -> str:
    # SQLite can reuse a deleted node's integer id.
    return f"{PREFIX}{node.id}:{node.created_at.isoformat()}"


def _label(state: dict, value: str) -> str | None:
    options = state.get("antizapret_options") or []
    labels = [o.get("label") for o in options if o.get("value") == value]
    if len(labels) != 1 or labels[0] not in _PRESETS.values():
        return None
    return labels[0] if sum(o.get("label") == labels[0] for o in options) == 1 else None


def replica_choice(params: dict, state: dict) -> dict:
    """Keep the primary's meaning, not the number used by this version of kresd.conf."""
    if params["antizapret"] == "custom":
        return params
    return {**params, "preset": _label(state, str(params["antizapret"]))}


def _mapped_choice(params: dict, preset: str | None, state: dict) -> dict | None:
    if params["antizapret"] == "custom":
        return params
    if not preset:
        return None
    for option in state.get("antizapret_options") or []:
        value = option.get("value")
        if value in _PRESETS and _label(state, value) == preset:
            if value == str(params["antizapret"]):
                return params
            # Only GeoHide moved (7 ↔ 6); 1 and 2 also control full VPN inheritance.
            if {value, str(params["antizapret"])} == {"6", "7"}:
                return {**params, "antizapret": int(value)}
    return None


def prepare_replica_dns(adapter, pending: dict) -> tuple[dict, str | None, str | None]:
    """Resolve afresh on every retry. Never pass queue metadata to the agent."""
    params = dict(pending)
    preset = params.pop("preset", None)
    value = str(params["antizapret"])
    if value == "custom":
        return params, None, None
    # Older queues had no identity. Only the first five slots were stable across releases.
    if "preset" not in pending and value in ("1", "2", "3", "4", "5"):
        preset = _PRESETS[value]
    state = adapter.get_dns_servers()
    mapped = _mapped_choice(params, preset, state)
    if not state.get("supported") or not mapped:
        raise HTTPException(409, "Нельзя однозначно сопоставить набор DNS на реплике. Проверьте выбор на основном узле.")
    return mapped, preset, state.get("dns_revision")


def confirm_replica_dns(params: dict, preset: str | None, result: dict) -> None:
    if params["antizapret"] != "custom" and (
        _label(result, str(params["antizapret"])) != preset
        or result.get("antizapret") != str(params["antizapret"])
        or result.get("applied_antizapret", str(params["antizapret"])) != str(params["antizapret"])
    ):
        raise HTTPException(409, "Реплика не подтвердила выбранный набор DNS.")


def _matches(state: dict, params: dict) -> bool:
    return (
        state.get("antizapret") == str(params["antizapret"])
        and state.get("vpn") == str(params["vpn"])
        and state.get("custom") == params.get("custom")
        and state.get("applied_antizapret") == str(params["antizapret"])
        and state.get("applied_vpn_dns") == ("2" if str(params["vpn"]) == "2" else "custom")
    )


def remember_dns(db: Session, node: Node, params: dict, result: dict) -> None:
    key = _key(node)
    if not params.get("custom"):
        db.query(AppSetting).filter_by(key=key).delete()
        db.commit()
        return
    if not _matches(result, params):
        raise HTTPException(409, "Узел не подтвердил применение своих DNS. Проверьте конфигурацию.")
    group, role = find_sync_group_containing_node(db, node.id)
    record = {
        "choice": params,
        "date": result.get("setup_date"),
        "preset": _label(result, str(params["antizapret"])),
        "group": group.id if group else None,
        "role": role,
        "host": node.host,
        "status": "confirmed",
    }
    if not record["date"] or not result.get("dns_revision"):
        result.setdefault("warnings", []).append("Нет метки установки: возврат своих DNS потребует подтверждения.")
    _set_setting(db, key, json.dumps(record), commit=True)


def show_saved_dns(db: Session, node: Node, state: dict) -> None:
    """Offer the existing Apply action for a reset; never mutate the node on GET."""
    raw = _get_setting(db, _key(node))
    if not raw:
        return
    saved = json.loads(raw)
    params = _mapped_choice(saved["choice"], saved["preset"], state)
    if saved["host"] != node.host or (params and _matches(state, params)):
        return
    warnings = state.setdefault("warnings", [])
    warnings.append(saved.get("error") or "DNS на узле отличаются от сохранённого выбора панели.")
    if not state.get("custom") and params:
        state.update(antizapret=str(params["antizapret"]), vpn=str(params["vpn"]), custom=params["custom"])
        warnings.append("Показаны сохранённые адреса. Проверьте их перед повторным применением.")
    else:
        warnings.append("Сохранённые адреса: " + "; ".join(
            f"{key}: {', '.join(values)}" for key, values in saved["choice"]["custom"].items()
        ))


def _restore(db: Session, node: Node, raw: str) -> None:
    saved = json.loads(raw)
    key, name, node_id = _key(node), node.name, node.id
    group, role = find_sync_group_containing_node(db, node_id)
    group_id = group.id if group else None
    if (node.host != saved["host"] or role != saved["role"] or group_id != saved["group"]
            or (group and group.sync_status == SyncStatus.pending)):
        return
    if role == "replica":
        if not is_auto_sync_enabled(group) or db.query(ReplicaPendingChange).filter_by(
            group_id=group_id, node_id=node_id, operation="dns_servers"
        ).first():
            return
    params = ResolverChoice.model_validate(saved["choice"]).model_dump(exclude_none=True)
    if not params.get("custom"):
        return
    adapter = get_adapter_for_node(node)
    db.commit()
    current = adapter.get_dns_servers()
    date = current.get("setup_date")
    revision = current.get("dns_revision")
    params = _mapped_choice(params, saved["preset"], current)
    if params and _matches(current, params):
        if date and saved["date"] != date:
            saved.update(date=date, status="confirmed")
            saved.pop("error", None)
            db.query(AppSetting).filter_by(key=key, value=raw).update({"value": json.dumps(saved)})
            db.commit()
        return
    if saved.get("status") == "failed" and saved.get("failed_date") == date:
        return  # Do not repeatedly restart a broken resolver; retry is explicit.
    try:
        if (not date or not saved["date"] or date == saved["date"]
                or date.startswith("client:") != saved["date"].startswith("client:")):
            raise HTTPException(409, "Переустановка не подтверждена. Проверьте правки DNS на узле.")
        if (not revision or not current.get("supported") or not current.get("stock_dns")
                or current.get("warnings") or current.get("custom")
                or not params):
            raise HTTPException(409, "Изменилась схема DNS или настройки узла. Требуется проверка.")
        if _get_setting(db, key) != raw:
            return
        db.commit()
        result = adapter.apply_dns_servers(**params, expected_revision=revision)
        if (_mapped_choice(params, saved["preset"], result) != params
                or not _matches(result, params) or result.get("warnings")):
            raise HTTPException(409, "Узел не подтвердил восстановление DNS.")
    except (HTTPException, OSError) as exc:
        message = str(exc.detail if isinstance(exc, HTTPException) else exc)[:500]
        saved.update(status="failed", failed_date=date, error=message)
    else:
        message = "Свои DNS восстановлены после переустановки AntiZapret-VPN."
        saved.update(status="restored", date=date)
        saved.pop("error", None)
    if not db.query(AppSetting).filter_by(key=key, value=raw).update({"value": json.dumps(saved)}):
        db.rollback()
        return
    db.commit()
    failed = saved["status"] == "failed"
    if failed and group_id:
        mark_group_sync_failed(db, group_id, f"{name}: {message}", skip_if_pending=True)
    write_admin_panel_notification(
        db, event_type="dns_restore", title="Восстановление DNS", message=f"{name}: {message}",
        level="warning" if failed else "info",
    )


def check_dns() -> None:
    from app.database import SessionLocal

    if not is_openvpn_enabled():
        return
    with SessionLocal() as db:
        keys = db.query(AppSetting.key).filter(AppSetting.key.startswith(PREFIX)).all()
    for (key,) in keys:
        if background_pause_requested():
            break
        try:
            with SessionLocal() as db:
                node_id = int(key[len(PREFIX):].split(":")[0])
                raw = _get_setting(db, key)
                if not raw:
                    continue
                group_id = json.loads(raw)["group"]
                db.commit()
                with ha_group_lock(group_id) if group_id else nullcontext():
                    node = db.get(Node, node_id)
                    if (node and node.node_kind == "vpn" and node.status == NodeStatus.online
                            and (node.is_local or is_nodes_enabled()) and _key(node) == key
                            and _get_setting(db, key) == raw):
                        _restore(db, node, raw)
        except Exception:  # noqa: BLE001 - один недоступный узел не должен остановить остальные
            logger.exception("Не удалось сверить DNS: %s", key)


async def run_dns_restore_loop() -> None:
    while True:
        await run_background_step(check_dns)
        await asyncio.sleep(300)
