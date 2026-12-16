"""Свёртка минутных user_traffic_sample старше окна в 15-минутные корзины."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, insert, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import AppSetting, Node, UserTrafficSample
from app.services import retention_worker
from app.services.app_setting_store import _set_setting
from app.services.noc_report import _top_clients, _traffic_by_node_period
from app.services.traffic import chart, rollup

NOW = datetime(2026, 12, 16, 12, 7, 30)
CUTOFF = datetime(2026, 12, 9, 12, 0, 0)
CLIENTS = ("alice", "bob", "carol")
PROTOCOLS = ("openvpn-udp", "wireguard", "amneziawg2")
NETWORKS = ("vpn", "antizapret")


@pytest.fixture(autouse=True)
def _no_batch_pause(monkeypatch):
    monkeypatch.setattr(rollup, "_BATCH_PAUSE_SECONDS", 0)


def _make_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False)()
    for name in ("n1", "n2"):
        db.add(Node(name=name, host="10.0.0.1", port=9100, api_key_hash="", api_key_encrypted="",
                    is_local=name == "n1", node_metadata="{}"))
    db.commit()
    return db


def _seed(db, *, now: datetime = NOW, days: int = 12, seed: int = 7) -> None:
    rng = random.Random(seed)
    node_ids = [row[0] for row in db.execute(select(Node.id)).all()]
    at = now - timedelta(days=days)
    rows = []
    while at <= now:
        for node_id in node_ids:
            for name in rng.sample(CLIENTS, 2):
                rows.append({
                    "node_id": node_id,
                    "common_name": name,
                    "network_type": rng.choice(NETWORKS),
                    "protocol_type": rng.choice(PROTOCOLS),
                    "delta_received": rng.randint(0, 5000),
                    "delta_sent": rng.randint(0, 5000),
                    "created_at": at + timedelta(seconds=rng.randint(0, 59), microseconds=rng.randint(0, 999999)),
                })
        at += timedelta(minutes=1)
    db.execute(insert(UserTrafficSample), rows)
    db.commit()


def _snapshot(db) -> list[tuple]:
    rows = db.execute(
        select(
            UserTrafficSample.node_id, UserTrafficSample.common_name, UserTrafficSample.network_type,
            UserTrafficSample.protocol_type, UserTrafficSample.delta_received, UserTrafficSample.delta_sent,
            UserTrafficSample.created_at,
        ).order_by(
            UserTrafficSample.node_id, UserTrafficSample.common_name, UserTrafficSample.network_type,
            UserTrafficSample.protocol_type, UserTrafficSample.created_at,
        )
    ).all()
    return [tuple(row) for row in rows]


def _window_sums(db, since: datetime, until: datetime) -> dict[tuple, int]:
    total = UserTrafficSample.delta_received + UserTrafficSample.delta_sent
    rows = db.execute(
        select(
            UserTrafficSample.node_id, UserTrafficSample.common_name, UserTrafficSample.network_type,
            UserTrafficSample.protocol_type, func.sum(total),
        )
        .where(UserTrafficSample.created_at >= since, UserTrafficSample.created_at < until)
        .group_by(UserTrafficSample.node_id, UserTrafficSample.common_name,
                  UserTrafficSample.network_type, UserTrafficSample.protocol_type)
    ).all()
    return {tuple(row[:4]): int(row[4]) for row in rows}


ALIGNED_WINDOWS = [
    (datetime(2026, 12, 4, 21, 0), datetime(2026, 12, 5, 21, 0)),
    (datetime(2026, 12, 7, 0, 0), datetime(2026, 12, 8, 0, 0)),
    (datetime(2026, 12, 5, 3, 15), datetime(2026, 12, 5, 3, 30)),
    (datetime(2026, 12, 8, 23, 45), datetime(2026, 12, 9, 12, 0)),
    (datetime(2026, 12, 8, 6, 30), datetime(2026, 12, 12, 18, 45)),
    (datetime(2026, 11, 30, 0, 0), datetime(2026, 12, 17, 0, 0)),
]


def test_rollup_preserves_sums_of_every_aligned_window():
    db = _make_db()
    _seed(db)
    before = [_window_sums(db, since, until) for since, until in ALIGNED_WINDOWS]
    rows_before = db.scalar(select(func.count(UserTrafficSample.id)))

    removed = rollup.rollup_old_samples(db, now=NOW)

    assert removed > 0
    assert db.scalar(select(func.count(UserTrafficSample.id))) == rows_before - removed
    assert [_window_sums(db, since, until) for since, until in ALIGNED_WINDOWS] == before


def test_old_rows_sit_on_bucket_starts_one_row_per_group():
    db = _make_db()
    _seed(db)

    rollup.rollup_old_samples(db, now=NOW)

    old = [row for row in _snapshot(db) if row[6] < CUTOFF]
    assert old
    assert all(row[6].minute % 15 == 0 and row[6].second == 0 and row[6].microsecond == 0 for row in old)
    keys = [row[:4] + (row[6],) for row in old]
    assert len(keys) == len(set(keys))


def test_rows_inside_raw_window_are_untouched():
    db = _make_db()
    _seed(db)
    raw_before = [row for row in _snapshot(db) if row[6] >= CUTOFF]

    rollup.rollup_old_samples(db, now=NOW)

    assert [row for row in _snapshot(db) if row[6] >= CUTOFF] == raw_before


def test_rollup_is_idempotent_and_advances_watermark():
    db = _make_db()
    _seed(db)

    rollup.rollup_old_samples(db, now=NOW)
    first = _snapshot(db)
    removed_again = rollup.rollup_old_samples(db, now=NOW)

    assert removed_again == 0
    assert _snapshot(db) == first
    watermark = db.scalar(select(AppSetting.value).where(AppSetting.key == rollup.WATERMARK_KEY))
    assert datetime.fromisoformat(watermark) == CUTOFF


def test_rolled_range_is_not_reread_on_the_next_run(monkeypatch):
    db = _make_db()
    _seed(db)
    rollup.rollup_old_samples(db, now=NOW)
    spans: list[tuple[datetime, datetime]] = []
    original = rollup._rollup_node_span

    def spy(db_, node_id, start, end):
        spans.append((start, end))
        return original(db_, node_id, start, end)

    monkeypatch.setattr(rollup, "_rollup_node_span", spy)

    rollup.rollup_old_samples(db, now=NOW + timedelta(hours=2))

    assert spans
    assert min(start for start, _ in spans) >= CUTOFF


def test_interrupted_run_resumes_and_matches_uninterrupted_run(monkeypatch):
    clean = _make_db()
    _seed(clean)
    rollup.rollup_old_samples(clean, now=NOW)

    db = _make_db()
    _seed(db)
    sums_before = _window_sums(db, datetime(2026, 11, 1), datetime(2026, 12, 17))
    calls = {"n": 0}

    def pause_after_nine(_seconds):
        calls["n"] += 1
        return calls["n"] < 10

    monkeypatch.setattr(rollup, "sleep_unless_paused", pause_after_nine)
    interrupted_removed = rollup.rollup_old_samples(db, now=NOW)
    assert interrupted_removed > 0
    assert _snapshot(db) != _snapshot(clean)

    monkeypatch.setattr(rollup, "sleep_unless_paused", lambda _seconds: True)
    rollup.rollup_old_samples(db, now=NOW)

    assert _snapshot(db) == _snapshot(clean)
    assert _window_sums(db, datetime(2026, 11, 1), datetime(2026, 12, 17)) == sums_before


def test_late_row_in_rolled_bucket_is_merged_into_it():
    db = _make_db()
    _seed(db)
    rollup.rollup_old_samples(db, now=NOW)
    node_id = db.scalar(select(Node.id).order_by(Node.id))
    bucket = datetime(2026, 12, 5, 10, 30)
    same_group = (
        UserTrafficSample.node_id == node_id,
        UserTrafficSample.common_name == "alice",
        UserTrafficSample.network_type == "vpn",
        UserTrafficSample.protocol_type == "wireguard",
        UserTrafficSample.created_at == bucket,
    )
    total = UserTrafficSample.delta_received + UserTrafficSample.delta_sent
    existing = int(db.scalar(select(func.coalesce(func.sum(total), 0)).where(*same_group)))
    db.add(UserTrafficSample(node_id=node_id, common_name="alice", network_type="vpn", protocol_type="wireguard",
                             delta_received=11, delta_sent=22, created_at=bucket + timedelta(minutes=4)))
    _set_setting(db, rollup.WATERMARK_KEY, datetime(2026, 12, 5).isoformat(), commit=True)

    rollup.rollup_old_samples(db, now=NOW)

    merged = db.scalars(select(UserTrafficSample).where(*same_group)).all()
    assert len(merged) == 1
    assert merged[0].delta_received + merged[0].delta_sent == existing + 33


def test_readers_return_identical_numbers_after_rollup():
    db = _make_db()
    _seed(db)
    node_id = db.scalar(select(Node.id).order_by(Node.id))
    since, until = datetime(2026, 12, 2, 0, 0), datetime(2026, 12, 9, 12, 0)

    def read_all():
        base = db.query(UserTrafficSample).filter(
            UserTrafficSample.node_id.in_([node_id]),
            UserTrafficSample.common_name == "alice",
            UserTrafficSample.created_at >= since,
            UserTrafficSample.created_at < until,
        )
        chart_rows = sorted(
            (row.bucket_key, row.protocol, int(row.vpn_bytes), int(row.antizapret_bytes))
            for row in chart._aggregate_rows(base, "day", "all", "Europe/Moscow")
        )
        return (
            _traffic_by_node_period(db, since=since, until=until),
            _top_clients(db, since=since, until=until, limit=10),
            chart_rows,
        )

    before = read_all()
    rollup.rollup_old_samples(db, now=NOW)

    assert read_all() == before


@pytest.mark.parametrize(("configured", "expected"), [(7, 7), (30, 30), (2, 2), (1, 2), (0, 2)])
def test_raw_window_has_a_two_day_floor(monkeypatch, configured, expected):
    monkeypatch.setattr(rollup, "get_settings", lambda: SimpleNamespace(traffic_sample_raw_days=configured))

    assert rollup.raw_window_days() == expected


def test_retention_worker_purges_expired_rows_then_rolls_up(monkeypatch):
    db = _make_db()
    real_now = datetime.utcnow().replace(microsecond=0)
    # Two rows inside one 15-minute bucket, independent of the current wall-clock minute.
    mid_bucket = (real_now - timedelta(days=20)).replace(minute=0, second=0)
    node_id = db.scalar(select(Node.id).order_by(Node.id))
    db.add_all([
        UserTrafficSample(node_id=node_id, common_name="old", network_type="vpn", protocol_type="wireguard",
                          delta_received=1, delta_sent=1, created_at=real_now - timedelta(days=120)),
        UserTrafficSample(node_id=node_id, common_name="mid", network_type="vpn", protocol_type="wireguard",
                          delta_received=3, delta_sent=4, created_at=mid_bucket + timedelta(minutes=2)),
        UserTrafficSample(node_id=node_id, common_name="mid", network_type="vpn", protocol_type="wireguard",
                          delta_received=5, delta_sent=6, created_at=mid_bucket + timedelta(minutes=1)),
    ])
    db.commit()
    monkeypatch.setattr(retention_worker, "SessionLocal", sessionmaker(bind=db.get_bind(), autoflush=False))

    retention_worker._purge_once()

    names = db.scalars(select(UserTrafficSample.common_name)).all()
    assert names.count("old") == 0
    assert names.count("mid") == 1
    total = db.scalar(select(func.sum(UserTrafficSample.delta_received + UserTrafficSample.delta_sent)))
    assert total == 18
