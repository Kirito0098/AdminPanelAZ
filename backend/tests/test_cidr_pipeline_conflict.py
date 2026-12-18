"""CIDR pipeline answers `already_running` when the same task type is already active.

The panel used to adopt the foreign task id and report the admin's action as a
success, although no new task was started.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.routers import cidr_db
from app.services.cidr import cidr_tasks


@pytest.fixture(autouse=True)
def _memory_tasks(monkeypatch):
    monkeypatch.setattr(cidr_tasks, "_USE_MEMORY", True)
    monkeypatch.setattr(cidr_tasks, "_CIDR_TASKS", {})
    yield
    cidr_tasks._CIDR_TASKS.clear()


@pytest.fixture
def primary_only(monkeypatch):
    monkeypatch.setattr(cidr_db, "require_ha_primary_for_config_ops", lambda _db: None)


def _admin() -> SimpleNamespace:
    return SimpleNamespace(id=1, username="admin")


ALREADY_RUNNING_CASES = [
    (
        "cidr_db_refresh",
        lambda: cidr_db.cidr_db_refresh(
            cidr_db.CidrDbRefreshRequest(),
            user=_admin(),
            db=MagicMock(),
            cidr_db=MagicMock(),
        ),
    ),
    (
        "cidr_generate_from_db",
        lambda: cidr_db.cidr_db_generate(
            cidr_db.CidrDbGenerateRequest(action="generate"),
            _=_admin(),
            db=MagicMock(),
        ),
    ),
    (
        "cidr_deploy",
        lambda: cidr_db.cidr_db_deploy(
            cidr_db.CidrDbDeployRequest(),
            user=_admin(),
            db=MagicMock(),
        ),
    ),
    (
        "cidr_rollback",
        lambda: cidr_db.cidr_db_rollback(
            cidr_db.CidrDbRollbackRequest(backup_stamp="20260101_000000_000000"),
            user=_admin(),
            db=MagicMock(),
        ),
    ),
]


@pytest.mark.parametrize(
    ("task_type", "call"),
    ALREADY_RUNNING_CASES,
    ids=[case[0] for case in ALREADY_RUNNING_CASES],
)
def test_mutating_endpoint_reports_already_running(primary_only, task_type, call):
    active_id = cidr_tasks.create_cidr_task(task_type, f"{task_type} is running")
    try:
        response = call()
        assert response["task_id"] == active_id
        assert response["already_running"] is True
    finally:
        cidr_tasks._CIDR_TASKS.clear()


def test_fresh_start_does_not_report_already_running(primary_only, monkeypatch):
    monkeypatch.setattr(cidr_db, "start_cidr_task", lambda *_args, **_kwargs: None)

    response = cidr_db.cidr_db_refresh(
        cidr_db.CidrDbRefreshRequest(),
        user=_admin(),
        db=MagicMock(),
        cidr_db=MagicMock(),
    )

    assert response.get("already_running") is not True
