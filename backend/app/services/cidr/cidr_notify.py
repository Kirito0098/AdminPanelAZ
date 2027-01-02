"""Telegram alerts for CIDR pipeline failures."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.services.plural import NODES, ON_NODES, plural_ru
from app.services.admin_notify import admin_notify_service
from app.services.app_setting_store import _get_setting, _set_setting

logger = logging.getLogger(__name__)

CIDR_INGEST_NOTIFY_STATE_KEY = "cidr_ingest_notify_state"
CIDR_INGEST_NOTIFY_COOLDOWN_SECONDS = 7 * 24 * 3600


def _ingest_notify_signature(result: dict[str, Any]) -> str:
    status = str(result.get("status") or "")
    per_provider = result.get("per_provider") or {}
    problems: list[str] = []
    if isinstance(per_provider, dict):
        for name, info in sorted(per_provider.items()):
            if not isinstance(info, dict):
                continue
            provider_status = str(info.get("status") or "")
            if provider_status in ("error", "partial"):
                problems.append(f"{name}:{provider_status}")
    return json.dumps(
        {
            "status": status,
            "updated": int(result.get("providers_updated") or 0),
            "failed": int(result.get("providers_failed") or 0),
            "problems": problems,
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def _should_notify_ingest(db: Session, signature: str, *, now: datetime) -> bool:
    try:
        raw = _get_setting(db, CIDR_INGEST_NOTIFY_STATE_KEY, "{}")
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict) or data.get("signature") != signature:
        return True
    try:
        last = datetime.fromisoformat(str(data.get("at") or ""))
    except ValueError:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (now - last).total_seconds() >= CIDR_INGEST_NOTIFY_COOLDOWN_SECONDS


def _mark_ingest_notified(db: Session, signature: str, *, now: datetime) -> None:
    _set_setting(
        db,
        CIDR_INGEST_NOTIFY_STATE_KEY,
        json.dumps({"signature": signature, "at": now.isoformat()}, ensure_ascii=False),
        commit=True,
    )


def _clear_ingest_notify_state(db: Session) -> None:
    try:
        raw = _get_setting(db, CIDR_INGEST_NOTIFY_STATE_KEY, "{}")
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return
    if isinstance(data, dict) and data.get("signature"):
        _set_setting(db, CIDR_INGEST_NOTIFY_STATE_KEY, "{}", commit=True)


def _format_deploy_failure_details(result: dict[str, Any]) -> str:
    per_node = result.get("per_node") or []
    failed = [entry for entry in per_node if entry.get("status") == "failed"]
    skipped = [entry for entry in per_node if entry.get("status") == "skipped"]

    parts: list[str] = []
    message = str(result.get("message") or "").strip()
    if message:
        parts.append(message)

    if failed:
        labels = []
        for entry in failed[:5]:
            name = entry.get("node_name") or f"#{entry.get('node_id')}"
            err = str(entry.get("error") or "").strip()
            if err:
                labels.append(f"{name}: {err[:120]}")
            else:
                labels.append(str(name))
        suffix = f" (+{len(failed) - 5})" if len(failed) > 5 else ""
        parts.append(f"Ошибки на {plural_ru(len(failed), ON_NODES)}: {', '.join(labels)}{suffix}")

    if skipped and not failed:
        labels = [entry.get("node_name") or f"#{entry.get('node_id')}" for entry in skipped[:5]]
        suffix = f" (+{len(skipped) - 5})" if len(skipped) > 5 else ""
        parts.append(f"Пропущено {plural_ru(len(skipped), NODES)}: {', '.join(labels)}{suffix}")

    deploy_failed = result.get("deploy", {}).get("failed") or []
    if deploy_failed and not failed:
        first = deploy_failed[0]
        parts.append(f"Файл {first.get('file', '?')}: {first.get('error', 'ошибка')}")

    return " · ".join(parts) if parts else "Развёртывание CIDR завершилось с ошибкой"


def _format_ingest_partial_details(result: dict[str, Any]) -> str:
    parts: list[str] = []
    updated = int(result.get("providers_updated") or 0)
    failed = int(result.get("providers_failed") or 0)
    parts.append(f"Обновлено: {updated}, ошибок: {failed}")

    per_provider = result.get("per_provider") or {}
    problem_providers: list[str] = []
    for name, info in per_provider.items():
        if not isinstance(info, dict):
            continue
        status = str(info.get("status") or "")
        if status in ("error", "partial"):
            problem_providers.append(str(name))

    if problem_providers:
        labels = problem_providers[:8]
        suffix = f" (+{len(problem_providers) - 8})" if len(problem_providers) > 8 else ""
        parts.append(f"Проблемные: {', '.join(labels)}{suffix}")

    return " · ".join(parts) if parts else "Обновление CIDR БД завершилось частично"


def _format_ingest_failure_details(result: dict[str, Any]) -> str:
    if result.get("source") == "github":
        return f"Загрузка снимка GitHub · {result.get('message') or 'ошибка загрузки'}"
    details = _format_ingest_partial_details(result)
    return f"Все провайдеры недоступны · {details}"


def maybe_notify_ingest_partial(
    db: Session,
    result: dict[str, Any],
    *,
    triggered_by: str | None = None,
) -> None:
    if result.get("dry_run"):
        return
    status = str(result.get("status") or "")
    now = datetime.now(timezone.utc)
    if status == "error":
        signature = _ingest_notify_signature(result)
        if not _should_notify_ingest(db, signature, now=now):
            return
        admin_notify_service.send_cidr_ingest_partial(
            db,
            details=_format_ingest_failure_details(result),
            actor_username=triggered_by,
        )
        _mark_ingest_notified(db, signature, now=now)
        return
    if status != "partial":
        if status == "ok":
            _clear_ingest_notify_state(db)
        return
    signature = _ingest_notify_signature(result)
    if not _should_notify_ingest(db, signature, now=now):
        return
    admin_notify_service.send_cidr_ingest_partial(
        db,
        details=_format_ingest_partial_details(result),
        actor_username=triggered_by,
    )
    _mark_ingest_notified(db, signature, now=now)


def maybe_notify_deploy_failed(
    db: Session,
    result: dict[str, Any],
    *,
    triggered_by: str | None = None,
) -> None:
    if bool(result.get("success")) or bool(result.get("noop")):
        return
    nodes_failed = int(result.get("nodes_failed") or 0)
    nodes_deployed = int(result.get("nodes_deployed") or 0)
    nodes_skipped = int(result.get("nodes_skipped") or 0)
    if nodes_failed == 0 and nodes_deployed == 0 and nodes_skipped > 0:
        return
    admin_notify_service.send_cidr_deploy_failed(
        db,
        details=_format_deploy_failure_details(result),
        actor_username=triggered_by,
    )


def _format_rollback_failure_details(result: dict[str, Any]) -> str:
    parts: list[str] = []
    message = str(result.get("message") or "").strip()
    if message:
        parts.append(message)
    missing = result.get("missing") or []
    if missing:
        parts.append(f"Не найдено: {', '.join(missing[:5])}")
    deploy = result.get("deploy") or {}
    failed = deploy.get("failed") or []
    if failed:
        first = failed[0]
        parts.append(f"Deploy {first.get('file', '?')}: {first.get('error', 'ошибка')}")
    return " · ".join(parts) if parts else "Откат CIDR завершился с ошибкой"


def maybe_notify_rollback_failed(
    db: Session,
    result: dict[str, Any],
    *,
    triggered_by: str | None = None,
) -> None:
    if bool(result.get("success")):
        return
    if "per_node" in result or "deploy" in result:
        return
    admin_notify_service.send_cidr_rollback_failed(
        db,
        details=_format_rollback_failure_details(result),
        actor_username=triggered_by,
    )
