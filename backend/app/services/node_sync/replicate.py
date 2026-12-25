"""Central HA auto-sync dispatcher: replicate operations from primary to replicas."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Node, NodeSyncGroup, SyncStatus, VpnConfig, VpnType
from app.services.action_log import log_action
from app.services.access_policy import delete_client_access_policies, forget_deleted_openvpn_client
from app.services.node_manager import get_adapter_for_node
from app.services.node_sync.groups import get_replica_nodes, is_auto_sync_enabled
from app.services.node_sync.group_status import group_is_pending, has_open_problem, notify_replica_drift
from app.services.node_sync.vpn_state_sync import (
    ReplicaRuntimeError,
    _error_detail,
    sync_vpn_crypto_from_primary,
)
from app.services.policy_import import copy_single_client_policy

logger = logging.getLogger(__name__)


class ReplicateOperation(str, Enum):
    CLIENT_CREATE = "client_create"
    CLIENT_DELETE = "client_delete"
    CLIENT_RENEW_CERT = "client_renew_cert"
    CLIENT_METADATA_PATCH = "client_metadata_patch"
    POLICY_APPLY = "policy_apply"
    POLICY_COPY_ALL = "policy_copy_all"
    CONFIG_FILES_WRITE = "config_files_write"
    ANTIZAPRET_SETTINGS_PATCH = "antizapret_settings_patch"
    ROUTING_APPLY = "routing_apply"
    CIDR_DEPLOY_FILES = "cidr_deploy_files"
    OPENVPN_DISCONNECT = "openvpn_disconnect"


@dataclass
class ReplicateResult:
    operation: ReplicateOperation
    skipped: bool = False
    successes: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    drifts: list[dict[str, Any]] = field(default_factory=list)

    def to_legacy_dict(self) -> dict[str, Any]:
        if self.operation == ReplicateOperation.CLIENT_CREATE:
            return {"replicated": self.successes, "errors": self.errors, "skipped": self.skipped}
        if self.operation == ReplicateOperation.CLIENT_DELETE:
            return {"deleted": self.successes, "errors": self.errors, "skipped": self.skipped}
        return {
            "operation": self.operation.value,
            "successes": self.successes,
            "errors": self.errors,
            "skipped": self.skipped,
        }


@dataclass(frozen=True)
class _OperationSpec:
    handler: Callable[[Session, NodeSyncGroup, dict[str, Any]], ReplicateResult]
    set_synced_on_success: bool = True
    audit_on_partial_failure: bool = False


def get_shadow_configs(db: Session, group: NodeSyncGroup, primary_config: VpnConfig) -> list[VpnConfig]:
    """Return replica VpnConfig rows linked to the primary config."""
    replica_ids = {node.id for node in get_replica_nodes(db, group)}
    if not replica_ids:
        return []
    shadows = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.ha_primary_config_id == primary_config.id,
            VpnConfig.node_id.in_(replica_ids),
        )
        .all()
    )
    return shadows


def _primary_adapter(db: Session, group: NodeSyncGroup):
    primary_node = db.get(Node, group.primary_node_id)
    if primary_node is None:
        raise ValueError(f"Primary node {group.primary_node_id} not found")
    return get_adapter_for_node(primary_node)


def _classify_replica_failure(node: Node, exc: Exception, result: ReplicateResult) -> bool:
    """Record a replica failure: ``ReplicaRuntimeError`` is drift, everything else is an error.

    Returns True when the replica is merely in drift (files copied, runtime not applied),
    so the caller keeps updating shadow rows; False when the replica must be skipped.
    """
    entry = {"node_id": node.id, "node_name": node.name, "error": _error_detail(exc)}
    if isinstance(exc, ReplicaRuntimeError):
        logger.warning(
            "HA auto-sync %s: runtime not applied on replica %s: %s",
            result.operation.value,
            node.name,
            exc,
        )
        result.drifts.append(entry)
        return True
    logger.warning(
        "HA auto-sync %s failed on replica %s: %s",
        result.operation.value,
        node.name,
        exc,
    )
    result.errors.append(entry)
    return False


def copy_primary_config_fields(shadow: VpnConfig, primary_config: VpnConfig) -> None:
    """Mirror the primary config metadata onto its replica shadow row."""
    shadow.owner_id = primary_config.owner_id
    shadow.description = primary_config.description
    shadow.cert_expire_days = primary_config.cert_expire_days
    shadow.cert_expires_at = primary_config.cert_expires_at
    shadow.expires_at = primary_config.expires_at


def upsert_shadow_config(
    db: Session,
    group: NodeSyncGroup,
    replica_node_id: int,
    primary_config: VpnConfig,
    existing: VpnConfig | None,
) -> VpnConfig:
    """Create or update a replica shadow VpnConfig linked to the primary row."""
    if existing is not None:
        existing.sync_group_id = group.id
        existing.ha_primary_config_id = primary_config.id
        copy_primary_config_fields(existing, primary_config)
        return existing

    shadow = VpnConfig(
        node_id=replica_node_id,
        client_name=primary_config.client_name,
        vpn_type=primary_config.vpn_type,
        owner_id=primary_config.owner_id,
        cert_expire_days=primary_config.cert_expire_days,
        cert_expires_at=primary_config.cert_expires_at,
        expires_at=primary_config.expires_at,
        description=primary_config.description,
        sync_group_id=group.id,
        ha_primary_config_id=primary_config.id,
    )
    db.add(shadow)
    db.flush()
    return shadow


def _handle_client_create(db: Session, group: NodeSyncGroup, payload: dict[str, Any]) -> ReplicateResult:
    primary_config: VpnConfig = payload["primary_config"]
    result = ReplicateResult(operation=ReplicateOperation.CLIENT_CREATE)
    primary_adapter = _primary_adapter(db, group)
    primary_node = db.get(Node, group.primary_node_id)

    for replica_node in get_replica_nodes(db, group):
        # Не держим транзакцию записи через сетевой вызов к узлу: иначе узел,
        # который отвечает секундами, блокирует всех писателей SQLite.
        db.commit()
        try:
            sync_vpn_crypto_from_primary(
                primary_adapter,
                get_adapter_for_node(replica_node),
                primary_config.vpn_type,
                db=db,
                replica_node=replica_node,
                client_name=primary_config.client_name,
                openvpn_multihome=replica_node.openvpn_multihome,
            )
        except Exception as exc:
            if not _classify_replica_failure(replica_node, exc, result):
                continue

        existing = (
            db.query(VpnConfig)
            .filter(
                VpnConfig.node_id == replica_node.id,
                VpnConfig.client_name == primary_config.client_name,
                VpnConfig.vpn_type == primary_config.vpn_type,
            )
            .first()
        )
        shadow = upsert_shadow_config(db, group, replica_node.id, primary_config, existing)
        # Скопировать политику доступа (block/limit/access_until) на свежую shadow-строку —
        # синхронный replicate_inherited_access_until в provision_config гонялся до её создания.
        if primary_node is not None:
            copy_single_client_policy(
                db,
                primary_node,
                replica_node,
                primary_config.client_name,
                vpn_type=primary_config.vpn_type,
            )
        result.successes.append({"node_id": replica_node.id, "config_id": shadow.id})

    primary_config.sync_group_id = group.id
    primary_config.ha_primary_config_id = None
    return result


def _handle_client_delete(db: Session, group: NodeSyncGroup, payload: dict[str, Any]) -> ReplicateResult:
    primary_config: VpnConfig = payload["primary_config"]
    result = ReplicateResult(operation=ReplicateOperation.CLIENT_DELETE)
    primary_adapter = _primary_adapter(db, group)

    for shadow in get_shadow_configs(db, group, primary_config):
        # Коммит до сетевого вызова: удаление shadow на этой итерации не должно
        # держать write-lock, пока идёт сеть к следующей реплике.
        db.commit()
        replica_node = db.get(Node, shadow.node_id)
        if not replica_node:
            db.delete(shadow)
            continue
        try:
            replica_adapter = get_adapter_for_node(replica_node)
            sync_vpn_crypto_from_primary(
                primary_adapter,
                replica_adapter,
                shadow.vpn_type,
                db=db,
                replica_node=replica_node,
                openvpn_multihome=replica_node.openvpn_multihome,
            )
        except Exception as exc:
            if not _classify_replica_failure(replica_node, exc, result):
                continue
        result.successes.append({"node_id": replica_node.id, "config_id": shadow.id})
        if shadow.vpn_type == VpnType.openvpn:
            forget_deleted_openvpn_client(
                db, replica_adapter, node_id=replica_node.id, client_name=shadow.client_name
            )
        delete_client_access_policies(db, shadow)
        db.delete(shadow)

    return result


def _handle_client_renew_cert(db: Session, group: NodeSyncGroup, payload: dict[str, Any]) -> ReplicateResult:
    primary_config: VpnConfig = payload["primary_config"]
    cert_expire_days = int(payload["cert_expire_days"])
    result = ReplicateResult(operation=ReplicateOperation.CLIENT_RENEW_CERT)

    if primary_config.vpn_type != VpnType.openvpn:
        result.errors.append({"error": "cert renew applies only to OpenVPN clients"})
        return result

    primary_adapter = _primary_adapter(db, group)
    shadow_by_node_id = {shadow.node_id: shadow for shadow in get_shadow_configs(db, group, primary_config)}
    for replica_node in get_replica_nodes(db, group):
        # Обновлённый cert_expires_at предыдущей итерации не должен держать
        # write-lock во время сетевого вызова к следующей реплике.
        db.commit()
        shadow = shadow_by_node_id.get(replica_node.id)
        try:
            sync_vpn_crypto_from_primary(
                primary_adapter,
                get_adapter_for_node(replica_node),
                VpnType.openvpn,
                openvpn_multihome=replica_node.openvpn_multihome,
                db=db,
                replica_node=replica_node,
                # Перевыпуск одного клиента не должен копировать все профили узла.
                client_name=primary_config.client_name,
            )
            if shadow is not None:
                shadow.cert_expire_days = cert_expire_days
                shadow.cert_expires_at = primary_config.cert_expires_at
                db.flush()
        except Exception as exc:
            _classify_replica_failure(replica_node, exc, result)
            continue
        if shadow is None:
            existing = (
                db.query(VpnConfig)
                .filter(
                    VpnConfig.node_id == replica_node.id,
                    VpnConfig.client_name == primary_config.client_name,
                    VpnConfig.vpn_type == primary_config.vpn_type,
                )
                .first()
            )
            shadow = upsert_shadow_config(db, group, replica_node.id, primary_config, existing)
            shadow.cert_expire_days = cert_expire_days
            shadow.cert_expires_at = primary_config.cert_expires_at
            db.flush()
            result.successes.append({"node_id": replica_node.id, "config_id": shadow.id})
        else:
            result.successes.append({"node_id": replica_node.id, "config_id": shadow.id})

    return result


def _handle_client_metadata_patch(db: Session, group: NodeSyncGroup, payload: dict[str, Any]) -> ReplicateResult:
    primary_config: VpnConfig = payload["primary_config"]
    result = ReplicateResult(operation=ReplicateOperation.CLIENT_METADATA_PATCH)
    shadow_by_node_id = {shadow.node_id: shadow for shadow in get_shadow_configs(db, group, primary_config)}

    for replica_node in get_replica_nodes(db, group):
        shadow = shadow_by_node_id.get(replica_node.id)
        if shadow is None:
            message = (
                f"shadow VpnConfig not found for client {primary_config.client_name} "
                f"on replica {replica_node.name}"
            )
            result.errors.append(
                {"node_id": replica_node.id, "node_name": replica_node.name, "error": message}
            )
            continue
        shadow.description = primary_config.description
        shadow.owner_id = primary_config.owner_id
        db.flush()
        result.successes.append({"node_id": replica_node.id, "config_id": shadow.id})

    return result


_OPERATION_REGISTRY: dict[ReplicateOperation, _OperationSpec] = {
    ReplicateOperation.CLIENT_CREATE: _OperationSpec(
        handler=_handle_client_create,
        set_synced_on_success=True,
        audit_on_partial_failure=True,
    ),
    ReplicateOperation.CLIENT_DELETE: _OperationSpec(
        handler=_handle_client_delete,
        set_synced_on_success=False,
    ),
    ReplicateOperation.CLIENT_RENEW_CERT: _OperationSpec(
        handler=_handle_client_renew_cert,
        set_synced_on_success=True,
        audit_on_partial_failure=True,
    ),
    ReplicateOperation.CLIENT_METADATA_PATCH: _OperationSpec(
        handler=_handle_client_metadata_patch,
        set_synced_on_success=True,
        audit_on_partial_failure=True,
    ),
}

# Операции, которые доменные модули выполняют сами (и сами зовут finalize_replicate_outcome).
# Вызов через реестр для них не нужен и не должен менять sync_status группы.
_DOMAIN_HANDLED_OPERATIONS: dict[ReplicateOperation, str] = {
    ReplicateOperation.POLICY_APPLY: "policy_sync.replicate_policy_op",
    ReplicateOperation.POLICY_COPY_ALL: "policy_sync.heal_policy_drift",
    ReplicateOperation.CONFIG_FILES_WRITE: "config_sync.replicate_config_files",
    ReplicateOperation.ANTIZAPRET_SETTINGS_PATCH: "antizapret_sync.replicate_antizapret_settings",
    ReplicateOperation.ROUTING_APPLY: "antizapret_sync.enqueue_ha_routing_apply_replicas",
    ReplicateOperation.CIDR_DEPLOY_FILES: "provider_sync.deploy_compiled_providers_to_replicas",
    ReplicateOperation.OPENVPN_DISCONNECT: "client_ops_sync.replicate_openvpn_disconnect",
}


def _resolve_operation(operation: ReplicateOperation | str) -> ReplicateOperation:
    if isinstance(operation, ReplicateOperation):
        return operation
    return ReplicateOperation(str(operation).strip())


def _audit_subject_for_result(result: ReplicateResult, payload: dict[str, Any]) -> str | None:
    if result.operation == ReplicateOperation.ANTIZAPRET_SETTINGS_PATCH:
        filtered = payload.get("filtered_updates")
        if isinstance(filtered, dict):
            keys = ",".join(sorted(filtered.keys())) or "-"
            return f"settings_keys={keys}"
        return "settings_keys=-"

    if result.operation == ReplicateOperation.CIDR_DEPLOY_FILES:
        filename = payload.get("filename")
        if filename:
            return f"provider={filename}"
        filenames = payload.get("filenames")
        if isinstance(filenames, list) and filenames:
            return f"providers={','.join(str(name) for name in filenames)}"
        return "providers=-"

    client_name = payload.get("client_name")
    if client_name and result.operation == ReplicateOperation.OPENVPN_DISCONNECT:
        return f"client={client_name}, op=openvpn_disconnect"

    primary_config = payload.get("primary_config")
    if primary_config is not None:
        if result.operation == ReplicateOperation.CLIENT_CREATE:
            return f"client={primary_config.client_name}"
        if result.operation == ReplicateOperation.POLICY_APPLY:
            policy_op = payload.get("policy_op") or "unknown"
            return f"client={primary_config.client_name}, op={policy_op}"
        if result.operation in {
            ReplicateOperation.CLIENT_RENEW_CERT,
            ReplicateOperation.CLIENT_METADATA_PATCH,
        }:
            return f"client={primary_config.client_name}, op={result.operation.value}"
    return None


def finalize_replicate_outcome(
    db: Session,
    group: NodeSyncGroup,
    result: ReplicateResult,
    *,
    payload: dict[str, Any] | None = None,
    set_synced_on_success: bool = True,
    audit_on_partial_failure: bool = False,
) -> None:
    """Apply sync_status, commit, and optional partial-failure audit."""
    payload = payload or {}
    notify_drift = False

    if not group_is_pending(db, group):
        if result.errors:
            group.sync_status = SyncStatus.failed
            group.last_sync_error = result.errors[0]["error"]
        elif result.drifts:
            notify_drift = group.sync_status != SyncStatus.drift
            group.sync_status = SyncStatus.drift
            group.last_sync_error = result.drifts[0]["error"]
        elif not has_open_problem(group):
            if set_synced_on_success:
                group.sync_status = SyncStatus.synced
            group.last_sync_error = None

    db.commit()

    if notify_drift:
        notify_replica_drift(db, group, result.drifts)

    if not result.errors or not audit_on_partial_failure or not get_settings().audit_log_enabled:
        return

    audit_subject = _audit_subject_for_result(result, payload)
    if not audit_subject:
        return

    successful_names: list[str] = []
    for entry in result.successes:
        node = db.get(Node, entry["node_id"])
        if node:
            successful_names.append(node.name)
    failed_names = [entry["node_name"] for entry in result.errors if entry.get("node_name")]
    log_action(
        db,
        action="ha_replicate_partial_failure",
        details=(
            f"{audit_subject}, "
            f"successful_replicas={','.join(successful_names) or '-'}, "
            f"failed_replicas={','.join(failed_names)}"
        ),
    )


def replicate_to_replicas(
    db: Session,
    group: NodeSyncGroup,
    operation: ReplicateOperation | str,
    payload: dict[str, Any],
) -> ReplicateResult:
    operation = _resolve_operation(operation)

    if not is_auto_sync_enabled(group):
        return ReplicateResult(operation=operation, skipped=True)

    spec = _OPERATION_REGISTRY.get(operation)
    if spec is None:
        domain_owner = _DOMAIN_HANDLED_OPERATIONS.get(operation)
        if domain_owner is not None:
            logger.warning(
                "replicate_to_replicas(%s) обслуживается %s — статус группы не меняется",
                operation.value,
                domain_owner,
            )
            return ReplicateResult(operation=operation, skipped=True)
        logger.warning("unknown replicate operation: %s", operation.value)
        return ReplicateResult(
            operation=operation,
            errors=[{"error": f"unknown replicate operation: {operation.value}"}],
        )

    result = spec.handler(db, group, payload)
    finalize_replicate_outcome(
        db,
        group,
        result,
        payload=payload,
        set_synced_on_success=spec.set_synced_on_success,
        audit_on_partial_failure=spec.audit_on_partial_failure,
    )
    return result
