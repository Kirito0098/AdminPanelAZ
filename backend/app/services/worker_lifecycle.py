"""Decide whether background workers should start (resource profiles + toggles)."""

from __future__ import annotations

from app.services.feature_guards import get_feature_service


def should_start_traffic_collector() -> bool:
    # Always spawn — loop re-checks traffic_sync_enabled + TRAFFIC_SYNC each tick.
    return True


def should_start_connection_history() -> bool:
    # Always spawn — loop re-checks FEATURE_CONNECTION_HISTORY_ENABLED + resource_monitor each tick.
    return True


def should_start_cert_sync() -> bool:
    # Always spawn — loop re-checks CERT_SYNC_ENABLED / openvpn each tick.
    return True


def should_start_node_health() -> bool:
    # Always spawn — loop re-checks NODE_HEALTH_SYNC_ENABLED each tick.
    return True


def should_start_resource_metrics() -> bool:
    # Always spawn — loop re-checks resource_metrics_enabled each tick.
    return True


def should_start_panel_resource_metrics() -> bool:
    # Always spawn — loop re-checks panel_resource_metrics_enabled each tick.
    return True


def should_start_backup_scheduler() -> bool:
    # Always spawn when lifecycle is on — loop re-checks backups toggle each hour.
    return True


def should_start_runtime_backup_cleanup() -> bool:
    # Always spawn — loop re-checks runtime_backup_cleanup toggle each hour.
    return True


def should_start_cidr_scheduler() -> bool:
    # Always spawn — loop re-checks cidr_db_refresh + routing each tick.
    return True


def should_start_wg_policy_sync() -> bool:
    # Always spawn — loop re-checks wg_policy_sync toggle each tick.
    return True


def should_start_node_sync_reconcile() -> bool:
    # Always spawn — loop re-checks NODE_SYNC_RECONCILE_ENABLED each tick.
    return True


def should_start_nightly_idle_restart() -> bool:
    # Always spawn — loop re-checks settings + nightly_idle_restart toggle each tick.
    return True


def should_start_key_rotation() -> bool:
    # Always spawn — loop re-checks FEATURE_KEY_ROTATION_ENABLED and rotation-days each tick.
    return True


def should_start_user_reminders() -> bool:
    # Always spawn — loop re-checks SELF_SERVICE_REMINDER_ENABLED each tick.
    return True


def should_start_retention() -> bool:
    # Always spawn — loop re-checks RETENTION_ENABLED each tick so settings
    # API flips apply without process restart.
    return True


def should_start_resource_monitor() -> bool:
    # Always spawn — the managed loop re-checks resource_monitor each tick so the
    # toggle applies without a panel restart and steps stay inside background_gate.
    return True


def should_start_noc_report_scheduler() -> bool:
    # Always spawn — loop re-checks noc_report + telegram each tick.
    return True


def should_start_alert_rules_worker() -> bool:
    # Always spawn — loop re-checks alert_rules_enabled + telegram each tick.
    return True


def should_start_awg2_expire() -> bool:
    # Always spawn — loop re-checks awg2 module each tick.
    return True


def should_start_access_expiry() -> bool:
    # Always spawn — loop re-checks FEATURE_ACCESS_EXPIRY_ENABLED each tick.
    return True


def should_start_cloudflare_ips_scheduler() -> bool:
    return True


def should_start_openvpn_buffer_guard() -> bool:
    # Always spawn — loop re-checks per-node settings each tick.
    return True
