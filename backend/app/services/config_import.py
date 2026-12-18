"""Import VPN clients from node disk into VpnConfig."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.models import Node, VpnConfig, VpnType
from app.services.client_portal import cleanup_deleted_client_records
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.client_sync import purge_ha_shadow_configs
from app.services.openvpn_cert import (
    days_remaining_until,
    resolve_openvpn_cert_not_after,
    to_naive_utc,
)
from app.services.openvpn_pki import load_cert_expiry_map
from app.services.protocols import protocol_badge

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConfigDiskSyncResult:
    imported: int
    removed: int
    awg2_skipped: bool = False


def _is_on_disk(
    client_name: str,
    vpn_type: VpnType,
    ovpn_on_disk: set[str],
    wg_on_disk: set[str],
    awg2_on_disk: set[str],
) -> bool:
    if vpn_type == VpnType.openvpn:
        return client_name in ovpn_on_disk
    if vpn_type == VpnType.amneziawg2:
        return client_name in awg2_on_disk
    return client_name in wg_on_disk


def _remove_stale_configs(
    db: Session,
    node_id: int,
    ovpn_on_disk: set[str],
    wg_on_disk: set[str],
    awg2_on_disk: set[str] | None,
    configs: list[VpnConfig] | None = None,
) -> int:
    """Remove VpnConfig rows for this node that no longer exist on disk; ``None`` leaves AWG2 rows alone."""
    removed = 0
    if configs is None:
        configs = db.query(VpnConfig).filter(VpnConfig.node_id == node_id).all()
    for config in configs:
        if awg2_on_disk is None and config.vpn_type == VpnType.amneziawg2:
            continue
        if _is_on_disk(config.client_name, config.vpn_type, ovpn_on_disk, wg_on_disk, awg2_on_disk or set()):
            continue
        if config.ha_primary_config_id is None:
            purge_ha_shadow_configs(db, config.id)
        db.delete(config)
        cleanup_deleted_client_records(db, config)
        removed += 1
    return removed


def _load_openvpn_expiry_map(adapter, node_id: int) -> dict[str, object]:
    """One node round-trip for every client's certificate expiry; empty map falls back per client."""
    try:
        return load_cert_expiry_map(adapter)
    except Exception as exc:  # noqa: BLE001 — the per-client profile fallback below still fills the dates
        logger.warning("Cert expiry map for node %s failed: %s", node_id, exc)
        return {}


def import_clients_from_disk(db: Session, node: Node, owner_id: int) -> ConfigDiskSyncResult:
    """Import OpenVPN/WireGuard clients from node disk and drop stale panel rows."""
    adapter = get_adapter_for_node(node)
    node_id = node.id
    imported = 0

    ovpn_on_disk = set(adapter.list_openvpn_clients())
    wg_on_disk = set(adapter.list_wireguard_clients())
    awg2_on_disk: set[str] | None
    try:
        awg2_on_disk = set(adapter.list_amneziawg2_clients())
    except (HTTPException, ConnectionError, OSError) as exc:
        logger.warning("Skipping AWG2 import probe for node %s: %s", node_id, exc)
        awg2_on_disk = None

    existing = {
        (config.client_name, config.vpn_type): config
        for config in db.query(VpnConfig).filter(VpnConfig.node_id == node_id).all()
    }
    expiry_by_cn = _load_openvpn_expiry_map(adapter, node_id) if ovpn_on_disk else {}

    for client_name in ovpn_on_disk:
        exists = existing.get((client_name, VpnType.openvpn))
        not_after = expiry_by_cn.get(client_name)
        if not_after is None:
            not_after = resolve_openvpn_cert_not_after(adapter, client_name)
        cert_days = days_remaining_until(not_after)
        if not exists:
            db.add(
                VpnConfig(
                    node_id=node_id,
                    client_name=client_name,
                    vpn_type=VpnType.openvpn,
                    owner_id=owner_id,
                    cert_expire_days=cert_days,
                    cert_expires_at=to_naive_utc(not_after),
                )
            )
            imported += 1
        else:
            if exists.cert_expire_days is None and cert_days is not None:
                exists.cert_expire_days = cert_days
            if not_after is not None:
                exists.cert_expires_at = to_naive_utc(not_after)

    for client_name in wg_on_disk:
        if existing.get((client_name, VpnType.wireguard)) is not None:
            continue
        db.add(
            VpnConfig(
                node_id=node_id,
                client_name=client_name,
                vpn_type=VpnType.wireguard,
                owner_id=owner_id,
            )
        )
        imported += 1

    for client_name in awg2_on_disk or ():
        if existing.get((client_name, VpnType.amneziawg2)) is not None:
            continue
        db.add(
            VpnConfig(
                node_id=node_id,
                client_name=client_name,
                vpn_type=VpnType.amneziawg2,
                owner_id=owner_id,
            )
        )
        imported += 1

    removed = _remove_stale_configs(
        db,
        node_id,
        ovpn_on_disk,
        wg_on_disk,
        awg2_on_disk,
        configs=list(existing.values()),
    )

    db.commit()
    return ConfigDiskSyncResult(imported=imported, removed=removed, awg2_skipped=awg2_on_disk is None)


def format_config_disk_sync_message(result: ConfigDiskSyncResult) -> str:
    parts: list[str] = []
    if result.imported:
        parts.append(f"добавлено {result.imported}")
    if result.removed:
        parts.append(f"удалено {result.removed}")
    message = f"Синхронизация: {', '.join(parts)}" if parts else "Синхронизация завершена без изменений"
    if result.awg2_skipped:
        message += f". {protocol_badge('amneziawg2')} на узле не ответил — его клиенты не изменены"
    return message
