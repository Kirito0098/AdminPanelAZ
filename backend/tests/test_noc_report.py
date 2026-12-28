"""AWG 2.0 sessions must not be counted as OpenVPN/WireGuard in alert rules and the NOC report."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import ConnectionCountSample, Node, NodeStatus, TrafficSessionState
from app.services import alert_rules as alert_rules_service
from app.services import noc_report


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
) -> None:
    db.add(
        TrafficSessionState(
            node_id=node_id,
            session_key=f"{profile}|{name}",
            profile=profile,
            common_name=name,
            is_active=True,
        )
    )
    db.commit()


def test_alert_rule_session_counts_exclude_awg2_from_openvpn(db):
    node = _node(db)
    _session(db, node.id, "ovpn-1", "antizapret-udp")
    _session(db, node.id, "wg-1", "antizapret-wg")
    _session(db, node.id, "wg-2", "vpn-wg")
    _session(db, node.id, "awg2-1", "antizapret-awg2")
    _session(db, node.id, "awg2-2", "vpn-awg2")

    assert alert_rules_service._session_counts(db) == {"openvpn": 1, "wireguard": 2, "amneziawg2": 2}


def test_noc_connections_come_from_the_history_and_are_unknown_without_it(db, monkeypatch):
    monkeypatch.setattr(noc_report, "is_awg2_enabled", lambda _db: True)
    first, second = _node(db), _node(db, "node-b")
    until = datetime(2026, 1, 1, 12, 0, 0)
    window = {"since": until - timedelta(days=1), "until": until}

    empty = noc_report.build_noc_report_data(db, period="daily", **window)["summary"]
    for minute, node, counts in ((1, first, (4, 1, 0)), (1, second, (2, 0, 3)), (2, first, (0, 3, 0)), (2, second, (2, 0, 3))):
        db.add(
            ConnectionCountSample(
                node_id=node.id,
                openvpn_count=counts[0],
                wireguard_count=counts[1],
                amneziawg2_count=counts[2],
                created_at=until - timedelta(minutes=minute),
            )
        )
    db.commit()
    summary = noc_report.build_noc_report_data(db, period="daily", **window)["summary"]

    assert empty["total_openvpn"] is None
    assert [summary[f"total_{name}"] for name in ("openvpn", "wireguard", "amneziawg2")] == [4.0, 2.0, 3.0]
    assert summary["total_openvpn_peak"] == 6
    assert [node["wireguard_peak"] for node in summary["nodes"]] == [3, 0]


class _Scheduler:
    """Runs ticks for one admin with a 09:00 UTC report."""

    def __init__(self, monkeypatch, *, weekly: bool = False):
        from types import SimpleNamespace

        from app.services import noc_report_scheduler as scheduler

        self.store: dict[str, str] = {}
        self.sent: list[tuple[str, str]] = []
        self.online = True
        self.tick_fn = scheduler.process_user_noc_tick
        self.user = SimpleNamespace(
            id=1,
            noc_daily_time=None if weekly else "09:00",
            noc_weekly_dow="1" if weekly else None,
            noc_weekly_time="09:00" if weekly else None,
        )
        self.settings = SimpleNamespace(
            noc_report_daily_cron="", noc_report_weekly_cron="", noc_report_weekly_image_enabled=False
        )
        monkeypatch.setattr(scheduler, "_last_attempts", {})
        monkeypatch.setattr("app.services.noc_schedule.effective_user_timezone", lambda _user: "UTC")
        monkeypatch.setattr(scheduler, "_get_setting", lambda _db, key, default="": self.store.get(key, default))
        monkeypatch.setattr(scheduler, "_set_setting", lambda _db, key, value, commit=False: self.store.update({key: value}))
        monkeypatch.setattr(scheduler, "send_noc_report", self._send)

    def _send(self, _db, *, period, recipients):
        self.sent.append((period, self.now.strftime("%H:%M")))
        return {"status": "sent", "sent": int(self.online)}

    def tick(self, *clock: int, day: int = 7) -> None:
        self.now = datetime(2026, 12, day, *clock, tzinfo=timezone.utc)
        self.tick_fn(None, self.user, now=self.now, settings=self.settings)


@pytest.mark.parametrize("weekly", [False, True])
def test_noc_report_missed_at_its_minute_is_sent_once_later(monkeypatch, weekly):
    # 7 December 2026 is a Monday.
    run = _Scheduler(monkeypatch, weekly=weekly)
    run.tick(8, 59, 59)
    run.tick(9, 1, 0)
    run.tick(9, 2, 0)
    run.tick(11, 0, 0)

    assert run.sent == [("weekly" if weekly else "daily", "09:01")]


def test_noc_report_retries_with_a_pause_until_delivered(monkeypatch):
    run = _Scheduler(monkeypatch)
    run.online = False
    for minute in range(0, 15):
        run.tick(9, minute, 0)
    run.online = True
    for minute in range(15, 40):
        run.tick(9, minute, 0)

    assert run.sent == [("daily", "09:00"), ("daily", "09:10"), ("daily", "09:20")]


def test_noc_report_is_not_sent_hours_late(monkeypatch):
    run = _Scheduler(monkeypatch)
    run.tick(12, 1, 0)

    assert run.sent == []


def test_noc_report_env_cron_is_caught_up(monkeypatch):
    run = _Scheduler(monkeypatch)
    run.user.noc_daily_time = None
    run.settings.noc_report_daily_cron = "0 9 * * *"
    run.tick(9, 5, 0)
    run.tick(9, 6, 0)

    assert run.sent == [("daily", "09:05")]
