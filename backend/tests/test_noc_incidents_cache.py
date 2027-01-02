from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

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


def test_service_episode_tracks_remote_unit_only_on_confirmed_observations(db, monkeypatch):
    from app.services.monitoring_journal import ticket_details

    nodes = [Node(id=i, name=f"node-{i}", host=f"h{i}", is_local=i == 1, status=NodeStatus.online) for i in (1, 2)]
    db.add_all(nodes)
    db.commit()
    unit = SimpleNamespace(name="wg-quick@vpn", active=False, status="failed")
    payload = dict(node=nodes[1], services=[unit], ovpn_clients=[], wireguard_peers=[], error=None)
    monkeypatch.setattr(noc_incidents, "_collect_nodes_monitoring_data", lambda db: [payload])
    monkeypatch.setattr(noc_incidents, "get_cached_monitoring_overview", lambda key, ttl, fn, **kw: (fn(), False))
    key = "service_down:2:wg-quick@vpn"
    ticket = build_noc_incidents(db).tickets[key]
    assert parse_qs(urlsplit(ticket.href).query) == {"tab": ["services"], "node": ["2"], "service": [unit.name]}
    unit.status = "unknown"
    assert key not in build_noc_incidents(db).tickets
    unit.active, unit.status = True, "active"
    payload["error"] = "timeout"
    build_noc_incidents(db)
    payload["error"] = None
    payload["services"] = []
    build_noc_incidents(db)
    assert ticket_details(db, ticket.id).resolved_at is None
    payload["services"] = [unit]
    build_noc_incidents(db)
    assert ticket_details(db, ticket.id).resolved_at is not None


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


def test_incident_assignment_review_recovery_and_version_conflict(db):
    from fastapi import HTTPException
    from app.models import User, UserRole
    from app.schemas import NocIncidentItem
    from app.services.monitoring_journal import TicketChange, change_ticket, journal, reconcile, ticket_details

    admin = User(username="operator", role=UserRole.admin, password_hash="disabled")
    db.add(admin)
    db.commit()
    now = utcnow_naive()
    item = NocIncidentItem(id="client_ips:1:openvpn:c", kind="client_ips", severity="warning", title="Тест")
    first = reconcile(db, [item], set(), now, 1).tickets[item.id]
    claim = TicketChange(version=first.version, action="claim")
    row = change_ticket(db, first.id, claim, admin)
    assert row.assignee == admin.username
    with pytest.raises(HTTPException) as stale:
        change_ticket(db, first.id, claim, admin)
    assert stale.value.status_code == 409
    row = change_ticket(db, row.id, TicketChange(version=row.version, action="review"), admin)
    assert row.reviewed and not row.resolved_at
    assert journal(db, "тест", "assigned", 0).total == 1
    reconcile(db, [], set(), now, 1)
    assert ticket_details(db, first.id).resolved_at is None
    reconcile(db, [], {item.id}, now, 1)
    assert ticket_details(db, first.id).resolved_at == now
    second = reconcile(db, [item], set(), now, 1).tickets[item.id]
    assert second.id != first.id and not second.reviewed and not second.assignee
    assert len(ticket_details(db, first.id).history) == 4


def test_concurrent_admin_comments_require_refresh_and_explicit_retry(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import event

    from app.models import User, UserRole
    from app.routers import monitoring
    from app.services.monitoring_journal import Incident

    engine = create_engine(f"sqlite:///{tmp_path / 'journal.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False)
    with sessions.begin() as db:
        db.add_all(User(username=name, role=UserRole.admin, password_hash="disabled") for name in ("alpha", "beta"))
        db.add(Incident(id=1, signal="test", kind="node_offline", title="test", opened_at=utcnow_naive()))

    def get_db():
        with sessions() as db:
            yield db

    def client(name):
        app = FastAPI()
        app.include_router(monitoring.router)
        app.dependency_overrides[monitoring.get_db] = get_db
        with sessions() as db:
            admin = db.query(User).filter_by(username=name).one()
        app.dependency_overrides[monitoring.require_admin] = lambda: admin
        return TestClient(app)

    # Both transactions pass the initial version check before either writes.
    ready = Barrier(2, timeout=10)

    def before_flush(session, *_):
        ready.wait()

    path = "/monitoring/incidents/1"
    with client("alpha") as a, client("beta") as b, ThreadPoolExecutor(2) as pool:
        clients = {"alpha": a, "beta": b}
        drafts = {
            name: dict(version=c.get(path).json()["version"], action="comment", text=f"draft:{name}")
            for name, c in clients.items()
        }
        event.listen(sessions, "before_flush", before_flush)
        pending = {name: pool.submit(c.patch, path, json=drafts[name]) for name, c in clients.items()}
        codes = {name: future.result().status_code for name, future in pending.items()}
        event.remove(sessions, "before_flush", before_flush)
        assert sorted(codes.values()) == [200, 409]
        loser, winner = sorted(codes, key=codes.get, reverse=True)
        retry = clients[loser]
        assert retry.patch(path, json=drafts[loser]).status_code == 409
        current = retry.get(path).json()
        assert [e["actor"] for e in current["history"]] == [winner]
        result = retry.patch(path, json={**drafts[loser], "version": current["version"]})
        assert result.status_code == 200
        final = clients[winner].get(path).json()
        assert final["version"] == drafts[winner]["version"] + 2
        assert [e["actor"] for e in final["history"]] == [loser, winner]
        assert all(e["message"].endswith(drafts[e["actor"]]["text"]) for e in final["history"])
    engine.dispose()


def test_signal_thresholds_do_not_mix_protocols_or_ports(db):
    from app.models import TrafficSessionState, UserTrafficSample
    from app.services.monitoring_journal import client_signals

    now = utcnow_naive()
    node = Node(id=1, name="node-a", host="h1", is_local=True, status=NodeStatus.online)
    db.add(node)
    for i, address in enumerate(["192.0.2.1:12", "192.0.2.1:13", "192.0.2.2:14", "192.0.2.3:15"]):
        db.add(TrafficSessionState(
            node_id=1, session_key=str(i), common_name="x", real_address=address,
            profile="vpn-udp" if i < 3 else "vpn-wg", last_seen_at=now,
        ))
    for protocol in ("openvpn", "wireguard"):
        db.add(UserTrafficSample(
            node_id=1, protocol_type=protocol, common_name="x", delta_sent=256 * 1024**2, created_at=now,
        ))
    db.commit()
    assert not client_signals(db, now, [node])[0]
    db.add(TrafficSessionState(
        node_id=1, session_key="extra", common_name="x", profile="vpn-udp",
        real_address="192.0.2.3:16", last_seen_at=now,
    ))
    db.add(UserTrafficSample(
        node_id=1, protocol_type="openvpn", common_name="x", delta_sent=256 * 1024**2, created_at=now,
    ))
    db.commit()
    items, _ = client_signals(db, now, [node])
    assert {item.id for item in items} == {"client_volume:1:openvpn:x", "client_ips:1:openvpn:x"}
