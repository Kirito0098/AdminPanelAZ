"""Единый реестр фоновых задач, которые нельзя запускать одновременно.

Публикация панели и портала, обновление системы, пересборка интерфейса и
применение настроек сервера переписывают nginx и/или перезапускают юнит панели.
Раньше каждый роутер вёл свой список типов задач, и наборы разошлись: обновление
не видело идущую публикацию панели, а публикация — идущее обновление.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi.responses import JSONResponse

from app.services.background_tasks import background_task_service

PANEL_OPS_GROUP = "panel_ops"


@dataclass(frozen=True)
class TaskConflict:
    task_id: str
    task_type: str
    detail: str


# Одна группа взаимного исключения: любая из этих задач блокирует остальные.
_PANEL_OPS_TASKS: tuple[tuple[str, str], ...] = (
    ("update_system", "Обновление системы уже выполняется"),
    ("rebuild_frontend", "Пересборка frontend уже выполняется"),
    ("server_config", "Настройки сервера уже обновляются"),
    ("vpn_network_publish", "Публикация панели уже выполняется"),
    ("portal_publish", "Сейчас выполняется настройка портала"),
)

_GROUPS: dict[str, tuple[tuple[str, str], ...]] = {PANEL_OPS_GROUP: _PANEL_OPS_TASKS}


def find_conflict(
    group: str = PANEL_OPS_GROUP,
    *,
    overrides: dict[str, str] | None = None,
) -> TaskConflict | None:
    """Первая активная задача группы, иначе None. ``overrides`` меняет текст для типа."""
    for task_type, detail in _GROUPS.get(group, ()):
        task = background_task_service.find_active_task(task_type)
        if task is not None:
            return TaskConflict(
                task_id=task.id,
                task_type=task_type,
                detail=(overrides or {}).get(task_type, detail),
            )
    return None


def conflict_response(
    group: str = PANEL_OPS_GROUP,
    *,
    overrides: dict[str, str] | None = None,
) -> JSONResponse | None:
    """409 с ``active_task_id`` для фронта; None, когда конфликтующих задач нет."""
    conflict = find_conflict(group, overrides=overrides)
    if conflict is None:
        return None
    return JSONResponse(
        status_code=409,
        content={"detail": conflict.detail, "active_task_id": conflict.task_id},
    )
