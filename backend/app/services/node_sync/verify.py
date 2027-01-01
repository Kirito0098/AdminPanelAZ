"""Parity verification between primary and replica nodes in a sync group."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    NodeStatus,
    NodeSyncGroup,
    OpenVpnAccessPolicy,
    SyncStatus,
    VpnConfig,
    WgAccessPolicy,
)
from app.services.access_policy import is_node_default_policy_client
from app.services.antizapret_params import ANTIZAPRET_PARAMS
from app.services.antizapret_settings import normalize_choice_settings
from app.services.node_adapter import NodeAdapter
from app.services.node_http_gate import NodeHttpBusy, NodeHttpTimeout, node_http_gate_nonblocking
from app.services.node_manager import check_node_health, get_adapter_for_node, update_node_from_health
from app.services.node_sync.fingerprints import CONFIG_FP_PREFIX
from app.services.node_sync.group_status import group_is_pending
from app.services.node_sync.groups import (
    effective_openvpn_domain,
    effective_wireguard_domain,
    is_auto_sync_enabled,
    optional_wireguard_domain,
    parse_replica_node_ids,
)
from app.services.node_sync.vpn_state_sync import (
    AWG2_REPLICA_NOT_INSTALLED_MSG,
    WIREGUARD_INTERFACES,
    _error_detail,
)
from app.services.openvpn_pki import profile_issues_payload, validate_all_openvpn_profiles

logger = logging.getLogger(__name__)


def _refresh_node_online(db: Session, node: Node | None) -> bool:
    """Live health check before parity verify — avoids stale offline status in DB."""
    if not node:
        return False
    # Take a detached snapshot and close the read transaction before the network
    # probe: an expired node would otherwise lazily SELECT while health is checked.
    if node in db:
        db.refresh(node)
        db.expunge(node)
    db.commit()
    with node_http_gate_nonblocking():
        health = check_node_health(node)
    update_node_from_health(node, health, db)
    if node in db:
        db.refresh(node)
    return node.status == NodeStatus.online


def _health_probe_detail(exc: Exception) -> str:
    """Russian reason for a failed health probe: the gate exceptions carry only host:port."""
    if isinstance(exc, NodeHttpBusy):
        return "агент занят другим запросом — повторите проверку позже"
    if isinstance(exc, NodeHttpTimeout):
        return "агент не освободился за отведённое время — повторите проверку позже"
    return _error_detail(exc)


def _safe_refresh_node_online(db: Session, node: Node | None) -> tuple[bool, str | None]:
    """Health check that never raises: a busy or slow node is a reason, not a failed verify."""
    try:
        # Startup polling can briefly own the node gate. Retry contention only, never a failed probe.
        for delay in (0.15, 0.35, 0.7):
            try:
                return _refresh_node_online(db, node), None
            except NodeHttpBusy:
                time.sleep(delay)
        return _refresh_node_online(db, node), None
    except Exception as exc:  # noqa: BLE001 - one node's probe must not fail the whole verify
        logger.warning("Verify: health check failed for node %s: %s", getattr(node, "name", node), exc)
        return False, _health_probe_detail(exc)


def _client_set_diff(primary: set[str], replica: set[str]) -> dict[str, list[str]]:
    only_primary = sorted(primary - replica)
    only_replica = sorted(replica - primary)
    if not only_primary and not only_replica:
        return {}
    return {"only_primary": only_primary, "only_replica": only_replica}


def _live_wireguard_peers(adapter: NodeAdapter) -> dict[tuple[str, str], str]:
    peers: dict[tuple[str, str], str] = {}
    for peer in adapter.parse_wireguard_status():
        if peer.interface not in WIREGUARD_INTERFACES:
            continue
        peers[(peer.interface, peer.public_key)] = f"{peer.interface}: {peer.client_name or peer.public_key[:12]}"
    return peers


def _live_peer_diff(
    primary: dict[tuple[str, str], str],
    replica: dict[tuple[str, str], str],
) -> dict[str, list[str]]:
    only_primary = sorted(primary[key] for key in primary.keys() - replica.keys())
    only_replica = sorted(replica[key] for key in replica.keys() - primary.keys())
    if not only_primary and not only_replica:
        return {}
    return {"only_primary": only_primary, "only_replica": only_replica}


def _probe_awg2_clients(adapter: NodeAdapter) -> tuple[str, set[str] | None, str | None]:
    """Tri-state AWG2 probe: (installed|not_installed|unknown, clients, error detail)."""
    try:
        health = adapter.get_awg2_health()
    except Exception as exc:  # noqa: BLE001 - a failed probe must become a verify mismatch, not offline
        status_code = getattr(exc, "status_code", None)
        if status_code in (404, 405):
            return (
                "unknown",
                None,
                "AWG 2.0: агент не поддерживает проверку установки — обновите node agent",
            )
        return "unknown", None, f"AWG 2.0: не удалось проверить установку: {_error_detail(exc)}"
    if not isinstance(health, dict):
        return "unknown", None, "AWG 2.0: некорректный ответ проверки установки"
    if health.get("installed") is not True:
        return "not_installed", None, None
    try:
        return "installed", set(adapter.list_amneziawg2_clients()), None
    except Exception as exc:  # noqa: BLE001 - same tri-state: list failure is unknown, not offline
        status_code = getattr(exc, "status_code", None)
        if status_code in (404, 405):
            return (
                "unknown",
                None,
                "AWG 2.0: агент не поддерживает список клиентов — обновите node agent",
            )
        return "unknown", None, f"AWG 2.0: список клиентов недоступен: {_error_detail(exc)}"


_HOST_SETTING_KEYS = ("openvpn_host", "wireguard_host")


def _settings_view(adapter: NodeAdapter) -> dict[str, str] | None:
    """``None`` only when an old agent has no such endpoint; any other failure fails the check."""
    try:
        settings = adapter.get_antizapret_settings()
    except HTTPException as exc:
        if exc.status_code in (404, 405):
            return None
        raise
    if not isinstance(settings, dict):
        return None
    return {
        key: str(value if value is not None else "").strip()
        for key, value in normalize_choice_settings(settings).items()
    }


def _host_settings_view(settings: dict[str, str] | None) -> dict[str, str] | None:
    return None if settings is None else {key: settings.get(key, "") for key in _HOST_SETTING_KEYS}


def _setup_settings_mismatch(
    group: NodeSyncGroup, primary: dict[str, str] | None, replica: dict[str, str] | None
) -> dict[str, Any] | None:
    """Settings the panel copies to replicas. In manual_full mode it does not copy them."""
    if primary is None or replica is None or not is_auto_sync_enabled(group):
        return None
    different = [
        param
        for param in ANTIZAPRET_PARAMS
        if param["key"] not in _HOST_SETTING_KEYS
        # A key missing on one side means an older node agent, not a different value.
        and param["key"] in primary
        and param["key"] in replica
        and primary[param["key"]] != replica[param["key"]]
    ]
    if not different:
        return None
    return {
        "kind": "antizapret_settings",
        "path": ",".join(param["env"] for param in different),
        "detail": "; ".join(
            f"{param['env']}: основной «{primary[param['key']] or '—'}», реплика «{replica[param['key']] or '—'}»"
            for param in different
        ),
    }


def _replica_change_mismatches(db: Session, group: NodeSyncGroup) -> dict[int, list[dict[str, Any]]]:
    from app.services.node_sync.replica_apply import operation_label, pending_changes

    found: dict[int, list[dict[str, Any]]] = {}
    for change in pending_changes(db, group):
        reason = change.error or "ещё не применено"
        found.setdefault(change.node_id, []).append(
            {
                "kind": "replica_change",
                "path": change.operation,
                "detail": f"{operation_label(change.operation)}: {reason}",
            }
        )
    return found


def _group_domain_mismatch(group: NodeSyncGroup, primary_name: str, hosts: dict[str, str] | None) -> dict | None:
    """The nodes may agree with each other on an old domain while the group already has a new one."""
    if hosts is None:
        return None
    expected = {
        "openvpn_host": effective_openvpn_domain(group),
        "wireguard_host": effective_wireguard_domain(group),
    }
    different = [key for key in _HOST_SETTING_KEYS if hosts[key].lower() != expected[key].lower()]
    if not different:
        return None
    pairs = "; ".join(f"{key.upper()}: в группе «{expected[key]}», на узле «{hosts[key] or '—'}»" for key in different)
    return {
        "kind": "group_domain",
        "path": ",".join(different),
        "detail": f"Домен группы не применён на «{primary_name}»: {pairs}. Нажмите «Домен»",
    }


_POLICY_MODELS = (OpenVpnAccessPolicy, WgAccessPolicy, AmneziaWg2AccessPolicy)


def _same_term(first: datetime | None, second: datetime | None) -> bool:
    """A term in days is counted on each node from its own moment, so seconds may differ."""
    if first is None or second is None:
        return first is second
    return abs(first - second) < timedelta(hours=1)


def _policy_diff_clients(db: Session, primary_id: int, replica_id: int) -> list[str]:
    """Clients whose permanent/manual block, term or limit differs between the two nodes."""
    different: set[str] = set()
    now = datetime.utcnow()
    primary_names = {
        name.lower() for (name,) in db.query(VpnConfig.client_name).filter(VpnConfig.node_id == primary_id)
    }
    for model in _POLICY_MODELS:
        until = "expires_at" if model is WgAccessPolicy else "access_until"
        by_node: dict[int, dict[str, tuple]] = {primary_id: {}, replica_id: {}}
        for row in db.query(model).filter(model.node_id.in_([primary_id, replica_id])):
            if is_node_default_policy_client(row.client_name):
                continue
            # A finished temporary block is no block; automatic ones (limit, quota) each node sets itself.
            temporary = bool(row.is_temp_blocked and row.block_until and row.block_until > now)
            name = row.client_name if model is OpenVpnAccessPolicy else row.client_name.lower()
            by_node[row.node_id][name] = (
                getattr(row, until),
                (
                    bool(row.is_permanent_blocked),
                    temporary,
                    row.traffic_limit_bytes or None,
                    (row.traffic_limit_period_days or None) if row.traffic_limit_bytes else None,
                ),
            )
        empty = (None, (False, False, None, None))
        for name in by_node[primary_id].keys() | by_node[replica_id].keys():
            if name.lower() not in primary_names:
                continue
            primary_term, primary_rest = by_node[primary_id].get(name, empty)
            replica_term, replica_rest = by_node[replica_id].get(name, empty)
            if primary_rest != replica_rest or not _same_term(primary_term, replica_term):
                different.add(name)
    return sorted(different)


def _shadow_config_mismatch(db: Session, group: NodeSyncGroup, replica_id: int) -> dict[str, Any] | None:
    if not is_auto_sync_enabled(group):
        return None
    primary_configs = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.node_id == group.primary_node_id,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .all()
    )
    if not primary_configs:
        return None
    linked_ids = {
        row.ha_primary_config_id
        for row in db.query(VpnConfig).filter(VpnConfig.node_id == replica_id).all()
        if row.ha_primary_config_id is not None
    }
    missing = [config for config in primary_configs if config.id not in linked_ids]
    if not missing:
        return None
    return {
        "kind": "shadow_configs",
        "only_primary": sorted(str(config.client_name) for config in missing),
    }


def _carry_auto_heal_failures(group: NodeSyncGroup, result: dict[str, Any]) -> None:
    """Keep the auto-heal failure count while the group is out of sync; a ready check
    (manual, reconcile or after Push full) drops it and resumes suspended auto-heal."""
    if result.get("ready") or not group.last_verify_result:
        return
    try:
        prior = json.loads(group.last_verify_result)
    except (TypeError, ValueError, json.JSONDecodeError):
        return
    if isinstance(prior, dict) and "auto_heal_failures" in prior:
        result["auto_heal_failures"] = prior["auto_heal_failures"]


def _config_file_maps(fingerprints: dict[str, str]) -> dict[str, str]:
    prefix = f"{CONFIG_FP_PREFIX}/"
    return {
        key[len(prefix) :]: value
        for key, value in fingerprints.items()
        if key.startswith(prefix) and key != CONFIG_FP_PREFIX
    }


def _has_config_file_detail(fingerprints: dict[str, str]) -> bool:
    return bool(_config_file_maps(fingerprints))


def _enrich_config_fingerprints(fingerprints: dict[str, str], adapter: NodeAdapter) -> dict[str, str]:
    if _has_config_file_detail(fingerprints):
        return fingerprints
    try:
        file_hashes = adapter.get_config_file_fingerprints()
    except Exception:
        logger.debug("verify: config file fingerprints unavailable", exc_info=True)
        return fingerprints
    if not file_hashes:
        return fingerprints
    enriched = dict(fingerprints)
    for filename, digest in file_hashes.items():
        enriched[f"{CONFIG_FP_PREFIX}/{filename}"] = digest
    return enriched


def _config_file_detail_note(primary_fp: dict[str, str], replica_fp: dict[str, str]) -> str | None:
    """Explain a missing per-file capability; it is not a content difference."""
    has_primary_detail = bool(_config_file_maps(primary_fp))
    has_replica_detail = bool(_config_file_maps(replica_fp))
    if has_primary_detail == has_replica_detail:
        return None
    if has_primary_detail:
        return "Детализация по файлам недоступна на реплике — обновите node agent и повторите проверку."
    return "Детализация по файлам недоступна на основном узле — обновите node agent и повторите проверку."


BANNED_CLIENTS_FILE = "banned_clients"


def _config_files_diff(primary_fp: dict[str, str], replica_fp: dict[str, str]) -> dict[str, Any] | None:
    primary_agg = primary_fp.get(CONFIG_FP_PREFIX)
    replica_agg = replica_fp.get(CONFIG_FP_PREFIX)
    primary_files = _config_file_maps(primary_fp)
    replica_files = _config_file_maps(replica_fp)
    has_primary_detail = bool(primary_files)
    has_replica_detail = bool(replica_files)

    changed_files: list[str] = []
    only_primary: list[str] = []
    only_replica: list[str] = []
    detail: str | None = None

    bans_differ = False
    if has_primary_detail and has_replica_detail:
        # Баны панель ведёт на каждом узле по политикам доступа, список может законно отличаться
        # (кулдаун, Buffer Guard) или отсутствовать: это не расхождение config/.
        bans_differ = primary_files.pop(BANNED_CLIENTS_FILE, None) != replica_files.pop(BANNED_CLIENTS_FILE, None)
        for name in sorted(set(primary_files) | set(replica_files)):
            primary_hash = primary_files.get(name)
            replica_hash = replica_files.get(name)
            if primary_hash is None:
                only_replica.append(name)
            elif replica_hash is None:
                only_primary.append(name)
            elif primary_hash != replica_hash:
                changed_files.append(name)
    elif has_primary_detail != has_replica_detail:
        detail = _config_file_detail_note(primary_fp, replica_fp)

    # Равные агрегаты и никаких различий — это паритет: отсутствие пофайловой
    # детализации на одной стороне (старый агент) не делает группу неготовой.
    # Агрегат считает узел вместе с banned_clients, поэтому разница только в банах его тоже меняет.
    if (primary_agg == replica_agg or bans_differ) and not changed_files and not only_primary and not only_replica:
        return None

    result: dict[str, Any] = {
        "changed_files": changed_files,
        "only_primary": only_primary,
        "only_replica": only_replica,
    }
    if detail:
        result["detail"] = detail
    return result


def _profile_cert_warning(
    primary_issues: list[dict[str, str | None]],
    replica_issues: dict[int, list[dict[str, str | None]]],
) -> str | None:
    """Warning line for .ovpn certificate findings: they never block DNS failover."""
    names = {str(issue.get("client_name") or "").strip() for issue in primary_issues}
    for issues in replica_issues.values():
        names.update(str(issue.get("client_name") or "").strip() for issue in issues)
    names.discard("")
    if not names:
        return None
    return f"Предупреждение: сертификаты в .ovpn — затронуто клиентов: {len(names)}"


def _fingerprint_mismatches(primary_fp: dict[str, str], replica_fp: dict[str, str]) -> list[dict[str, Any]]:
    config_prefix = f"{CONFIG_FP_PREFIX}/"
    skip_keys = {CONFIG_FP_PREFIX} | {
        key for key in (set(primary_fp) | set(replica_fp)) if key.startswith(config_prefix)
    }
    mismatches: list[dict[str, Any]] = []

    for key in sorted((set(primary_fp) | set(replica_fp)) - skip_keys):
        primary_hash = primary_fp.get(key)
        replica_hash = replica_fp.get(key)
        if primary_hash != replica_hash:
            mismatches.append(
                {
                    "kind": "fingerprint",
                    "path": key,
                    "primary": primary_hash,
                    "replica": replica_hash,
                }
            )

    config_diff = _config_files_diff(primary_fp, replica_fp)
    if config_diff:
        mismatches.append(
            {
                "kind": "fingerprint",
                "path": CONFIG_FP_PREFIX,
                "primary": primary_fp.get(CONFIG_FP_PREFIX),
                "replica": replica_fp.get(CONFIG_FP_PREFIX),
                **config_diff,
            }
        )

    return mismatches


def _group_revision(db: Session, group_id: int) -> datetime | None:
    return db.query(NodeSyncGroup.updated_at).filter(NodeSyncGroup.id == group_id).scalar()


def verify_sync_group(
    db: Session,
    group: NodeSyncGroup,
    *,
    progress_callback: Callable[[int, str, str | None], None] | None = None,
) -> dict[str, Any]:
    def progress(percent: int, stage: str, message: str | None = None) -> None:
        if progress_callback:
            progress_callback(percent, stage, message)

    # An operation that fails while the nodes are being compared must keep its failure.
    started_revision = _group_revision(db, group.id)

    def persist(result: dict[str, Any], *, sync_status_allowed: bool = False) -> dict[str, Any]:
        _carry_auto_heal_failures(group, result)
        unchanged = _group_revision(db, group.id) == started_revision
        group.last_verify_at = datetime.utcnow()
        group.last_verify_result = json.dumps(result, ensure_ascii=False)
        if sync_status_allowed and unchanged and not group_is_pending(db, group):
            group.sync_status = SyncStatus.synced
            group.last_sync_error = None
        db.commit()
        return result

    progress(5, "Проверка паритета…", "Primary")
    primary_node = db.get(Node, group.primary_node_id)
    primary_online, primary_health_error = _safe_refresh_node_online(db, primary_node)
    # Коммит после health-пробы: дальше идут сетевые вызовы, которые не должны
    # держать read-снимок SQLite (verify на 200+ клиентов идёт минутами).
    db.commit()
    if not primary_node or not primary_online:
        summary = "Основной узел offline или не найден"
        if primary_health_error:
            summary = f"Основной узел не ответил: {primary_health_error}"
        result = {
            "ready": False,
            "shared_domain": group.shared_domain,
            "shared_domain_wireguard": optional_wireguard_domain(group),
            "primary_node_id": group.primary_node_id,
            "replicas": [],
            "summary": summary,
        }
        return persist(result)

    try:
        primary_adapter = get_adapter_for_node(primary_node)
        db.commit()
        primary_ovpn = set(primary_adapter.list_openvpn_clients())
        primary_wg = set(primary_adapter.list_wireguard_clients())
        primary_peers = _live_wireguard_peers(primary_adapter)
        primary_awg2_status, primary_awg2, primary_awg2_error = _probe_awg2_clients(primary_adapter)
        primary_settings = _settings_view(primary_adapter)
        primary_hosts = _host_settings_view(primary_settings)
        domain_mismatch = _group_domain_mismatch(group, primary_node.name, primary_hosts)
        primary_fp = _enrich_config_fingerprints(
            primary_adapter.get_antizapret_fingerprints(),
            primary_adapter,
        )
        # Клиенты уже перечислены выше: передаём список, чтобы не запрашивать узел дважды.
        primary_profile_validation = validate_all_openvpn_profiles(
            primary_adapter, sorted(primary_ovpn)
        )
    except Exception as exc:  # noqa: BLE001 - primary endpoint failures are a verify result
        logger.warning("Verify: primary node data unavailable: %s", exc)
        result = {
            "ready": False,
            "shared_domain": group.shared_domain,
            "shared_domain_wireguard": optional_wireguard_domain(group),
            "primary_node_id": group.primary_node_id,
            "replicas": [],
            "summary": f"Основной узел не ответил: {_error_detail(exc)}",
        }
        return persist(result)

    profile_cert_ready = primary_profile_validation.ready

    replica_results: list[dict[str, Any]] = []
    replica_ids = parse_replica_node_ids(group.replica_node_ids)
    ready = primary_awg2_status != "unknown"

    replica_profile_issues: dict[int, list[dict[str, str | None]]] = {}
    file_detail_notes: list[dict[str, Any]] = []
    policy_differences: list[dict[str, Any]] = []
    policies_replicated = is_auto_sync_enabled(group) and get_settings().node_sync_auto_replicate_policies

    for index, replica_id in enumerate(replica_ids):
        percent = 10 + int((index / max(len(replica_ids), 1)) * 80)
        node = db.get(Node, replica_id)
        node_name = node.name if node else str(replica_id)
        db.commit()
        progress(percent, f"Verify: {node_name}")

        mismatches: list[dict[str, Any]] = []
        online, health_error = _safe_refresh_node_online(db, node)
        db.commit()
        if not online:
            ready = False
            detail = health_error or "узел offline или не найден"
            mismatches.append({"kind": "node_status", "detail": detail})
            replica_results.append(
                {
                    "node_id": replica_id,
                    "node_name": node_name,
                    "online": False,
                    "mismatches": mismatches,
                }
            )
            continue

        try:
            adapter = get_adapter_for_node(node)
            restart_pending = node.openvpn_restart_pending is True
            db.commit()
            replica_ovpn = set(adapter.list_openvpn_clients())
            replica_wg = set(adapter.list_wireguard_clients())
            replica_peers = _live_wireguard_peers(adapter)
            replica_awg2_status, replica_awg2, replica_awg2_error = _probe_awg2_clients(adapter)
            replica_settings = _settings_view(adapter)
            replica_hosts = _host_settings_view(replica_settings)
            replica_fp = _enrich_config_fingerprints(
                adapter.get_antizapret_fingerprints(),
                adapter,
            )
            replica_profile_validation = validate_all_openvpn_profiles(adapter, sorted(replica_ovpn))
        except Exception as exc:
            logger.warning("Verify: replica %s unreachable: %s", node_name, exc)
            ready = False
            mismatches.append({"kind": "node_status", "detail": f"нет связи с узлом: {_error_detail(exc)}"})
            replica_results.append(
                {
                    "node_id": replica_id,
                    "node_name": node_name,
                    "online": False,
                    "mismatches": mismatches,
                }
            )
            continue

        ovpn_diff = _client_set_diff(primary_ovpn, replica_ovpn)
        if ovpn_diff:
            ready = False
            mismatches.append({"kind": "openvpn_clients", **ovpn_diff})

        wg_diff = _client_set_diff(primary_wg, replica_wg)
        if wg_diff:
            ready = False
            mismatches.append({"kind": "wireguard_clients", **wg_diff})

        peer_diff = _live_peer_diff(primary_peers, replica_peers)
        if peer_diff:
            ready = False
            mismatches.append({"kind": "wireguard_peers", **peer_diff})

        if primary_awg2_status == "installed" and replica_awg2_status == "unknown":
            ready = False
            mismatches.append(
                {"kind": "awg2_probe", "detail": replica_awg2_error or "AWG 2.0: проверка недоступна"}
            )
        elif primary_awg2_status == "installed" and replica_awg2_status == "not_installed":
            ready = False
            mismatches.append({"kind": "awg2_probe", "detail": AWG2_REPLICA_NOT_INSTALLED_MSG})
        elif primary_awg2_status == "installed" and primary_awg2 is not None:
            awg2_diff = _client_set_diff(primary_awg2, replica_awg2 or set())
            if awg2_diff:
                ready = False
                mismatches.append({"kind": "awg2_clients", **awg2_diff})

        if primary_hosts is not None and replica_hosts is not None and primary_hosts != replica_hosts:
            ready = False
            changed_hosts = sorted(
                key for key in _HOST_SETTING_KEYS if primary_hosts.get(key) != replica_hosts.get(key)
            )
            mismatches.append(
                {
                    "kind": "host_settings",
                    "path": ",".join(changed_hosts),
                    "detail": (
                        f"OPENVPN_HOST/WIREGUARD_HOST: primary={primary_hosts}, "
                        f"replica={replica_hosts}"
                    ),
                }
            )

        if domain_mismatch:
            ready = False
            mismatches.append(domain_mismatch)

        policy_clients = _policy_diff_clients(db, group.primary_node_id, replica_id)
        if policy_clients and policies_replicated:
            ready = False
            mismatches.append(
                {
                    "kind": "client_policies",
                    "detail": f"Блокировка, срок или лимит отличаются: {', '.join(policy_clients)}",
                }
            )
        elif policy_clients:
            policy_differences.append(
                {"node_id": replica_id, "node_name": node_name, "clients": policy_clients}
            )

        settings_mismatch = _setup_settings_mismatch(group, primary_settings, replica_settings)
        if settings_mismatch:
            ready = False
            mismatches.append(settings_mismatch)

        shadow_mismatch = _shadow_config_mismatch(db, group, replica_id)
        if shadow_mismatch:
            ready = False
            mismatches.append(shadow_mismatch)

        fp_mismatches = _fingerprint_mismatches(primary_fp, replica_fp)
        if fp_mismatches:
            ready = False
            mismatches.extend(fp_mismatches)
        else:
            detail_note = _config_file_detail_note(primary_fp, replica_fp)
            if detail_note:
                file_detail_notes.append(
                    {"node_id": replica_id, "node_name": node_name, "detail": detail_note}
                )

        if not replica_profile_validation.ready:
            # Предупреждение, а не расхождение: .ovpn с отозванным/истёкшим сертификатом
            # не мешает узлу принять DNS-трафик и не запускает авто-лечение.
            profile_cert_ready = False
            replica_profile_issues[replica_id] = profile_issues_payload(replica_profile_validation)

        if restart_pending:
            ready = False
            mismatches.append(
                {
                    "kind": "openvpn_restart_pending",
                    "detail": (
                        "Новые CA, сертификат или ключ сервера OpenVPN уже на реплике, "
                        "но OpenVPN ещё не перезапущен и работает со старыми"
                    ),
                }
            )

        # Read last: the change may have been applied while the nodes were being compared.
        unapplied = _replica_change_mismatches(db, group).get(replica_id) or []
        if unapplied:
            ready = False
            mismatches.extend(unapplied)

        replica_results.append(
            {
                "node_id": replica_id,
                "node_name": node_name,
                "online": True,
                "mismatches": mismatches,
            }
        )

    primary_profile_issues = profile_issues_payload(primary_profile_validation)
    summary = "Готово к DNS-переключению" if ready else "Расхождения между основным узлом и репликой"
    if primary_awg2_status == "unknown" and primary_awg2_error:
        summary = f"{summary}. {primary_awg2_error}"
    cert_warning = _profile_cert_warning(primary_profile_issues, replica_profile_issues)
    if cert_warning:
        summary = f"{summary}. {cert_warning}"
    result = {
        "ready": ready,
        "shared_domain": group.shared_domain,
        "shared_domain_wireguard": optional_wireguard_domain(group),
        "primary_node_id": group.primary_node_id,
        "replicas": replica_results,
        "summary": summary,
        "openvpn_profile_certs": {
            "ready": profile_cert_ready,
            "primary_issues": primary_profile_issues,
            "replica_issues": {
                str(node_id): issues for node_id, issues in replica_profile_issues.items()
            },
        },
    }
    if policy_differences:
        result["policy_differences"] = policy_differences
    if file_detail_notes:
        result["file_detail_unavailable"] = file_detail_notes

    persist(result, sync_status_allowed=ready)

    progress(100, "Verify завершён")
    return result


