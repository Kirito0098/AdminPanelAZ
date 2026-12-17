"""PATCH /alert-rules: explicit `node_id: null` detaches the rule (core-02-F8).

`model_dump(exclude_none=True)` used to drop the null, so the rule silently kept
its old node (and its node-scoped metric kept firing on that node).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from pydantic import ValidationError
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import AlertRule, AlertRuleMetric, AlertRuleOperator, Node, NodeStatus
from app.routers import alert_rules as alert_rules_router
from app.services import alert_rules as alert_rules_service
from app.schemas import AlertRuleUpdate


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _node(db) -> Node:
    node = Node(
        name="node-a",
        host="10.0.0.1",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        is_local=False,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _rule(db, node: Node, metric: AlertRuleMetric) -> AlertRule:
    rule = AlertRule(
        name="rule",
        metric=metric,
        operator=AlertRuleOperator.gt,
        threshold=1,
        node_id=node.id,
        cooldown_minutes=30,
        enabled=True,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def test_patch_clears_node_id(db):
    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.ovpn_online_total)

    response = alert_rules_router.update_alert_rule(
        rule.id,
        AlertRuleUpdate(node_id=None),
        db=db,
        admin=SimpleNamespace(username="tester"),
    )

    assert response.node_id is None
    db.expire_all()
    assert db.get(AlertRule, rule.id).node_id is None


def test_patch_keeps_other_fields_when_only_node_is_cleared(db):
    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.ovpn_online_total)

    alert_rules_router.update_alert_rule(
        rule.id, AlertRuleUpdate(node_id=None), db=db, admin=SimpleNamespace(username="tester")
    )

    db.expire_all()
    stored = db.get(AlertRule, rule.id)
    assert stored.name == "rule"
    assert stored.threshold == 1
    assert stored.cooldown_minutes == 30


def test_patch_rejects_node_less_node_scoped_metric(db):
    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.node_offline_seconds)

    with pytest.raises(HTTPException) as exc:
        alert_rules_router.update_alert_rule(
            rule.id,
            AlertRuleUpdate(node_id=None),
            db=db,
            admin=SimpleNamespace(username="tester"),
        )

    assert exc.value.status_code == 400
    assert exc.value.detail == "Для этой метрики нужно указать узел"
    db.expire_all()
    assert db.get(AlertRule, rule.id).node_id == node.id


def test_patch_without_node_key_keeps_node(db):
    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.ovpn_online_total)

    response = alert_rules_router.update_alert_rule(
        rule.id,
        AlertRuleUpdate(threshold=5),
        db=db,
        admin=SimpleNamespace(username="tester"),
    )

    assert response.node_id == node.id
    assert response.threshold == 5


# ── HTTP-контракт /api/alert-rules ────────────────────────────────────────


@pytest.fixture()
def client(db):
    app = FastAPI()
    app.include_router(alert_rules_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(username="admin")
    return TestClient(app)


def test_metrics_catalog_marks_node_scoped_metric(client):
    response = client.get("/api/alert-rules/metrics")

    assert response.status_code == 200, response.text
    requires = {item["id"]: item["requires_node"] for item in response.json()}
    assert requires["node_offline_seconds"] is True
    assert requires["nodes_offline"] is False
    assert set(requires) == {metric.value for metric in AlertRuleMetric}


def test_create_rule_without_node_for_global_metric(client):
    response = client.post(
        "/api/alert-rules",
        json={"name": "Много offline", "metric": "nodes_offline", "operator": "gte", "threshold": 2},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["metric"] == "nodes_offline"
    assert body["operator"] == "gte"
    assert body["node_id"] is None
    assert body["cooldown_minutes"] == 30


def test_create_rule_with_node(client, db):
    node = _node(db)

    response = client.post(
        "/api/alert-rules",
        json={
            "name": "Узел offline",
            "metric": "node_offline_seconds",
            "operator": "gt",
            "threshold": 300,
            "node_id": node.id,
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["node_id"] == node.id


def test_create_node_scoped_metric_without_node_is_400(client):
    response = client.post(
        "/api/alert-rules",
        json={"name": "Узел offline", "metric": "node_offline_seconds", "threshold": 300},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Для этой метрики нужно указать узел"


def test_create_with_unknown_node_is_400(client):
    response = client.post(
        "/api/alert-rules",
        json={"name": "Узел", "metric": "nodes_online", "threshold": 1, "node_id": 999999},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Узел не найден"


def test_create_with_unknown_metric_is_400(client):
    response = client.post(
        "/api/alert-rules",
        json={"name": "Правило", "metric": "uptime", "threshold": 1},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Неизвестная метрика"


def test_create_with_unknown_operator_is_400(client):
    response = client.post(
        "/api/alert-rules",
        json={"name": "Правило", "metric": "nodes_online", "operator": "neq", "threshold": 1},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Неизвестный оператор"


def test_create_rejects_empty_name(client):
    response = client.post(
        "/api/alert-rules", json={"name": "", "metric": "nodes_online", "threshold": 1}
    )

    assert response.status_code == 422, response.text


def test_list_returns_rules_by_id(client, db):
    node = _node(db)
    first = _rule(db, node, AlertRuleMetric.nodes_online)
    second = _rule(db, node, AlertRuleMetric.wg_online_total)

    response = client.get("/api/alert-rules")

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [first.id, second.id]


def test_patch_through_http_clears_node(client, db):
    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.ovpn_online_total)

    response = client.patch(f"/api/alert-rules/{rule.id}", json={"node_id": None})

    assert response.status_code == 200, response.text
    assert response.json()["node_id"] is None


def test_patch_with_unknown_metric_is_400(client, db):
    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.ovpn_online_total)

    response = client.patch(f"/api/alert-rules/{rule.id}", json={"metric": "uptime"})

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Неизвестная метрика"


def test_patch_missing_rule_is_404(client):
    response = client.patch("/api/alert-rules/999999", json={"threshold": 1})

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Правило не найдено"


def test_delete_rule(client, db):
    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.nodes_online)

    response = client.delete(f"/api/alert-rules/{rule.id}")

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Правило удалено"
    assert client.delete(f"/api/alert-rules/{rule.id}").status_code == 404


def test_mutations_write_action_log(db, monkeypatch):
    recorded: list[dict] = []
    monkeypatch.setattr(
        alert_rules_router,
        "log_action",
        lambda _db, **kwargs: recorded.append(kwargs),
    )
    node = _node(db)
    admin = SimpleNamespace(username="root")

    created = alert_rules_router.create_alert_rule(
        alert_rules_router.AlertRuleCreate(
            name="Много offline",
            metric="nodes_offline",
            operator="gte",
            threshold=2,
        ),
        db=db,
        admin=admin,
    )
    alert_rules_router.update_alert_rule(
        created.id,
        AlertRuleUpdate(threshold=3),
        db=db,
        admin=admin,
    )
    alert_rules_router.delete_alert_rule(created.id, db=db, admin=admin)

    assert [item["action"] for item in recorded] == [
        "alert_rule_create",
        "alert_rule_update",
        "alert_rule_delete",
    ]
    assert all(item["username"] == "root" for item in recorded)
    assert all(item["details"] for item in recorded)
    assert node.id is not None


def test_disabled_alert_rules_module_blocks_router(client, monkeypatch):
    monkeypatch.setattr(
        alert_rules_router,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: key != "alert_rules"),
    )

    response = client.get("/api/alert-rules")

    assert response.status_code == 403
    assert "Правила алертов" in response.json()["detail"]


def test_worker_gate_ignores_telegram_feature(monkeypatch):
    from app.services import alert_rule_worker, feature_guards

    monkeypatch.setattr(
        feature_guards,
        "get_feature_service",
        lambda: SimpleNamespace(
            is_enabled=lambda key: key in {"alert_rules"} and key != "telegram"
        ),
    )

    assert alert_rule_worker._is_alert_rules_runtime_enabled() is True


def test_worker_gate_skips_when_alert_rules_feature_off(monkeypatch):
    from app.services import alert_rule_worker, feature_guards

    monkeypatch.setattr(
        feature_guards,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _key: False),
    )

    assert alert_rule_worker._is_alert_rules_runtime_enabled() is False


def test_disabled_rule_is_not_evaluated(db, monkeypatch):
    rule = AlertRule(
        name="disabled",
        metric=AlertRuleMetric.nodes_offline,
        operator=AlertRuleOperator.gte,
        threshold=0,
        enabled=False,
    )
    db.add(rule)
    db.commit()
    called: list[object] = []
    monkeypatch.setattr(
        alert_rules_service,
        "resolve_metric_value",
        lambda *_args, **_kwargs: called.append(True) or 10.0,
    )

    result = alert_rules_service.evaluate_rule(db, rule)

    assert result["skipped_reason"] == "disabled"
    assert called == []


def test_one_failing_rule_does_not_stop_others_and_commits_each(db, monkeypatch):
    first = AlertRule(
        name="first",
        metric=AlertRuleMetric.nodes_offline,
        operator=AlertRuleOperator.gte,
        threshold=0,
        enabled=True,
    )
    second = AlertRule(
        name="second",
        metric=AlertRuleMetric.nodes_online,
        operator=AlertRuleOperator.gte,
        threshold=0,
        enabled=True,
    )
    db.add_all([first, second])
    db.commit()

    def fake_notify(_db, rule, _value):
        if rule.id == first.id:
            raise RuntimeError("boom")

    monkeypatch.setattr(alert_rules_service, "notify_rule_trigger", fake_notify)
    results = alert_rules_service.evaluate_alert_rules(db, notify=True)

    by_id = {item["rule_id"]: item for item in results}
    assert by_id[first.id]["skipped_reason"] == "error"
    assert by_id[first.id]["triggered"] is False
    assert by_id[second.id]["triggered"] is True
    db.expire_all()
    assert db.get(AlertRule, first.id).last_triggered_at is None
    assert db.get(AlertRule, second.id).last_triggered_at is not None


def test_session_counts_cached_across_rules_in_one_tick(db, monkeypatch):
    rules = [
        AlertRule(
            name="ovpn",
            metric=AlertRuleMetric.ovpn_online_total,
            operator=AlertRuleOperator.gte,
            threshold=0,
            enabled=True,
        ),
        AlertRule(
            name="wg",
            metric=AlertRuleMetric.wg_online_total,
            operator=AlertRuleOperator.gte,
            threshold=0,
            enabled=True,
        ),
    ]
    db.add_all(rules)
    db.commit()
    calls: list[bool] = []
    monkeypatch.setattr(
        alert_rules_service,
        "_session_counts",
        lambda _db: calls.append(True) or (3, 4),
    )

    results = alert_rules_service.evaluate_alert_rules(db, notify=False)

    assert [item["value"] for item in results] == [3.0, 4.0]
    assert len(calls) == 1


def test_cooldown_normalizes_aware_and_naive_utc(db):
    now = datetime(2026, 1, 1, 12, 0, 0)
    rule = AlertRule(
        name="recent",
        metric=AlertRuleMetric.nodes_offline,
        operator=AlertRuleOperator.gte,
        threshold=0,
        enabled=True,
        cooldown_minutes=30,
        last_triggered_at=now - timedelta(minutes=10),
    )
    db.add(rule)
    db.commit()

    aware_now = now.replace(tzinfo=timezone.utc).astimezone(timezone(timedelta(hours=3)))
    result = alert_rules_service.evaluate_rule(db, rule, now=aware_now)

    assert result["skipped_reason"] == "cooldown"
    assert result["triggered"] is False


def test_traffic_collector_lag_without_samples_is_unavailable_not_negative(db):
    rule = AlertRule(
        name="lag",
        metric=AlertRuleMetric.traffic_collector_lag_seconds,
        operator=AlertRuleOperator.lt,
        threshold=60,
        enabled=True,
        cooldown_minutes=30,
    )
    db.add(rule)
    db.commit()

    result = alert_rules_service.evaluate_rule(db, rule)

    assert result["value"] is None
    assert result["skipped_reason"] == "metric_unavailable"
    assert result["triggered"] is False


@pytest.mark.parametrize("threshold", [-5, 1e12])
def test_create_rejects_threshold_out_of_range(client, threshold):
    response = client.post(
        "/api/alert-rules",
        json={"name": "Порог", "metric": "nodes_offline", "operator": "gt", "threshold": threshold},
    )

    assert response.status_code == 422


def test_update_rejects_negative_threshold():
    with pytest.raises(ValidationError):
        AlertRuleUpdate(threshold=-1)
