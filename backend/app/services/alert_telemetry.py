"""Read-only measurements shared by the rules worker and the admin catalogue."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import fmean

from cryptography import x509
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import ConnectionCountSample, Node, NodeResourceSample, NodeStatus, NodeSyncGroup, SyncStatus
from app.services.feature_guards import get_feature_service
from app.services.shared_helpers import is_resource_monitor_enabled, parse_bool

VPN_METRICS = {"cpu_sustained", "disk_free", "connections_drop"}
COUNT_METRICS = {"ha_error", "proxy_offline"}
UNITS = {
    "cpu_sustained": "%", "disk_free": "%", "connections_drop": "%",
    "ha_error": "групп", "proxy_offline": "прокси", "cert_days": "дн.", "backup_age": "ч",
}
WINDOW = timedelta(minutes=5)


def _utc_stamp(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        stamp = datetime.fromisoformat(raw)
        return stamp.astimezone(timezone.utc).replace(tzinfo=None) if stamp.tzinfo else stamp
    except (ValueError, OverflowError):
        return None


def _cert_days(now: datetime) -> float | None:
    from app.services.env_file import EnvFileService
    from app.services.panel_publish_info import SELF_SIGNED_CERT_PATH, nginx_ssl_cert_path_for_domain

    cfg = get_settings()
    get = EnvFileService(Path(__file__).resolve().parents[2] / ".env").get_env_value
    try:
        if parse_bool(get("BEHIND_NGINX") or None, default=cfg.behind_nginx):
            path = nginx_ssl_cert_path_for_domain(get("DOMAIN") or cfg.domain) or get("SSL_CERT")
            if not path and get("PUBLISH_MODE") == "nginx_selfsigned":
                path = str(SELF_SIGNED_CERT_PATH)
        elif parse_bool(get("USE_HTTPS")):
            path = get("SSL_CERT")
        else:
            return None
        if not path or not Path(path).is_file():
            return None
        leaf = x509.load_pem_x509_certificate(Path(path).read_bytes())
        return float((leaf.not_valid_after_utc.replace(tzinfo=None) - now).days)
    except (OSError, ValueError):
        return None


def _backup_age(now: datetime) -> float | None:
    from app.services.backup_operations import _get_backup_manager

    # list_backups() creates/chmods the directory and falls back to mtime for
    # unfinished archives. Only count published archives with panel DB metadata.
    manager = _get_backup_manager()
    newest = None
    try:
        for path in manager.backup_root.iterdir():
            if not path.name.endswith((manager.ARCHIVE_SUFFIX, manager.ENCRYPTED_ARCHIVE_SUFFIX)):
                continue
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                continue
            meta = manager._read_metadata(path)
            if not isinstance(meta, dict) or not isinstance(meta.get("components"), list) or "db" not in meta["components"]:
                continue
            stamp = _utc_stamp(meta.get("created_at"))
            if stamp and (newest is None or stamp > newest):
                newest = stamp
    except (OSError, UnicodeError):
        return None
    return (now - newest).total_seconds() / 3600 if newest and newest <= now else None


def global_value(db: Session, metric: str, now: datetime) -> float | None:
    features = get_feature_service()
    if metric == "cert_days":
        return _cert_days(now)
    if metric == "backup_age":
        return _backup_age(now) if features.is_enabled("backups") else None
    if metric == "ha_error" and features.is_enabled("nodes"):
        states = db.query(NodeSyncGroup.sync_status).all()
        if not states or any(status in (SyncStatus.unknown, SyncStatus.pending) for status, in states):
            return None
        return float(sum(status in (SyncStatus.failed, SyncStatus.drift) for status, in states))
    if metric == "proxy_offline" and features.is_enabled("proxy_nodes"):
        from app.services.node_manager import node_metadata_dict

        cfg = get_settings()
        proxies = db.query(Node).filter(Node.node_kind == "proxy").all()
        if not cfg.node_health_sync_enabled or not proxies:
            return None
        ttl = timedelta(seconds=2 * max(15, cfg.node_health_sync_interval_seconds or 60))
        for node in proxies:
            if node.status == NodeStatus.online:
                stamp = node.last_seen_at
            elif node.status == NodeStatus.offline:
                error = node_metadata_dict(node).get("last_link_error")
                stamp = _utc_stamp(error.get("at")) if isinstance(error, dict) else None
            else:
                return None
            if not stamp or not now - ttl <= stamp <= now:
                return None
        return float(sum(node.status == NodeStatus.offline for node in proxies))
    return None


def vpn_values(db: Session, metric: str, now: datetime) -> dict[int, float]:
    cfg = get_settings()
    if not cfg.resource_metrics_enabled or not is_resource_monitor_enabled():
        return {}
    connections = metric == "connections_drop"
    if connections and not get_feature_service().is_enabled("connection_history"):
        return {}
    model = ConnectionCountSample if connections else NodeResourceSample
    interval = max(5, cfg.resource_metrics_interval_seconds or 60)
    ttl = timedelta(seconds=2 * interval)
    # Allow sampling jitter but never infer a five-minute window from sparse data.
    tolerance = timedelta(seconds=min(90, interval * 1.5))
    since = now - (ttl if metric == "disk_free" else WINDOW + tolerance)
    rows = (
        db.query(model).join(Node, Node.id == model.node_id)
        .filter(Node.node_kind == "vpn", Node.status == NodeStatus.online, model.created_at.between(since, now))
        .order_by(model.created_at.desc(), model.id.desc())
    )
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.node_id].append(row)
    values = {}
    for node_id, samples in grouped.items():
        latest = samples[0]
        if now - latest.created_at > ttl:
            continue
        if metric == "disk_free":
            if 0 <= latest.disk_percent <= 100:
                values[node_id] = round(100 - latest.disk_percent, 6)
            continue
        if now - latest.created_at > tolerance:
            continue
        target = latest.created_at - WINDOW
        if connections:
            baseline = min(samples, key=lambda row: abs(row.created_at - target))
            if abs(baseline.created_at - target) > tolerance:
                continue
            before, after = (_total(row) for row in (baseline, latest))
            if before > 0 and after >= 0:
                values[node_id] = max(0, 100 * (before - after) / before)
        else:
            window = [row for row in samples if row.created_at >= now - WINDOW]
            if window[-1].created_at > now - WINDOW + tolerance or len(window) < 3:
                continue
            if any(a.created_at - b.created_at > tolerance for a, b in zip(window, window[1:])):
                continue
            if all(0 <= row.cpu_percent <= 100 for row in window):
                values[node_id] = fmean(row.cpu_percent for row in window)
    return values


def _total(row: ConnectionCountSample) -> int:
    return row.openvpn_count + row.wireguard_count + row.amneziawg2_count
