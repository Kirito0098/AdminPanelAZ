"""PATCH /alert-rules: explicit `node_id: null` detaches the rule (core-02-F8).

`model_dump(exclude_none=True)` used to drop the null, so the rule silently kept
its old node (and its node-scoped metric kept firing on that node).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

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
    stored = db.get(AlertRule, rule.id)
    assert stored.node_id is None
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


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        ({"name": "Узел offline", "metric": "node_offline_seconds", "threshold": 300}, 400),
        ({"name": "Узел", "metric": "nodes_online", "threshold": 1, "node_id": 999999}, 400),
        ({"name": "Правило", "metric": "uptime", "threshold": 1}, 400),
        ({"name": "Правило", "metric": "nodes_online", "operator": "neq", "threshold": 1}, 400),
        ({"name": "", "metric": "nodes_online", "threshold": 1}, 422),
        ({"name": "Порог", "metric": "nodes_offline", "operator": "gt", "threshold": -5}, 422),
        ({"name": "Порог", "metric": "nodes_offline", "operator": "gt", "threshold": 1e12}, 422),
    ],
    ids=[
        "node_scoped_metric_without_node",
        "unknown_node",
        "unknown_metric",
        "unknown_operator",
        "empty_name",
        "negative_threshold",
        "huge_threshold",
    ],
)
def test_create_rejects_invalid_payload(client, payload, status):
    response = client.post("/api/alert-rules", json=payload)

    assert response.status_code == status, response.text


def test_list_returns_rules_by_id(client, db):
    node = _node(db)
    first = _rule(db, node, AlertRuleMetric.nodes_online)
    second = _rule(db, node, AlertRuleMetric.wg_online_total)

    response = client.get("/api/alert-rules")

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [first.id, second.id]


def test_patch_with_unknown_metric_is_400(client, db):
    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.ovpn_online_total)

    response = client.patch(f"/api/alert-rules/{rule.id}", json={"metric": "uptime"})

    assert response.status_code == 400, response.text


def test_patch_missing_rule_is_404(client):
    response = client.patch("/api/alert-rules/999999", json={"threshold": 1})

    assert response.status_code == 404, response.text


def test_delete_rule(client, db):
    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.nodes_online)

    response = client.delete(f"/api/alert-rules/{rule.id}")

    assert response.status_code == 200, response.text
    assert client.delete(f"/api/alert-rules/{rule.id}").status_code == 404


def test_mutations_write_action_log(db, monkeypatch):
    recorded: list[dict] = []
    monkeypatch.setattr(
        alert_rules_router,
        "log_action",
        lambda _db, **kwargs: recorded.append(kwargs),
    )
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


def test_disabled_alert_rules_module_blocks_router(client, monkeypatch):
    monkeypatch.setattr(
        alert_rules_router,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: key != "alert_rules"),
    )

    response = client.get("/api/alert-rules")

    assert response.status_code == 403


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
    # Stamped before sending: a failing channel must not repeat the alert every minute.
    assert db.get(AlertRule, first.id).last_triggered_at is not None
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
        lambda _db: calls.append(True) or {"openvpn": 3, "wireguard": 4, "amneziawg2": 0},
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


def test_update_rejects_negative_threshold():
    with pytest.raises(ValidationError):
        AlertRuleUpdate(threshold=-1)


def test_new_metric_scope_and_units_on_create_and_patch(client, db):
    vpn = _node(db)
    proxy = _node(db)
    proxy.node_kind = "proxy"
    db.commit()
    url = "/api/alert-rules"
    for metric, threshold, node in (
        ("cpu_sustained", 90, None), ("disk_free", 1, proxy.id), ("connections_drop", 101, vpn.id),
        ("ha_error", 0.5, None), ("proxy_offline", 1, proxy.id), ("backup_age", 2, vpn.id),
        ("cert_days", 1.5, None),
    ):
        payload = dict(name="test", metric=metric, threshold=threshold, node_id=node)
        assert client.post(url, json=payload).status_code == 400
    response = client.post(url, json=dict(name="cpu", metric="cpu_sustained", threshold=90, node_id=vpn.id))
    assert response.status_code == 201
    path = f"{url}/{response.json()['id']}"
    assert client.patch(path, json={"threshold": 100.1}).status_code == 400
    assert client.patch(path, json={"metric": "cert_days"}).status_code == 400
    assert client.patch(path, json={"metric": "cert_days", "node_id": None}).status_code == 200


@pytest.fixture()
def telemetry(monkeypatch):
    from app.services import alert_telemetry

    monkeypatch.setattr(alert_telemetry, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _: True))
    monkeypatch.setattr(alert_telemetry, "is_resource_monitor_enabled", lambda: True)
    monkeypatch.setattr(alert_telemetry, "get_settings", lambda: SimpleNamespace(
        resource_metrics_enabled=True, resource_metrics_interval_seconds=60,
        node_health_sync_enabled=True, node_health_sync_interval_seconds=60, behind_nginx=False,
    ))
    return alert_telemetry


def test_window_metrics_and_no_recovery_until_measured(db, monkeypatch, telemetry):
    from app.models import NodeResourceSample, ConnectionCountSample
    from app.services.resource_metrics import metrics_to_sample_fields

    node = _node(db)
    rule = _rule(db, node, AlertRuleMetric.disk_free)
    rule.operator = AlertRuleOperator.lt
    now = datetime(2027, 1, 1, 12)
    sent = []
    monkeypatch.setattr(alert_rules_service.admin_notify_service, "send", lambda _, event, **kw: sent.append(event))
    with pytest.raises(ValueError):
        metrics_to_sample_fields({"cpu_percent": 0})
    for minute in range(6):
        at = now - timedelta(minutes=minute)
        db.add(NodeResourceSample(node_id=node.id, created_at=at, cpu_percent=80 + minute, disk_percent=100))
        db.add(ConnectionCountSample(node_id=node.id, created_at=at, openvpn_count=minute, wireguard_count=5))
    db.commit()
    resolve = alert_rules_service.resolve_metric_value
    assert resolve(db, "cpu_sustained", node.id, now=now) == 82.5
    assert resolve(db, "connections_drop", node.id, now=now) == 50
    assert alert_rules_service.evaluate_alert_rules(db, now=now)[0]["value"] == 0
    later = now + timedelta(minutes=4)
    assert alert_rules_service.evaluate_alert_rules(db, now=later)[0]["skipped_reason"] == "metric_unavailable"
    assert rule.active_since == now
    db.add(NodeResourceSample(node_id=node.id, created_at=later, cpu_percent=0, disk_percent=99))
    db.commit()
    assert resolve(db, "cpu_sustained", node.id, now=later) is None
    alert_rules_service.evaluate_alert_rules(db, now=later)
    assert sent == ["alert_rule", "alert_rule_resolved"]
    assert rule.active_since is None


def test_fleet_metrics_unknown_and_zero(db, telemetry):
    from app.models import NodeSyncGroup, SyncStatus

    now = datetime(2027, 1, 1, 12)
    assert telemetry.global_value(db, "ha_error", now) is None
    assert telemetry.global_value(db, "proxy_offline", now) is None
    primary = _node(db)
    proxy = _node(db)
    proxy.node_kind = "proxy"
    proxy.status = NodeStatus.offline
    proxy.node_metadata = '{"last_link_error":{"at":"2027-01-01T12:00:00Z"}}'
    group = NodeSyncGroup(name="ha", shared_domain="test", primary_node_id=primary.id, sync_status=SyncStatus.drift)
    db.add(group)
    db.commit()
    for expected in [1, 0]:
        assert telemetry.global_value(db, "ha_error", now) == expected
        assert telemetry.global_value(db, "proxy_offline", now) == expected
        group.sync_status = SyncStatus.synced
        proxy.status = NodeStatus.online
        proxy.last_seen_at = now
        db.commit()
    assert telemetry.global_value(db, "proxy_offline", now + timedelta(hours=1)) is None


def test_panel_metrics_missing_and_complete(db, telemetry, tmp_path, monkeypatch):
    from app.services import backup_operations, env_file
    from app.services.backup_manager import backup_meta_path

    now = datetime(2027, 1, 1, 12)
    manager = backup_operations._get_backup_manager()
    manager.backup_root = tmp_path
    monkeypatch.setattr(backup_operations, "_get_backup_manager", lambda: manager)
    path = tmp_path / "panel.tar.gz"
    path.write_bytes(b"archive")
    assert telemetry.global_value(db, "backup_age", now) is None
    backup_meta_path(path).write_text('{"components":["db"],"created_at":"2026-12-31T10:30:00Z"}')
    assert telemetry.global_value(db, "backup_age", now) == 25.5
    cert = tmp_path / "panel.crt"
    monkeypatch.setattr(env_file.EnvFileService, "get_env_value",
                        lambda _, key: {"USE_HTTPS": "true", "SSL_CERT": str(cert)}.get(key, ""))
    assert telemetry.global_value(db, "cert_days", now) is None
    cert.write_bytes(b"leaf")
    monkeypatch.setattr(telemetry.x509, "load_pem_x509_certificate", lambda _: SimpleNamespace(
        not_valid_after_utc=(now + timedelta(days=14, hours=2)).replace(tzinfo=timezone.utc)))
    assert telemetry.global_value(db, "cert_days", now) == 14


def test_recovery_is_announced_once_per_episode(db, monkeypatch):
    rule = AlertRule(
        name="offline",
        metric=AlertRuleMetric.nodes_offline,
        operator=AlertRuleOperator.gte,
        threshold=1,
        cooldown_minutes=60,
        enabled=True,
    )
    db.add(rule)
    db.commit()
    sent: list[str] = []
    monkeypatch.setattr(
        alert_rules_service.admin_notify_service, "send", lambda _db, event_type, **_kwargs: sent.append(event_type)
    )
    start = datetime(2026, 1, 1, 12, 0)
    for minute, offline in enumerate([0, 1, 1, 0, 0]):
        monkeypatch.setattr(alert_rules_service, "resolve_metric_value", lambda *_a, value=offline, **_k: float(value))
        alert_rules_service.evaluate_alert_rules(db, now=start + timedelta(minutes=minute))

    assert sent == ["alert_rule", "alert_rule_resolved"]
    assert rule.active_since is None
    assert rule.resolved_at == start + timedelta(minutes=3)
