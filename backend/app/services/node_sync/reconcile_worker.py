"""Background Node Sync reconcile worker — periodic parity checks."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings
from app.database import SessionLocal
from app.models import NodeSyncGroup, SyncStatus
from app.services.node_sync.antizapret_sync import heal_antizapret_drift
from app.services.node_sync.client_sync import ha_group_lock, replica_sync_in_progress
from app.services.node_sync.config_sync import heal_config_drift
from app.services.node_sync.group_status import group_is_pending, recover_stuck_pending_groups
from app.services.node_sync.groups import (
    AUTO_HEAL_SUSPENDED_PREFIX,
    auto_heal_max_failures,
    auto_heal_suspended_text,
    awaits_first_sync,
    is_auto_sync_enabled,
)
from app.services.node_sync.policy_sync import heal_policy_drift
from app.services.node_sync.replica_apply import heal_replica_changes
from app.services.node_sync.vpn_state_sync import heal_crypto_drift
from app.services.node_sync.verify import verify_sync_group
from app.services.background_gate import background_pause_requested, run_background_step

logger = logging.getLogger(__name__)
settings = get_settings()

_PKI_FP_PREFIX = "easyrsa3/"
_CLIENT_DRIFT_KINDS = frozenset({"openvpn_clients", "wireguard_clients"})
_CRYPTO_DRIFT_KINDS = frozenset({"openvpn_restart_pending", "wireguard_peers", "awg2_clients"})
# heal_crypto_drift берёт per-group flock сам. Повторный захват из того же
# процесса (другой open file description) заблокировался бы навсегда.
_HEALS_TAKING_GROUP_LOCK = frozenset({"crypto_sync"})


def classify_heal_actions(verify_result: dict[str, Any]) -> tuple[set[str], bool]:
    """Return heal action names and whether drift is entirely unhealable incrementally."""
    actions: set[str] = set()
    has_unhealable = False
    has_healable = False

    for replica in verify_result.get("replicas") or []:
        for mismatch in replica.get("mismatches") or []:
            kind = mismatch.get("kind")
            if kind == "node_status":
                has_unhealable = True
                continue
            if kind == "openvpn_profile_certs":
                # Предупреждение, а не дрейф: сертификат внутри .ovpn не лечится репликацией.
                continue
            if kind in _CLIENT_DRIFT_KINDS:
                actions.add("crypto_sync")
                actions.add("policy")
                has_healable = True
                continue
            if kind in _CRYPTO_DRIFT_KINDS:
                actions.add("crypto_sync")
                has_healable = True
                continue
            if kind == "replica_change":
                actions.add("replica_changes")
                has_healable = True
                continue
            if kind in {"host_settings", "antizapret_settings"}:
                actions.add("antizapret")
                has_healable = True
                continue
            if kind == "group_domain":
                # Applying the domain restarts OpenVPN on every node: only by the «Домен» button.
                has_unhealable = True
                continue
            if kind in {"shadow_configs", "client_policies"}:
                actions.add("policy")
                has_healable = True
                continue
            if kind == "awg2_probe":
                has_unhealable = True
                continue
            if kind == "fingerprint":
                path = str(mismatch.get("path") or "")
                if path == "antizapret/config":
                    actions.add("config")
                    actions.add("antizapret")
                    has_healable = True
                elif (
                    path in {"wireguard/conf_files", "openvpn/client_profiles"}
                    or path.startswith(_PKI_FP_PREFIX)
                ):
                    actions.add("crypto_sync")
                    has_healable = True
                else:
                    # Unknown path: do not heal blindly with config files.
                    has_unhealable = True

    if has_unhealable and not has_healable:
        return set(), True
    return actions, False


def _read_heal_failure_count(verify_result: dict[str, Any] | None) -> int:
    if not verify_result:
        return 0
    raw = verify_result.get("auto_heal_failures")
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


def _merge_heal_failure_count(verify_result: dict[str, Any], count: int) -> dict[str, Any]:
    merged = dict(verify_result)
    merged["auto_heal_failures"] = max(0, int(count))
    return merged


def _persist_verify_result(group: NodeSyncGroup, verify_result: dict[str, Any]) -> None:
    group.last_verify_result = json.dumps(verify_result, ensure_ascii=False)


@dataclass(frozen=True)
class _HealOutcome:
    """What one incremental heal cycle did: whether heals ran, real errors and runtime drift."""

    attempted: bool = False
    errors: list[str] = field(default_factory=list)
    drifts: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _attempt_incremental_heal(
    db,
    group: NodeSyncGroup,
    verify_result: dict[str, Any],
) -> _HealOutcome:
    """Run incremental heal paths for detected drift. Never invokes Push full."""
    actions, unhealable_only = classify_heal_actions(verify_result)
    if unhealable_only or not actions:
        # Офлайн-узел или нечего лечить инкрементально: хилы не запускались, и это
        # не неудачная попытка автолечения.
        return _HealOutcome()

    errors: list[str] = []
    drifts: list[str] = []
    replica_entries = verify_result.get("replicas") or []
    target_replica_ids = (
        {
            int(replica["node_id"])
            for replica in replica_entries
            if replica.get("online", True) and replica.get("node_id") is not None
        }
        if replica_entries
        else None
    )

    def _invoke(heal) -> dict[str, Any]:
        if target_replica_ids is None:
            return heal(db, group)
        try:
            supports_filter = "replica_ids" in inspect.signature(heal).parameters
        except (TypeError, ValueError):
            supports_filter = False
        if supports_filter:
            return heal(db, group, replica_ids=target_replica_ids)
        return heal(db, group)

    heal_calls = (
        ("crypto_sync", heal_crypto_drift),
        ("config", heal_config_drift),
        ("antizapret", heal_antizapret_drift),
        ("policy", heal_policy_drift),
        ("replica_changes", heal_replica_changes),
    )
    for action, heal in heal_calls:
        if action not in actions:
            continue
        try:
            if action in _HEALS_TAKING_GROUP_LOCK:
                result = _invoke(heal)
            else:
                # Тот же per-group flock, что у синхронизации клиента и AWG2: хил не
                # должен перемешиваться с операцией, меняющей те же реплики.
                with ha_group_lock(group.id):
                    result = _invoke(heal)
        except Exception as exc:  # noqa: BLE001 - one heal action must not abort the rest
            logger.warning("Node sync auto-heal %s failed for group %s: %s", action, group.name, exc)
            errors.append(f"{action}: {exc}")
            continue
        errors.extend(str(entry.get("error") or entry) for entry in result.get("errors") or [])
        drifts.extend(str(entry.get("error") or entry) for entry in result.get("drifts") or [])

    return _HealOutcome(attempted=True, errors=errors, drifts=drifts)


def _reconcile_group(db, group: NodeSyncGroup) -> tuple[dict[str, Any] | None, bool]:
    """Verify and heal one group; returns (drift item for notification, stop the tick)."""
    prior_verify: dict[str, Any] | None = None
    if group.last_verify_result:
        try:
            parsed = json.loads(group.last_verify_result)
            if isinstance(parsed, dict):
                prior_verify = parsed
        except (TypeError, ValueError, json.JSONDecodeError):
            prior_verify = None
    prior_failures = _read_heal_failure_count(prior_verify)

    if replica_sync_in_progress(group.id):
        return None, False
    # A ready check drops the failure count inside verify_sync_group.
    result = verify_sync_group(db, group)

    if result.get("ready"):
        return None, False
    if group_is_pending(db, group) or replica_sync_in_progress(group.id):
        return None, False

    max_failures = auto_heal_max_failures(settings)
    auto_heal = settings.node_sync_auto_heal and is_auto_sync_enabled(group)
    heal_suspended = auto_heal and prior_failures >= max_failures
    heal = _HealOutcome()
    if auto_heal and not heal_suspended:
        if background_pause_requested():
            return None, True
        heal = _attempt_incremental_heal(db, group, result)
        if heal.attempted and heal.ok:
            result = verify_sync_group(db, group)
            if result.get("ready"):
                logger.info(
                    "Node sync auto-heal succeeded: group=%s domain=%s",
                    group.name,
                    group.shared_domain,
                )
                return None, False

    # Дрейф (файлы скопированы, runtime не применён) — не неудачная попытка
    # автолечения: счётчик растёт только на реальные ошибки и на непонятное
    # расхождение, которое «успешный» хил не убрал. Оставшийся offline-узел
    # (или другая нелечимая причина) неудачей автолечения не считается.
    remaining_actions, remaining_unhealable_only = classify_heal_actions(result)
    has_healable_remaining = bool(remaining_actions) and not remaining_unhealable_only
    heal_incremented = bool(
        heal.attempted and (bool(heal.errors) or (not heal.drifts and has_healable_remaining))
    )
    heal_failures = prior_failures + 1 if heal_incremented else prior_failures
    result = _merge_heal_failure_count(result, heal_failures)
    _persist_verify_result(group, result)

    # Suspended cycles stay silent: the attempt that reached the limit already notified.
    just_suspended = heal_incremented and heal_failures >= max_failures
    notify = not auto_heal or just_suspended
    if group_is_pending(db, group):
        db.commit()
        return None, False
    drift_only = heal.attempted and not heal.errors and bool(heal.drifts)
    group.sync_status = SyncStatus.drift if drift_only else SyncStatus.failed
    summary = str(result.get("summary") or "parity mismatch")
    if just_suspended:
        detail = "; ".join(heal.errors) if heal.errors else summary
        group.last_sync_error = f"{auto_heal_suspended_text(heal_failures)}. Последняя ошибка: {detail}"
    elif drift_only:
        group.last_sync_error = "; ".join(heal.drifts)
    elif heal.attempted:
        detail = "; ".join(heal.errors) if heal.errors else summary
        group.last_sync_error = f"auto-heal attempt {heal_failures}/{max_failures}: {detail}"
    elif heal_suspended:
        if not str(group.last_sync_error or "").startswith(AUTO_HEAL_SUSPENDED_PREFIX):
            group.last_sync_error = f"{auto_heal_suspended_text(heal_failures)}. Проверка: {summary}"
    else:
        group.last_sync_error = summary
    db.commit()

    drift_item = {
        "group_id": group.id,
        "name": group.name,
        "shared_domain": group.shared_domain,
        "summary": result.get("summary"),
        "auto_heal_failures": heal_failures,
        "notify": notify,
    }
    if heal_suspended or just_suspended:
        drift_item["auto_heal_suspended"] = True
    if just_suspended:
        drift_item["hint"] = (
            f"Автолечение приостановлено после {heal_failures} неудачных попыток подряд: "
            "запустите «Синхронизировать» (Push full) вручную или устраните расхождение на primary"
        )
    logger.warning(
        "Node sync drift: group=%s domain=%s summary=%s heal_failures=%s notify=%s",
        group.name,
        group.shared_domain,
        result.get("summary"),
        heal_failures,
        notify,
    )
    return drift_item, False


def reconcile_sync_groups_once() -> dict:
    db = SessionLocal()
    checked = 0
    drift_groups: list[dict] = []
    healthy_groups: list[dict] = []
    try:
        recover_stuck_pending_groups(db)
        groups = db.query(NodeSyncGroup).order_by(NodeSyncGroup.id).all()
        for group in groups:
            if background_pause_requested():
                logger.info("Node sync reconcile stopped: backup restore in progress")
                break
            group_id = group.id
            if group.sync_status == SyncStatus.pending or awaits_first_sync(group):
                continue
            checked += 1
            try:
                drift_item, stop_tick = _reconcile_group(db, group)
            except Exception as exc:  # noqa: BLE001 - one group must not stop the tick
                logger.warning("Node sync reconcile: group %s failed: %s", group_id, exc)
                db.rollback()
                continue
            if drift_item is not None:
                drift_groups.append(drift_item)
            elif not stop_tick and not group_is_pending(db, group):
                healthy_groups.append(
                    {
                        "group_id": group_id,
                        "name": group.name,
                        "shared_domain": group.shared_domain,
                    }
                )
            if stop_tick:
                logger.info("Node sync reconcile stopped: backup restore in progress")
                break
        return {
            "node_sync_reconcile": "ok",
            "checked": checked,
            "drift": drift_groups,
            "healthy": healthy_groups,
        }
    except Exception as exc:
        logger.warning("Node sync reconcile failed: %s", exc)
        return {"node_sync_reconcile": "error", "error": str(exc)}
    finally:
        db.close()


def reconcile_sync_groups_safe() -> dict:
    started = time.perf_counter()
    result = reconcile_sync_groups_once()
    if result.get("node_sync_reconcile") == "ok":
        drift = result.get("drift") or []
        healthy = result.pop("healthy", [])
        logger.info(
            "Node sync reconcile: checked=%d drift=%d duration_ms=%d",
            result.get("checked", 0),
            len(drift),
            int((time.perf_counter() - started) * 1000),
        )
        to_notify = [item for item in drift if item.get("notify", True)]
        if to_notify or healthy:
            _notify_drift(to_notify, healthy)
    return result


def _notify_drift(drift_groups: list[dict], healthy_groups: list[dict] | None = None) -> None:
    try:
        from app.services.node_sync.drift_notify import notify_reconcile_outcome

        db = SessionLocal()
        try:
            notify_reconcile_outcome(
                db,
                drift_items=drift_groups,
                healthy_groups=healthy_groups or [],
            )
        finally:
            db.close()
    except Exception as exc:
        logger.debug("Node sync drift notify skipped: %s", exc)


async def run_node_sync_reconcile_loop() -> None:
    """Reconcile loop — re-checks NODE_SYNC_RECONCILE_ENABLED each tick."""
    while True:
        loop_settings = get_settings()
        interval = max(60, int(loop_settings.node_sync_reconcile_interval_seconds or 600))
        try:
            if not loop_settings.node_sync_reconcile_enabled:
                logger.debug(
                    "node_sync_reconcile skipped — NODE_SYNC_RECONCILE_ENABLED disabled"
                )
            else:
                await run_background_step(reconcile_sync_groups_safe)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Node sync reconcile loop error: %s", exc)
        await asyncio.sleep(interval)
