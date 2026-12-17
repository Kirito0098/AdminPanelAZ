"""Settings audit 2.27.2 medium backend fixes: admin audit log and AWG 2.0 metrics."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import (
    Node,
    NodeStatus,
    TrafficSessionState,
    User,
    UserActionLog,
    UserMessage,
    UserRole,
)
from app.routers import maintenance as maintenance_router
from app.routers import security as security_router
from app.services import alert_rules as alert_rules_service
from app.services import noc_report, security_operations

ADMIN = SimpleNamespace(id=42, username="audit-admin", role=UserRole.admin)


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


def _client(db, router):
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: ADMIN
    return TestClient(app)


def _node(db, name: str = "node-a") -> Node:
    node = Node(
        name=name,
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


def _session(
    db,
    node_id: int,
    name: str,
    profile: str,
    *,
    connected_since_ts: int = 0,
    last_seen_at: datetime | None = None,
) -> None:
    db.add(
        TrafficSessionState(
            node_id=node_id,
            session_key=f"{profile}|{name}",
            profile=profile,
            common_name=name,
            connected_since_ts=connected_since_ts,
            is_active=True,
            last_seen_at=last_seen_at,
        )
    )
    db.commit()


def test_clear_scanner_bans_logs_count_and_actor(db, monkeypatch):
    monkeypatch.setattr(
        security_operations.ip_restriction_service,
        "clear_all_bans",
        lambda: 2,
    )
    client = _client(db, security_router.router)

    response = client.post("/api/security/scanner-bans/clear")

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Все баны сканеров сняты"
    rows = (
        db.query(UserActionLog)
        .filter(UserActionLog.action == "settings_security_clear_bans")
        .all()
    )
    assert len(rows) == 1, [row.action for row in db.query(UserActionLog).all()]
    assert rows[0].user_id == ADMIN.id
    assert rows[0].username == ADMIN.username
    assert "cleared=2" in (rows[0].details or "")


def test_purge_chat_attachments_logs_cleared_messages(db):
    user = User(username="client", password_hash="x", role=UserRole.user)
    db.add(user)
    db.commit()
    db.refresh(user)
    db.add_all(
        [
            UserMessage(
                user_id=user.id,
                direction="in",
                text="чек",
                attachment_file_id="file-1",
            ),
            UserMessage(
                user_id=user.id,
                direction="out",
                text="ответ",
                attachment_file_id="file-2",
            ),
            UserMessage(user_id=user.id, direction="in", text="без фото"),
        ]
    )
    db.commit()
    client = _client(db, maintenance_router.router)

    response = client.post("/api/maintenance/chat-attachments/purge")

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Удалено фото из переписок: 2"
    db.expire_all()
    assert (
        db.query(UserMessage).filter(UserMessage.attachment_file_id.isnot(None)).count() == 0
    )
    rows = (
        db.query(UserActionLog)
        .filter(UserActionLog.action == "settings_chat_attachments_purge")
        .all()
    )
    assert len(rows) == 1, [row.action for row in db.query(UserActionLog).all()]
    assert rows[0].username == ADMIN.username
    assert "messages=2" in (rows[0].details or "")


def test_alert_rule_session_counts_exclude_awg2_from_openvpn(db):
    node = _node(db)
    _session(db, node.id, "ovpn-1", "antizapret-udp")
    _session(db, node.id, "wg-1", "antizapret-wg")
    _session(db, node.id, "wg-2", "vpn-wg")
    _session(db, node.id, "awg2-1", "antizapret-awg2")
    _session(db, node.id, "awg2-2", "vpn-awg2")

    assert alert_rules_service._session_counts(db) == (1, 2)


def test_noc_summary_excludes_awg2_from_openvpn_and_wireguard(db, monkeypatch):
    monkeypatch.setattr(noc_report, "is_awg2_enabled", lambda _db: False)
    node = _node(db)
    _session(db, node.id, "ovpn-1", "antizapret-udp")
    _session(db, node.id, "wg-1", "antizapret-wg")
    _session(db, node.id, "awg2-1", "antizapret-awg2")

    summary = noc_report.build_noc_summary(db)

    assert summary["total_openvpn"] == 1
    assert summary["total_wireguard"] == 1
    node_line = next(item for item in summary["nodes"] if item["node_id"] == node.id)
    assert node_line["openvpn"] == 1
    assert node_line["wireguard"] == 1


def test_noc_period_session_stats_exclude_awg2(db):
    node = _node(db)
    until = datetime(2026, 1, 1, 12, 0, 0)
    since = until - timedelta(minutes=1)
    connected_ts = int((since - timedelta(minutes=5)).replace(tzinfo=timezone.utc).timestamp())
    _session(db, node.id, "ovpn-1", "antizapret-udp", connected_since_ts=connected_ts)
    _session(
        db,
        node.id,
        "wg-1",
        "antizapret-wg",
        last_seen_at=until - timedelta(seconds=10),
    )
    _session(
        db,
        node.id,
        "awg2-1",
        "antizapret-awg2",
        last_seen_at=until - timedelta(seconds=30),
    )

    stats_by_node, fleet_peaks = noc_report._session_stats_by_node(
        db, since=since, until=until
    )

    assert stats_by_node[node.id]["openvpn"] == 1.0
    assert stats_by_node[node.id]["wireguard"] == 1.0
    assert fleet_peaks["openvpn_peak"] == 1
