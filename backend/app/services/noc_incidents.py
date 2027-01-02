"""Build mixed NOC incident feed for the monitoring page."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from app.models import AlertRule, AlertRuleMetric, CidrDbRefreshLog, Node, NodeStatus
from app.schemas import MonitoringNodeSummary, NocIncidentItem
from app.services.monitoring_journal import Feed, client_signals, reconcile
from app.services.alert_rules import format_rule_condition
from app.services.monitoring_overview import _build_node_summary, _collect_nodes_monitoring_data
from app.services.node_manager import is_vpn_node, node_metadata_dict
from app.services.node_remote_cache import (
    FEDERATED_OVERVIEW_CACHE_KEY,
    get_cached_monitoring_overview,
)
from app.config import get_settings
from app.services.feature_guards import get_feature_service
from app.services.node_status_notify import OFFLINE_SINCE_META_KEY
from app.services.shared_helpers import utcnow_naive as _utcnow

logger = logging.getLogger(__name__)

_CIDR_OK_STATUSES = frozenset({"ok", "success"})
_ALERT_WINDOW_DAYS = 7
_CIDR_WINDOW_HOURS = 48
# Отдельный ключ: роутер мониторинга под FEDERATED_OVERVIEW_CACHE_KEY кэширует
# MonitoringOverview (у scope=all поле services пустое), а инцидентам нужны сервисы
# каждого VPN-узла. TTL и сборщик — те же, что у обзора.
_NOC_INCIDENTS_OVERVIEW_CACHE_KEY = f"{FEDERATED_OVERVIEW_CACHE_KEY}:noc-incidents"


def _as_naive_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _offline_since(node: Node) -> datetime | None:
    raw = node_metadata_dict(node).get(OFFLINE_SINCE_META_KEY)
    try:
        return _as_naive_utc(datetime.fromisoformat(str(raw)))
    except ValueError:
        return node.last_seen_at


def _alert_severity(metric: AlertRuleMetric | str) -> str:
    key = metric.value if hasattr(metric, "value") else str(metric)
    if key in {
        AlertRuleMetric.nodes_offline.value,
        AlertRuleMetric.node_offline_seconds.value,
    }:
        return "danger"
    return "warning"


def build_noc_incidents(db: Session, *, limit: int = 20) -> Feed:
    limit = max(1, min(100, int(limit)))
    now = _utcnow()
    items: list[NocIncidentItem] = []
    recovered: set[str] = set()

    rules_checked = get_settings().alert_rules_enabled and get_feature_service().is_enabled("alert_rules")
    alert_since = now - timedelta(days=_ALERT_WINDOW_DAYS)
    for rule in db.query(AlertRule).order_by(AlertRule.last_triggered_at.desc()).all():
        triggered = _as_naive_utc(rule.last_triggered_at)
        active = rules_checked and rule.enabled and rule.active_since is not None
        if rules_checked and rule.enabled and not active:
            recovered.add(f"alert:{rule.id}")
        if not active and (triggered is None or triggered < alert_since):
            continue
        items.append(
            NocIncidentItem(
                id=f"alert:{rule.id}",
                kind="alert_rule",
                severity=_alert_severity(rule.metric) if active else "info",  # type: ignore[arg-type]
                title=rule.name,
                detail=format_rule_condition(rule),
                at=_as_naive_utc(rule.active_since) if active else triggered,
                href="/settings/monitoring",
                resolved=not active,
            )
        )

    nodes = db.query(Node).order_by(Node.id.asc()).all()
    payloads: list[dict] = []
    summary_by_id: dict[int, MonitoringNodeSummary] = {}
    try:
        # Один сбор на TTL обзора, а не полный обход парка на каждые 60 с опроса.
        ttl = max(0, int(get_settings().monitoring_overview_cache_ttl_seconds))
        payloads, _ = get_cached_monitoring_overview(
            _NOC_INCIDENTS_OVERVIEW_CACHE_KEY,
            ttl,
            lambda: _collect_nodes_monitoring_data(db),
            share_build=True,
        )
        by_id = {payload["node"].id: payload for payload in payloads}
        summary_by_id = {key: _build_node_summary(payload) for key, payload in by_id.items()}
    except Exception:  # noqa: BLE001 - unrelated signals remain available without telemetry
        logger.exception("noc incidents: node monitoring collect failed")
        by_id = {}
        summary_by_id = {}

    for node in nodes:
        status = node.status.value
        summary = summary_by_id.get(node.id)
        error = summary.error if summary else None
        if status == NodeStatus.online.value and summary and not error:
            recovered.update((f"node_offline:{node.id}", f"node_error:{node.id}"))
            if summary.health_level == "ok":
                recovered.add(f"node_unhealthy:{node.id}")
        if status != NodeStatus.online.value:
            unknown = status == NodeStatus.unknown.value
            items.append(
                NocIncidentItem(
                    id=f"node_offline:{node.id}",
                    kind="node_offline",
                    severity="danger",
                    title=f"Состояние узла неизвестно: {node.name}" if unknown else f"Узел не в сети: {node.name}",
                    detail=str(error)[:240] if error else None,
                    at=None if unknown else _offline_since(node),
                    href="/nodes",
                )
            )
        elif error:
            role = "прокси-узла" if not is_vpn_node(node) else "VPN-узла"
            items.append(
                NocIncidentItem(
                    id=f"node_error:{node.id}",
                    kind="node_error",
                    severity="danger",
                    title=f"Ошибка {role}: {node.name}",
                    detail=str(error)[:240],
                    href="/nodes",
                )
            )
        if summary is not None:
            score = summary.health_score
            level = summary.health_level
            if level and level != "ok" and status == NodeStatus.online.value:
                role_nom = "Прокси-узел" if not is_vpn_node(node) else "VPN-узел"
                items.append(
                    NocIncidentItem(
                        id=f"node_unhealthy:{node.id}",
                        kind="node_unhealthy",
                        severity="danger" if level == "critical" else "warning",
                        title=f"{role_nom} перегружен или работает не полностью: {node.name}",
                        detail=f"Оценка состояния: {score} из 100",
                        href="/nodes",
                    )
                )

        if status != NodeStatus.online.value or not summary or error or not is_vpn_node(node):
            continue
        for service in by_id[node.id]["services"]:
            name = service.name
            if not name:
                continue
            key = f"service_down:{node.id}:{name}"
            if service.active and service.status == "active":
                recovered.add(key)
            elif not service.active and service.status in {"inactive", "failed"}:
                query = urlencode({"tab": "services", "node": node.id, "service": name})
                items.append(
                    NocIncidentItem(
                        id=key,
                        kind="service_down",
                        severity="warning",
                        title=f"Служба неактивна: {name}",
                        detail=f"Узел: {node.name}",
                        href=f"/monitoring?{query}",
                    )
                )

    cidr_since = now - timedelta(hours=_CIDR_WINDOW_HOURS)
    cidr_rows = (
        db.query(CidrDbRefreshLog)
        .filter(CidrDbRefreshLog.started_at >= cidr_since)
        .order_by(CidrDbRefreshLog.started_at.desc())
        .all()
    )
    for row in cidr_rows:
        status = str(row.status or "")
        if status in {"cleared", "running"}:
            continue
        if status in _CIDR_OK_STATUSES and int(row.providers_failed or 0) == 0:
            continue
        started = _as_naive_utc(row.started_at) or now
        detail_parts = []
        if row.providers_failed:
            detail_parts.append(f"Не загружено списков провайдеров: {row.providers_failed}")
        if row.error:
            detail_parts.append(str(row.error)[:160])
        items.append(
            NocIncidentItem(
                id=f"cidr:{row.id}",
                kind="cidr_failure",
                severity="warning",
                title="Ошибка обновления CIDR",
                detail="; ".join(detail_parts) or None,
                at=started,
                href="/routing",
            )
        )

    if get_feature_service().is_enabled("traffic_sync"):
        anomalies, observed = client_signals(db, now, nodes)
        items.extend(anomalies)
        recovered.update(observed)

    # What is broken now comes first, then the newest.
    items.sort(key=lambda item: (not item.resolved, item.at or now), reverse=True)
    return reconcile(db, items, recovered, now, limit)
