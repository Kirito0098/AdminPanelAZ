from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.database import get_db
from app.models import AlertRule, AlertRuleMetric, AlertRuleOperator, Node, User
from app.schemas import (
    AlertMetricInfo,
    AlertRuleCreate,
    AlertRuleResponse,
    AlertRuleUpdate,
    MessageResponse,
)
from app.services.action_log import log_action
from app.services.alert_telemetry import COUNT_METRICS, UNITS, VPN_METRICS
from app.services.alert_rules import (
    METRICS_REQUIRING_NODE,
    metric_catalog,
)
from app.services.feature_guards import get_feature_service, module_disabled_message

router = APIRouter(prefix="/alert-rules", tags=["alert-rules"])


def _ensure_alert_rules_enabled() -> None:
    if not get_feature_service().is_enabled("alert_rules"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=module_disabled_message("alert_rules"),
        )


def _to_response(rule: AlertRule) -> AlertRuleResponse:
    return AlertRuleResponse.model_validate(rule)


def _parse_metric(value: str | AlertRuleMetric) -> AlertRuleMetric:
    if isinstance(value, AlertRuleMetric):
        return value
    try:
        return AlertRuleMetric(value)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Неизвестная метрика") from exc


def _parse_operator(value: str | AlertRuleOperator) -> AlertRuleOperator:
    if isinstance(value, AlertRuleOperator):
        return value
    try:
        return AlertRuleOperator(value)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Неизвестный оператор") from exc


def _validate_rule_payload(
    *,
    metric: AlertRuleMetric,
    node_id: int | None,
    threshold: float,
    db: Session,
) -> None:
    if metric.value in VPN_METRICS and threshold > 100:
        raise HTTPException(status_code=400, detail="Порог в процентах должен быть от 0 до 100")
    if metric.value in COUNT_METRICS | {"cert_days"} and not float(threshold).is_integer():
        raise HTTPException(status_code=400, detail="Укажите целое число")
    if metric.value in UNITS and metric.value not in VPN_METRICS and node_id is not None:
        raise HTTPException(status_code=400, detail="Эта метрика не привязана к отдельному узлу")
    if metric.value in METRICS_REQUIRING_NODE and node_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Для этой метрики нужно указать узел",
        )
    if node_id is not None:
        node = db.query(Node).filter(Node.id == node_id).first()
        if not node:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Узел не найден")
        if metric.value in VPN_METRICS and node.node_kind != "vpn":
            raise HTTPException(status_code=400, detail="Выберите VPN-узел")


@router.get("/metrics", response_model=list[AlertMetricInfo])
def list_alert_metrics(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    _ensure_alert_rules_enabled()
    return [AlertMetricInfo.model_validate(item) for item in metric_catalog(db)]


@router.get("", response_model=list[AlertRuleResponse])
def list_alert_rules(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    _ensure_alert_rules_enabled()
    rules = db.query(AlertRule).order_by(AlertRule.id.asc()).all()
    return [_to_response(rule) for rule in rules]


@router.post("", response_model=AlertRuleResponse, status_code=status.HTTP_201_CREATED)
def create_alert_rule(
    payload: AlertRuleCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    _ensure_alert_rules_enabled()
    metric = _parse_metric(payload.metric)
    _validate_rule_payload(metric=metric, node_id=payload.node_id, threshold=payload.threshold, db=db)
    rule = AlertRule(
        name=payload.name,
        metric=metric,
        operator=_parse_operator(payload.operator),
        threshold=payload.threshold,
        node_id=payload.node_id,
        cooldown_minutes=payload.cooldown_minutes,
        enabled=payload.enabled,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    log_action(
        db,
        action="alert_rule_create",
        username=admin.username,
        details=(
            f"id={rule.id} name={rule.name} metric={rule.metric.value} "
            f"operator={rule.operator.value} threshold={rule.threshold:g} enabled={rule.enabled}"
        ),
    )
    return _to_response(rule)


@router.patch("/{rule_id}", response_model=AlertRuleResponse)
def update_alert_rule(
    rule_id: int,
    payload: AlertRuleUpdate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    _ensure_alert_rules_enabled()
    rule = db.query(AlertRule).filter(AlertRule.id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Правило не найдено")

    data = payload.model_dump(exclude_none=True)
    if "node_id" in payload.model_fields_set:
        # None is a legal value ("все узлы"); exclude_none cannot distinguish it from "not sent".
        data["node_id"] = payload.node_id
    metric = _parse_metric(data.get("metric", rule.metric))
    node_id = data.get("node_id", rule.node_id)
    _validate_rule_payload(metric=metric, node_id=node_id, threshold=data.get("threshold", rule.threshold), db=db)
    if "metric" in data:
        data["metric"] = metric
    if "operator" in data:
        data["operator"] = _parse_operator(data["operator"])

    if any(getattr(rule, key) != data[key] for key in ("metric", "operator", "threshold", "node_id") if key in data):
        # Another condition: its state is unknown until the next check.
        rule.active_since = None
        rule.resolved_at = None
    for key, value in data.items():
        setattr(rule, key, value)
    db.commit()
    db.refresh(rule)
    log_action(
        db,
        action="alert_rule_update",
        username=admin.username,
        details=(
            f"id={rule.id} name={rule.name} metric={rule.metric.value} "
            f"operator={rule.operator.value} threshold={rule.threshold:g} enabled={rule.enabled}"
        ),
    )
    return _to_response(rule)


@router.delete("/{rule_id}", response_model=MessageResponse)
def delete_alert_rule(
    rule_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    _ensure_alert_rules_enabled()
    rule = db.query(AlertRule).filter(AlertRule.id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Правило не найдено")
    rule_name = rule.name
    db.delete(rule)
    db.commit()
    log_action(
        db,
        action="alert_rule_delete",
        username=admin.username,
        details=f"id={rule_id} name={rule_name}",
    )
    return MessageResponse(message="Правило удалено")

