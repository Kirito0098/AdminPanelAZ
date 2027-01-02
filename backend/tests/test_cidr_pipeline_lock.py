"""One CIDR pipeline at a time, HA-primary only, and a stale runner must stop.

Concurrency is a critical node: two tabs used to start two ingests against the
same pool, a cron run could overlap a manual deploy, and a task marked failed by
the stale watchdog kept writing for minutes.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.routers import cidr_db
from app.services.cidr import cidr_scheduler, cidr_tasks
from app.services.cidr.cidr_scheduler import run_nightly_cidr_pipeline
from app.services.node_sync import groups


pytestmark = pytest.mark.usefixtures("cidr_task_store")


@pytest.fixture
def primary_only(monkeypatch):
    monkeypatch.setattr(cidr_db, "require_ha_primary_for_config_ops", lambda _db: None)


def _admin() -> SimpleNamespace:
    return SimpleNamespace(id=1, username="admin")


def _wait_terminal(task_id: str, timeout: float = 3.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = cidr_tasks.get_cidr_task(task_id)
        if task and task.get("finished_at"):
            return task
        time.sleep(0.01)
    raise AssertionError("task did not reach a terminal state")


def test_mutating_route_rejects_other_active_task(primary_only):
    cidr_tasks.create_cidr_task("cidr_deploy", "deploy is running")

    with pytest.raises(HTTPException) as excinfo:
        cidr_db.cidr_db_generate(
            cidr_db.CidrDbGenerateRequest(action="generate"),
            _=_admin(),
            db=MagicMock(),
        )

    assert excinfo.value.status_code == 409
    assert "cidr_deploy" in str(excinfo.value.detail)


@pytest.mark.parametrize(
    "task_type",
    ["cidr_db_refresh", "cidr_generate_from_db", "cidr_deploy", "antifilter_refresh"],
)
def test_clear_rejects_any_active_task(primary_only, task_type):
    cidr_tasks.create_cidr_task(task_type, "busy")

    with pytest.raises(HTTPException) as excinfo:
        cidr_db.cidr_db_clear(
            cidr_db.CidrDbClearRequest(),
            user=_admin(),
            db=MagicMock(),
            cidr_db=MagicMock(),
        )

    assert excinfo.value.status_code == 409


def test_cron_skips_when_pipeline_busy(monkeypatch):
    cidr_tasks.create_cidr_task("cidr_deploy", "manual deploy")
    ingest = MagicMock()
    monkeypatch.setattr("app.services.cidr.cidr_scheduler.run_ingest", ingest)

    summary = run_nightly_cidr_pipeline(MagicMock(), MagicMock())

    ingest.assert_not_called()
    assert summary["skipped"] == "active_task"
    assert summary["refresh"] is None


def test_stale_task_requests_cancel_and_runner_stops():
    task_id = cidr_tasks.create_cidr_task("cidr_db_refresh", "stale refresh")
    cidr_tasks.update_cidr_task(
        task_id,
        started_at=datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    task = cidr_tasks.get_cidr_task(task_id)

    assert cidr_tasks.fail_stale_cidr_task(task, max_age_seconds=60) is True
    assert cidr_tasks.is_cancel_requested(task_id)

    reached_end = []

    def runner(progress_callback):
        progress_callback(5, "Провайдер 1/3: загрузка")
        reached_end.append("ran past the checkpoint")
        return {"success": True}

    cidr_tasks.start_cidr_task(task_id, runner)
    # finished_at is already set by the stale check, so wait for the runner itself to let go.
    deadline = time.monotonic() + 3
    while cidr_tasks.is_cancel_requested(task_id) and time.monotonic() < deadline:
        time.sleep(0.01)
    final = cidr_tasks.get_cidr_task(task_id)

    assert reached_end == []
    assert final["status"] == "failed"
    assert final["message"] == cidr_tasks.CIDR_TASK_CANCELLED_MESSAGE
    assert not cidr_tasks.is_cancel_requested(task_id)


def test_runner_stops_at_checkpoint_after_mid_run_cancel():
    task_id = cidr_tasks.create_cidr_task("cidr_db_refresh", "refresh")
    checkpoints = []

    def runner(progress_callback):
        progress_callback(5, "Файл 1/3")
        cidr_tasks.request_cancel(task_id)
        progress_callback(30, "Файл 2/3")
        checkpoints.append("leaked past the next checkpoint")
        return {"success": True}

    cidr_tasks.start_cidr_task(task_id, runner)
    final = _wait_terminal(task_id)

    assert checkpoints == []
    assert final["status"] == "failed"
    assert not cidr_tasks.is_cancel_requested(task_id)


def test_successful_run_clears_cancel_registry():
    task_id = cidr_tasks.create_cidr_task("cidr_generate_from_db", "compile")
    cidr_tasks.request_cancel("unrelated-task")

    cidr_tasks.start_cidr_task(task_id, lambda progress_callback: {"success": True})
    final = _wait_terminal(task_id)

    assert final["status"] == "completed"
    assert not cidr_tasks.is_cancel_requested(task_id)
    assert cidr_tasks.is_cancel_requested("unrelated-task")


def test_ha_replica_rejects_mutating_route(monkeypatch):
    replica = SimpleNamespace(id=2, name="replica-1")
    primary = SimpleNamespace(id=1, name="primary-1")
    group = SimpleNamespace(
        id=10,
        name="ha-group",
        primary_node_id=1,
        shared_domain="vpn.example.com",
        shared_domain_wireguard=None,
    )
    db = MagicMock()
    db.get.side_effect = lambda _model, node_id: {1: primary, 2: replica}.get(node_id)

    monkeypatch.setattr(
        "app.services.node_manager.get_active_node",
        lambda _db: replica,
    )
    monkeypatch.setattr(groups, "find_sync_group_containing_node", lambda _db, _id: (group, "replica"))

    with pytest.raises(HTTPException) as excinfo:
        cidr_db.cidr_db_clear(
            cidr_db.CidrDbClearRequest(),
            user=_admin(),
            db=db,
            cidr_db=MagicMock(),
        )

    assert excinfo.value.status_code == 403
    assert "replica" in str(excinfo.value.detail)


def test_cron_claims_the_pipeline_and_repeats_the_last_manual_build(monkeypatch):
    options = {"selected_files": ["akamai-ips.txt"], "filter_by_antifilter": True, "dropped_option": 1}
    monkeypatch.setattr(cidr_scheduler, "_get_setting", lambda _db, _key, _default="": json.dumps(options))
    monkeypatch.setattr(cidr_scheduler, "CidrDbUpdaterService", MagicMock())
    monkeypatch.setattr(cidr_scheduler, "compute_artifact_stamp", lambda: "stamp")
    built = []

    def ingest(_db, *, triggered_by, progress_callback):
        with pytest.raises(HTTPException):
            cidr_tasks.start_pipeline_task("cidr_generate_from_db", "manual build at night")
        return {"status": "ok"}

    def compile_(*, progress_callback, **kwargs):
        built.append(kwargs)
        return {"success": True}

    monkeypatch.setattr(cidr_scheduler, "run_ingest", ingest)
    monkeypatch.setattr(cidr_scheduler, "run_compile", compile_)
    settings = SimpleNamespace(cidr_db_compile_after_refresh=True, cidr_db_deploy_after_compile=False)

    summary = run_nightly_cidr_pipeline(MagicMock(), settings)

    assert summary["compile"] == {"success": True}
    assert built == [{"selected_files": ["akamai-ips.txt"], "filter_by_antifilter": True}]
    assert cidr_tasks.find_active_pipeline_task() is None


def test_cron_github_failure_does_not_fall_back_to_provider_downloads(monkeypatch):
    cfg = SimpleNamespace(cidr_db_refresh_source="github", cidr_db_compile_after_refresh=True)
    fetch = MagicMock(return_value={"status": "error", "message": "offline", "success": False})
    ingest = MagicMock()
    compile_ = MagicMock()
    monkeypatch.setattr(cidr_scheduler.snapshot_status, "fetch_snapshot", fetch)
    monkeypatch.setattr(cidr_scheduler, "run_ingest", ingest)
    monkeypatch.setattr(cidr_scheduler, "run_compile", compile_)
    summary = {}
    cidr_scheduler._run_pipeline_stages(MagicMock(), MagicMock(), cfg, summary, None)
    fetch.assert_called_once()
    ingest.assert_not_called()
    compile_.assert_not_called()
    assert summary["refresh"]["status"] == "error"


def test_cron_github_retries_once_and_keeps_last_version_on_failure(cidr_task_store, monkeypatch, tmp_path):
    from app.services.app_setting_store import _set_setting
    from app.services.cidr import snapshot, snapshot_status

    cfg = SimpleNamespace(
        cidr_db_refresh_source="github", cidr_db_refresh_interval_days=1,
        cidr_db_refresh_enabled=True, cidr_db_refresh_retry=True,
    )
    monkeypatch.setattr(cidr_scheduler, "SessionLocal", cidr_task_store)
    monkeypatch.setattr(snapshot, "get_snapshot_temp_root", lambda: tmp_path)
    download = MagicMock(side_effect=snapshot.SnapshotError("offline"))
    monkeypatch.setattr(snapshot, "download_snapshot", download)

    def nightly(db, settings):
        return {"refresh": snapshot_status.fetch_snapshot(db, triggered_by="snapshot:cron")}

    monkeypatch.setattr(cidr_scheduler, "run_nightly_cidr_pipeline", nightly)
    with cidr_task_store() as db:
        _set_setting(db, snapshot_status.INSTALLED, json.dumps({"version": "old"}), commit=True)
    cidr_scheduler._run_scheduled_refresh(cfg)
    with cidr_task_store() as db:
        due = cidr_scheduler.retry_time(db, cfg)
        assert due and timedelta(minutes=59) < due - datetime.now(timezone.utc) <= timedelta(hours=1)
        _set_setting(db, snapshot_status.RETRY, datetime.now(timezone.utc).isoformat(), commit=True)
    cidr_scheduler._run_scheduled_refresh(cfg, retry=True)
    cidr_scheduler._run_scheduled_refresh(cfg, retry=True)
    assert download.call_count == 2
    with cidr_task_store() as db:
        assert cidr_scheduler.retry_time(db, cfg) is None
        info = snapshot_status.snapshot_info(db)
        assert info["installed"]["version"] == "old"
        assert info["last_error"] == "offline"
