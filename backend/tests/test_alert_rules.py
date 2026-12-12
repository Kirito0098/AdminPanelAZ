"""PATCH /alert-rules: explicit `node_id: null` detaches the rule (core-02-F8).

`model_dump(exclude_none=True)` used to drop the null, so the rule silently kept
its old node (and its node-scoped metric kept firing on that node).
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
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
