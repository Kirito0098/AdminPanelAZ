"""`/traffic/chart` buckets in SQL and keeps its response byte-identical."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Node, UserTrafficSample
from app.services.chart_timezone import (
    local_bucket_start_as_utc_iso,
    naive_utc_to_local,
)
from app.services.traffic import chart
from app.services.traffic.period import chart_bucket_for_window, resolve_traffic_period

PROTOCOLS = ("openvpn-udp", "openvpn-tcp", "wireguard", "amneziawg2")
NETWORKS = ("vpn", "antizapret")


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    node = Node(
        name="n1",
        host="10.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        is_local=True,
        node_metadata="{}",
    )
    session.add(node)
    session.commit()
    session.refresh(node)
    return session, engine, node.id


def _sample(node_id, at, protocol, network, rx, tx):
    return UserTrafficSample(
        node_id=node_id,
        common_name="Alice",
        network_type=network,
        protocol_type=protocol,
        delta_received=rx,
        delta_sent=tx,
        created_at=at,
    )


def _reference_chart(rows, bucket, protocol_filter, tz_name, retention_days):
    grouped: dict = {}
    for item in rows:
        dt = item.created_at
        if not dt:
            continue
        local_dt = naive_utc_to_local(dt, tz_name)
        if bucket == "minute5":
            minute = (local_dt.minute // 5) * 5
            key = local_dt.strftime("%Y-%m-%d %H") + f":{minute:02d}"
            label = local_dt.strftime("%H") + f":{minute:02d}"
        elif bucket == "hour":
            key = local_dt.strftime("%Y-%m-%d %H")
            label = local_dt.strftime("%d.%m %H:00")
        elif bucket == "day":
            key = local_dt.strftime("%Y-%m-%d")
            label = local_dt.strftime("%d.%m")
        else:
            key = local_dt.strftime("%Y-%m")
            label = local_dt.strftime("%Y-%m")

        total_delta = int(item.delta_received or 0) + int(item.delta_sent or 0)
        net = "antizapret" if item.network_type == "antizapret" else "vpn"
        protocol = (item.protocol_type or "openvpn").strip().lower()
        if protocol.startswith("openvpn"):
            protocol = "openvpn"
        elif protocol not in ("wireguard", "amneziawg2"):
            protocol = "openvpn"
        if protocol_filter != "all" and protocol != protocol_filter:
            continue

        entry = grouped.setdefault(
            key, {"vpn": 0, "antizapret": 0, "openvpn": 0, "wireguard": 0, "amneziawg2": 0}
        )
        entry["label"] = label
        entry.setdefault("timestamp", local_bucket_start_as_utc_iso(local_dt, bucket))
        entry[net] += total_delta
        entry[protocol] += total_delta

    keys = sorted(grouped)
    vpn = [int(grouped[k].get("vpn", 0)) for k in keys]
    antizapret = [int(grouped[k].get("antizapret", 0)) for k in keys]
    return {
        "labels": [grouped[k].get("label", k) for k in keys],
        "timestamps": [grouped[k].get("timestamp") for k in keys],
        "vpn_bytes": vpn,
        "antizapret_bytes": antizapret,
        "openvpn_bytes": [int(grouped[k].get("openvpn", 0)) for k in keys],
        "wireguard_bytes": [int(grouped[k].get("wireguard", 0)) for k in keys],
        "amneziawg2_bytes": [int(grouped[k].get("amneziawg2", 0)) for k in keys],
        "total_vpn": sum(vpn),
        "total_antizapret": sum(antizapret),
        "total": sum(vpn) + sum(antizapret),
        "retention_days": retention_days,
    }


def _capture_sql(engine):
    captured: list[tuple[str, dict]] = []

    def _listen(_conn, _cursor, statement, parameters, _context, _many):
        captured.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", _listen)
    return captured, _listen


def _rows_returned(engine, statement, parameters):
    with engine.connect() as conn:
        return conn.exec_driver_sql(f"SELECT COUNT(*) FROM ({statement})", parameters).scalar()


def _aggregate_statements(captured):
    return [item for item in captured if "group by" in item[0].lower()]


@pytest.mark.parametrize("tz_name", ["UTC", "Europe/Berlin", "Asia/Kathmandu", "Australia/Lord_Howe"])
@pytest.mark.parametrize("protocol_filter", ["all", "openvpn", "wireguard", "amneziawg2"])
def test_chart_matches_raw_bucketing(tz_name, protocol_filter):
    session, engine, node_id = _session()
    window = resolve_traffic_period(
        period=None,
        from_s="2026-03-28",
        to_s="2026-03-30",
        retention_days=90,
        tz_name=tz_name,
        now=datetime(2026, 4, 1),
    )
    bucket = chart_bucket_for_window(window)
    start = window.since_utc
    stop = window.until_utc
    rows = []
    current = start
    index = 0
    while current < stop:
        rows.append(_sample(node_id, current, PROTOCOLS[index % 4], NETWORKS[index % 2], 100 + index, 10))
        current += timedelta(minutes=30)
        index += 1
    session.add_all(rows)
    session.commit()

    result = chart.fetch_traffic_chart(
        session,
        [node_id],
        "Alice",
        "7d",
        protocol_filter,
        tz_name=tz_name,
        period_window=window,
    )

    expected = _reference_chart(rows, bucket, protocol_filter, tz_name, 90)
    for key, value in expected.items():
        assert result[key] == value, (tz_name, protocol_filter, key)
    assert result["bucket"] == bucket
    assert result["range"] == "custom"
    assert result["timezone"] == tz_name
    assert result["client"] == "Alice"


def test_chart_sql_aggregation_matches_raw_sums():
    session, engine, node_id = _session()
    now = datetime.utcnow()
    rows = []
    current = now - timedelta(days=28)
    index = 0
    while current < now - timedelta(hours=1):
        rows.append(_sample(node_id, current, PROTOCOLS[index % 4], NETWORKS[index % 2], 7, 3))
        current += timedelta(minutes=4)
        index += 1
    session.add_all(rows)
    session.commit()

    captured, listener = _capture_sql(engine)
    try:
        result = chart.fetch_traffic_chart(
            session, [node_id], "Alice", "30d", tz_name="UTC", period_window=None
        )
    finally:
        event.remove(engine, "before_cursor_execute", listener)

    expected = _reference_chart(rows, "day", "all", "UTC", 90)
    for key, value in expected.items():
        assert result[key] == value, key

    aggregate = _aggregate_statements(captured)
    assert aggregate
    lifted = sum(_rows_returned(engine, statement, parameters) for statement, parameters in aggregate)
    local_days = {row.created_at.strftime("%Y-%m-%d") for row in rows}
    assert lifted <= len(local_days) * 3, (lifted, len(local_days))


def test_chart_protocol_filter_is_pushed_to_sql():
    session, engine, node_id = _session()
    now = datetime.utcnow()
    rows = []
    for index in range(120):
        at = now - timedelta(minutes=index * 10)
        rows.append(_sample(node_id, at, PROTOCOLS[index % 4], NETWORKS[index % 2], 5, 5))
    session.add_all(rows)
    session.commit()

    captured, listener = _capture_sql(engine)
    try:
        result = chart.fetch_traffic_chart(
            session, [node_id], "Alice", "1d", protocol_filter="wireguard", tz_name="UTC"
        )
    finally:
        event.remove(engine, "before_cursor_execute", listener)

    expected = _reference_chart(rows, "hour", "wireguard", "UTC", 90)
    for key, value in expected.items():
        assert result[key] == value, key
    aggregate = _aggregate_statements(captured)
    assert aggregate
    _statement, parameters = aggregate[-1]
    assert "wireguard" in str(parameters)


def test_chart_minute5_keeps_raw_path():
    session, engine, node_id = _session()
    now = datetime.utcnow()
    rows = []
    for index in range(60):
        at = now - timedelta(minutes=index)
        rows.append(_sample(node_id, at, PROTOCOLS[index % 4], NETWORKS[index % 2], 2, 1))
    session.add_all(rows)
    session.commit()

    captured, listener = _capture_sql(engine)
    try:
        result = chart.fetch_traffic_chart(
            session, [node_id], "Alice", "1h", tz_name="UTC", period_window=None
        )
    finally:
        event.remove(engine, "before_cursor_execute", listener)

    expected = _reference_chart(rows, "minute5", "all", "UTC", 90)
    for key, value in expected.items():
        assert result[key] == value, key
    assert result["bucket"] == "minute5"
    statement, _parameters = captured[-1]
    assert "group by" not in statement.lower()


def test_berlin_dst_local_day_boundaries():
    session, _engine, node_id = _session()
    window = resolve_traffic_period(
        period=None,
        from_s="2026-03-28",
        to_s="2026-03-30",
        retention_days=90,
        tz_name="Europe/Berlin",
        now=datetime(2026, 4, 1),
    )
    rows = [
        _sample(node_id, datetime(2026, 3, 28, 12), "openvpn-udp", "vpn", 100, 0),
        _sample(node_id, datetime(2026, 3, 29, 12), "openvpn-udp", "vpn", 200, 0),
        _sample(node_id, datetime(2026, 3, 30, 12), "openvpn-udp", "vpn", 400, 0),
    ]
    session.add_all(rows)
    session.commit()

    result = chart.fetch_traffic_chart(
        session, [node_id], "Alice", "7d", tz_name="Europe/Berlin", period_window=window
    )

    assert result["labels"] == ["28.03", "29.03", "30.03"]
    assert result["timestamps"] == [
        "2026-03-27T23:00:00Z",
        "2026-03-28T23:00:00Z",
        "2026-03-29T22:00:00Z",
    ]
    assert result["vpn_bytes"] == [100, 200, 400]
    assert result["total"] == 700
