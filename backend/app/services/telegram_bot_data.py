"""Shared data helpers for Telegram bot handlers (reuse panel services)."""

from __future__ import annotations

from datetime import datetime
from html import escape

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Query, Session

from app.models import User, UserRole, VpnConfig
from app.services.feature_guards import get_feature_service
from app.services.node_adapter import node_quick_read
from app.services.node_manager import get_active_adapter, get_active_node
from app.services.node_sync.groups import find_sync_group_containing_node
from app.services.traffic_limit import human_bytes
from app.services.wireguard_status import wireguard_peer_is_online


@node_quick_read()
def build_dashboard_summary(db: Session, user: User) -> dict:
    from app.services.config_access import list_accessible_configs

    node = get_active_node(db)
    query = db.query(VpnConfig).filter(VpnConfig.node_id == node.id)
    total_configs = len(list_accessible_configs(db, user, query))
    node_name = node.name
    adapter = get_active_adapter(db)
    db.commit()  # статус читаем с узла без открытой read-транзакции SQLite
    ovpn = adapter.parse_openvpn_status()
    wg = adapter.parse_wireguard_status()
    server_ip = adapter.get_server_ip()
    return {
        "total_configs": total_configs,
        "connected_openvpn": len(ovpn),
        "connected_wireguard": sum(1 for p in wg if wireguard_peer_is_online(p)),
        "server_ip": server_ip,
        "node_name": node_name,
        "timestamp": datetime.utcnow().isoformat(),
    }


@node_quick_read()
def build_server_status_block(db: Session) -> str | None:
    """CPU/RAM/disk/load and live interface throughput for Telegram /status (admin)."""
    if not get_feature_service().is_enabled("server_monitor"):
        return None

    from app.services import telegram_bot_i18n as i18n

    adapter = get_active_adapter(db)
    node = get_active_node(db)
    node_name = node.name or ""
    db.commit()  # метрики узла читаем без открытой read-транзакции SQLite
    try:
        metrics = adapter.get_server_metrics(accurate_cpu=True)
        live = adapter.get_server_live_throughput(interval=0.8, max_interfaces=6)
    except Exception:
        return i18n.STATUS_SERVER_UNAVAILABLE.format(node_name=escape(node_name))

    mem_used = human_bytes(int(metrics.get("memory_used") or 0)) or "—"
    mem_total = human_bytes(int(metrics.get("memory_total") or 0)) or "—"
    lines = [
        i18n.STATUS_SERVER_HEADER,
        i18n.STATUS_SERVER_METRICS.format(
            cpu=metrics.get("cpu_percent", "—"),
            ram=metrics.get("memory_percent", "—"),
            mem_used=mem_used,
            mem_total=mem_total,
            disk=metrics.get("disk_percent", "—"),
            uptime=metrics.get("uptime", "—"),
        ),
    ]

    load = metrics.get("load_average") or {}
    if load:
        lines.append(
            i18n.STATUS_SERVER_LOAD.format(
                load_1m=load.get("load_1m", "—"),
                load_5m=load.get("load_5m", "—"),
                load_15m=load.get("load_15m", "—"),
            )
        )

    iface_rows = live.get("interfaces") or []
    if iface_rows:
        iface_lines = []
        for row in iface_rows:
            state = "🟢" if row.get("is_up", True) else "⚪"
            iface_lines.append(
                i18n.STATUS_SERVER_NETWORK_LINE.format(
                    state=state,
                    name=row.get("name", "—"),
                    tx_mbps=row.get("tx_mbps", 0),
                    rx_mbps=row.get("rx_mbps", 0),
                )
            )
        lines.append(i18n.STATUS_SERVER_NETWORK.format(iface_lines="\n".join(iface_lines)))
    else:
        lines.append(i18n.STATUS_SERVER_NETWORK_EMPTY)

    return "\n".join(lines)


def node_labels(db: Session, node_ids: set[int]) -> dict[int, str]:
    """``node_id → имя`` для подписей в боте (без похода на узлы)."""
    from app.models import Node

    if not node_ids:
        return {}
    rows = db.query(Node).filter(Node.id.in_(node_ids)).all()
    return {node.id: (node.name or str(node.id)) for node in rows}


def config_node_label(db: Session, config: VpnConfig) -> str:
    """Подпись узла конфига для карточек бота."""
    return node_labels(db, {config.node_id}).get(config.node_id, str(config.node_id))


def viewer_configs_query(db: Session, user: User) -> Query:
    """Свои конфиги на всех узлах, чужие только на активном; HA-тени скрыты.

    Доп. доступ выдан по имени без узла: на другом узле то же имя может быть у чужого клиента.
    """
    query = db.query(VpnConfig).filter(VpnConfig.ha_primary_config_id.is_(None))
    if user.role == UserRole.admin:
        return query
    try:
        active = get_active_node(db)
    except HTTPException:  # узлов нет или активный удалён
        return query.filter(VpnConfig.owner_id == user.id)
    group, _role = find_sync_group_containing_node(db, active.id)
    node_id = group.primary_node_id if group else active.id
    return query.filter(or_(VpnConfig.owner_id == user.id, VpnConfig.node_id == node_id))


def list_user_configs(db: Session, user: User, *, node_id: int | None = None) -> list[VpnConfig]:
    """Доступные конфиги пользователя по всем узлам; HA-тени скрыты.

    Раньше список ограничивался активным узлом панели — конфиги с других серверов
    не были видны в боте, хотя файлы с них отдавались (см. ``telegram_config_send``).
    """
    from app.services.config_access import list_accessible_configs

    query = viewer_configs_query(db, user)
    if node_id is not None:
        query = query.filter(VpnConfig.node_id == node_id)
    configs = list_accessible_configs(db, user, query)
    if not configs:
        return []
    labels = node_labels(db, {config.node_id for config in configs})
    return sorted(configs, key=lambda config: (labels.get(config.node_id, ""), config.client_name))


def find_configs_by_name(db: Session, user: User, name: str) -> list[VpnConfig]:
    """Все конфиги с таким именем: одно имя может жить на нескольких узлах."""
    normalized = (name or "").strip().lower()
    if not normalized:
        return []
    return [config for config in list_user_configs(db, user) if config.client_name.lower() == normalized]



def search_user_configs(db: Session, user: User, query: str, *, limit: int = 20) -> list[VpnConfig]:
    configs = list_user_configs(db, user)
    normalized = (query or "").strip().lower()
    if not normalized:
        return configs[:limit]
    matched = [config for config in configs if normalized in config.client_name.lower()]
    return matched[:limit]
