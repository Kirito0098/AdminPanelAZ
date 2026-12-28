"""Unified background task queue with DB-backed progress tracking."""

from __future__ import annotations

import contextvars
import inspect
import json
import logging
import os
import secrets
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

from fastapi import HTTPException
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import DEFAULT_BACKEND_PORT
from app.database import SessionLocal
from app.models import BackgroundTask
from app.services.cidr.apply_pipeline import apply_routing_changes, format_apply_output
from app.services.expected_node import forget_confirmed_node
from app.services.process_identity import current_process_owner, is_owner_alive

logger = logging.getLogger(__name__)

APP_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = APP_ROOT.parent
MAX_OUTPUT_CHARS = 50_000
_COMMIT_RETRY_ATTEMPTS = 5
_COMMIT_RETRY_DELAY_SEC = 0.1
_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="bg-task")


def _submit_in_current_context(fn: Callable[..., Any], *args: Any) -> None:
    # The request context carries X-Expected-Node-Id: a task must not act on a node switched after enqueue.
    context = contextvars.copy_context()
    context.run(forget_confirmed_node)
    _EXECUTOR.submit(context.run, fn, *args)

_PIPELINE_TASK_TYPES = {
    "server_config",
    "cidr_db_refresh",
    "cidr_db_refresh_dry_run",
    "cidr_db_snapshot",
    "cidr_estimate_from_db",
    "cidr_generate_from_db",
    "cidr_deploy",
    "cidr_rollback",
    "routing_sync",
    "antifilter_refresh",
    "config_bulk_op",
    "config_csv_import",
    "node_sync_push_full",
    "node_sync_shared_domain",
    "node_sync_retry_settings",
    "node_update_roll",
    "user_provision",
    "user_delete_cleanup",
    "bulk_user_nodes",
    "ha_client_sync",
    "config_apply",
    "recreate_profiles",
    "ha_awg2_sync",
}

# Tasks that rewrite config/, result/ and iptables on a node: two of them on one
# host race each other, so only one may be queued/running at a time.
HEAVY_APPLY_TASK_TYPES = frozenset(
    {
        "run_doall",
        "routing_apply",
        "routing_apply_replica",
        "config_apply",
        "recreate_profiles",
    }
)

_TASK_START_PROGRESS: dict[str, tuple[str, str, int]] = {
    "run_doall": ("AntiZapret: применение изменений…", "AntiZapret: запуск doall.sh…", 5),
    "routing_apply": ("Применение маршрутизации…", "Синхронизация провайдеров…", 5),
    "routing_apply_replica": ("Применение маршрутизации на replica…", "Синхронизация провайдеров…", 5),
    "routing_sync": ("Синхронизация провайдеров…", "Чтение списков с активного узла…", 5),
    "restart_service": ("Перезапуск службы…", "Перезапуск службы…", 10),
    "update_system": ("Обновление кода и зависимостей…", "Обновление: проверка репозитория…", 5),
    "rebuild_frontend": ("Пересборка интерфейса…", "npm run build:all…", 10),
    "cidr_db_refresh": ("Обновление CIDR БД…", "Подготовка обновления провайдеров…", 3),
    "cidr_db_refresh_dry_run": ("Пробный прогон CIDR БД…", "Подготовка обновления провайдеров…", 3),
    "cidr_db_snapshot": ("Загрузка готовой CIDR БД…", "Скачивание снимка с GitHub…", 3),
    "cidr_estimate_from_db": ("Оценка CIDR из БД…", "Подготовка оценки…", 3),
    "cidr_generate_from_db": ("Генерация CIDR из БД…", "Подготовка генерации…", 3),
    "cidr_deploy": ("Развёртывание CIDR на узел…", "Подготовка развёртывания…", 3),
    "antifilter_refresh": ("Обновление Antifilter…", "Подготовка Antifilter…", 3),
    "vpn_network_publish": ("Публикация панели…", "Запуск nginx-setup.sh…", 5),
    "config_bulk_op": ("Массовая операция с клиентами…", "Подготовка…", 3),
    "config_csv_import": ("Импорт CSV клиентов…", "Подготовка импорта…", 3),
    "node_sync_push_full": ("Синхронизация HA…", "Подготовка push-full…", 5),
    "node_sync_retry_settings": ("Повтор настроек на репликах…", "Подготовка…", 5),
    "node_sync_shared_domain": ("Применение общего домена…", "Запись хостов в setup…", 5),
    "node_update_roll": ("Обновление агентов по очереди…", "Подготовка очереди…", 3),
    "user_provision": ("Применение плана конфигов…", "Подготовка плана…", 5),
    "user_delete_cleanup": ("Удаление пользователя…", "Подготовка очистки…", 5),
    "bulk_user_nodes": ("Массовая выдача серверов…", "Запуск…", 5),
    "ha_client_sync": ("Синхронизация HA клиентов…", "Подготовка…", 5),
    "config_apply": ("Применение конфигурации…", "Подготовка…", 5),
    "recreate_profiles": ("Пересоздание профилей…", "client.sh 7…", 5),
    "ha_awg2_sync": ("HA-синхронизация AWG 2.0…", "Подготовка…", 5),
}

_TASK_DONE_PROGRESS: dict[str, str] = {
    "run_doall": "AntiZapret: изменения применены",
    "routing_apply": "Маршрутизация применена",
    "routing_apply_replica": "Маршрутизация на replica применена",
    "routing_sync": "Провайдеры синхронизированы",
    "restart_service": "Служба перезапущена",
    "update_system": "Обновление завершено",
    "rebuild_frontend": "Пересборка завершена",
    "cidr_db_refresh": "CIDR БД обновлена",
    "cidr_db_refresh_dry_run": "Пробный прогон завершён",
    "cidr_db_snapshot": "Готовая CIDR БД загружена",
    "cidr_estimate_from_db": "Оценка завершена",
    "cidr_generate_from_db": "Генерация завершена",
    "cidr_deploy": "Развёртывание завершено",
    "antifilter_refresh": "Antifilter обновлён",
    "vpn_network_publish": "Публикация панели завершена",
    "config_bulk_op": "Массовая операция завершена",
    "config_csv_import": "Импорт CSV завершён",
    "node_sync_push_full": "Синхронизация HA завершена",
    "node_sync_retry_settings": "Настройки отправлены на реплики",
    "node_sync_shared_domain": "Shared domain применён на узлах",
    "node_update_roll": "Обновление агентов завершено",
    "user_provision": "План конфигов применён",
    "user_delete_cleanup": "Пользователь удалён",
    "bulk_user_nodes": "Массовая операция с серверами завершена",
    "ha_client_sync": "Синхронизация HA клиентов завершена",
    "config_apply": "Конфигурация применена",
    "recreate_profiles": "Профили пересозданы",
    "ha_awg2_sync": "HA-синхронизация AWG 2.0 завершена",
}


class BackgroundTaskCallable(Protocol):
    def __call__(self, *args: Any, **kwargs: Any) -> dict[str, Any] | None:
        ...


def _is_problem_entry(item: Any) -> bool:
    return isinstance(item, dict) and bool(
        item.get("error")
        or item.get("warning")
        or item.get("ok") is False
        or item.get("success") is False
        or item.get("status") in ("failed", "error")
    )


def _shrink_json_result(text: str, limit: int) -> str | None:
    """Drop list entries until the result fits, successful ones first; None if that is impossible.

    ``truncated`` tells how many entries each list lost.
    """
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    truncated: dict[str, int] = {}
    while len(text) > limit:
        lists: list[tuple[int, int, dict[str, Any], str]] = []
        for holder in [payload, *(value for value in payload.values() if isinstance(value, dict))]:
            for key, value in holder.items():
                if isinstance(value, list) and value:
                    plain = sum(not _is_problem_entry(item) for item in value)
                    lists.append((plain, len(value), holder, key))
        if lists:
            plain, size, holder, key = max(lists, key=lambda entry: entry[:2])
            keep = (plain or size) // 2
            kept: list[Any] = []
            for item in holder[key]:
                if plain and _is_problem_entry(item):
                    kept.append(item)
                elif keep > 0:
                    kept.append(item)
                    keep -= 1
            truncated[key] = truncated.get(key, 0) + size - len(kept)
            holder[key] = kept
            payload["truncated"] = truncated
        else:
            strings = {key: value for key, value in payload.items() if isinstance(value, str)}
            longest = max(strings, key=lambda key: len(strings[key]), default=None)
            if longest is None or len(strings[longest]) < 100:
                return None
            payload[longest] = strings[longest][: len(strings[longest]) // 2] + "…"
        text = json.dumps(payload, ensure_ascii=False)
    return text


class BackgroundTaskService:
    def _commit_with_retry(self, db: Session, apply_changes: Callable[[], None]) -> None:
        for attempt in range(_COMMIT_RETRY_ATTEMPTS):
            apply_changes()
            try:
                db.commit()
                return
            except OperationalError as exc:
                # A failed flush leaves the session unusable and rollback drops pending changes,
                # so each attempt applies them again.
                db.rollback()
                if "database is locked" not in str(exc).lower() or attempt == _COMMIT_RETRY_ATTEMPTS - 1:
                    raise
                time.sleep(_COMMIT_RETRY_DELAY_SEC * (attempt + 1))

    def trim_background_task_text(self, value: str | None) -> str:
        text = (value or "").strip()
        if len(text) <= MAX_OUTPUT_CHARS:
            return text
        # A result cut in the middle is not JSON any more and the UI would lose it whole.
        shrunk = _shrink_json_result(text, MAX_OUTPUT_CHARS)
        return shrunk if shrunk is not None else text[:MAX_OUTPUT_CHARS] + "\n...[truncated]"

    def _parse_result_from_output(self, task_type: str, output: str | None) -> dict[str, Any] | None:
        if task_type == "vpn_network_publish" and output:
            try:
                parsed = json.loads(output)
            except (TypeError, ValueError, json.JSONDecodeError):
                return None
            return parsed if isinstance(parsed, dict) else None
        if task_type not in _PIPELINE_TASK_TYPES or not output:
            return None
        try:
            parsed = json.loads(output)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def serialize_background_task(self, task: BackgroundTask | dict[str, Any]) -> dict[str, Any]:
        if isinstance(task, dict):
            payload = dict(task)
            task_type = str(payload.get("task_type") or "")
            output = payload.get("output")
        else:
            task_type = task.task_type
            output = task.output
            payload = {
                "task_id": task.id,
                "task_type": task.task_type,
                "status": task.status,
                "message": task.message,
                "output": task.output,
                "error": task.error,
                "progress_percent": task.progress_percent or 0,
                "progress_stage": task.progress_stage,
                "created_at": task.created_at,
                "started_at": task.started_at,
                "finished_at": task.finished_at,
            }

        payload["progress_percent"] = int(payload.get("progress_percent") or 0)
        for key in ("created_at", "started_at", "finished_at", "updated_at"):
            value = payload.get(key)
            payload[key] = value.isoformat() if isinstance(value, datetime) else value

        result = self._parse_result_from_output(task_type, output if isinstance(output, str) else None)
        payload["result"] = result
        return payload

    def update_background_task(self, task_id: str, **fields: Any) -> None:
        for key in ("message", "progress_stage"):
            if isinstance(fields.get(key), str):
                fields[key] = fields[key][:255]
        db = SessionLocal()
        try:
            def apply_changes() -> None:
                task = db.get(BackgroundTask, task_id)
                if task is None:
                    return
                for key, value in fields.items():
                    setattr(task, key, value)

            self._commit_with_retry(db, apply_changes)
        finally:
            db.close()

    def get_task(self, task_id: str) -> BackgroundTask | None:
        db = SessionLocal()
        try:
            return db.get(BackgroundTask, task_id)
        finally:
            db.close()

    def find_active_task(self, task_type: str, subject_key: str | None = None) -> BackgroundTask | None:
        db = SessionLocal()
        try:
            q = db.query(BackgroundTask).filter(
                BackgroundTask.task_type == task_type,
                BackgroundTask.status.in_(["queued", "running"]),
            )
            if subject_key is not None:
                q = q.filter(BackgroundTask.subject_key == subject_key)
            for task in q.order_by(BackgroundTask.created_at.desc()).all():
                if is_owner_alive(task.owner):
                    return task
            return None
        finally:
            db.close()

    def find_active_subject_keys(self, task_type: str, subject_keys: list[str]) -> set[str]:
        """Active (queued/running) subject keys of one task type — batch form of ``find_active_task``."""
        keys = {str(key) for key in subject_keys if key}
        if not keys:
            return set()
        db = SessionLocal()
        try:
            rows = (
                db.query(BackgroundTask.subject_key)
                .filter(
                    BackgroundTask.task_type == task_type,
                    BackgroundTask.status.in_(["queued", "running"]),
                    BackgroundTask.subject_key.in_(keys),
                )
                .all()
            )
            return {str(row[0]) for row in rows if row[0]}
        finally:
            db.close()

    def recover_stale_running_tasks(self) -> int:
        """Mark running/queued tasks of dead workers as failed; other workers may still be running theirs."""
        db = SessionLocal()
        recovered = 0
        try:
            def apply_changes() -> None:
                nonlocal recovered
                stale = [
                    task
                    for task in db.query(BackgroundTask).filter(BackgroundTask.status.in_(["queued", "running"])).all()
                    if not is_owner_alive(task.owner)
                ]
                now = datetime.now(timezone.utc)
                for task in stale:
                    task.status = "failed"
                    task.finished_at = now
                    task.progress_percent = 100
                    task.progress_stage = "Прервано перезапуском панели"
                    task.message = "Задача прервана перезапуском панели"
                    task.error = "Задача прервана перезапуском панели"
                recovered = len(stale)
                from app.services.node_sync.group_status import mark_interrupted_ha_syncs

                mark_interrupted_ha_syncs(db, stale)

            self._commit_with_retry(db, apply_changes)
            return recovered
        finally:
            db.close()

    def find_last_completed_task(self, task_type: str) -> BackgroundTask | None:
        db = SessionLocal()
        try:
            return (
                db.query(BackgroundTask)
                .filter(
                    BackgroundTask.task_type == task_type,
                    BackgroundTask.status.in_(["completed", "failed"]),
                )
                .order_by(BackgroundTask.finished_at.desc())
                .first()
            )
        finally:
            db.close()

    def create_queued_task(
        self,
        task_type: str,
        message: str,
        *,
        created_by_username: str | None = None,
        subject_key: str | None = None,
        input: str | None = None,
    ) -> str:
        task_id = secrets.token_hex(16)
        owner = current_process_owner()
        db = SessionLocal()
        try:
            def apply_changes() -> None:
                db.add(
                    BackgroundTask(
                        id=task_id,
                        task_type=task_type,
                        status="queued",
                        created_by_username=created_by_username,
                        message=(message or "Задача поставлена в очередь")[:255],
                        input=input,
                        progress_percent=0,
                        progress_stage="Ожидание запуска задачи…",
                        owner=owner,
                        subject_key=subject_key,
                    )
                )

            self._commit_with_retry(db, apply_changes)
            return task_id
        finally:
            db.close()

    def _task_start_progress(self, task_type: str) -> tuple[str, str, int]:
        return _TASK_START_PROGRESS.get(task_type, ("Задача выполняется…", "Запуск…", 5))

    def _task_done_stage(self, task_type: str) -> str:
        return _TASK_DONE_PROGRESS.get(task_type, "Готово")

    def _make_progress_updater(self, task_id: str) -> Callable[[int, str, str | None], None]:
        def updater(percent: int, stage: str, message: str | None = None) -> None:
            fields: dict[str, Any] = {
                "status": "running",
                "progress_percent": max(0, min(99, int(percent))),
                "progress_stage": str(stage or "").strip()[:255] or None,
            }
            if message:
                fields["message"] = str(message).strip()[:255]
            self.update_background_task(task_id, **fields)

        return updater

    def _invoke_task_callable(
        self,
        task_callable: BackgroundTaskCallable,
        progress_updater: Callable[[int, str, str | None], None],
    ) -> dict[str, Any]:
        try:
            signature = inspect.signature(task_callable)
        except (TypeError, ValueError):
            signature = None

        if signature is not None and "progress_updater" in signature.parameters:
            return task_callable(progress_updater=progress_updater) or {}

        return task_callable() or {}

    @staticmethod
    def exception_text(exc: BaseException) -> str:
        if isinstance(exc, HTTPException):
            detail = exc.detail
            if isinstance(detail, str):
                return detail
            if isinstance(detail, dict) and isinstance(detail.get("message"), str):
                return detail["message"]
        return str(exc)

    @staticmethod
    def _task_failure_text(result: dict[str, Any]) -> str:
        for key in ("error", "message"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        errors = result.get("errors")
        if isinstance(errors, list):
            parts: list[str] = []
            for item in errors:
                if isinstance(item, str) and item.strip():
                    parts.append(item.strip())
                elif isinstance(item, dict):
                    text = item.get("error") or item.get("message")
                    if isinstance(text, str) and text.strip():
                        parts.append(text.strip())
            if parts:
                return "; ".join(parts)
        block_reason = result.get("block_reason")
        if isinstance(block_reason, str) and block_reason.strip():
            return block_reason.strip()
        return "Задача завершилась с ошибкой"

    def run_background_task(self, task_id: str, task_callable: BackgroundTaskCallable) -> None:
        db = SessionLocal()
        try:
            task = db.get(BackgroundTask, task_id)
            task_type = str(getattr(task, "task_type", "") or "")
        finally:
            db.close()

        running_message, starting_stage, starting_percent = self._task_start_progress(task_type)
        progress_updater = self._make_progress_updater(task_id)

        self.update_background_task(
            task_id,
            status="running",
            started_at=datetime.now(timezone.utc),
            message=running_message,
            progress_percent=starting_percent,
            progress_stage=starting_stage,
        )

        try:
            result = self._invoke_task_callable(task_callable, progress_updater)
            done_stage = self._task_done_stage(task_type)
            output_value = result.get("output", "")
            if task_type in _PIPELINE_TASK_TYPES and isinstance(result, dict) and "success" in result:
                output_value = json.dumps(result, ensure_ascii=False)
            elif task_type == "vpn_network_publish" and isinstance(result, dict):
                output_value = json.dumps(
                    {
                        "log": result.get("log", result.get("output", "")),
                        "panel_restarted": bool(result.get("panel_restarted")),
                        "requires_manual_restart": bool(result.get("requires_manual_restart")),
                        "restart_command": str(result.get("restart_command") or ""),
                        "resolved_ssl_cert": str(result.get("resolved_ssl_cert") or ""),
                        "resolved_ssl_key": str(result.get("resolved_ssl_key") or ""),
                        "access_url": str(result.get("access_url") or ""),
                        "publish_mode": str(result.get("publish_mode") or ""),
                    },
                    ensure_ascii=False,
                )
            serialized_output = self.trim_background_task_text(
                output_value if isinstance(output_value, str) else str(output_value or "")
            )

            current_task = self.get_task(task_id)
            already_failed = current_task is not None and current_task.status == "failed"
            result_failed = result.get("success") is False
            if already_failed or result_failed:
                failure_text = self._task_failure_text(result)
                now = datetime.now(timezone.utc)
                if already_failed:
                    existing_message = (current_task.message or "").strip()
                    existing_error = (current_task.error or "").strip()
                    existing_stage = (current_task.progress_stage or "").strip()
                    failed_fields: dict[str, Any] = {
                        "status": "failed",
                        "finished_at": current_task.finished_at or now,
                        "message": (
                            existing_message
                            if existing_message and existing_message != running_message
                            else failure_text
                        )[:255],
                        "error": self.trim_background_task_text(existing_error or failure_text),
                        "progress_percent": 100,
                        "progress_stage": (
                            existing_stage
                            if existing_stage and existing_stage != starting_stage
                            else "Ошибка выполнения"
                        )[:255],
                    }
                    if not (current_task.output or "").strip():
                        failed_fields["output"] = serialized_output
                else:
                    failed_fields = {
                        "status": "failed",
                        "finished_at": now,
                        "message": str(result.get("message") or failure_text)[:255],
                        "output": serialized_output,
                        "error": self.trim_background_task_text(failure_text),
                        "progress_percent": 100,
                        "progress_stage": "Ошибка выполнения",
                    }
                self.update_background_task(task_id, **failed_fields)
                return

            self.update_background_task(
                task_id,
                status="completed",
                finished_at=datetime.now(timezone.utc),
                message=str(result.get("message") or running_message)[:255],
                output=serialized_output,
                error=None,
                progress_percent=100,
                progress_stage=done_stage,
            )
        except Exception as exc:
            logger.exception("Background task %s failed: %s", task_id, exc)
            self.update_background_task(
                task_id,
                status="failed",
                finished_at=datetime.now(timezone.utc),
                message="Задача завершилась с ошибкой",
                error=self.trim_background_task_text(self.exception_text(exc)),
                progress_percent=100,
                progress_stage="Ошибка выполнения",
            )

    def enqueue_background_task(
        self,
        task_type: str,
        task_callable: BackgroundTaskCallable,
        *,
        created_by_username: str | None = None,
        queued_message: str | None = None,
        subject_key: str | None = None,
    ) -> BackgroundTask:
        task_id = self.create_queued_task(
            task_type,
            queued_message or "Задача поставлена в очередь",
            created_by_username=created_by_username,
            subject_key=subject_key,
        )
        _submit_in_current_context(self.run_background_task, task_id, task_callable)
        task = self.get_task(task_id)
        if task is None:
            raise RuntimeError("Failed to create background task")
        return task

    def run_checked_command(
        self,
        args: list[str],
        cwd: str | Path | None = None,
        timeout: int = 120,
        env: dict[str, str] | None = None,
    ) -> tuple[str, str]:
        run_env = os.environ.copy()
        if env:
            run_env.update(env)
        result = subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
            env=run_env,
        )
        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()
        if result.returncode != 0:
            raise RuntimeError(
                f"Команда {' '.join(args)} завершилась с кодом {result.returncode}. {stderr or stdout}"
            )
        return stdout, stderr

    def _adapter_error(self, exc: Exception) -> RuntimeError:
        if isinstance(exc, HTTPException):
            detail = exc.detail
            if isinstance(detail, list):
                detail = "; ".join(str(item) for item in detail)
            if isinstance(detail, dict):
                return RuntimeError(self._detail_error_text(detail))
            return RuntimeError(str(detail or "Ошибка операции"))
        return RuntimeError(str(exc))

    @staticmethod
    def _detail_error_text(detail: dict[str, Any]) -> str:
        # Link errors carry {"code", "message", "hint"}: show the message, not a Python dict repr.
        message = str(detail.get("message") or "").strip()
        if not message:
            return json.dumps(detail, ensure_ascii=False)
        hint = str(detail.get("hint") or "").strip()
        if hint:
            return f"{message} ({hint})"
        code = str(detail.get("code") or "").strip()
        if code:
            return f"{message} [{code}]"
        return message

    def task_run_doall(
        self,
        adapter,
        progress_updater: Callable[[int, str, str | None], None] | None = None,
        *,
        recreate_profiles: bool = True,
        hosts: list[str] | None = None,
        ensure_openvpn_multihome: bool = False,
        ips_only: bool = False,
    ) -> dict[str, str]:
        try:
            result = apply_routing_changes(
                adapter,
                sync=False,
                doall=True,
                ips_only=ips_only,
                recreate_profiles=recreate_profiles,
                hosts=hosts,
                ensure_multihome=ensure_openvpn_multihome,
                run_config_queue=True,
                progress=progress_updater,
            )
        except Exception as exc:
            raise self._adapter_error(exc) from exc
        return {
            "message": (
                "doall и пересоздание профилей клиентов выполнены успешно"
                if recreate_profiles
                else "doall выполнен успешно (профили не пересоздавались)"
            ),
            "output": format_apply_output(result),
        }

    def task_routing_apply(
        self,
        adapter,
        progress_updater: Callable[[int, str, str | None], None] | None = None,
        *,
        recreate_profiles: bool = True,
        hosts: list[str] | None = None,
        ensure_openvpn_multihome: bool = False,
    ) -> dict[str, str]:
        try:
            # Routing apply only rewrites CIDR files: hosts/adblock lists are untouched, skip their download.
            result = apply_routing_changes(
                adapter,
                sync=True,
                doall=True,
                ips_only=True,
                recreate_profiles=recreate_profiles,
                hosts=hosts,
                ensure_multihome=ensure_openvpn_multihome,
                progress=progress_updater,
            )
        except Exception as exc:
            raise self._adapter_error(exc) from exc
        return {
            "message": "Маршрутизация применена (doall.sh)",
            "output": format_apply_output(result),
        }

    def make_routing_apply_for_node_callable(
        self,
        node_id: int,
        *,
        recreate_profiles: bool = True,
    ) -> BackgroundTaskCallable:
        captured_node_id = int(node_id)
        captured_recreate = bool(recreate_profiles)

        def _callable(progress_updater: Callable[[int, str, str | None], None] | None = None) -> dict[str, str]:
            from app.models import Node
            from app.services.node_manager import get_adapter_for_node
            from app.services.profile_delivery import load_node_remote_hosts

            db = SessionLocal()
            try:
                node = db.get(Node, captured_node_id)
                if node is None:
                    raise RuntimeError(f"Node {captured_node_id} not found")

                node_label = node.name or str(captured_node_id)

                def _node_progress(percent: int, stage: str, message: str | None = None) -> None:
                    if not progress_updater:
                        return
                    staged = f"{node_label}: {stage}" if stage else node_label
                    msg = f"{node_label}: {message}" if message else None
                    progress_updater(percent, staged, msg)

                adapter = get_adapter_for_node(node)
                hosts = load_node_remote_hosts(db, captured_node_id) if captured_recreate else None
                result = self.task_routing_apply(
                    adapter,
                    _node_progress,
                    recreate_profiles=captured_recreate,
                    hosts=hosts,
                    ensure_openvpn_multihome=node.openvpn_multihome,
                )
                result["message"] = f"{node_label}: {result.get('message', 'Маршрутизация применена')}"
                result["output"] = json.dumps(
                    {
                        "node_id": captured_node_id,
                        "node_name": node.name,
                        "log": result.get("output", ""),
                    },
                    ensure_ascii=False,
                )
                return result
            finally:
                db.close()

        return _callable

    def task_update_system(
        self,
        progress_updater: Callable[[int, str, str | None], None] | None = None,
        *,
        allow_local_build: bool = False,
    ) -> dict[str, str]:
        from app.services.node_update import update_lock
        from app.services.system_update import apply_controller_update

        def _progress(percent: int, stage: str) -> None:
            if progress_updater:
                progress_updater(percent, stage)

        with update_lock(PROJECT_ROOT):
            result = apply_controller_update(
                repo_root=PROJECT_ROOT,
                progress=_progress,
                allow_local_build=allow_local_build,
            )
        if not result.get("success"):
            error_text = "; ".join(result.get("errors") or []) or "Обновление не выполнено"
            raise RuntimeError(error_text)
        return {
            "message": str(result.get("message") or "Обновление применено"),
            "output": str(result.get("output") or ""),
        }

    def task_rebuild_frontend(
        self,
        progress_updater: Callable[[int, str, str | None], None] | None = None,
        *,
        allow_local_build: bool = False,
    ) -> dict[str, str]:
        from app.services.node_update import update_lock
        from app.services.system_update import apply_controller_rebuild

        def _progress(percent: int, stage: str) -> None:
            if progress_updater:
                progress_updater(percent, stage)

        with update_lock(PROJECT_ROOT):
            result = apply_controller_rebuild(
                repo_root=PROJECT_ROOT,
                progress=_progress,
                allow_local_build=allow_local_build,
            )
        if not result.get("success"):
            error_text = "; ".join(result.get("errors") or []) or "Пересборка не выполнена"
            raise RuntimeError(error_text)
        return {
            "message": str(result.get("message") or "Frontend пересобран"),
            "output": str(result.get("output") or ""),
        }

    def task_vpn_network_publish(
        self,
        payload: dict[str, object],
        progress_updater: Callable[[int, str, str | None], None] | None = None,
    ) -> dict[str, str | bool]:
        from app.services.env_file import EnvFileService
        from app.services.panel_publish_info import panel_restart_command, resolve_publish_ssl_paths
        from app.services.system_update import _systemd_unit_installed, schedule_controller_restart

        mode_flags = {
            "http_direct": "--http",
            "nginx_le": "--nginx-le",
            "nginx_selfsigned": "--nginx-selfsigned",
            "nginx_custom": "--nginx-custom",
            "uvicorn_le": "--uvicorn-le",
            "uvicorn_selfsigned": "--uvicorn-selfsigned",
            "uvicorn_custom": "--uvicorn-custom",
        }
        mode = str(payload.get("mode") or "")
        flag = mode_flags.get(mode)
        if not flag:
            raise RuntimeError(f"Неизвестный режим публикации: {mode}")

        uvicorn_modes = {"uvicorn_le", "uvicorn_selfsigned", "uvicorn_custom"}
        backend_port = int(payload.get("backend_port") or DEFAULT_BACKEND_PORT)
        domain = str(payload.get("domain") or "").strip()
        ssl_cert = str(payload.get("ssl_cert") or "").strip()
        ssl_key = str(payload.get("ssl_key") or "").strip()
        resolved_cert = ssl_cert
        resolved_key = ssl_key

        env_path = APP_ROOT / ".env"
        env = EnvFileService(env_path)
        if mode in {"nginx_custom", "uvicorn_custom"}:
            resolved_cert, resolved_key = resolve_publish_ssl_paths(
                ssl_cert=ssl_cert or None,
                ssl_key=ssl_key or None,
                domain=domain or None,
                get_env_value=env.get_env_value,
            )

        if progress_updater:
            progress_updater(10, "Подготовка nginx-setup.sh…")

        cmd_env: dict[str, str] = {
            "NON_INTERACTIVE": "true",
            "SKIP_PANEL_RESTART": "true",
            "BACKEND_PORT": str(backend_port),
            "HTTPS_PUBLIC_PORT": str(
                backend_port if mode in uvicorn_modes else (payload.get("https_public_port") or 443)
            ),
            "HTTP_ACME_PORT": str(payload.get("http_acme_port") or 80),
        }
        if domain:
            cmd_env["DOMAIN"] = domain
        email = payload.get("email")
        if email:
            cmd_env["EMAIL"] = str(email)
        if resolved_cert:
            cmd_env["SSL_CERT"] = resolved_cert
        if resolved_key:
            cmd_env["SSL_KEY"] = resolved_key
        access_path = str(payload.get("access_path") or "").strip()
        # Явно передаём ACCESS_PATH (в т.ч. пустой), чтобы сбросить подпуть в .env.
        cmd_env["ACCESS_PATH"] = access_path
        if payload.get("nginx_subpath_integrate"):
            cmd_env["NGINX_SUBPATH_INTEGRATE"] = "true"

        script = PROJECT_ROOT / "scripts" / "nginx-setup.sh"
        if not script.is_file():
            raise RuntimeError(f"Скрипт не найден: {script}")

        if progress_updater:
            progress_updater(25, f"Запуск nginx-setup.sh {flag}…")

        stdout, stderr = self.run_checked_command(
            ["bash", str(script), "--non-interactive", flag],
            cwd=PROJECT_ROOT,
            timeout=600,
            env=cmd_env,
        )

        restart_cmd = panel_restart_command()
        log_output = "\n".join(part for part in [stdout, stderr] if part).strip()
        access_url = ""
        for line in log_output.splitlines():
            if "ACCESS_URL=" in line:
                access_url = line.split("ACCESS_URL=", 1)[-1].strip()
                break

        mode_labels = {
            "http_direct": "Прямой HTTP · Uvicorn",
            "nginx_le": "Let's Encrypt · Nginx",
            "nginx_selfsigned": "Самоподписанный SSL · Nginx",
            "nginx_custom": "Собственные сертификаты · Nginx",
            "uvicorn_le": "Let's Encrypt · Uvicorn",
            "uvicorn_selfsigned": "Самоподписанный SSL · Uvicorn",
            "uvicorn_custom": "Собственные сертификаты · Uvicorn",
        }
        message = f"Публикация применена: {mode_labels.get(mode, mode)}"
        if access_url:
            message += f". Откройте: {access_url}"

        portal_access_url = ""
        if payload.get("configure_portal"):
            portal_domain = str(payload.get("portal_domain") or "").strip().split(":")[0].lower()
            if portal_domain:
                if progress_updater:
                    progress_updater(85, f"Настройка клиентского портала {portal_domain}…")
                try:
                    portal_result = self.task_portal_publish(
                        {
                            "portal_domain": portal_domain,
                            "email": payload.get("email"),
                            "domain": domain,
                            "publish_mode": mode,
                            "backend_port": backend_port,
                            "https_public_port": payload.get("https_public_port") or 443,
                            "http_acme_port": payload.get("http_acme_port") or 80,
                            "ssl_cert": resolved_cert,
                            "ssl_key": resolved_key,
                        },
                        None,
                        restart_panel=False,
                    )
                    portal_access_url = str(portal_result.get("access_url") or "")
                    message += f". Портал: {portal_domain}"
                    if portal_access_url:
                        message += f" ({portal_access_url}p/…)"
                    log_output = "\n".join(
                        part for part in [log_output, str(portal_result.get("log") or "")] if part
                    ).strip()
                except Exception as exc:
                    message += f". Портал не настроен: {exc}"

        # Last: systemd stops the whole process group, a script still running would be killed.
        panel_restarted = _systemd_unit_installed()
        requires_manual_restart = not panel_restarted
        if panel_restarted:
            if progress_updater:
                progress_updater(90, "Перезапуск панели…")
            schedule_controller_restart(PROJECT_ROOT)
            message += ". Панель перезапускается через несколько секунд"
        else:
            message += f". Перезапустите панель: {restart_cmd}"

        return {
            "message": message,
            "log": log_output,
            "panel_restarted": panel_restarted,
            "requires_manual_restart": requires_manual_restart,
            "restart_command": restart_cmd,
            "resolved_ssl_cert": resolved_cert,
            "resolved_ssl_key": resolved_key,
            "access_url": access_url,
            "publish_mode": mode,
            "portal_access_url": portal_access_url,
        }

    def task_portal_publish(
        self,
        payload: dict[str, object],
        progress_updater: Callable[[int, str, str | None], None] | None = None,
        *,
        restart_panel: bool = True,
    ) -> dict[str, str | bool]:
        from app.services.env_file import EnvFileService
        from app.services.panel_publish_info import panel_restart_command
        from app.services.system_update import _systemd_unit_installed, schedule_controller_restart

        portal_domain = str(payload.get("portal_domain") or "").strip().split(":")[0].lower()
        if not portal_domain:
            raise RuntimeError("portal_domain обязателен")

        env_path = APP_ROOT / ".env"
        env = EnvFileService(env_path)
        mode = str(payload.get("publish_mode") or env.get_env_value("PUBLISH_MODE", "") or "").strip()
        backend_port = str(payload.get("backend_port") or env.get_env_value("BACKEND_PORT", str(DEFAULT_BACKEND_PORT)) or DEFAULT_BACKEND_PORT)
        domain = str(payload.get("domain") or env.get_env_value("DOMAIN", "") or "").strip().split(":")[0]
        ssl_cert = str(payload.get("ssl_cert") or env.get_env_value("SSL_CERT", "") or "").strip()
        ssl_key = str(payload.get("ssl_key") or env.get_env_value("SSL_KEY", "") or "").strip()

        if progress_updater:
            progress_updater(15, "Подготовка настройки портала…")

        cmd_env: dict[str, str] = {
            "NON_INTERACTIVE": "true",
            "PORTAL_DOMAIN": portal_domain,
            "BACKEND_PORT": backend_port,
            "HTTPS_PUBLIC_PORT": str(payload.get("https_public_port") or env.get_env_value("HTTPS_PUBLIC_PORT", "443") or "443"),
            "HTTP_ACME_PORT": str(payload.get("http_acme_port") or env.get_env_value("HTTP_ACME_PORT", "80") or "80"),
        }
        if mode:
            # Ensure script sees the intended mode even if .env lagging
            cmd_env["PUBLISH_MODE"] = mode
        if domain:
            cmd_env["DOMAIN"] = domain
        email = payload.get("email")
        if email:
            cmd_env["EMAIL"] = str(email)
        if ssl_cert:
            cmd_env["SSL_CERT"] = ssl_cert
        if ssl_key:
            cmd_env["SSL_KEY"] = ssl_key

        script = PROJECT_ROOT / "scripts" / "nginx-setup-portal.sh"
        if not script.is_file():
            raise RuntimeError(f"Скрипт не найден: {script}")

        if progress_updater:
            progress_updater(40, f"Настройка портала {portal_domain}…")

        stdout, stderr = self.run_checked_command(
            ["bash", str(script)],
            cwd=PROJECT_ROOT,
            timeout=600,
            env=cmd_env,
        )

        # Persist PUBLISH_MODE into env for script helpers that read via nginx_env_get
        if mode:
            env.set_env_value("PUBLISH_MODE", mode)

        restart_cmd = panel_restart_command()
        panel_restarted = False
        requires_manual_restart = mode.startswith("uvicorn_") if mode else False

        if restart_panel and requires_manual_restart and _systemd_unit_installed():
            if progress_updater:
                progress_updater(90, "Перезапуск панели (обновлён TLS)…")
            schedule_controller_restart(PROJECT_ROOT)
            panel_restarted = True
            requires_manual_restart = False

        log_output = "\n".join(part for part in [stdout, stderr] if part).strip()
        access_url = ""
        for line in log_output.splitlines():
            if "PORTAL_ACCESS_URL=" in line:
                access_url = line.split("PORTAL_ACCESS_URL=", 1)[-1].strip()

        message = f"Клиентский портал настроен: {portal_domain}"
        if access_url:
            message += f". Откройте: {access_url}p/…"
        if panel_restarted:
            message += ". Панель перезапускается"
        elif requires_manual_restart:
            message += f". Перезапустите панель: {restart_cmd}"

        return {
            "message": message,
            "log": log_output,
            "panel_restarted": panel_restarted,
            "requires_manual_restart": requires_manual_restart,
            "restart_command": restart_cmd,
            "portal_domain": portal_domain,
            "access_url": access_url,
            "publish_mode": mode,
        }

    def start_cidr_runner(self, task_id: str, runner: Callable) -> None:
        progress_lock = threading.Lock()
        progress_state = {"last_at": 0.0, "last_pct": -1, "last_stage": ""}

        def _progress_callback(percent: int, stage: str) -> None:
            pct = max(0, min(99, int(percent)))
            stage_str = str(stage or "Выполняется операция…")
            now = time.monotonic()
            skip_percent = False
            with progress_lock:
                stage_changed = stage_str != progress_state["last_stage"]
                if (
                    pct < 99
                    and not stage_changed
                    and (now - progress_state["last_at"]) < 1.5
                    and pct <= progress_state["last_pct"] + 1
                ):
                    return
                if (
                    pct < 99
                    and (now - progress_state["last_at"]) < 1.5
                    and pct <= progress_state["last_pct"] + 1
                ):
                    skip_percent = True
                progress_state["last_at"] = now
                progress_state["last_stage"] = stage_str
                if not skip_percent:
                    progress_state["last_pct"] = pct

            fields: dict[str, Any] = {
                "status": "running",
                "progress_stage": stage_str,
                "message": stage_str,
            }
            if not skip_percent:
                fields["progress_percent"] = pct
            self.update_background_task(task_id, **fields)

        def _worker() -> None:
            self.update_background_task(
                task_id,
                status="running",
                progress_percent=1,
                progress_stage="Подготовка к выполнению…",
                started_at=datetime.now(timezone.utc),
            )
            try:
                result = runner(_progress_callback) or {}
                if not bool(result.get("success")):
                    self.update_background_task(
                        task_id,
                        status="failed",
                        progress_percent=100,
                        progress_stage="Операция завершилась с ошибкой",
                        message=str(result.get("message") or "Операция завершилась с ошибкой")[:255],
                        error=str(result.get("message") or "Операция завершилась с ошибкой"),
                        output=json.dumps(result, ensure_ascii=False),
                        finished_at=datetime.now(timezone.utc),
                    )
                    return
                self.update_background_task(
                    task_id,
                    status="completed",
                    progress_percent=100,
                    progress_stage="Операция успешно завершена",
                    message=str(result.get("message") or "Операция завершена")[:255],
                    error=None,
                    output=json.dumps(result, ensure_ascii=False),
                    finished_at=datetime.now(timezone.utc),
                )
            except Exception as exc:
                logger.exception("CIDR background task failed (%s): %s", task_id, exc)
                self.update_background_task(
                    task_id,
                    status="failed",
                    progress_percent=100,
                    progress_stage="Операция завершилась с ошибкой",
                    message="Операция завершилась с ошибкой",
                    error=self.exception_text(exc),
                    finished_at=datetime.now(timezone.utc),
                )

        self.update_background_task(
            task_id,
            status="running",
            progress_percent=1,
            progress_stage="Запуск фоновой задачи…",
            started_at=datetime.now(timezone.utc),
        )
        _submit_in_current_context(_worker)

    def build_accepted_payload(self, task: BackgroundTask, message: str) -> dict[str, Any]:
        from app.config import get_settings
        from app.services.panel_paths import api_prefix

        payload = self.serialize_background_task(task)
        payload.update(
            {
                "success": True,
                "queued": True,
                "message": message,
                "status_url": f"{api_prefix(get_settings())}/tasks/{task.id}",
            }
        )
        return payload


def _subject_node_id(subject_key: str | None) -> int | None:
    """Node id from a ``node:<id>:<scope>`` subject key; None when not pinned."""
    parts = (subject_key or "").split(":")
    if len(parts) >= 2 and parts[0] == "node":
        try:
            return int(parts[1])
        except ValueError:
            return None
    return None


def find_active_heavy_apply_task(
    db: Session,
    *,
    node_id: int | None = None,
) -> BackgroundTask | None:
    """Unfinished heavy apply task, newest first.

    ``node_id`` only narrows node-pinned tasks (``config_apply``,
    ``recreate_profiles``): a task without a node in its subject key may act on
    any node and therefore conflicts with every node.
    """
    active = list(
        db.query(BackgroundTask)
        .filter(
            BackgroundTask.task_type.in_(HEAVY_APPLY_TASK_TYPES),
            BackgroundTask.status.in_(["queued", "running"]),
        )
        .order_by(BackgroundTask.created_at.desc())
        .all()
    )
    for task in active:
        if node_id is None:
            return task
        pinned = _subject_node_id(task.subject_key)
        if pinned is None or pinned == node_id:
            return task
    return None


def assert_heavy_apply_idle(db: Session, *, node_id: int | None = None) -> None:
    """Reject a second heavy apply with 409 while another one is unfinished."""
    active = find_active_heavy_apply_task(db, node_id=node_id)
    if active is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Применение уже выполняется: {active.task_type}",
        )


background_task_service = BackgroundTaskService()
