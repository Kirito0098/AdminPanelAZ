"""Custom alert rules evaluated against DB aggregates and Prometheus-style metrics."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import func, true
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AlertRule, AlertRuleMetric, AlertRuleOperator, Node, NodeStatus, TrafficSessionState
from app.services.admin_notify import admin_notify_service
from app.services.protocols import protocol_from_profile
from app.services.shared_helpers import as_utc, utcnow_naive

logger = logging.getLogger(__name__)

ALERT_METRIC_LABELS: dict[str, str] = {
    AlertRuleMetric.ovpn_online_total.value: "OpenVPN online (все узлы)",
    AlertRuleMetric.wg_online_total.value: "WireGuard online (все узлы)",
    AlertRuleMetric.nodes_online.value: "Узлы online",
    AlertRuleMetric.nodes_offline.value: "Узлы offline",
    AlertRuleMetric.node_offline_seconds.value: "Узел offline (сек)",
    AlertRuleMetric.traffic_collector_lag_seconds.value: "Задержка traffic collector (сек)",
}

OPERATOR_LABELS: dict[str, str] = {
    AlertRuleOperator.gt.value: ">",
    AlertRuleOperator.gte.value: "≥",
    AlertRuleOperator.lt.value: "<",
    AlertRuleOperator.lte.value: "≤",
    AlertRuleOperator.eq.value: "=",
}

METRICS_REQUIRING_NODE = frozenset({AlertRuleMetric.node_offline_seconds.value})


def metric_catalog() -> list[dict]:
    return [
        {
            "id": metric_id,
            "label": label,
            "requires_node": metric_id in METRICS_REQUIRING_NODE,
        }
        for metric_id, label in ALERT_METRIC_LABELS.items()
    ]


def _compare(operator: AlertRuleOperator | str, value: float, threshold: float) -> bool:
    op = operator.value if isinstance(operator, AlertRuleOperator) else str(operator)
    if op == AlertRuleOperator.gt.value:
        return value > threshold
    if op == AlertRuleOperator.gte.value:
        return value >= threshold
    if op == AlertRuleOperator.lt.value:
        return value < threshold
    if op == AlertRuleOperator.lte.value:
        return value <= threshold
    if op == AlertRuleOperator.eq.value:
        return value == threshold
    return False


def _session_counts(db: Session) -> tuple[int, int]:
    active_rows = (
        db.query(TrafficSessionState.profile, func.count(TrafficSessionState.id))
        .filter(TrafficSessionState.is_active == true())
        .group_by(TrafficSessionState.profile)
        .all()
    )
    total_ovpn = 0
    total_wg = 0
    for profile, count in active_rows:
        protocol = protocol_from_profile(profile)
        if protocol == "amneziawg2":
            continue
        if protocol == "wireguard":
            total_wg += int(count or 0)
        else:
            total_ovpn += int(count or 0)
    return total_ovpn, total_wg


def _naive_utc(value: datetime | None) -> datetime:
    if value is None:
        return utcnow_naive()
    if value.tzinfo is None:
        return value
    normalized = as_utc(value)
    return normalized.replace(tzinfo=None) if normalized is not None else utcnow_naive()


def _traffic_collector_lag_seconds(db: Session) -> float | None:
    from app.models import UserTrafficSample

    last_sample = db.query(func.max(UserTrafficSample.created_at)).scalar()
    if last_sample is None:
        return None
    last_naive = _naive_utc(last_sample)
    now = utcnow_naive()
    return float(max(0, int((now - last_naive).total_seconds())))


def _node_offline_seconds(node: Node, now: datetime) -> float:
    if node.status != NodeStatus.offline:
        return 0.0
    anchor = node.last_seen_at or node.updated_at
    if anchor is None:
        return 0.0
    return float(max(0, int((now - _naive_utc(anchor)).total_seconds())))


def _cached_value(cache: dict | None, key, loader):
    if cache is None:
        return loader()
    if key not in cache:
        cache[key] = loader()
    return cache[key]


def resolve_metric_value(
    db: Session,
    metric: AlertRuleMetric | str,
    node_id: int | None,
    *,
    now: datetime | None = None,
    cache: dict | None = None,
) -> float | None:
    metric_key = metric.value if isinstance(metric, AlertRuleMetric) else str(metric)
    current = _naive_utc(now)

    if metric_key == AlertRuleMetric.ovpn_online_total.value:
        counts = _cached_value(cache, "session_counts", lambda: _session_counts(db))
        return float(counts[0])
    if metric_key == AlertRuleMetric.wg_online_total.value:
        counts = _cached_value(cache, "session_counts", lambda: _session_counts(db))
        return float(counts[1])
    if metric_key == AlertRuleMetric.nodes_online.value:
        count = _cached_value(
            cache,
            metric_key,
            lambda: db.query(func.count(Node.id)).filter(Node.status == NodeStatus.online).scalar() or 0,
        )
        return float(count)
    if metric_key == AlertRuleMetric.nodes_offline.value:
        count = _cached_value(
            cache,
            metric_key,
            lambda: db.query(func.count(Node.id)).filter(Node.status == NodeStatus.offline).scalar() or 0,
        )
        return float(count)
    if metric_key == AlertRuleMetric.traffic_collector_lag_seconds.value:
        lag = _cached_value(
            cache,
            metric_key,
            lambda: _traffic_collector_lag_seconds(db),
        )
        return None if lag is None else float(lag)
    if metric_key == AlertRuleMetric.node_offline_seconds.value:
        if node_id is not None:
            node = _cached_value(
                cache,
                ("node", node_id),
                lambda: db.query(Node).filter(Node.id == node_id).first(),
            )
            if not node:
                return None
            return _node_offline_seconds(node, current)
        offline_nodes = _cached_value(
            cache,
            "offline_nodes",
            lambda: db.query(Node).filter(Node.status == NodeStatus.offline).all(),
        )
        if not offline_nodes:
            return 0.0
        return max(_node_offline_seconds(node, current) for node in offline_nodes)

    return None


def format_rule_condition(rule: AlertRule, value: float | None = None) -> str:
    metric_label = ALERT_METRIC_LABELS.get(rule.metric.value, str(rule.metric))
    op_label = OPERATOR_LABELS.get(rule.operator.value, str(rule.operator))
    current = f" (сейчас {value:g})" if value is not None else ""
    return f"{metric_label} {op_label} {rule.threshold:g}{current}"


def _cooldown_active(rule: AlertRule, now: datetime) -> bool:
    if not rule.last_triggered_at:
        return False
    last = _naive_utc(rule.last_triggered_at)
    current = _naive_utc(now)
    return (current - last) < timedelta(minutes=max(1, rule.cooldown_minutes))


def evaluate_rule(
    db: Session,
    rule: AlertRule,
    *,
    now: datetime | None = None,
    cache: dict | None = None,
) -> dict:
    now = _naive_utc(now)
    metric_key = rule.metric.value
    result = {
        "rule_id": rule.id,
        "name": rule.name,
        "metric": metric_key,
        "value": None,
        "threshold": rule.threshold,
        "operator": rule.operator.value,
        "triggered": False,
        "skipped_reason": None,
    }
    if not rule.enabled:
        result["skipped_reason"] = "disabled"
        return result
    value = resolve_metric_value(db, metric_key, rule.node_id, now=now, cache=cache)
    result["value"] = value
    if value is None:
        result["skipped_reason"] = "metric_unavailable"
        return result
    if not _compare(rule.operator, value, rule.threshold):
        result["skipped_reason"] = "threshold_not_met"
        return result
    if _cooldown_active(rule, now):
        result["skipped_reason"] = "cooldown"
        return result
    result["triggered"] = True
    return result


def notify_rule_trigger(db: Session, rule: AlertRule, value: float) -> None:
    node_name = None
    if rule.node_id is not None:
        node = db.query(Node).filter(Node.id == rule.node_id).first()
        node_name = node.name if node else None
    admin_notify_service.send(
        db,
        "alert_rule",
        target_name=rule.name,
        details=format_rule_condition(rule, value),
        node_id=rule.node_id,
        node_name=node_name,
    )


def evaluate_alert_rules(db: Session, *, notify: bool = True, now: datetime | None = None) -> list[dict]:
    current = _naive_utc(now)
    rules = db.query(AlertRule).order_by(AlertRule.id.asc()).all()
    results: list[dict] = []
    cache: dict = {}
    for rule in rules:
        try:
            result = evaluate_rule(db, rule, now=current, cache=cache)
            if result["triggered"]:
                if notify:
                    notify_rule_trigger(db, rule, float(result["value"]))
                    rule.last_triggered_at = current
                    db.commit()
            results.append(result)
        except Exception as exc:  # noqa: BLE001 - one broken rule must not stop the rest of the tick
            db.rollback()
            logger.warning("Alert rule evaluation failed rule_id=%s: %s", getattr(rule, "id", None), exc)
            results.append(
                {
                    "rule_id": getattr(rule, "id", None),
                    "name": getattr(rule, "name", None),
                    "metric": getattr(getattr(rule, "metric", None), "value", None),
                    "value": None,
                    "threshold": getattr(rule, "threshold", None),
                    "operator": getattr(getattr(rule, "operator", None), "value", None),
                    "triggered": False,
                    "skipped_reason": "error",
                    "error": str(exc),
                }
            )
    return results


def run_alert_rules_tick(*, notify: bool = True, now: datetime | None = None) -> dict:
    settings = get_settings()
    if not settings.alert_rules_enabled:
        return {"status": "disabled"}

    from app.database import SessionLocal

    db = SessionLocal()
    try:
        results = evaluate_alert_rules(db, notify=notify, now=now)
        triggered = sum(1 for item in results if item.get("triggered"))
        return {"status": "ok", "evaluated": len(results), "triggered": triggered, "results": results}
    except Exception as exc:
        logger.exception("Alert rules tick failed: %s", exc)
        return {"status": "error", "error": str(exc)}
    finally:
        db.close()
