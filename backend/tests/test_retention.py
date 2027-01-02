from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import TelegramWidget, User, UserAccessRequest, UserRole
from app.services import retention
from app.services import user_access_requests as uar
from app.services.telegram_widgets import access_request as ar
from app.services.telegram_widgets import hub


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _retention_settings(monkeypatch):
    monkeypatch.setattr(
        retention,
        "get_settings",
        lambda: SimpleNamespace(
            retention_batch_size=100,
            traffic_sample_retention_days=90,
            action_log_retention_days=365,
            resource_metrics_retention_days=30,
            panel_resource_metrics_retention_days=30,
            traffic_session_retention_days=30,
            user_messages_retention_days=180,
        ),
    )


def _user(user_id: int, username: str, telegram_id: str, role: UserRole = UserRole.user) -> User:
    return User(
        id=user_id,
        username=username,
        password_hash="x",
        role=role,
        telegram_id=telegram_id,
    )


def _request_row(db, **kwargs) -> UserAccessRequest:
    defaults = {
        "request_type": "new_user",
        "telegram_id": "777",
        "status": "pending",
    }
    row = UserAccessRequest(**{**defaults, **kwargs})
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_retention_expires_requests_and_updates_applicant_cards_outside_tx(db, monkeypatch):
    _retention_settings(monkeypatch)
    stale = _request_row(
        db,
        telegram_id="710",
        created_at=datetime.utcnow() - timedelta(days=uar.PENDING_REQUEST_TTL_DAYS + 1),
    )
    captured: list[int] = []
    in_transaction: list[bool] = []

    def fake_refresh(ids):
        in_transaction.append(db.in_transaction())
        captured.extend(ids)

    monkeypatch.setattr(uar, "refresh_expired_request_cards", fake_refresh)

    counts = retention.run_retention_purge(db)

    assert captured == [stale.id]
    assert in_transaction == [False]
    db.refresh(stale)
    assert stale.status == "expired"
    assert counts["user_access_requests_expired"] == 1


def test_retention_purges_stale_and_orphan_telegram_widgets(db, monkeypatch):
    _retention_settings(monkeypatch)
    monkeypatch.setattr(uar, "refresh_expired_request_cards", lambda ids: None)
    now = datetime.utcnow()
    alive_user = _user(10, "alive", "900")
    db.add(alive_user)
    db.commit()
    old_resolved = _request_row(
        db,
        telegram_id="700",
        status="approved",
        created_at=now - timedelta(days=40),
        reviewed_at=now - timedelta(days=40),
    )
    recent_resolved = _request_row(
        db,
        telegram_id="701",
        status="rejected",
        created_at=now - timedelta(days=2),
        reviewed_at=now - timedelta(days=2),
    )
    pending = _request_row(db, telegram_id="702", status="pending", created_at=now)

    rows = [
        TelegramWidget(
            chat_id="700", message_id=1, telegram_id="700", kind=ar.KIND_ACCESS_REQUEST,
            ref_id=old_resolved.id, last_state='{"s":"approved"}',
        ),
        TelegramWidget(
            chat_id="701", message_id=2, telegram_id="701", kind=ar.KIND_ACCESS_REQUEST,
            ref_id=recent_resolved.id, last_state='{"s":"rejected"}',
        ),
        TelegramWidget(
            chat_id="702", message_id=3, telegram_id="702", kind=ar.KIND_ACCESS_REQUEST,
            ref_id=pending.id, last_state='{"s":"pending"}',
        ),
        TelegramWidget(
            chat_id="703", message_id=4, telegram_id="703", kind=ar.KIND_ACCESS_REQUEST,
            ref_id=99999, last_state='{"s":"pending"}',
        ),
        TelegramWidget(
            chat_id="900", message_id=5, telegram_id="900", kind="portal",
            ref_id=alive_user.id, last_state="{}",
        ),
        TelegramWidget(
            chat_id="901", message_id=6, telegram_id="901", kind="portal",
            ref_id=99998, last_state="{}",
        ),
        TelegramWidget(
            chat_id="777", message_id=7, telegram_id="777", kind=hub.KIND_HUB,
            ref_id=None, last_state='{"v":"menu","r":"guest"}',
        ),
        TelegramWidget(
            chat_id="999", message_id=8, telegram_id="999", kind=hub.KIND_HUB,
            ref_id=None, last_state='{"v":"menu","r":"user"}',
        ),
        TelegramWidget(
            chat_id="900", message_id=9, telegram_id="900", kind=hub.KIND_HUB,
            ref_id=None, last_state='{"v":"menu","r":"user"}',
        ),
        TelegramWidget(
            chat_id="910", message_id=10, telegram_id="910", kind=hub.KIND_HUB,
            ref_id=None, last_state='{"v":"menu","r":"guest"}',
        ),
    ]
    old_stamp = now - timedelta(days=61)
    rows[9].created_at = old_stamp
    rows[9].updated_at = old_stamp
    db.add_all(rows)
    db.commit()
    ids = {row.message_id: row.id for row in rows}

    counts = retention.run_retention_purge(db)

    remaining = {row.message_id for row in db.query(TelegramWidget).all()}
    assert remaining == {2, 3, 5, 7, 9}
    assert counts["telegram_widgets"] == 5
    assert db.get(TelegramWidget, ids[1]) is None
    assert db.get(TelegramWidget, ids[4]) is None
    assert db.get(TelegramWidget, ids[6]) is None
    assert db.get(TelegramWidget, ids[8]) is None
    assert db.get(TelegramWidget, ids[10]) is None


def test_storage_cleanup_rolls_back_changed_selection(db, monkeypatch):
    from fastapi import HTTPException
    from app.models import UserActionLog

    _retention_settings(monkeypatch)
    actor = _user(1, "operator", "7654", UserRole.admin)
    db.add_all([actor, UserActionLog(action="old", created_at=datetime.utcnow() - timedelta(days=400)),
                UserActionLog(action="new")])
    db.commit()
    report = retention.storage_report(db)
    logs = next(group for group in report["groups"] if group["key"] == "actions")
    assert logs["eligible"] == 1
    with pytest.raises(HTTPException) as conflict:
        retention.cleanup_storage(db, {"actions": 1, "nodes": 2}, report["at"], actor)
    assert conflict.value.status_code == 409
    assert db.query(UserActionLog).count() == 2
    assert retention.cleanup_storage(db, {"actions": 1}, report["at"], actor) == 1
    assert {row.action for row in db.query(UserActionLog)} == {"new", "storage_cleanup"}


def test_manual_storage_window_is_scoped_and_not_saved(db, monkeypatch):
    from fastapi import HTTPException
    from app.models import TrafficSessionState, UserActionLog
    from app.schemas import StorageCleanupRequest

    _retention_settings(monkeypatch)
    now = datetime(2026, 12, 31)
    monkeypatch.setattr(retention, "_utcnow", lambda: now)
    actor = _user(1, "operator", "7654", UserRole.admin)
    db.add_all([actor, UserActionLog(action="old", created_at=now - timedelta(days=8)),
                UserActionLog(action="boundary", created_at=now - timedelta(days=7)),
                TrafficSessionState(node_id=1, session_key="active", common_name="x", is_active=True,
                                    last_seen_at=now - timedelta(days=20))])
    db.commit()
    report = retention.storage_report(db)
    assert not any(g["eligible"] for g in report["groups"])
    short = retention.storage_report(db, 7)
    selection = {g["key"]: g["eligible"] for g in short["groups"] if g["eligible"]}
    assert selection == {"actions": 1}
    payload = StorageCleanupRequest(selection=selection, at=short["at"], days_override=7)
    assert retention.manual_cleanup_result(db, payload, actor) == {"removed": 1, "database_delta": None}
    assert retention.get_settings().action_log_retention_days == 365
    with pytest.raises(HTTPException) as conflict:
        retention.manual_cleanup_result(db, payload, actor)
    assert conflict.value.status_code == 409
    assert db.query(UserActionLog).filter_by(action="boundary").count() == 1
    assert db.query(TrafficSessionState).count() == 1


@pytest.mark.parametrize(("free", "forecast"), [(400, 8), (600, None), (0, 0)])
def test_storage_daily_disk_forecast_skips_gaps_and_unknown_sizes(db, monkeypatch, free, forecast):
    from app.services import storage_metrics as metrics

    now = datetime(2026, 12, 31)
    sample = dict(at=now.isoformat(), disk_total=1000, disk_free=free, database=None)
    monkeypatch.setattr(metrics, "disk_sample", lambda db, at: sample)
    assert metrics.disk_report(db, now)["growth_days"] is None
    for age in (91, 40, 2, 2):
        then = now - timedelta(days=age)
        metrics.collect_daily(db, then, {**sample, "at": then.isoformat(), "disk_free": 500}, retention._STORAGE)
    report = metrics.disk_report(db, now)
    assert len(report["daily"]) == 2
    assert report["growth_days"] == 2
    assert report["forecast_days"] == forecast
    assert report["growth_bytes_per_day"] == (500 - free) / 2
    assert all(value > 0 for value in report["daily"][0]["categories"].values())


def test_storage_worker_persists_schedule_pressure_and_failure_once(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from app.models import AdminPanelNotification, UserActionLog
    from app.services import retention_worker as worker

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    now = datetime(2026, 12, 31, 20, 59)
    cfg = SimpleNamespace(retention_first_run="00:00", retention_timezone="Europe/Moscow",
                          retention_interval_hours=24, retention_threshold=85, retention_pressure=True,
                          retention_enabled=True, retention_notify=True)
    calls = []

    def purge(*, pressure):
        calls.append(pressure)
        if pressure:
            raise OSError("test")

    free = 16
    monkeypatch.setattr(worker, "adopt_env_file_settings", lambda *_: None)
    monkeypatch.setattr(worker, "get_settings", lambda: cfg)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(worker, "_purge_once", purge)
    monkeypatch.setattr(worker, "utcnow_naive", lambda: now)
    monkeypatch.setattr(worker, "disk_sample", lambda db, at: dict(
        at=at.isoformat(), disk_total=100, disk_free=free, database=1,
    ))
    with factory() as session:
        worker._tick()
        assert not calls
        now += timedelta(minutes=1)
        with retention.storage_lock(session):
            with pytest.raises(HTTPException) as conflict:
                with retention.storage_lock(session):
                    pytest.fail("overlapping cleanup")
            assert conflict.value.status_code == 409
            worker._tick()
            assert not calls
        worker._tick()
        free = 15
        worker._tick()
        worker._tick()
        assert calls == [False, True]
        assert worker.schedule_state(session)["next_run"] == "2027-01-01T21:00:00"
        assert session.query(AdminPanelNotification).count() == 1
        assert session.query(UserActionLog).filter_by(action="storage_auto_failed").count() == 1
    engine.dispose()


def test_storage_api_schedule_and_one_time_preview(db, monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.models import UserActionLog
    from app.routers import settings

    actor = _user(1, "operator", "7654", UserRole.admin)
    db.add_all([actor, UserActionLog(action="old", created_at=datetime.utcnow() - timedelta(days=8))])
    db.commit()
    app = FastAPI()
    app.include_router(settings.router)
    app.dependency_overrides[settings.get_db] = lambda: db
    app.dependency_overrides[settings.require_admin] = lambda: actor
    monkeypatch.setattr(settings, "ENV_FILE", tmp_path / "test.env")
    monkeypatch.setattr(settings.admin_notify_service, "send_settings_change", lambda *args, **kwargs: None)
    schedule = dict(first_run="23:59", timezone="Europe/Moscow", threshold=50, pressure=True,
                    interval_hours=168, notify=False, action_log_retention_days=3650)
    for key in schedule:
        monkeypatch.setenv(key.upper() if key.endswith("_days") else "RETENTION_" + key.upper(), "")
    try:
        with TestClient(app) as client:
            for field, value in (("first_run", "24:00"), ("threshold", 49), ("interval_hours", 169),
                                 ("timezone", "invalid"), ("action_log_retention_days", 3651)):
                assert client.patch("/settings/retention", json={field: value}).status_code == 422
            saved = client.patch("/settings/retention", json=schedule).json()
            assert schedule.items() <= saved.items()
            assert client.get("/settings/storage?days_override=0").status_code == 422
            preview = client.get("/settings/storage?days_override=7").json()
            assert next(g for g in preview["groups"] if g["key"] == "actions")["eligible"] == 1
            result = client.post("/settings/storage/cleanup", json={
                "at": preview["at"], "days_override": 7, "selection": {"actions": 1},
            })
            assert result.json() == {"removed": 1, "database_delta": None}
            assert client.get("/settings/retention").json() == saved
    finally:
        settings.load_app_config.cache_clear()
