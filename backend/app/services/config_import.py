"""Import VPN clients from node disk into VpnConfig."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from fastapi import HTTPException, status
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


class ConfigSyncRemovalNotConfirmed(Exception):
    """Sync would drop panel rows, with their owners, terms and links, that nobody agreed to drop."""

    def __init__(self, stale: list[VpnConfig]):
        self.count = len(stale)
        names = [f"{config.client_name} ({protocol_badge(config.vpn_type.value)})" for config in stale[:10]]
        rest = f" и ещё {self.count - len(names)}" if self.count > len(names) else ""
        self.message = (
            f"На узле нет клиентов, которые есть в панели: {self.count}. Синхронизация удалит их из панели "
            f"вместе с владельцами, сроками, лимитами, тегами и ссылками: {', '.join(names)}{rest}. "
            "Если VPN на узле ещё не восстановлен, сначала восстановите его"
        )
        super().__init__(self.message)


def _client_names(names: list[str]) -> set[str]:
    """Names the node returned; client.sh prints its errors into the same list."""
    for name in names:
        if any(ch.isspace() for ch in name):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Узел вернул ошибку вместо списка клиентов, ничего не изменено: {name[:200]}",
            )
    return set(names)


def _stale_configs(
    configs: list[VpnConfig],
    ovpn_on_disk: set[str],
    wg_on_disk: set[str],
    awg2_on_disk: set[str] | None,
) -> list[VpnConfig]:
    """Rows whose client is no longer on the node; ``None`` leaves AWG2 rows alone."""
    return [
        config
        for config in configs
        if not (awg2_on_disk is None and config.vpn_type == VpnType.amneziawg2)
        and not _is_on_disk(config.client_name, config.vpn_type, ovpn_on_disk, wg_on_disk, awg2_on_disk or set())
    ]


def _remove_configs(db: Session, configs: list[VpnConfig]) -> None:
    for config in configs:
        if config.ha_primary_config_id is None:
            purge_ha_shadow_configs(db, config.id)
        db.delete(config)
        cleanup_deleted_client_records(db, config)


def _load_openvpn_expiry_map(adapter, node_id: int) -> dict[str, object]:
    """One node round-trip for every client's certificate expiry; empty map falls back per client."""
    try:
        return load_cert_expiry_map(adapter)
    except Exception as exc:  # noqa: BLE001 — the per-client profile fallback below still fills the dates
        logger.warning("Cert expiry map for node %s failed: %s", node_id, exc)
        return {}


def _read_node_clients(adapter, node_id: int) -> tuple[set[str], set[str], set[str] | None]:
    """OpenVPN, WireGuard and AWG2 clients of the node; ``None`` when AWG2 cannot be read there."""
    ovpn_on_disk = _client_names(adapter.list_openvpn_clients())
    wg_on_disk = _client_names(adapter.list_wireguard_clients())
    try:
        return ovpn_on_disk, wg_on_disk, set(adapter.list_amneziawg2_clients())
    except (HTTPException, ConnectionError, OSError) as exc:
        logger.warning("Skipping AWG2 client list of node %s: %s", node_id, exc)
        return ovpn_on_disk, wg_on_disk, None


def list_unmanaged_clients(db: Session, node: Node) -> list[dict[str, str]]:
    """Clients that work on the node but have no panel row: no owner, term or block applies to them."""
    adapter, node_id = get_adapter_for_node(node), node.id
    known = {
        (config.client_name.lower(), config.vpn_type)
        for config in db.query(VpnConfig).filter(VpnConfig.node_id == node_id)
    }
    db.commit()  # no open read transaction while the node answers
    ovpn, wireguard, awg2 = _read_node_clients(adapter, node_id)
    on_node = ((VpnType.openvpn, ovpn), (VpnType.wireguard, wireguard), (VpnType.amneziawg2, awg2 or set()))
    return [
        {"client_name": name, "vpn_type": vpn_type.value}
        for vpn_type, names in on_node
        for name in sorted(names)
        if (name.lower(), vpn_type) not in known
    ]


def import_clients_from_disk(
    db: Session, node: Node, owner_id: int, *, max_removals: int | None = None
) -> ConfigDiskSyncResult:
    """Import OpenVPN/WireGuard clients from node disk and drop stale panel rows.

    ``max_removals`` is how many removals a person agreed to; ``None`` (HA push) does not ask.
    """
    adapter = get_adapter_for_node(node)
    node_id = node.id
    imported = 0

    ovpn_on_disk, wg_on_disk, awg2_on_disk = _read_node_clients(adapter, node_id)

    existing = {
        (config.client_name, config.vpn_type): config
        for config in db.query(VpnConfig).filter(VpnConfig.node_id == node_id).all()
    }
    stale = _stale_configs(list(existing.values()), ovpn_on_disk, wg_on_disk, awg2_on_disk)
    if max_removals is not None and len(stale) > max_removals:
        raise ConfigSyncRemovalNotConfirmed(stale)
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

    _remove_configs(db, stale)

    db.commit()
    return ConfigDiskSyncResult(imported=imported, removed=len(stale), awg2_skipped=awg2_on_disk is None)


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
