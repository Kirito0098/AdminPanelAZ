"""«Детали клиента»: ограничение источников, счётчики урезания и best-effort гео."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import TrafficSessionState
from app.services.traffic import sessions


def _session():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _add_session(
    db,
    *,
    session_key: str,
    real_address: str | None,
    common_name: str = "client",
    node_id: int = 1,
    virtual_address: str | None = "10.8.0.2",
    received: int = 100,
    sent: int = 50,
    is_active: bool = False,
    last_seen_at: datetime | None = None,
):
    naive_now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(
        TrafficSessionState(
            node_id=node_id,
            session_key=session_key,
            common_name=common_name,
            real_address=real_address,
            virtual_address=virtual_address,
            last_bytes_received=received,
            last_bytes_sent=sent,
            is_active=is_active,
            last_seen_at=last_seen_at or naive_now,
        )
    )


def test_sources_are_capped_and_truncation_is_counted(monkeypatch):
    db = _session()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for i in range(150):
        _add_session(
            db,
            session_key=f"k{i}",
            real_address=f"udp4:203.0.113.{i}:{5000 + i}",
            last_seen_at=now - timedelta(minutes=i),
        )
    db.commit()

    calls: list[list[str]] = []
    kwargs_seen: list[dict] = []

    def fake_lookup(ips, **kwargs):
        calls.append(list(ips))
        kwargs_seen.append(kwargs)
        return {}

    monkeypatch.setattr(sessions, "lookup_ips_geo", fake_lookup)

    result = sessions.fetch_client_sessions(db, [1], "client")

    assert result["sources_total"] == 150
    assert result["sources_truncated"] == 50
    assert len(result["by_source"]) == 100
    assert result["unique_sources"] == 150
    assert result["total_sessions"] == 150
    assert result["recent_sessions"] == []
    # Новейший источник идёт первым.
    assert result["by_source"][0]["client_ip"] == "203.0.113.0"
    # Гео получает только отдаваемые строки и не ходит в сеть по умолчанию.
    assert len(calls) == 1
    assert len(calls[0]) <= 100
    assert kwargs_seen[0].get("allow_network") is False
    db.close()


def test_ports_of_one_ip_merge_into_a_single_source(monkeypatch):
    db = _session()
    monkeypatch.setattr(sessions, "lookup_ips_geo", lambda ips, **kw: {})
    _add_session(db, session_key="a", real_address="udp4:198.51.100.7:1111", received=10, sent=5)
    _add_session(db, session_key="b", real_address="udp4:198.51.100.7:2222", received=30, sent=15)
    db.commit()

    result = sessions.fetch_client_sessions(db, 1, "client")

    assert result["sources_total"] == 1
    assert result["sources_truncated"] == 0
    assert len(result["by_source"]) == 1
    source = result["by_source"][0]
    assert source["client_ip"] == "198.51.100.7"
    assert source["sessions_count"] == 2
    assert source["total_bytes"] == 60
    assert result["total_sessions"] == 2
    db.close()


def test_missing_real_address_groups_into_one_source(monkeypatch):
    db = _session()
    monkeypatch.setattr(sessions, "lookup_ips_geo", lambda ips, **kw: {})
    _add_session(db, session_key="a", real_address=None)
    _add_session(db, session_key="b", real_address=None)
    db.commit()

    result = sessions.fetch_client_sessions(db, [1], "client")

    assert result["sources_total"] == 1
    assert result["by_source"][0]["client_ip"]
    assert result["by_source"][0]["sessions_count"] == 2
    db.close()


def test_empty_scope_returns_empty_payload(monkeypatch):
    db = _session()
    called = []
    monkeypatch.setattr(sessions, "lookup_ips_geo", lambda ips, **kw: called.append(ips) or {})

    result = sessions.fetch_client_sessions(db, [1, 2], "nobody")

    assert result["total_sessions"] == 0
    assert result["sources_total"] == 0
    assert result["sources_truncated"] == 0
    assert result["by_source"] == []
    assert result["recent_sessions"] == []
    assert called == []
    db.close()


def test_ha_scope_reports_node_breakdown(monkeypatch):
    db = _session()
    monkeypatch.setattr(sessions, "lookup_ips_geo", lambda ips, **kw: {})
    _add_session(db, session_key="a", real_address="udp4:198.51.100.1:1", node_id=1, received=100)
    _add_session(db, session_key="b", real_address="udp4:198.51.100.2:2", node_id=2, received=400)
    db.commit()

    result = sessions.fetch_client_sessions(db, [1, 2], "client", node_names={1: "primary", 2: "replica"})

    assert result["ha_aggregated"] is True
    assert result["nodes"] == [
        {"node_id": 2, "node_name": "replica", "sessions_count": 1, "total_bytes": 450, "is_active": False},
        {"node_id": 1, "node_name": "primary", "sessions_count": 1, "total_bytes": 150, "is_active": False},
    ]
    db.close()


@pytest.mark.parametrize("client", ["", "   "])
def test_blank_client_is_rejected(monkeypatch, client):
    db = _session()
    monkeypatch.setattr(sessions, "lookup_ips_geo", lambda ips, **kw: {})
    assert sessions.fetch_client_sessions(db, [1], client) == {"error": "client is required"}
    db.close()


def test_session_breakdown_filters_profile_protocol():
    with _session() as db:
        _add_session(db, session_key="a", real_address="192.0.2.1:1")
        _add_session(db, session_key="b", real_address="192.0.2.2:2")
        db.flush()
        db.query(TrafficSessionState).filter_by(session_key="b").one().profile = "vpn-wg"
        db.commit()
        result = sessions.fetch_client_sessions(db, 1, "client", protocol="wireguard")
        assert result["total_sessions"] == 1
        assert result["by_source"][0]["client_ip"] == "192.0.2.2"
