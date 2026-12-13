"""PATCH /alert-rules: explicit `node_id: null` detaches the rule (core-02-F8).

`model_dump(exclude_none=True)` used to drop the null, so the rule silently kept
its old node (and its node-scoped metric kept firing on that node).
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import AlertRule, AlertRuleMetric, AlertRuleOperator, Node, NodeStatus
from app.routers import alert_rules as alert_rules_router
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
        _=None,
    )

    assert response.node_id is None
    db.expire_all()
    assert db.get(AlertRule, rule.id).node_id is None


def test_patch_keeps_other_fields_when_only_node_is_cleared(db):
    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.ovpn_online_total)

    alert_rules_router.update_alert_rule(rule.id, AlertRuleUpdate(node_id=None), db=db, _=None)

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
            _=None,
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
        _=None,
    )

    assert response.node_id == node.id
    assert response.threshold == 5


# ── HTTP-контракт /api/alert-rules ────────────────────────────────────────


@pytest.fixture()
def client(db):
    app = FastAPI()
    app.include_router(alert_rules_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: None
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
