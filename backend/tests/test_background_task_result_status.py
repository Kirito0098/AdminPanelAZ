from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import BackgroundTask
from app.services import background_tasks as bg_tasks


@pytest.fixture()
def task_factory(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine)
    monkeypatch.setattr(bg_tasks, "SessionLocal", make)
    try:
        yield make
    finally:
        engine.dispose()


def _create_task(make, *, task_type: str = "server_config", task_id: str = "task-1") -> str:
    with make() as db:
        db.add(
            BackgroundTask(
                id=task_id,
                task_type=task_type,
                status="queued",
                message="Задача поставлена в очередь",
                progress_percent=0,
            )
        )
        db.commit()
    return task_id


def test_callable_returning_success_false_marks_task_failed_and_keeps_message(task_factory):
    task_id = _create_task(task_factory, task_type="server_config")
    failure_message = "Шаги не выполнялись — подробности в журнале задачи"

    def _callable():
        return {"success": False, "message": failure_message, "rows": []}

    bg_tasks.background_task_service.run_background_task(task_id, _callable)

    with task_factory() as db:
        task = db.get(BackgroundTask, task_id)
        assert task is not None
        assert task.status == "failed"
        assert task.message == failure_message
        assert task.error == failure_message
        assert task.finished_at is not None
        assert task.progress_percent == 100
        assert json.loads(task.output) == {"success": False, "message": failure_message, "rows": []}


def test_already_failed_task_keeps_callable_fields_and_gets_finished_at(task_factory):
    task_id = _create_task(task_factory, task_type="user_delete_cleanup")
    callable_output = json.dumps({"success": False, "errors": ["cw (node 1): boom"]}, ensure_ascii=False)

    def _callable():
        bg_tasks.background_task_service.update_background_task(
            task_id,
            status="failed",
            progress_percent=100,
            progress_stage="Ошибка очистки",
            message="Очистка не завершена: ошибок 1",
            error="deprovision failed: boom",
            output=callable_output,
        )
        return {"success": False, "errors": ["cw (node 1): boom"]}

    bg_tasks.background_task_service.run_background_task(task_id, _callable)

    with task_factory() as db:
        task = db.get(BackgroundTask, task_id)
        assert task is not None
        assert task.status == "failed"
        assert task.message == "Очистка не завершена: ошибок 1"
        assert task.error == "deprovision failed: boom"
        assert task.progress_stage == "Ошибка очистки"
        assert task.output == callable_output
        assert task.finished_at is not None
        assert task.progress_percent == 100


def test_already_failed_task_is_not_overwritten_by_success_result(task_factory):
    task_id = _create_task(task_factory, task_type="user_provision")

    def _callable():
        bg_tasks.background_task_service.update_background_task(
            task_id,
            status="failed",
            progress_percent=100,
            progress_stage="Ошибка выполнения",
            message="Пользователь не найден",
            error="пользователь не найден",
        )
        return {"success": True, "message": "Готово", "items": []}

    bg_tasks.background_task_service.run_background_task(task_id, _callable)

    with task_factory() as db:
        task = db.get(BackgroundTask, task_id)
        assert task is not None
        assert task.status == "failed"
        assert task.message == "Пользователь не найден"
        assert task.error == "пользователь не найден"
        assert task.finished_at is not None


def test_result_without_success_key_still_completes(task_factory):
    task_id = _create_task(task_factory, task_type="vpn_network_publish")

    def _callable():
        return {
            "message": "Публикация применена",
            "log": "script output",
            "panel_restarted": False,
            "requires_manual_restart": True,
            "restart_command": "systemctl restart adminpanelaz",
            "resolved_ssl_cert": "",
            "resolved_ssl_key": "",
            "access_url": "http://example.org",
            "publish_mode": "http_direct",
        }

    bg_tasks.background_task_service.run_background_task(task_id, _callable)

    with task_factory() as db:
        task = db.get(BackgroundTask, task_id)
        assert task is not None
        assert task.status == "completed"
        assert task.message == "Публикация применена"
        assert task.error is None
        assert task.finished_at is not None
        assert task.progress_percent == 100
