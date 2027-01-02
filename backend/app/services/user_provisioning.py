"""Desired-state user provisioning.

``compute_plan`` is pure: it diffs the user's desired state
(nodes × protocols × plan names) against the configs they own and never makes
network calls. The background ``user_provision`` task applies the plan,
calling ``provision_config``/``deprovision_config`` with an explicit node —
never the active node.
"""

from __future__ import annotations

import hashlib
import httpx
import json
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import logging

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Query, Session

logger = logging.getLogger(__name__)

from app.config import get_settings
from app.database import SessionLocal
from app.models import (
    BackgroundTask,
    ClientPortalToken,
    Node,
    NodeStatus,
    NodeSyncGroup,
    RefreshToken,
    TelegramRequestBan,
    UnlockCode,
    UnlockCodeRedemption,
    User,
    UserAccessRequest,
    UserActionLog,
    UserConfigAccess,
    UserNodeAssignment,
    UserPortalToken,
    UserReminderLog,
    UserRole,
    VpnConfig,
    VpnType,
    WebAuthnCredential,
)
from app.services.access_policy import RESTRICTED_CONFIG_DETAIL, has_own_restriction
from app.services.admin_notify import admin_notify_service
from app.services.background_tasks import _submit_in_current_context, background_task_service
from app.services.client_names import (
    assert_client_base_name_valid,
    names_under_base,
    parse_plan_indexes,
    plan_name_for_index,
)
from app.services.config_provisioning import deprovision_config, provision_config
from app.services.expected_node import forget_confirmed_node
from app.services.feature_guards import get_feature_service
from app.services.ssh_tunnel_pool import SshTunnelError

TASK_TYPE = "user_provision"
USER_DELETE_CLEANUP_TASK_TYPE = "user_delete_cleanup"
USER_DELETE_RETRY_INTERVAL = timedelta(minutes=15)

# После первой ошибки «узел недоступен» на узле остальные его элементы пропускаются.


def _is_node_unreachable(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.HTTPError, OSError, SshTunnelError)):
        return True
    if isinstance(exc, HTTPException):
        return exc.status_code >= 500 or exc.status_code in {408, 502, 503, 504}
    return False

# Протоколы → ключ модуля (как require_vpn_type): WG доступен при wireguard ИЛИ amneziawg.
_PROTOCOL_FEATURE_KEYS: dict[str, tuple[str, ...]] = {
    "openvpn": ("openvpn",),
    "wireguard": ("wireguard", "amneziawg"),
    "amneziawg": ("amneziawg", "wireguard"),
    "amneziawg2": ("awg2",),
}

# Совместимость для bulk_user_nodes и тестов, которые импортируют имя.


def _protocol_feature_enabled(feature, protocol: str) -> bool:
    keys = _PROTOCOL_FEATURE_KEYS.get(protocol)
    if keys is None:
        return True
    return any(feature.is_enabled(key) for key in keys)


ACTION_CREATE = "create"
ACTION_DELETE = "delete"
ACTION_CONFLICT = "conflict"
ACTION_SKIPPED = "skipped"


@dataclass
class PlanItem:
    node_id: int
    node_label: str
    client_name: str
    vpn_type: str
    action: str  # create|delete|conflict|skipped
    reason: str | None = None
    config_id: int | None = None


@dataclass
class ProvisionPlan:
    create: list[PlanItem] = field(default_factory=list)
    delete: list[PlanItem] = field(default_factory=list)
    conflict: list[PlanItem] = field(default_factory=list)
    skipped: list[PlanItem] = field(default_factory=list)
    blocked: bool = False
    block_reason: str | None = None


def user_has_plan(user: User, *, provisioning_enabled: bool = True) -> bool:
    """План есть, пока модуль включён и у пользователя задано базовое имя конфигов.

    Точка включения (toggle `user_provisioning`) подключается на следующем этапе;
    пока что достаточно ``bool(user.client_base_name)``.
    """
    return bool(provisioning_enabled and getattr(user, "client_base_name", None))


def plan_name_count(user: User) -> int:
    """Число имён в плане пользователя (D3 квота): индексы ``plan_config_indexes``, а не созданные файлы.

    1 → ``base``, k → ``base-k``; реальные конфиги на узлах здесь не считаются.
    """
    return len(parse_plan_indexes(getattr(user, "plan_config_indexes", None) or []))


def desired_protocols_for_user(user: User) -> list[str]:
    """Протоколы, заявленные пользователем в ``desired_protocols`` (JSON-массив строк)."""
    raw = user.desired_protocols or ""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [str(p) for p in data]


def plan_names_for_user(user: User) -> list[str]:
    """Имена плана пользователя: ``base``, ``base-2`` … по ``plan_config_indexes``."""
    base = (user.client_base_name or "").strip()
    if not base:
        return []
    return [plan_name_for_index(base, index) for index in parse_plan_indexes(user.plan_config_indexes)]


def _tail_index(base: str, name: str) -> int | None:
    """Индекс k для имени base-k; None, если имя не подходит под пространство базы."""
    prefix = base + "-"
    if not name or not name.startswith(prefix):
        return None
    try:
        k = int(name[len(prefix):])
    except ValueError:
        return None
    return k if 1 <= k <= 20 else None


def prefill_for_unmanaged(db: Session, user: User) -> dict[str, Any] | None:
    """Подсказка плана для пользователя без базового имени (не пишет в БД).

    База — самое частое владельческое имя конфига, которое проходит валидацию и
    свободно среди других пользователей. Индексы восстанавливаются из имён
    base / base-k, узлы и протоколы — из владельческих конфигов.
    """
    configs = db.query(VpnConfig).filter(VpnConfig.owner_id == user.id).all()
    if not configs:
        return None

    counter = Counter((c.client_name or "") for c in configs)
    base: str | None = None
    for name, _ in counter.most_common():
        try:
            assert_client_base_name_valid(name)
        except ValueError:
            continue
        taken = (
            db.query(User)
            .filter(func.lower(User.client_base_name) == name.lower(), User.id != user.id)
            .first()
        )
        if taken is not None:
            continue
        base = name
        break
    if base is None:
        return None

    indexes: set[int] = set()
    for c in configs:
        name = c.client_name or ""
        if name == base:
            indexes.add(1)
        else:
            k = _tail_index(base, name)
            if k is not None:
                indexes.add(k)

    return {
        "client_base_name": base,
        "plan_config_indexes": sorted(indexes) if indexes else [1],
        "node_ids": sorted({c.node_id for c in configs}),
        "protocols": sorted({c.vpn_type.value for c in configs}),
    }


def validate_plan_nodes(db: Session, node_ids: list[int]) -> list[Node]:
    """Узлы для плана: существуют, не прокси и не реплики HA (только standalone/primary)."""
    if not node_ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Укажите хотя бы один узел")
    unique = list(dict.fromkeys(node_ids))
    nodes = db.query(Node).filter(Node.id.in_(unique)).all()
    if len(nodes) != len(unique):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Один из узлов не найден")
    replicas: set[int] = set()
    for group in db.query(NodeSyncGroup).all():
        try:
            replicas.update(int(item) for item in json.loads(group.replica_node_ids or "[]"))
        except (TypeError, ValueError):
            continue
    for node in nodes:
        if node.node_kind == "proxy":
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Узел «{node.name}» — прокси, его нельзя назначать в план абонента",
            )
        if node.id in replicas:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Узел «{node.name}» — реплика HA, назначьте первичный узел группы",
            )
    return nodes


def apply_users_list_filters(
    query: Query,
    *,
    role: str | None = None,
    q: str | None = None,
    state: str | None = None,
) -> Query:
    """Фильтры списка пользователей — общие для ``GET /users`` и массовых операций.

    Единый DSL: неизвестный ``role`` игнорируется, ``q`` ищет по имени,
    ``state`` — состояние предоставления либо чипы списка
    (attention / unmanaged / expiring_7d / expired / suspended).
    """
    if role:
        try:
            query = query.filter(User.role == UserRole(role))
        except ValueError:
            pass  # неизвестное значение фильтра — игнорируем
    if q:
        query = query.filter(User.username.ilike(f"%{q}%"))
    if state:
        query = _apply_users_state_filter(query, state)
    return query


def _apply_users_state_filter(query: Query, state: str) -> Query:
    text = (state or "").strip().lower()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if text == "attention":
        return query.filter(User.provision_state.in_(["partial", "pending"]))
    if text == "expired":
        return query.filter(User.access_until.isnot(None), User.access_until < now)
    if text in ("expiring", "expiring_7d"):
        return query.filter(
            User.access_until.isnot(None),
            User.access_until >= now,
            User.access_until <= now + timedelta(days=7),
        )
    if text == "suspended":
        return query.filter(User.suspended_at.isnot(None))
    return query.filter(User.provision_state == state)


def compute_plan(db: Session, user: User) -> ProvisionPlan:
    """Чистый diff желаемого и фактического состояния. Без сетевых вызовов."""
    plan = ProvisionPlan()
    if not user_has_plan(user):
        return plan

    until = getattr(user, "access_until", None)
    if until is not None:
        now = datetime.now(timezone.utc)
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        if until < now:
            plan.blocked = True
            plan.block_reason = "access_expired"
            return plan

    names = plan_names_for_user(user)
    protocols = desired_protocols_for_user(user)
    if not names or not protocols:
        return plan

    plan_names_lc = {name.lower() for name in names}
    under_base_lc = names_under_base(getattr(user, "client_base_name", None) or "")

    assignment_rows = (
        db.query(UserNodeAssignment).filter(UserNodeAssignment.user_id == user.id).all()
    )
    node_ids = [row.node_id for row in assignment_rows]
    nodes = {
        node.id: node
        for node in (db.query(Node).filter(Node.id.in_(node_ids)).all() if node_ids else [])
    }

    def node_label(node_id: int) -> str:
        node = nodes.get(node_id)
        return node.name if node else str(node_id)

    # Ключи желаемого состояния: (node_id, protocol, lower(name)).
    desired_keys = {
        (node_id, protocol, name.lower())
        for node_id in node_ids
        for protocol in protocols
        for name in names
    }

    # Owned configs on assigned nodes. Names outside this user's base namespace are
    # off-plan and ignored. Names under the base but not in desired indexes/protocols
    # are deletions (e.g. indexes [1,2,3]→[1,3] removes base-2).
    actual = (
        db.query(VpnConfig)
        .filter(VpnConfig.owner_id == user.id, VpnConfig.node_id.in_(node_ids))
        .all()
    ) if node_ids else []

    key_to_config: dict[tuple[int, str, str], int] = {}
    for config in actual:
        name_lc = (config.client_name or "").lower()
        if name_lc not in under_base_lc:
            continue
        key = (config.node_id, config.vpn_type.value, name_lc)
        if key not in desired_keys:
            plan.delete.append(
                PlanItem(
                    node_id=config.node_id,
                    node_label=node_label(config.node_id),
                    client_name=config.client_name,
                    vpn_type=config.vpn_type.value,
                    action=ACTION_DELETE,
                    config_id=config.id,
                )
            )
        else:
            key_to_config.setdefault(key, config.id)

    # Конфликты: желаемое имя на узле/протоколе принадлежит другому владельцу.
    conflict_keys: set[tuple[int, str, str]] = set()
    if node_ids:
        others = (
            db.query(VpnConfig)
            .filter(VpnConfig.node_id.in_(node_ids), VpnConfig.owner_id != user.id)
            .all()
        )
        for config in others:
            if (config.client_name or "").lower() not in plan_names_lc:
                continue
            key = (config.node_id, config.vpn_type.value, (config.client_name or "").lower())
            if key in desired_keys and key not in conflict_keys:
                conflict_keys.add(key)
                plan.conflict.append(
                    PlanItem(
                        node_id=config.node_id,
                        node_label=node_label(config.node_id),
                        client_name=config.client_name,
                        vpn_type=config.vpn_type.value,
                        action=ACTION_CONFLICT,
                        reason=(
                            f"Имя «{config.client_name}» занято на этом узле и протоколе "
                            f"другим владельцем"
                        ),
                        config_id=config.id,
                    )
                )

    feature = get_feature_service()
    for node_id, protocol, name_lower in sorted(desired_keys):
        if (node_id, protocol, name_lower) in key_to_config:
            continue  # уже есть у пользователя
        if (node_id, protocol, name_lower) in conflict_keys:
            continue  # уже сообщено как конфликт

        node = nodes.get(node_id)
        skip_reason: str | None = None
        if node is None:
            skip_reason = "node_not_found"
        elif node.status != NodeStatus.online:
            skip_reason = "node_offline"
        elif not _protocol_feature_enabled(feature, protocol):
            skip_reason = "protocol_disabled"

        item = PlanItem(
            node_id=node_id,
            node_label=node_label(node_id),
            client_name=next(name for name in names if name.lower() == name_lower),
            vpn_type=protocol,
            action=ACTION_CREATE,
        )
        if skip_reason is not None:
            item.action = ACTION_SKIPPED
            item.reason = skip_reason
            plan.skipped.append(item)
        else:
            plan.create.append(item)

    return plan


def is_in_plan_config(db: Session, user: User, config: VpnConfig) -> bool:
    """True, если конфиг входит в актуальный план пользователя (имя × узел × протокол)."""
    if not user_has_plan(user):
        return False
    if config.owner_id != user.id:
        return False
    if (config.client_name or "").lower() not in {name.lower() for name in plan_names_for_user(user)}:
        return False
    if config.vpn_type.value not in desired_protocols_for_user(user):
        return False
    return (
        db.query(UserNodeAssignment)
        .filter_by(user_id=user.id, node_id=config.node_id)
        .first()
        is not None
    )


def user_delete_preview(
    db: Session, ids: list[int], revision: str | None = None, *,
    bulk_scope: tuple[int, int | None] | None = None,
    per_user: dict[int, str] | None = None,
) -> dict[str, Any]:
    """Snapshot of primary configs only. Mirrors cleanup rules without contacting nodes."""
    users = {u.id: u for u in db.query(User).filter(User.id.in_(ids)).populate_existing()}
    if not ids or len(users) != len(ids):
        raise HTTPException(409, "Список абонентов изменился. Обновите страницу.")
    snapshot = [
        (u.id, u.username, u.role.value, u.client_base_name, u.plan_config_indexes,
         u.desired_protocols, u.provision_state, str(u.created_at))
        for u in sorted(users.values(), key=lambda item: item.id)
    ]
    configs = (
        db.query(VpnConfig)
        .filter(VpnConfig.owner_id.in_(ids))
        .order_by(VpnConfig.id)
        .populate_existing()
    )
    items = []
    profiles = {uid: [] for uid in ids}
    for cfg in configs:
        owner = users[cfg.owner_id]
        if cfg.ha_primary_config_id is not None:
            if bulk_scope is not None:
                profiles[cfg.owner_id].append((cfg.id, cfg.node_id, cfg.ha_primary_config_id, cfg.sync_group_id,
                                               cfg.client_name, cfg.vpn_type.value, str(cfg.created_at)))
            continue
        remove = (bulk_scope is None and not user_has_plan(owner)) or is_in_plan_config(db, owner, cfg)
        items.append((cfg.id, cfg.owner_id, cfg.node_id, cfg.client_name, cfg.vpn_type.value, remove))
        profiles[cfg.owner_id].append((*items[-1], cfg.sync_group_id, str(cfg.created_at)))
    if bulk_scope is None:
        digest = hashlib.sha256(json.dumps([snapshot, items]).encode()).hexdigest()
    else:
        # A legacy preview allowed deletion of every unmanaged profile. Never reuse it.
        revisions = {
            row[0]: hashlib.sha256(json.dumps(["bulk-transfer-v2", bulk_scope, row, profiles[row[0]]]).encode()).hexdigest()
            for row in snapshot
        }
        if per_user is not None:
            per_user.update(revisions)
        digest = hashlib.sha256(json.dumps(revisions).encode()).hexdigest()
    if revision is not None and revision != digest:
        raise HTTPException(409, "Состав профилей изменился. Проверьте удаление заново.")
    removed = sum(item[-1] for item in items)
    return {
        "mode": "bulk-transfer-v2" if bulk_scope is not None else "individual",
        "revision": digest,
        "remove": removed,
        "transfer": len(items) - removed,
        "nodes": len({item[2] for item in items}),
        "planned": sum(user_has_plan(u) for u in users.values()),
    }


def plan_add_index(db: Session, user: User) -> int:
    """Добавить в план самое свободное имя (индекс 1..20). Возвращает новый индекс."""
    if not user.client_base_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="У пользователя нет плана конфигов"
        )
    indexes = parse_plan_indexes(user.plan_config_indexes or [])
    used = set(indexes)
    free = next((item for item in range(1, 21) if item not in used), None)
    if free is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Нет свободных индексов имён (1..20)"
        )
    indexes.append(free)
    user.plan_config_indexes = json.dumps(sorted(indexes))
    user.provision_state = recompute_provision_state(db, user)
    db.commit()
    return free


def plan_remove_index(
    db: Session, user: User, index: int, *, confirm_deletions: bool = False, allow_restricted: bool = False
) -> None:
    """Удалить имя плана по индексу.

    Последнее имя → 409 ``last_config_name``; удаления конфигов без
    ``confirm_deletions`` → 409 ``confirm_deletions`` (как админский маршрут).
    """
    if not user.client_base_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="У пользователя нет плана конфигов"
        )
    if index < 1 or index > 20:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Индекс должен быть от 1 до 20"
        )
    indexes = parse_plan_indexes(user.plan_config_indexes or [])
    if index not in indexes:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Индекс не в плане пользователя"
        )
    if len(indexes) == 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "last_config_name",
                "message": "Последнее имя плана нельзя удалить — удалите пользователя или очистите план",
            },
        )

    if not allow_restricted:
        # Not from compute_plan(): it lists no deletions while the owner's access is expired.
        name = plan_name_for_index(user.client_base_name, index)
        # HA replicas are skipped: their policy rows may lag behind the primary.
        configs = db.query(VpnConfig).filter(
            VpnConfig.owner_id == user.id,
            VpnConfig.ha_primary_config_id.is_(None),
            func.lower(VpnConfig.client_name) == name.lower(),
        )
        if any(has_own_restriction(db, config) for config in configs.all()):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=RESTRICTED_CONFIG_DETAIL)

    original = user.plan_config_indexes
    user.plan_config_indexes = json.dumps([item for item in indexes if item != index])
    plan = compute_plan(db, user)
    user.plan_config_indexes = original
    if plan.delete and not confirm_deletions:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "confirm_deletions",
                "configs": [
                    {
                        "node_id": item.node_id,
                        "node_label": item.node_label,
                        "client_name": item.client_name,
                        "vpn_type": item.vpn_type,
                        "config_id": item.config_id,
                        "reason": item.reason,
                    }
                    for item in plan.delete
                ],
            },
        )

    user.plan_config_indexes = json.dumps(sorted(item for item in indexes if item != index))
    user.provision_state = recompute_provision_state(db, user)
    db.commit()


def move_user_node_assignments(
    db: Session, user_id: int, from_node_id: int, to_node_id: int
) -> None:
    """Переносит присвоения пользователя с одного узла на другой.

    Если пользователь уже назначен на целевой узел — исходное присвоение удаляется
    (дедупликация по уникальности ``(user_id, node_id)``), дубля не создаётся.
    """
    if from_node_id == to_node_id:
        return
    target_exists = (
        db.query(UserNodeAssignment)
        .filter_by(user_id=user_id, node_id=to_node_id)
        .first()
        is not None
    )
    rows = (
        db.query(UserNodeAssignment)
        .filter_by(user_id=user_id, node_id=from_node_id)
        .all()
    )
    for row in rows:
        if target_exists:
            db.delete(row)
        else:
            row.node_id = to_node_id
            target_exists = True
    db.flush()


def purge_user_before_delete(db: Session, user: User, successor: User) -> None:
    """Переносит владение оставшимися (off-plan) конфигами на successeur и
    обнуляет ссылки на удаляемого пользователя в смежных таблицах."""
    from app.auth import record_purged_username_tombstone
    from app.services.active_web_session import active_web_session_service

    record_purged_username_tombstone(db, user.username)
    active_web_session_service.revoke_user_sessions(db, user.username, commit=False)
    db.query(RefreshToken).filter(RefreshToken.user_id == user.id).delete(synchronize_session=False)
    db.query(UserConfigAccess).filter(UserConfigAccess.user_id == user.id).delete(synchronize_session=False)
    db.query(UserReminderLog).filter(UserReminderLog.user_id == user.id).delete(synchronize_session=False)
    db.query(WebAuthnCredential).filter(WebAuthnCredential.user_id == user.id).delete(synchronize_session=False)
    # Обнулённый user_id сделал бы погашение клиентским и мог бы нарушить уникальность (код, клиент, узел).
    db.query(UnlockCodeRedemption).filter(UnlockCodeRedemption.user_id == user.id).delete(synchronize_session=False)
    for model in (ClientPortalToken, UnlockCode, UserPortalToken):
        db.query(model).filter(model.created_by_user_id == user.id).update(
            {model.created_by_user_id: None},
            synchronize_session=False,
        )
    # Ключ продления абонента теряет привязку: строку не удаляем (история ключа),
    # а FK на users.id без ON DELETE не дал бы удалить абонента.
    db.query(UnlockCode).filter(UnlockCode.target_user_id == user.id).update(
        {UnlockCode.target_user_id: None},
        synchronize_session=False,
    )
    db.query(VpnConfig).filter(VpnConfig.owner_id == user.id).update(
        {VpnConfig.owner_id: successor.id},
        synchronize_session=False,
    )
    db.query(UserActionLog).filter(UserActionLog.user_id == user.id).update(
        {UserActionLog.user_id: None},
        synchronize_session=False,
    )
    # target_user_id — тоже FK без ON DELETE: без него DELETE users падал на
    # FOREIGN KEY constraint, и абонент навсегда оставался в pending_deletion.
    db.query(UserActionLog).filter(UserActionLog.target_user_id == user.id).update(
        {UserActionLog.target_user_id: None},
        synchronize_session=False,
    )
    # Stage 2: заявки / баны ссылаются на users без ON DELETE CASCADE.
    db.query(UserAccessRequest).filter(UserAccessRequest.reviewed_by_id == user.id).update(
        {UserAccessRequest.reviewed_by_id: None},
        synchronize_session=False,
    )
    db.query(UserAccessRequest).filter(UserAccessRequest.user_id == user.id).update(
        {UserAccessRequest.user_id: None},
        synchronize_session=False,
    )
    db.query(TelegramRequestBan).filter(TelegramRequestBan.banned_by_id == user.id).update(
        {TelegramRequestBan.banned_by_id: None},
        synchronize_session=False,
    )


def recompute_provision_state(db: Session, user: User) -> str:
    """ok | partial | pending | unmanaged (+ blocked, если план не применим)."""
    if not user_has_plan(user):
        return "unmanaged"
    plan = compute_plan(db, user)
    if plan.blocked:
        return "blocked"
    if plan.create or plan.delete or plan.conflict:
        return "pending"
    if plan.skipped:
        return "partial"
    return "ok"


def enqueue_user_provision(
    db: Session,
    *,
    user_id: int,
    actor_username: str,
    confirm_deletions: bool,
    creations_only: bool = False,
) -> BackgroundTask:
    """Поставить задачу применения плана в очередь.

    Raises HTTP 409 ``access_expired`` когда план заблокирован истёкшим доступом,
    HTTP 409 ``confirm_deletions`` когда в плане есть удаления, но флага нет.
    При ``creations_only`` удаления не применяются и флаг подтверждения не
    требуется. Возвращает уже активную задачу пользователя, если она есть.
    """
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")

    plan = compute_plan(db, user)
    if plan.blocked and not creations_only:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "access_expired", "message": plan.block_reason},
        )
    if plan.delete and not confirm_deletions and not creations_only:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "confirm_deletions"},
        )

    subject_key = f"user:{user_id}"
    existing = background_task_service.find_active_task(TASK_TYPE, subject_key=subject_key)
    if existing is not None:
        return existing

    message = f"Применение плана конфигов для {user.username or user_id}…"
    task_id = background_task_service.create_queued_task(
        TASK_TYPE,
        message,
        created_by_username=actor_username,
        subject_key=subject_key,
        input=json.dumps(
            {"creations_only": creations_only, "user_id": user_id, "actor": actor_username}
        ),
    )

    def _callable(progress_updater: Callable[..., Any] | None = None) -> dict[str, Any]:
        return run_user_provision_task(task_id, user_id)

    # Same path as enqueue_background_task after create_queued_task (keeps subject_key + known id).
    _submit_in_current_context(background_task_service.run_background_task, task_id, _callable)
    task = background_task_service.get_task(task_id)
    if task is None:
        raise RuntimeError("Не удалось создать фоновую задачу")
    return task


def _load_actor(session: Session, actor_username: str | None, fallback: User) -> User:
    if actor_username:
        actor = session.query(User).filter(User.username == actor_username).first()
        if actor is not None:
            return actor
    return fallback


def _apply_create(
    session: Session,
    node: Node,
    item: PlanItem,
    owner: User,
    actor: User,
) -> dict[str, Any]:
    result = {
        "node_id": item.node_id,
        "node_label": node.name if node else str(item.node_id),
        "client_name": item.client_name,
        "vpn_type": item.vpn_type,
        "action": ACTION_CREATE,
        "status": "done",
        "error": None,
    }
    try:
        outcome = provision_config(
            session,
            node=node,
            client_name=item.client_name,
            vpn_type=VpnType(item.vpn_type),
            owner=owner,
            actor=actor,
            notify=False,
        )
        if isinstance(outcome, tuple) and outcome:
            result["config_id"] = outcome[0].id
    except Exception as exc:
        session.rollback()
        result["status"] = "error"
        result["error"] = str(exc)
        if _is_node_unreachable(exc):
            result["unreachable"] = True
    return result


def _apply_delete(
    session: Session,
    node_label: str,
    item: PlanItem,
    actor: User,
) -> dict[str, Any]:
    result = {
        "node_id": item.node_id,
        "node_label": node_label,
        "client_name": item.client_name,
        "vpn_type": item.vpn_type,
        "action": ACTION_DELETE,
        "status": "done",
        "error": None,
    }
    try:
        config = session.get(VpnConfig, item.config_id)
        if config is not None:
            deprovision_config(session, config=config, actor_username=actor.username, notify=False)
    except Exception as exc:
        session.rollback()
        result["status"] = "error"
        result["error"] = str(exc)
        if _is_node_unreachable(exc):
            result["unreachable"] = True
    return result


def _apply_node(
    node_id: int,
    items: list[PlanItem],
    session: Session,
    owner: User,
    actor: User,
) -> list[dict[str, Any]]:
    """Элементы одного узла последовательно; после первой сетевой ошибки — skip остальных."""
    node = session.get(Node, node_id)
    node_label = node.name if node else str(node_id)
    results: list[dict[str, Any]] = []
    skip_rest = False
    for item in items:
        if skip_rest:
            results.append(
                {
                    "node_id": item.node_id,
                    "node_label": node_label,
                    "client_name": item.client_name,
                    "vpn_type": item.vpn_type,
                    "action": item.action,
                    "status": ACTION_SKIPPED,
                    "error": "Пропущено после сетевой ошибки на узле",
                }
            )
            continue
        if item.action == ACTION_CREATE:
            results.append(_apply_create(session, node, item, owner, actor))
        else:
            results.append(_apply_delete(session, node_label, item, actor))
        if results[-1].get("unreachable"):
            skip_rest = True
    return results


def run_user_provision_task(task_id: str, user_id: int) -> dict[str, Any]:
    """Применить план пользователя в фоне. Результат — summary по элементам."""
    forget_confirmed_node()

    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        if user is None:
            return {"success": False, "error": "пользователь не найден", "items": []}
        task = db.get(BackgroundTask, task_id)
        actor_username = task.created_by_username if task else None
        plan = compute_plan(db, user)
        if plan.blocked:
            return {
                "success": False,
                "blocked": True,
                "block_reason": plan.block_reason,
                "items": [],
            }

        try:
            task_payload = json.loads(task.input or "{}")
        except (ValueError, TypeError):
            task_payload = {}
        creations_only = bool(task_payload.get("creations_only"))
        apply_items = (
            plan.create
            if creations_only
            else sorted(
                (*plan.create, *plan.delete),
                key=lambda item: (item.action, item.client_name, item.node_id),
            )
        )
        node_ids = sorted({item.node_id for item in apply_items})
        nodes = {
            node.id: node
            for node in (db.query(Node).filter(Node.id.in_(node_ids)).all() if node_ids else [])
        }
    finally:
        db.close()

    results: list[dict[str, Any]] = []
    total_items = len(apply_items)
    done = 0
    results_lock = threading.Lock()
    progress_lock = threading.Lock()
    # Detached ORM instances from the closed session must not be used across threads.
    owner_id = user_id
    node_name_by_id = {nid: (nodes[nid].name if nid in nodes else str(nid)) for nid in node_ids}

    def _progress(node_label: str, client_name: str, vpn_type: str) -> None:
        # Вызывается без удержания results_lock: update_background_task открывает
        # своё БД-соединение; с одним соединением StaticPool иначе возможен
        # deadlock между потоками разных узлов.
        nonlocal done
        with progress_lock:
            done += 1
            percent = int(done / total_items * 100) if total_items else 100
        background_task_service.update_background_task(
            task_id,
            status="running",
            progress_percent=percent,
            progress_stage=f"{node_label}: {client_name} / {vpn_type} ({done}/{total_items})",
        )

    def _run_node(node_id: int) -> None:
        session = SessionLocal()
        try:
            owner = session.get(User, owner_id)
            if owner is None:
                return
            actor = _load_actor(session, actor_username, owner)
            node_results = _apply_node(
                node_id,
                [item for item in apply_items if item.node_id == node_id],
                session,
                owner,
                actor,
            )
        finally:
            session.close()
        node_label = node_name_by_id.get(node_id, str(node_id))
        with results_lock:
            results.extend(node_results)
        # Прогресс вне блокировки результатов, чтобы не держать БД-соединение
        # под мьютексом между потоками узлов.
        for item in [i for i in apply_items if i.node_id == node_id]:
            _progress(node_label, item.client_name, item.vpn_type)

    max_workers = max(1, int(get_settings().bulk_config_op_max_workers))
    if node_ids:
        # Sequential when max_workers==1 (tests / small installs): avoids StaticPool
        # deadlocks when the caller still holds a Session on the same engine.
        if max_workers == 1 or len(node_ids) == 1:
            for node_id in node_ids:
                _run_node(node_id)
        else:
            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="user-provision") as pool:
                list(pool.map(_run_node, node_ids))

    created = sum(1 for r in results if r["action"] == ACTION_CREATE and r["status"] == "done")
    deleted = sum(1 for r in results if r["action"] == ACTION_DELETE and r["status"] == "done")
    errors = sum(1 for r in results if r["status"] == "error")
    skipped = sum(1 for r in results if r["status"] == ACTION_SKIPPED)

    session = SessionLocal()
    try:
        user_row = session.get(User, user_id)
        if user_row is not None:
            user_row.provision_state = recompute_provision_state(session, user_row)
            session.commit()
    finally:
        session.close()

    session = SessionLocal()
    try:
        user_row = session.get(User, user_id)
        details = (
            f"{user_row.username if user_row else user_id}: "
            f"создано {created}, удалено {deleted}, ошибок {errors}"
        )
        if skipped:
            details += f", пропущено {skipped}"
        admin_notify_service.send(
            session,
            "user_provision_applied",
            actor_username=actor_username,
            target_name=user_row.username if user_row else str(user_id),
            details=details,
            # Успешная выдача — подтверждение своего действия; с ошибками автор должен её увидеть.
            read_for_author=errors == 0,
        )
    finally:
        session.close()

    ok = errors == 0
    summary_message = f"Готово: создано {created}, удалено {deleted}, ошибок {errors}"
    background_task_service.update_background_task(
        task_id,
        status="completed" if ok else "failed",
        progress_percent=100,
        progress_stage="Готово" if ok else "Ошибка выполнения",
        message=summary_message,
        error=None if ok else summary_message,
        output=json.dumps({"success": ok, "items": results}, ensure_ascii=False),
    )
    # Task 9 hook: после завершения задачи provision — единая доставка «Доступ одобрен».
    try:
        from app.services.user_access_requests import maybe_send_delivery_after_task

        maybe_send_delivery_after_task(user_id=user_id, created_count=created)
    except Exception as exc:  # доставка не должна ломать завершение задачи
        logger.exception("delivery follow-up after provision task failed: %s", exc)

    return {"success": ok, "message": summary_message, "items": results}


def _resolve_delete_actor(session: Session, actor_username: str | None, fallback: User) -> User:
    actor = _load_actor(session, actor_username, fallback)
    if actor.role == UserRole.admin and actor.is_active and actor.id != fallback.id:
        return actor
    admin = (
        session.query(User)
        .filter(User.role == UserRole.admin, User.is_active.is_(True), User.id != fallback.id)
        .first()
    )
    return admin or fallback


def enqueue_user_delete_cleanup(*, user_id: int, actor_username: str) -> BackgroundTask:
    """Поставить фоновую задачу очистки при удалении пользователя с планом.

    Возвращает уже активную задачу пользователя, если она есть (повторный
    DELETE не создаёт дублей).
    """
    subject_key = f"user:{user_id}"
    existing = background_task_service.find_active_task(
        USER_DELETE_CLEANUP_TASK_TYPE, subject_key=subject_key
    )
    if existing is not None:
        return existing

    task_id = background_task_service.create_queued_task(
        USER_DELETE_CLEANUP_TASK_TYPE,
        f"Удаление пользователя {user_id}…",
        created_by_username=actor_username,
        subject_key=subject_key,
    )

    def _callable(progress_updater: Callable[..., Any] | None = None) -> dict[str, Any]:
        return run_user_delete_cleanup(task_id, user_id, actor_username)

    _submit_in_current_context(background_task_service.run_background_task, task_id, _callable)
    task = background_task_service.get_task(task_id)
    if task is None:
        raise RuntimeError("Не удалось создать фоновую задачу удаления пользователя")
    return task


def _primary_configs_with_nodes(db: Session, user_id: int) -> list[tuple[VpnConfig, Node]]:
    return [
        (config, node)
        for config, node in db.query(VpnConfig, Node)
        .join(Node, Node.id == VpnConfig.node_id)
        .filter(VpnConfig.owner_id == user_id, VpnConfig.ha_primary_config_id.is_(None))
        .order_by(VpnConfig.id)
    ]


def is_node_offline(node: Node) -> bool:
    # Локальный узел — это сам хост панели: сетевой доступности у него нет.
    return not node.is_local and node.status != NodeStatus.online


def resume_user_deletions(db: Session) -> None:
    """Finish deletions left by an unreachable node or a panel restart, once every node is reachable."""
    retry_after = datetime.now(timezone.utc).replace(tzinfo=None) - USER_DELETE_RETRY_INTERVAL
    for (user_id,) in db.query(User.id).filter(User.provision_state == "pending_deletion").all():
        last = (
            db.query(BackgroundTask)
            .filter(
                BackgroundTask.task_type == USER_DELETE_CLEANUP_TASK_TYPE,
                BackgroundTask.subject_key == f"user:{user_id}",
            )
            .order_by(BackgroundTask.created_at.desc())
            .first()
        )
        if last is not None and last.created_at > retry_after:
            continue
        if any(is_node_offline(node) for _config, node in _primary_configs_with_nodes(db, user_id)):
            continue
        actor_username = (last.created_by_username if last is not None else None) or ""
        db.commit()
        enqueue_user_delete_cleanup(user_id=user_id, actor_username=actor_username)


def prepare_blocked_transfer(db: Session, user_id: int, actor: User, *, expected_ids: set[int] | None = None) -> None:
    """Confirm every remaining profile, then keep the final DB-only handover under a write lock."""
    from app.services.user_blocks import block_for_transfer, verify_transfer_blocks

    scope = (actor.id, None)
    revision = user_delete_preview(db, [user_id], bulk_scope=scope)["revision"]
    if expected_ids is not None:
        remaining = {cid for cid, in db.query(VpnConfig.id).filter_by(owner_id=user_id, ha_primary_config_id=None)}
        if remaining != expected_ids:
            raise HTTPException(409, "Состав профилей изменился во время удаления")
    block_for_transfer(db, user_id, actor=actor.username)
    db.rollback()
    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    user_delete_preview(db, [user_id], revision, bulk_scope=scope)
    if actor.id == user_id or actor.role != UserRole.admin or not actor.is_active:
        raise HTTPException(409, "Администратор для передачи профилей недоступен")
    verify_transfer_blocks(db, user_id)


def run_user_delete_cleanup(task_id: str, user_id: int, actor_username: str | None = None) -> dict[str, Any]:
    """Очистка пользователя: deprovision in-plan конфигов, reassign off-plan
    конфигов администратору (заблокированными), удаление присваиваний и строки User.

    Без плана удаляются все конфиги. Любая ошибка оставляет пользователя в
    ``pending_deletion`` с закрытым доступом, удаление повторяет ``resume_user_deletions``.
    """
    from app.services.active_web_session import active_web_session_service
    from app.services.client_portal import revoke_creator_portal_links
    from app.services.refresh_token import invalidate_user_sessions
    from app.services.user_blocks import apply_user_block

    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        if user is None:
            return {"success": True, "errors": []}

        actor = _resolve_delete_actor(db, actor_username, user)

        # Доступ в панель/портал и сессии отключаем сразу; Telegram освобождаем,
        # иначе удаляемый аккаунт держит чужой telegram_id до конца очистки.
        from app.services.user_access_requests import delete_user_write_archive

        user.panel_login_enabled = False
        user.is_active = False
        # The node check repeats this block, so a client on an unreachable node is closed when the node returns.
        user.suspended_at = user.suspended_at or datetime.now(timezone.utc).replace(tzinfo=None)
        user.token_version = (user.token_version or 0) + 1
        delete_user_write_archive(db, user)
        user.telegram_id = None
        revoke_creator_portal_links(db, user.id, keep_accessible=False)
        invalidate_user_sessions(db, user, reason="deleted", commit=False)
        active_web_session_service.revoke_user_sessions(db, user.username, commit=False)
        db.commit()

        configs = _primary_configs_with_nodes(db, user.id)
        has_plan = user_has_plan(user)
        in_plan: list[VpnConfig] = []
        off_plan: set[int] = set()
        errors: list[str] = []
        offline: list[str] = []
        for config, node in configs:
            delete = not has_plan or is_in_plan_config(db, user, config)
            label = f"{config.client_name} (node {config.node_id})"
            if is_node_offline(node):
                errors.append(f"{label}: сервер недоступен")
                if node.name not in offline:
                    offline.append(node.name)
                continue
            if not delete:
                off_plan.add(config.id)
                continue
            in_plan.append(config)
            try:
                deprovision_config(db, config=config, actor_username=actor.username, notify=False)
            except Exception as exc:  # noqa: BLE001 - continue cleanup on other nodes
                db.rollback()
                errors.append(f"{label}: {exc}")

        if not errors:
            try:
                prepare_blocked_transfer(db, user_id, actor, expected_ids=off_plan)
            except Exception as exc:  # noqa: BLE001 - keep ownership and retry failed node operations later
                db.rollback()
                errors.append(str(exc))

        if errors:
            db.commit()
            apply_user_block(db, user, "user_suspended", actor=actor.username)
            waiting = f" Недоступны: {', '.join(offline)}." if offline else ""
            background_task_service.update_background_task(
                task_id,
                status="failed",
                progress_percent=100,
                progress_stage="Ошибка очистки",
                message=(
                    f"Удаление не закончено, доступ закрыт.{waiting} "
                    "Панель повторит попытку сама, когда серверы ответят"
                )[:255],
                output=json.dumps({"success": False, "errors": errors}, ensure_ascii=False),
            )
            return {"success": False, "errors": errors}

        purge_user_before_delete(db, user, actor)  # остальные (off-plan) конфиги → администратор
        db.query(UserNodeAssignment).filter_by(user_id=user.id).delete(synchronize_session=False)
        db.delete(user)
        db.commit()

        output = {
            "success": True,
            "deprovisioned": len(in_plan),
            "reassigned": len(off_plan),
        }
        background_task_service.update_background_task(
            task_id,
            status="completed",
            progress_percent=100,
            progress_stage="Готово",
            message="Пользователь удалён",
            output=json.dumps(output, ensure_ascii=False),
        )
        return {"success": True, **output}
    finally:
        db.close()
