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

OTHER_PIPELINE_TYPES = [
    "cidr_db_refresh",
    "cidr_db_refresh_dry_run",
    "antifilter_refresh",
    "cidr_generate_from_db",
    "cidr_estimate_from_db",
    "cidr_deploy",
    "cidr_rollback",
]


pytestmark = pytest.mark.usefixtures("cidr_task_store")


def _admin() -> SimpleNamespace:
    return SimpleNamespace(id=1, username="admin")


@pytest.mark.parametrize(
    ("active_type", "attempted_type"),
    [("cidr_db_snapshot", other_type) for other_type in OTHER_PIPELINE_TYPES]
    + [(other_type, "cidr_db_snapshot") for other_type in OTHER_PIPELINE_TYPES],
)
def test_snapshot_and_other_pipeline_task_are_mutually_exclusive(active_type, attempted_type):
    if active_type == "cidr_db_snapshot":
        task_id, active = cidr_tasks.start_pipeline_task(
            active_type, "Загрузка готовой CIDR БД с GitHub запущена в фоне"
        )
        assert task_id
        assert active is None
    else:
        cidr_tasks.create_cidr_task(active_type, "busy")

    with pytest.raises(HTTPException) as excinfo:
        cidr_tasks.start_pipeline_task(attempted_type, "другая операция")

    assert excinfo.value.status_code == 409
    assert active_type in str(excinfo.value.detail)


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


def test_second_snapshot_joins_running_task(monkeypatch):
    active_id = cidr_tasks.create_cidr_task("cidr_db_snapshot", "снимок")
    monkeypatch.setattr(cidr_db, "require_ha_primary_for_config_ops", lambda _db: None)

    response = cidr_db.cidr_db_snapshot_download(user=_admin(), db=MagicMock())

    assert response["queued"] is True
    assert response["already_running"] is True
    assert response["task_id"] == active_id


@pytest.mark.parametrize(
    ("task_type", "same_node", "joins"),
    [
        ("cidr_deploy", True, True),
        ("cidr_deploy", False, False),
        ("cidr_generate_from_db", False, False),
        ("cidr_rollback", False, False),
        # The CIDR database is shared by all nodes: one refresh serves every admin.
        ("cidr_db_refresh", False, True),
    ],
)
def test_task_of_another_node_is_not_reported_as_own(monkeypatch, task_type, same_node, joins):
    monkeypatch.setattr(cidr_tasks, "work_node_id", lambda: 1)
    first, _ = cidr_tasks.start_pipeline_task(task_type, "первый администратор")

    monkeypatch.setattr(cidr_tasks, "work_node_id", lambda: 1 if same_node else 2)
    if joins:
        assert cidr_tasks.start_pipeline_task(task_type, "второй")[1]["task_id"] == first
    else:
        with pytest.raises(HTTPException) as excinfo:
            cidr_tasks.start_pipeline_task(task_type, "второй")
        assert excinfo.value.status_code == 409
