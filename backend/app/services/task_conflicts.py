"""Единый реестр фоновых задач, которые нельзя запускать одновременно.

Публикация панели и портала, обновление системы, пересборка интерфейса и
применение настроек сервера переписывают nginx и/или перезапускают юнит панели.
Раньше каждый роутер вёл свой список типов задач, и наборы разошлись: обновление
не видело идущую публикацию панели, а публикация — идущее обновление.
"""

from __future__ import annotations

import fcntl
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.services.background_tasks import background_task_service
from app.services.process_identity import is_owner_alive
from app.services.publication_watchdog import load as publication_state

PANEL_OPS_GROUP = "panel_ops"


@dataclass(frozen=True)
class TaskConflict:
    task_id: str
    task_type: str
    detail: str


# Одна группа взаимного исключения: любая из этих задач блокирует остальные.
_PANEL_OPS_TASKS: tuple[tuple[str, str], ...] = (
    ("update_system", "Обновление системы уже выполняется. Дождитесь окончания."),
    ("rebuild_frontend", "Пересборка интерфейса уже выполняется. Дождитесь окончания."),
    ("server_config", "Обновление настроек сервера уже выполняется. Дождитесь окончания."),
    ("vpn_network_publish", "Публикация панели уже выполняется. Дождитесь окончания."),
    ("portal_publish", "Настройка портала уже выполняется. Дождитесь окончания."),
    ("site_diagnostics_close_ip", "Закрытие доступа по IP уже выполняется. Дождитесь окончания."),
)

_GROUPS: dict[str, tuple[tuple[str, str], ...]] = {PANEL_OPS_GROUP: _PANEL_OPS_TASKS}

_LOCAL_LOCK = threading.RLock()
_LOCK_STATE = threading.local()


def _panel_ops_lock_path(db: Session | None) -> Path | None:
    if db is None:
        return None
    try:
        bind = db.get_bind()
        if bind.url.get_backend_name() != "sqlite":
            return None
        database = bind.url.database
    except Exception:  # noqa: BLE001 - a mocked session has no URL; share one local lock
        return None
    if not database or database == ":memory:" or str(database).startswith("file:"):
        return None
    return Path(f"{database}.panel-ops.lock")


@contextmanager
def panel_ops_lock(db: Session | None) -> Iterator[None]:
    """Межпроцессная блокировка вокруг проверки активных задач и постановки новой."""
    path = _panel_ops_lock_path(db)
    if path is None:
        with _LOCAL_LOCK:
            yield
        return
    held = getattr(_LOCK_STATE, "held", None)
    if held is None:
        held = {}
        _LOCK_STATE.held = held
    key = str(path)
    if held.get(key):
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        held[key] = 1
        try:
            yield
        finally:
            held.pop(key, None)
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


@contextmanager
def exclude_publication(db: Session) -> Iterator[None]:
    """Serialize synchronous nginx/firewall writers with the publication reservation."""
    with panel_ops_lock(db):
        if publication_state():
            raise HTTPException(409, "Сначала завершите публикацию панели")
        yield


def find_conflict(group: str = PANEL_OPS_GROUP) -> TaskConflict | None:
    """Первая активная задача группы с живым владельцем, иначе None."""
    if group == PANEL_OPS_GROUP and (operation := publication_state()):
        detail = "Сначала завершите публикацию панели"
        if operation["phase"].endswith("_failed"):
            detail = "Ошибка защиты публикации. Проверьте журнал службы adminpanelaz-publication"
        return TaskConflict(operation["operation_id"], "publication_guard", detail)
    for task_type, detail in _GROUPS.get(group, ()):
        task = background_task_service.find_active_task(task_type)
        if task is None:
            continue
        if hasattr(task, "owner") and not is_owner_alive(task.owner):
            continue
        return TaskConflict(task_id=task.id, task_type=task_type, detail=detail)
    return None


def conflict_response(group: str = PANEL_OPS_GROUP) -> JSONResponse | None:
    """409 с ``active_task_id`` для фронта; None, когда конфликтующих задач нет."""
    conflict = find_conflict(group)
    if conflict is None:
        return None
    if conflict.task_type == "publication_guard":
        return JSONResponse(status_code=409, content={"detail": conflict.detail, "operation_id": conflict.task_id})
    return JSONResponse(
        status_code=409,
        content={"detail": conflict.detail, "active_task_id": conflict.task_id},
    )
