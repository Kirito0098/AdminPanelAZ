"""NodeSyncGroup CRUD and preflight validation."""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus, VpnConfig
from app.services.node_manager import is_vpn_node, node_metadata_dict


def parse_replica_node_ids(raw: str | list[int] | None) -> list[int]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [int(item) for item in raw]
    try:
        parsed = json.loads(raw or "[]")
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [int(item) for item in parsed]


def serialize_replica_node_ids(replica_ids: list[int]) -> str:
    return json.dumps(sorted(set(int(item) for item in replica_ids)))


def effective_openvpn_domain(group: NodeSyncGroup) -> str:
    """HA OpenVPN host → OPENVPN_HOST (stored in shared_domain)."""
    return group.shared_domain.strip()


def optional_wireguard_domain(group: NodeSyncGroup) -> str | None:
    """Stored WG override, or None when unset / empty (fall back to OpenVPN)."""
    raw = getattr(group, "shared_domain_wireguard", None)
    if not isinstance(raw, str):
        return None
    return raw.strip() or None


def effective_wireguard_domain(group: NodeSyncGroup) -> str:
    """HA WireGuard/AmneziaWG host → WIREGUARD_HOST.

    Empty ``shared_domain_wireguard`` falls back to OpenVPN shared_domain (legacy
    single-domain groups and AntiZapret when both hosts match).
    """
    return optional_wireguard_domain(group) or effective_openvpn_domain(group)


def format_shared_domains_label(group: NodeSyncGroup) -> str:
    """Human-readable domain(s) for badges, DNS titles, confirm dialogs."""
    ovpn = effective_openvpn_domain(group)
    wg = effective_wireguard_domain(group)
    if not ovpn and not wg:
        return ""
    if not ovpn:
        return wg
    if not wg or ovpn == wg:
        return ovpn
    return f"{ovpn} / {wg}"


def group_member_node_ids(group: NodeSyncGroup) -> set[int]:
    members = {group.primary_node_id}
    members.update(parse_replica_node_ids(group.replica_node_ids))
    return members


def find_group_for_node(db: Session, node_id: int, *, exclude_group_id: int | None = None) -> NodeSyncGroup | None:
    groups = db.query(NodeSyncGroup).all()
    # Primary is the common case: answer without parsing the replica JSON.
    for group in groups:
        if exclude_group_id is not None and group.id == exclude_group_id:
            continue
        if group.primary_node_id == node_id:
            return group
    for group in groups:
        if exclude_group_id is not None and group.id == exclude_group_id:
            continue
        if node_id in parse_replica_node_ids(group.replica_node_ids):
            return group
    return None


def validate_sync_group_payload(
    db: Session,
    *,
    primary_node_id: int,
    replica_node_ids: list[int],
    exclude_group_id: int | None = None,
    existing_group: NodeSyncGroup | None = None,
) -> list[str]:
    errors: list[str] = []
    if not replica_node_ids:
        errors.append("Укажите хотя бы один replica-узел")
    if primary_node_id in replica_node_ids:
        errors.append("Primary не может быть в списке replica")

    existing_primary_id = existing_group.primary_node_id if existing_group else None
    existing_replica_ids = (
        set(parse_replica_node_ids(existing_group.replica_node_ids)) if existing_group else set()
    )

    primary = db.get(Node, primary_node_id)
    if not primary:
        errors.append(f"Primary узел {primary_node_id} не найден")
    elif primary.status != NodeStatus.online and primary.id != existing_primary_id:
        errors.append(f"Primary узел «{primary.name}» не online")

    replica_nodes: list[Node] = []
    for node_id in replica_node_ids:
        node = db.get(Node, node_id)
        if not node:
            errors.append(f"Replica узел {node_id} не найден")
            continue
        if node.status != NodeStatus.online and node_id not in existing_replica_ids:
            errors.append(f"Replica «{node.name}» не online")
        existing = find_group_for_node(db, node_id, exclude_group_id=exclude_group_id)
        if existing:
            errors.append(f"Узел «{node.name}» уже в группе «{existing.name}»")
        replica_nodes.append(node)

    if primary:
        existing = find_group_for_node(db, primary.id, exclude_group_id=exclude_group_id)
        if existing:
            errors.append(f"Primary «{primary.name}» уже в группе «{existing.name}»")

    _raise_if_non_vpn_members(primary, replica_nodes)

    versions: set[str] = set()
    for node in ([primary] if primary else []) + replica_nodes:
        meta = node_metadata_dict(node)
        version = str(meta.get("antizapret_version") or "").strip()
        if version:
            versions.add(version)
    if len(versions) > 1:
        errors.append(f"Разные версии AntiZapret на узлах: {', '.join(sorted(versions))}")

    return errors


def _raise_if_non_vpn_members(primary: Node | None, replica_nodes: list[Node]) -> None:
    """HA replicates VPN/crypto state between AntiZapret hosts; a proxy node cannot take part."""
    offenders = [
        node for node in ([primary] if primary else []) + replica_nodes if not is_vpn_node(node)
    ]
    if not offenders:
        return
    names = ", ".join(f"«{node.name}»" for node in offenders)
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=(
            f"В HA-группу можно включать только VPN-узлы: {names}. "
            "Прокси-узел в HA-репликации не участвует"
        ),
    )


def raise_if_preflight_errors(errors: list[str]) -> None:
    if not errors:
        return
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        # message keeps the preflight reason readable for the UI parser; errors stays for callers.
        detail={"message": "; ".join(errors), "errors": errors},
    )


def reset_sync_group_verify_state(group: NodeSyncGroup) -> None:
    group.last_verify_result = None
    group.last_verify_at = None
    group.last_sync_error = None
    group.sync_status = SyncStatus.unknown


def apply_group_fields(
    group: NodeSyncGroup,
    *,
    name: str | None = None,
    shared_domain: str | None = None,
    shared_domain_wireguard: str | None = None,
    primary_node_id: int | None = None,
    replica_node_ids: list[int] | None = None,
    sync_mode: str | None = None,
) -> None:
    if name is not None:
        group.name = name.strip()
    if shared_domain is not None:
        group.shared_domain = shared_domain.strip()
    if shared_domain_wireguard is not None:
        # Empty string clears the override → fall back to shared_domain on apply.
        stripped = shared_domain_wireguard.strip()
        group.shared_domain_wireguard = stripped or None
    if primary_node_id is not None:
        group.primary_node_id = primary_node_id
    if replica_node_ids is not None:
        group.replica_node_ids = serialize_replica_node_ids(replica_node_ids)
    if sync_mode is not None:
        group.sync_mode = sync_mode


AWAITING_FIRST_SYNC_TEXT = (
    "Первая синхронизация ещё не выполнена: изменения на реплики не отправляются. "
    "Сначала нажмите «Синхронизировать»"
)


def awaits_first_sync(group: NodeSyncGroup) -> bool:
    """The replicas still hold their own keys and clients: nothing may be sent to them."""
    return getattr(group, "awaiting_first_sync", False) is True


def is_auto_sync_enabled(group: NodeSyncGroup) -> bool:
    """Changes go to the replicas by themselves; never before the first full sync."""
    return group.sync_mode.strip().lower() == "auto" and not awaits_first_sync(group)


def find_sync_group_for_primary(db: Session, node_id: int) -> NodeSyncGroup | None:
    return db.query(NodeSyncGroup).filter(NodeSyncGroup.primary_node_id == node_id).first()


def find_sync_group_containing_node(
    db: Session,
    node_id: int,
) -> tuple[NodeSyncGroup | None, str]:
    group = find_group_for_node(db, node_id)
    if not group:
        return None, ""
    if group.primary_node_id == node_id:
        return group, "primary"
    return group, "replica"


def build_ha_node_context(db: Session, node_id: int) -> dict[str, Any] | None:
    group, role = find_sync_group_containing_node(db, node_id)
    if not group or not role:
        return None
    primary = db.get(Node, group.primary_node_id)
    return {
        "sync_group_id": group.id,
        "group_name": group.name,
        "shared_domain": group.shared_domain,
        "shared_domain_wireguard": optional_wireguard_domain(group),
        "role": role,
        "primary_node_id": group.primary_node_id,
        "primary_node_name": primary.name if primary else None,
        "sync_mode": group.sync_mode,
        "sync_status": group.sync_status.value if hasattr(group.sync_status, "value") else str(group.sync_status),
    }


def _raise_ha_replica_forbidden(
    db: Session,
    *,
    node_id: int,
    operation_hint: str,
) -> None:
    group, role = find_sync_group_containing_node(db, node_id)
    if not group or role != "replica":
        return
    node = db.get(Node, node_id)
    node_name = node.name if node else str(node_id)
    primary = db.get(Node, group.primary_node_id)
    primary_name = primary.name if primary else str(group.primary_node_id)
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=(
            f"Узел «{node_name}» — replica в HA-группе «{group.name}» ({format_shared_domains_label(group)}). "
            f"{operation_hint} на primary («{primary_name}»)."
        ),
    )


def require_ha_primary_for_client_ops(db: Session, *, node: Node | None = None) -> None:
    """Reject client create/delete/cert mutations on HA replica nodes."""
    if node is None:
        from app.services.node_manager import get_active_node

        node = get_active_node(db)
    _raise_ha_replica_forbidden(
        db,
        node_id=node.id,
        operation_hint="Создавайте и изменяйте клиентов",
    )


def require_ha_primary_for_config_ops(db: Session, *, node: Node | None = None) -> None:
    """Reject config/routing/settings writes on HA replica nodes."""
    if node is None:
        from app.services.node_manager import get_active_node

        node = get_active_node(db)
    _raise_ha_replica_forbidden(
        db,
        node_id=node.id,
        operation_hint="Редактируйте файлы, маршрутизацию и настройки",
    )


def require_ha_primary_for_node_activation(db: Session, *, node: Node) -> None:
    """Reject making an HA replica the active VPN node."""
    _raise_ha_replica_forbidden(
        db,
        node_id=node.id,
        operation_hint="Переключайте активный узел",
    )


AUTO_HEAL_SUSPENDED_PREFIX = "Автолечение приостановлено"


def auto_heal_max_failures(app_settings=None) -> int:
    """NODE_SYNC_AUTO_HEAL_MAX_FAILURES; at least 1, so 0 cannot suspend auto-heal before any attempt."""
    app_settings = app_settings or get_settings()
    return max(1, int(app_settings.node_sync_auto_heal_max_failures))


def auto_heal_suspended_text(failures: int) -> str:
    return (
        f"{AUTO_HEAL_SUSPENDED_PREFIX} после {failures} неудачных попыток подряд: "
        "нужна ручная синхронизация («Синхронизировать»). Проверка группы продолжается, "
        "автолечение возобновится после успешной синхронизации или проверки без расхождений"
    )


def group_member_warnings(group: NodeSyncGroup, nodes_by_id: dict[int, Node]) -> list[str]:
    """Flag legacy groups the create/update guards now refuse to build (HA-8, HA-9)."""
    member_ids = [group.primary_node_id, *parse_replica_node_ids(group.replica_node_ids)]
    members = [nodes_by_id[node_id] for node_id in member_ids if node_id in nodes_by_id]
    warnings: list[str] = []
    non_vpn = [node for node in members if not is_vpn_node(node)]
    if non_vpn:
        names = ", ".join(f"«{node.name}»" for node in non_vpn)
        warnings.append(
            f"В HA-группе есть не VPN-узлы: {names}. HA работает только между VPN-узлами"
        )
    if any(node.is_local for node in members) and not get_settings().local_antizapret_enabled:
        warnings.append(
            f"Локальный узел состоит в HA-группе «{group.name}» — сначала расформируйте группу"
        )
    return warnings


def build_group_warnings(group: NodeSyncGroup, verify_result: dict[str, Any] | None) -> list[str]:
    """Surface partial replication / shadow / auto-heal issues for the UI."""
    warnings: list[str] = []
    if awaits_first_sync(group):
        warnings.append(AWAITING_FIRST_SYNC_TEXT)
    if isinstance(verify_result, dict):
        failures = verify_result.get("auto_heal_failures")
        try:
            if failures is not None and int(failures) > 0:
                if (
                    get_settings().node_sync_auto_heal
                    and is_auto_sync_enabled(group)
                    and int(failures) >= auto_heal_max_failures()
                ):
                    warnings.append(auto_heal_suspended_text(int(failures)))
                else:
                    warnings.append(f"Auto-heal: {int(failures)} неудачных попыток")
        except (TypeError, ValueError):
            pass
        for item in verify_result.get("policy_differences") or []:
            clients = item.get("clients") or []
            more = f" и ещё {len(clients) - 10}" if len(clients) > 10 else ""
            warnings.append(
                f"На «{item.get('node_name') or item.get('node_id')}» отличаются блокировка, срок или лимит "
                f"клиентов: {', '.join(clients[:10])}{more}. «Синхронизировать» перенесёт их с основного узла"
            )
        if group.sync_status == SyncStatus.failed and verify_result.get("ready"):
            err = (group.last_sync_error or "").strip()
            if err:
                warnings.append(f"Репликация: {err}")
            else:
                warnings.append("Репликация не удалась, но проверка паритета успешна")
    err = (group.last_sync_error or "").strip()
    if err and "HA shadow linking" in err and err not in warnings:
        warnings.append(err)
    return warnings


def get_replica_nodes(db: Session, group: NodeSyncGroup) -> list[Node]:
    replica_ids = parse_replica_node_ids(group.replica_node_ids)
    if not replica_ids:
        return []
    nodes = db.query(Node).filter(Node.id.in_(replica_ids)).all()
    by_id = {node.id: node for node in nodes}
    return [by_id[node_id] for node_id in replica_ids if node_id in by_id]


def build_ha_metadata(group: NodeSyncGroup | None) -> dict[str, Any] | None:
    if not group:
        return None
    replica_count = len(parse_replica_node_ids(group.replica_node_ids))
    return {
        "sync_group_id": group.id,
        "shared_domain": group.shared_domain,
        "shared_domain_wireguard": optional_wireguard_domain(group),
        "node_count": replica_count + 1,
        "sync_status": group.sync_status.value if hasattr(group.sync_status, "value") else str(group.sync_status),
        "sync_mode": group.sync_mode,
    }


def _client_counts_by_node(db: Session, node_ids: list[int]) -> dict[int, int]:
    """VpnConfig rows per node — used to warn before a destructive replica overwrite."""
    if not node_ids:
        return {}
    rows = (
        db.query(VpnConfig.node_id, func.count(VpnConfig.id))
        .filter(VpnConfig.node_id.in_(node_ids))
        .group_by(VpnConfig.node_id)
        .all()
    )
    return {int(node_id): int(count) for node_id, count in rows}


def _build_members(
    group: NodeSyncGroup,
    nodes_by_id: dict[int, Node],
    replicas: list[int],
    client_counts: dict[int, int],
) -> list[dict[str, Any]]:
    members: list[dict[str, Any]] = []
    ordered = [(group.primary_node_id, "primary"), *((rid, "replica") for rid in replicas)]
    for node_id, role in ordered:
        node = nodes_by_id.get(node_id)
        status_value = (
            node.status.value if node and hasattr(node.status, "value") else (str(node.status) if node else "unknown")
        )
        members.append(
            {
                "node_id": node_id,
                "node_name": node.name if node else None,
                "role": role,
                "host": node.host if node else None,
                "online": bool(node and node.status == NodeStatus.online),
                "status": status_value,
                "client_count": int(client_counts.get(node_id, 0)),
            }
        )
    return members


def group_to_dict(group: NodeSyncGroup, db: Session) -> dict[str, Any]:
    replicas = parse_replica_node_ids(group.replica_node_ids)
    member_ids = [group.primary_node_id, *replicas]
    nodes_by_id = {
        node.id: node
        for node in db.query(Node).filter(Node.id.in_(member_ids)).all()
    }
    primary = nodes_by_id.get(group.primary_node_id)
    client_counts = _client_counts_by_node(db, member_ids)
    verify_result = None
    if group.last_verify_result:
        try:
            verify_result = json.loads(group.last_verify_result)
        except (TypeError, ValueError, json.JSONDecodeError):
            verify_result = None
    ready = None
    if isinstance(verify_result, dict) and "ready" in verify_result:
        ready = bool(verify_result.get("ready"))
    warnings = build_group_warnings(group, verify_result if isinstance(verify_result, dict) else None)
    warnings.extend(group_member_warnings(group, nodes_by_id))
    return {
        "members": _build_members(group, nodes_by_id, replicas, client_counts),
        "ready": ready,
        "warnings": warnings,
        "id": group.id,
        "name": group.name,
        "shared_domain": group.shared_domain,
        "shared_domain_wireguard": optional_wireguard_domain(group),
        "primary_node_id": group.primary_node_id,
        "primary_node_name": primary.name if primary else None,
        "replica_node_ids": replicas,
        "replica_node_names": [nodes_by_id[nid].name for nid in replicas if nid in nodes_by_id],
        "sync_mode": group.sync_mode,
        "sync_status": group.sync_status.value if hasattr(group.sync_status, "value") else str(group.sync_status),
        "awaiting_first_sync": awaits_first_sync(group),
        "last_sync_at": group.last_sync_at,
        "last_verify_at": group.last_verify_at,
        "last_sync_task_id": group.last_sync_task_id,
        "last_sync_error": group.last_sync_error,
        "last_verify_result": verify_result,
        "created_at": group.created_at,
        "updated_at": group.updated_at,
    }
