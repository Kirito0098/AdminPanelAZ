from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AlertRule, AlertRuleMetric, AlertRuleOperator, Node, NodeStatus
from app.services import monitoring_overview, noc_incidents, node_remote_cache
from app.services.noc_incidents import build_noc_incidents
from app.services.shared_helpers import utcnow_naive


class _Adapter:
    def __init__(self) -> None:
        self.service_calls = 0
        self.awg2_calls = 0

    def get_openvpn_status_snapshot(self):
        return [], "log"

    def parse_wireguard_status(self):
        return []

    def get_service_status(self):
        self.service_calls += 1
        return [
            SimpleNamespace(name="openvpn", status="active", active=True),
            SimpleNamespace(name="wireguard", status="inactive", active=False),
        ]

    def get_server_ip(self):
        return "203.0.113.10"

    def get_awg2_monitoring(self):
        self.awg2_calls += 1
        return {}


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.expire_on_commit = False
    yield session
    session.close()
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_cache():
    with node_remote_cache._lock:
        node_remote_cache._overview_cache.clear()
    yield
    with node_remote_cache._lock:
        node_remote_cache._overview_cache.clear()


def test_incidents_reuse_overview_cache(db, monkeypatch):
    db.add(Node(id=1, name="node-a", host="h1", is_local=True, status=NodeStatus.online))
    db.commit()
    adapter = _Adapter()
    monkeypatch.setattr(monitoring_overview, "get_adapter_for_node", lambda node: adapter)
    monkeypatch.setattr(monitoring_overview, "is_awg2_enabled", lambda db: True)
    monkeypatch.setattr(monitoring_overview, "fetch_awg2_peers_for_adapter", lambda adapter: [])
    monkeypatch.setattr(
        monitoring_overview, "extract_cidr_routes_count", lambda adapter, node_id: None
    )

    first = build_noc_incidents(db)
    calls_after_first = (adapter.service_calls, adapter.awg2_calls)
    second = build_noc_incidents(db)

    assert (adapter.service_calls, adapter.awg2_calls) == calls_after_first
    assert [item.id for item in second.items] == [item.id for item in first.items]
    assert "service_down:1:wireguard" in {item.id for item in first.items}


def test_alert_rule_incident_links_to_settings_monitoring_section(db, monkeypatch):
    db.add(Node(id=1, name="node-a", host="h1", is_local=True, status=NodeStatus.online))
    db.add(
        AlertRule(
            id=7,
            name="Много клиентов",
            metric=AlertRuleMetric.ovpn_online_total,
            operator=AlertRuleOperator.gt,
            threshold=5,
            last_triggered_at=utcnow_naive(),
        )
    )
    db.commit()
    adapter = _Adapter()
    monkeypatch.setattr(monitoring_overview, "get_adapter_for_node", lambda node: adapter)
    monkeypatch.setattr(monitoring_overview, "is_awg2_enabled", lambda db: True)
    monkeypatch.setattr(monitoring_overview, "fetch_awg2_peers_for_adapter", lambda adapter: [])
    monkeypatch.setattr(
        monitoring_overview, "extract_cidr_routes_count", lambda adapter, node_id: None
    )

    items = {item.id: item for item in build_noc_incidents(db).items}

    # SettingsPage читает раздел из /settings/:section?, а не из query-параметра.
    assert items["alert:7"].href == "/settings/monitoring"


def test_incidents_tell_ongoing_from_finished_and_keep_the_start_time(db, monkeypatch):
    now = utcnow_naive()
    db.add(
        Node(
            id=1,
            name="node-a",
            host="h1",
            is_local=True,
            status=NodeStatus.offline,
            node_metadata=json.dumps({"offline_since": (now - timedelta(days=3)).isoformat() + "+00:00"}),
        )
    )
    for rule_id, active_since in ((1, now - timedelta(hours=5)), (2, None)):
        db.add(
            AlertRule(
                id=rule_id,
                name=f"r{rule_id}",
                metric=AlertRuleMetric.nodes_offline,
                operator=AlertRuleOperator.gt,
                threshold=0,
                last_triggered_at=now - timedelta(hours=1),
                active_since=active_since,
            )
        )
    db.commit()
    monkeypatch.setattr(noc_incidents, "_collect_nodes_monitoring_data", lambda db: [])

    items = {item.id: item for item in build_noc_incidents(db).items}

    assert items["node_offline:1"].at == now - timedelta(days=3)
    assert (items["alert:1"].resolved, items["alert:1"].severity) == (False, "danger")
    assert items["alert:1"].at == now - timedelta(hours=5)
    assert (items["alert:2"].resolved, items["alert:2"].severity) == (True, "info")
