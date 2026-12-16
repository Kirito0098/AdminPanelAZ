"""Задача снимка CIDR-БД участвует в общем замке CIDR-конвейера.

Пока идёт загрузка готовой БД, остальные операции (обновление, генерация,
деплой, откат, антифильтр, ночной cron) должны получать 409, а /status —
показывать снимок как активную задачу.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.routers import cidr_db
from app.services.cidr import cidr_tasks
from app.services.cidr.cidr_scheduler import run_nightly_cidr_pipeline

OTHER_PIPELINE_TYPES = [
    "cidr_db_refresh",
    "cidr_db_refresh_dry_run",
    "antifilter_refresh",
    "cidr_generate_from_db",
    "cidr_estimate_from_db",
    "cidr_deploy",
    "cidr_rollback",
]


@pytest.fixture(autouse=True)
def _memory_tasks(monkeypatch):
    monkeypatch.setattr(cidr_tasks, "_USE_MEMORY", True)
    monkeypatch.setattr(cidr_tasks, "_CIDR_TASKS", {})
    for task_id in list(cidr_tasks._CANCEL_REQUESTED):
        cidr_tasks.clear_cancel(task_id)
    yield
    cidr_tasks._CIDR_TASKS.clear()


def _admin() -> SimpleNamespace:
    return SimpleNamespace(id=1, username="admin")


@pytest.mark.parametrize("other_type", OTHER_PIPELINE_TYPES)
def test_snapshot_blocks_other_pipeline_task(other_type):
    task_id, active = cidr_tasks.start_pipeline_task(
        "cidr_db_snapshot", "Загрузка готовой CIDR БД с GitHub запущена в фоне"
    )
    assert task_id
    assert active is None

    with pytest.raises(HTTPException) as excinfo:
        cidr_tasks.start_pipeline_task(other_type, "другая операция")

    assert excinfo.value.status_code == 409
    assert "cidr_db_snapshot" in str(excinfo.value.detail)


@pytest.mark.parametrize("other_type", OTHER_PIPELINE_TYPES)
def test_other_pipeline_task_blocks_snapshot(other_type):
    cidr_tasks.create_cidr_task(other_type, "busy")

    with pytest.raises(HTTPException) as excinfo:
        cidr_tasks.start_pipeline_task("cidr_db_snapshot", "снимок")

    assert excinfo.value.status_code == 409
    assert other_type in str(excinfo.value.detail)


def test_snapshot_is_reported_as_active_pipeline_task():
    task_id = cidr_tasks.create_cidr_task("cidr_db_snapshot", "снимок")

    active = cidr_tasks.find_active_pipeline_task()
    assert active is not None
    assert active["task_type"] == "cidr_db_snapshot"
    assert active["task_id"] == task_id


def test_status_and_summary_report_snapshot_as_active_task(monkeypatch):
    task_id = cidr_tasks.create_cidr_task("cidr_db_snapshot", "снимок")

    stub_svc = SimpleNamespace(
        get_db_status=lambda: {"providers": {}, "alerts": []},
        get_refresh_history=lambda limit=5: [],
    )
    monkeypatch.setattr(cidr_db, "_svc", lambda _db, _cidr_db: stub_svc)
    monkeypatch.setattr(cidr_db, "summarize_last_compile", lambda: None)
    monkeypatch.setattr(cidr_db, "summarize_last_deploy", lambda: None)
    monkeypatch.setattr(cidr_db, "list_compile_artifacts", lambda: [])
    monkeypatch.setattr(cidr_db, "list_runtime_backups", lambda: [])

    status_payload = cidr_db.cidr_db_status(
        _=_admin(),
        db=MagicMock(),
        cidr_db=MagicMock(),
    )
    assert status_payload["active_task"]["task_type"] == "cidr_db_snapshot"
    assert status_payload["active_task"]["task_id"] == task_id

    db = MagicMock()
    db.query.return_value.scalar.return_value = 0
    summary_payload = cidr_db.cidr_db_status_summary(_=_admin(), db=db)
    assert summary_payload["active_task"]["task_type"] == "cidr_db_snapshot"
    assert summary_payload["active_task"]["task_id"] == task_id


def test_cron_skips_when_snapshot_is_active(monkeypatch):
    cidr_tasks.create_cidr_task("cidr_db_snapshot", "снимок")
    ingest = MagicMock()
    monkeypatch.setattr("app.services.cidr.cidr_scheduler.run_ingest", ingest)

    summary = run_nightly_cidr_pipeline(MagicMock(), MagicMock())

    ingest.assert_not_called()
    assert summary["skipped"] == "active_task"
    assert summary["refresh"] is None


def test_second_snapshot_joins_running_task(monkeypatch):
    active_id = cidr_tasks.create_cidr_task("cidr_db_snapshot", "снимок")
    monkeypatch.setattr(cidr_db, "require_ha_primary_for_config_ops", lambda _db: None)

    response = cidr_db.cidr_db_snapshot_download(user=_admin(), db=MagicMock())

    assert response["queued"] is True
    assert response["already_running"] is True
    assert response["task_id"] == active_id


def test_snapshot_has_explicit_stale_timeout():
    assert cidr_tasks.CIDR_TASK_STALE_SECONDS["cidr_db_snapshot"] == 900
