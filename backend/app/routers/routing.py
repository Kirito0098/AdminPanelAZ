import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.cidr_database import get_cidr_db
from app.database import get_db
from app.models import BackgroundTask, User
from app.schemas import (
    AntizapretSettingFieldSchema,
    AntizapretSettingsResponse,
    AntizapretSettingsUpdateResponse,
    RoutingOverview,
)
from app.services.antizapret_params import RUNTIME_RESTART_KEYS, needs_antizapret_restart
from app.services.action_log import log_action
from app.services.antizapret_settings import (
    VERIFIED_WRITE_TYPES,
    az_host_updates_conflict_with_panel_domain,
    build_schema,
    filter_known_keys,
    normalize_choice_settings,
    openvpn_backup_tcp_conflict_warnings,
    setting_write_mismatch_warnings,
)
from app.services.background_tasks import (
    assert_heavy_apply_idle,
    background_task_service,
    find_active_heavy_apply_task,
)
from app.services.cidr.pipeline.db_service import CidrDbUpdaterService
from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY
from app.services.cidr.route_forecast import route_forecast
from app.services.env_file import EnvFileService
from app.services.ip_restriction import ip_restriction_service
from app.services.kresd_subnets import refuse_client_subnet_switch
from app.services.file_editor import normalize_ip_list
from app.services.node_manager import get_active_adapter, get_active_node, get_adapter_for_node
from app.services.node_sync.antizapret_sync import enqueue_ha_routing_apply_replicas, replicate_antizapret_settings
from app.services.node_sync.groups import find_sync_group_for_primary, is_auto_sync_enabled, require_ha_primary_for_config_ops
from app.services.node_sync.provider_sync import (
    deploy_compiled_providers_to_replicas,
    replicate_provider_content,
    replicate_provider_enabled,
)
from app.services.profile_delivery import load_node_remote_hosts

_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/routing", tags=["routing"])


def _replica_error_warnings(errors: list[dict[str, Any]]) -> list[str]:
    return [
        f"HA replica «{item.get('node_name') or item.get('node_id')}»: {item.get('error')}"
        for item in errors
    ]


def _enqueue_routing_apply_tasks(
    db: Session,
    *,
    created_by_username: str,
    replica_entries: list[dict[str, Any]] | None = None,
) -> BackgroundTask | None:
    """Enqueue routing apply on primary and HA replicas (independent background tasks)."""
    if background_task_service.find_active_task("routing_apply"):
        return None

    # Pin the node: activating another node in a parallel tab must not redirect this task.
    node_id = get_active_node(db).id
    if find_active_heavy_apply_task(db, node_id=node_id):
        logger.info("routing apply skipped: another heavy apply is running")
        return None

    def _callable(progress_updater=None):
        from app.database import SessionLocal
        from app.models import Node
        from app.services.node_manager import get_adapter_for_node

        worker_db = SessionLocal()
        try:
            node = worker_db.get(Node, node_id)
            if node is None:
                raise RuntimeError(f"Узел {node_id} больше не существует — применение маршрутизации отменено")
            return background_task_service.task_routing_apply(
                get_adapter_for_node(node),
                progress_updater,
                hosts=load_node_remote_hosts(worker_db, node.id),
                ensure_openvpn_multihome=bool(node.openvpn_multihome),
            )
        finally:
            worker_db.close()

    task = background_task_service.enqueue_background_task(
        "routing_apply",
        _callable,
        created_by_username=created_by_username,
        queued_message="Применение маршрутизации поставлено в очередь",
    )

    group = find_sync_group_for_primary(db, node_id)
    if group and is_auto_sync_enabled(group):
        enqueue_ha_routing_apply_replicas(
            db,
            group,
            created_by_username=created_by_username,
            entries=replica_entries,
        )

    return task


def _enqueue_routing_sync_task(
    db: Session,
    *,
    created_by_username: str,
) -> BackgroundTask:
    """Enqueue provider sync on the active node and HA deploy to replicas."""
    node_id = get_active_node(db).id

    def _callable(progress_updater=None):
        from app.database import SessionLocal
        from app.models import Node
        from app.services.node_manager import get_adapter_for_node

        worker_db = SessionLocal()
        try:
            node = worker_db.get(Node, node_id)
            if node is None:
                raise RuntimeError(f"Узел {node_id} больше не существует — синхронизация провайдеров отменена")
            adapter = get_adapter_for_node(node)
            if progress_updater:
                progress_updater(20, "Синхронизация провайдеров…")
            result = adapter.sync_cidr_providers()
            group = find_sync_group_for_primary(worker_db, node_id)
            if group and is_auto_sync_enabled(group):
                ha_deploy = deploy_compiled_providers_to_replicas(
                    worker_db, group, adapter, sync_result=result
                )
                result = {**result, "ha_deploy": ha_deploy}
                from app.services.cidr.pipeline.orchestrator import _ha_replica_warnings

                ha_warnings = _ha_replica_warnings({"ha_replicas": ha_deploy})
                if ha_warnings:
                    result = {**result, "warnings": ha_warnings}
            return {
                "success": True,
                "message": "Провайдеры синхронизированы",
                "output": json.dumps(result, ensure_ascii=False, default=str),
            }
        finally:
            worker_db.close()

    return background_task_service.enqueue_background_task(
        "routing_sync",
        _callable,
        created_by_username=created_by_username,
        queued_message="Синхронизация провайдеров поставлена в очередь",
    )


class ContentUpdate(BaseModel):
    content: str = ""


class ProviderEnabledUpdate(BaseModel):
    enabled: bool


@router.get("/overview", response_model=RoutingOverview)
def routing_overview(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    data = adapter.get_routing_overview()
    return RoutingOverview(
        **data,
        timestamp=datetime.utcnow(),
        node_id=node.id,
        node_name=node.name,
    )


@router.get("/forecast")
def routing_forecast(node_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    node = get_active_node(db)
    if node.id != node_id:
        raise HTTPException(409, "Узел изменился. Обновите обзор.")
    adapter = get_adapter_for_node(node)
    db.rollback()
    return route_forecast(adapter, node_id)


@router.get("/providers/{filename}")
def get_provider(filename: str, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    return get_active_adapter(db).get_provider_content(filename)


def _import_custom_provider_to_db(db: Session, cidr_db: Session, before: str, after: str) -> str | None:
    """Bring an edit of the manual list into the CIDR DB; return a warning on failure."""
    svc = CidrDbUpdaterService(db=db, cidr_db=cidr_db)
    try:
        svc.edit_custom_list(before, after)
        import_result = svc.refresh_all_providers(
            triggered_by="panel:custom-ips",
            selected_files=[CUSTOM_PROVIDER_KEY],
        )
    except Exception as exc:
        logger.warning("CIDR DB import of %s failed: %s", CUSTOM_PROVIDER_KEY, exc, exc_info=True)
        return f"Файл {CUSTOM_PROVIDER_KEY} сохранён, но импорт в CIDR БД не удался: {exc}"
    finally:
        svc.close()

    if import_result.get("success"):
        return None
    provider = (import_result.get("per_provider") or {}).get(CUSTOM_PROVIDER_KEY) or {}
    error = provider.get("error") or import_result.get("message") or import_result.get("status")
    logger.warning("CIDR DB import of %s failed: %s", CUSTOM_PROVIDER_KEY, error)
    return f"Файл {CUSTOM_PROVIDER_KEY} сохранён, но импорт в CIDR БД не удался: {error}"


@router.put("/providers/{filename}")
def save_provider(
    filename: str,
    payload: ContentUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
    cidr_db: Session = Depends(get_cidr_db),
    request: Request = None,
):
    require_ha_primary_for_config_ops(db)
    content = normalize_ip_list(payload.content, filename)
    adapter = get_active_adapter(db)
    previous = str(adapter.get_provider_content(filename).get("content") or "") if filename == CUSTOM_PROVIDER_KEY else ""
    result = adapter.save_provider_content(filename, content)
    active_node = get_active_node(db)
    group = find_sync_group_for_primary(db, active_node.id)
    if group and is_auto_sync_enabled(group):
        replicate = replicate_provider_content(db, group, filename, content)
        if replicate.errors:
            result = {
                **result,
                "warnings": [
                    *(result.get("warnings") or []),
                    *_replica_error_warnings(replicate.errors),
                ],
            }
    # The manual list is a DB provider: without the import the next compile drops the edit.
    if filename == CUSTOM_PROVIDER_KEY:
        warning = _import_custom_provider_to_db(db, cidr_db, previous, content)
        if warning:
            result = {**result, "warnings": [*result.get("warnings", []), warning]}
    log_action(
        db,
        action="routing_provider_save",
        user_id=_.id,
        username=_.username,
        remote_addr=ip_restriction_service.get_client_ip(request) if request is not None else None,
        details=f"{filename}: cidr_count={result.get('cidr_count')}",
    )
    return result


@router.post("/providers/{filename}/enabled")
def toggle_provider(
    filename: str,
    payload: ProviderEnabledUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    require_ha_primary_for_config_ops(db)
    result = get_active_adapter(db).set_provider_enabled(filename, payload.enabled)
    group = find_sync_group_for_primary(db, get_active_node(db).id)
    if group and is_auto_sync_enabled(group):
        replicate = replicate_provider_enabled(db, group, filename, payload.enabled)
        if replicate.errors:
            result = {
                **result,
                "warnings": [
                    *(result.get("warnings") or []),
                    *_replica_error_warnings(replicate.errors),
                ],
            }
    log_action(
        db,
        action="routing_provider_toggle",
        user_id=_.id,
        username=_.username,
        remote_addr=ip_restriction_service.get_client_ip(request) if request is not None else None,
        details=f"{filename}: enabled={payload.enabled}",
    )
    return result


@router.post("/sync", status_code=status.HTTP_202_ACCEPTED)
def sync_providers(
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    require_ha_primary_for_config_ops(db)
    active = background_task_service.find_active_task("routing_sync")
    if active:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "Синхронизация провайдеров уже выполняется",
                "active_task_id": active.id,
            },
        )
    task = _enqueue_routing_sync_task(db, created_by_username=admin.username)
    log_action(
        db,
        action="routing_sync_queued",
        user_id=admin.id,
        username=admin.username,
        remote_addr=ip_restriction_service.get_client_ip(request) if request is not None else None,
        details=f"task_id={getattr(task, 'id', None)}",
    )
    return background_task_service.build_accepted_payload(
        task,
        "Синхронизация провайдеров запущена в фоне",
    )


@router.get("/results")
def result_files(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return get_active_adapter(db).get_route_result_files()


@router.get("/results/{key}")
def result_content(key: str, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    return get_active_adapter(db).get_route_result_content(key)


@router.get("/antizapret-settings/updates")
def list_update_status(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    from app.services.antizapret_updates import update_status

    return update_status(db)


@router.post("/antizapret-settings/retry/{replica_id}", status_code=202)
def retry_list_apply(replica_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    from app.services.node_sync.replica_apply import ROUTING_APPLY, pending_changes

    require_ha_primary_for_config_ops(db)
    group = find_sync_group_for_primary(db, get_active_node(db).id)
    if not group or not is_auto_sync_enabled(group) or not any(
        item.node_id == replica_id and item.operation == ROUTING_APPLY for item in pending_changes(db, group)
    ):
        raise HTTPException(409, "Нет неудачного применения для этой реплики")
    assert_heavy_apply_idle(db)
    if background_task_service.find_active_task("routing_apply_replica"):
        raise HTTPException(409, "Дождитесь завершения применения на репликах")
    entries: list[dict[str, Any]] = []
    enqueue_ha_routing_apply_replicas(
        db, group, created_by_username=admin.username, replica_ids={replica_id}, entries=entries,
    )
    if not entries:
        raise HTTPException(409, "Состав группы изменился")
    log_action(db, action="routing_apply_queued", user_id=admin.id, username=admin.username,
               details=f"replica_id={replica_id} task_id={entries[0]['task_id']}")
    return entries[0]


@router.get("/antizapret-settings", response_model=AntizapretSettingsResponse)
def get_antizapret_settings(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    adapter = get_active_adapter(db)
    node = get_active_node(db)
    settings = normalize_choice_settings(adapter.get_antizapret_settings())
    return AntizapretSettingsResponse(
        settings=settings,
        restart_keys=sorted(RUNTIME_RESTART_KEYS),
        param_schema=[AntizapretSettingFieldSchema(**item) for item in build_schema()],
        node_id=node.id,
        node_name=node.name,
    )


def apply_antizapret_runtime_changes(
    adapter: Any,
    filtered: dict[str, Any],
    result: dict[str, Any],
    *,
    previous_subnets: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Применить файлы, которые setup.sh/update.sh не переписывают, и один раз перезапустить antizapret.

    Порядок важен: ``antizapret.service`` запускает ``/root/antizapret/proxy.py``. Сначала
    патчим ``proxy.py`` (``--fake-cidr``), потом перезапускаем службу — иначе новый fake-пул
    заработает только при следующем перезапуске, а up.sh уже поднимет правила под новые
    подсети. Один рестарт на всю пачку изменений.
    """
    subnets_requested = bool({"alternative_client_ip", "alternative_fake_ip"} & set(filtered))
    subnets_changed = False
    subnets_failed = False
    if subnets_requested:
        try:
            current = adapter.get_antizapret_settings()
            outcome = adapter.apply_client_subnets(
                alternative_client_ip=current.get("alternative_client_ip", "y") == "y",
                alternative_fake_ip=current.get("alternative_fake_ip", "y") == "y",
            )
            result["warnings"].extend(outcome.get("warnings") or [])
            result["restarted"] = [*(result.get("restarted") or []), *(outcome.get("restarted") or [])]
            subnets_changed = bool(outcome.get("changed"))
        except NotImplementedError:
            subnets_failed = True
            result["warnings"].append(
                "Подсети клиентов переключаются только на VPN-узле: обновите node agent на этом узле"
            )
        except Exception as exc:  # noqa: BLE001 — setup уже сохранён, файлы правим best-effort
            subnets_failed = True
            detail = getattr(exc, "detail", str(exc))
            logger.warning("client subnet change failed: %s", detail)
            result["warnings"].append(f"Подсети клиентов не применены к kresd.conf / proxy.py: {detail}")

    # up.sh читает firewall/WARP-ключи только при старте службы: без рестарта правила не меняются.
    rolled_back = False
    if subnets_failed and previous_subnets:
        try:
            adapter.update_antizapret_settings(previous_subnets)
            rolled_back = True
            if set(filtered) <= {"alternative_client_ip", "alternative_fake_ip"}:
                result["changes"] = 0
                result["needs_apply"] = False
            result["warnings"].append(
                "Настройки подсетей в setup возвращены как были — после обновления node agent "
                "переключите их снова"
            )
        except Exception as exc:  # noqa: BLE001 — best-effort откат
            logger.warning("client subnet rollback failed: %s", exc)
            result["warnings"].append(
                f"Не удалось вернуть прежние подсети в setup: {getattr(exc, 'detail', exc)}"
            )

    if subnets_failed and not rolled_back:
        result["warnings"].append(
            "Служба antizapret не перезапущена, чтобы правила не разошлись с proxy.py: "
            "обновите node agent на узле и сохраните настройки ещё раз"
        )
    elif needs_antizapret_restart(filtered) and (result.get("changes") or subnets_changed):
        try:
            adapter.restart_service("antizapret")
            result["antizapret_restarted"] = True
        except Exception as exc:  # noqa: BLE001 — настройки уже сохранены, отдаём предупреждение
            detail = getattr(exc, "detail", str(exc))
            logger.warning("antizapret restart failed after settings save: %s", detail)
            result["warnings"].append(
                f"Служба antizapret не перезапустилась, правила остались прежними: {detail}. "
                "На удалённом узле нужен node agent 1.15.0 или новее (Узлы → Обновить)."
            )
    return result


_MAX_SETTING_VALUE_LEN = 512


def _validate_setting_payload(payload: dict[str, str]) -> None:
    """Reject values that could break the root-readable setup file (setup is KEY=VALUE)."""
    for key, value in payload.items():
        if any(ch in value for ch in ("\r", "\n", "\t")):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{key}: недопустимые символы (перевод строки или табуляция)",
            )
        if len(value) > _MAX_SETTING_VALUE_LEN:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{key}: значение длиннее {_MAX_SETTING_VALUE_LEN} символов",
            )


@router.put("/antizapret-settings", response_model=AntizapretSettingsUpdateResponse)
def put_antizapret_settings(
    payload: dict[str, str],
    apply: bool = Query(False, description="После сохранения поставить apply в очередь (только HA auto)"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    _validate_setting_payload(payload)
    require_ha_primary_for_config_ops(db)
    filtered = filter_known_keys(payload)
    env = EnvFileService(_ENV_FILE)
    host_conflict = az_host_updates_conflict_with_panel_domain(
        filtered,
        env.get_env_value("DOMAIN", ""),
    )
    if host_conflict:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=host_conflict)
    adapter = get_active_adapter(db)
    previous_subnets: dict[str, str] = {}
    if {"alternative_client_ip", "alternative_fake_ip"} & set(filtered):
        try:
            current = adapter.get_antizapret_settings()
        except Exception as exc:  # noqa: BLE001 — откат подсетей best-effort
            logger.warning("cannot read current subnets before save: %s", exc)
            current = {}
        previous_subnets = {
            key: current[key]
            for key in ("alternative_client_ip", "alternative_fake_ip")
            if key in current
        }
    if "alternative_client_ip" in filtered:
        refuse_client_subnet_switch(
            adapter, filtered["alternative_client_ip"], previous_subnets.get("alternative_client_ip")
        )
    try:
        result = adapter.update_antizapret_settings(filtered)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Нет прав на запись") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    https_public_port = env.get_env_value("HTTPS_PUBLIC_PORT", "443") or "443"
    warnings = list(result.get("warnings") or [])
    if any(
        (field["type"] in VERIFIED_WRITE_TYPES or field.get("verify_write")) and field["key"] in filtered
        for field in build_schema()
    ):
        try:
            warnings.extend(setting_write_mismatch_warnings(filtered, adapter.get_antizapret_settings()))
        except Exception as exc:  # noqa: BLE001 — best-effort verification
            logger.warning("antizapret settings write verification failed: %s", exc)
    for warning in openvpn_backup_tcp_conflict_warnings(filtered, https_public_port=https_public_port):
        if warning not in warnings:
            warnings.append(warning)
    result["warnings"] = warnings

    result = apply_antizapret_runtime_changes(adapter, filtered, result, previous_subnets=previous_subnets)

    active_node = get_active_node(db)
    group = find_sync_group_for_primary(db, active_node.id)
    if group and is_auto_sync_enabled(group):
        replication = replicate_antizapret_settings(db, group, filtered)
        if replication.errors:
            result["warnings"] = [
                *(result.get("warnings") or []),
                *_replica_error_warnings(replication.errors),
            ]
        if apply and _enqueue_routing_apply_tasks(db, created_by_username=admin.username) is None:
            result["warnings"] = [
                *(result.get("warnings") or []),
                "Настройки сохранены, но не применены: уже выполняется другое применение. "
                "Дождитесь его окончания и примените ещё раз.",
            ]

    log_action(
        db,
        action="routing_antizapret_settings_update",
        user_id=admin.id,
        username=admin.username,
        remote_addr=ip_restriction_service.get_client_ip(request) if request is not None else None,
        details="keys=" + ",".join(sorted(filtered)),
    )
    return AntizapretSettingsUpdateResponse(**result)


@router.post("/apply", status_code=status.HTTP_202_ACCEPTED)
def apply_routing(
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    request: Request = None,
):
    require_ha_primary_for_config_ops(db)
    active = background_task_service.find_active_task("routing_apply")
    if active:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "Применение маршрутизации уже выполняется",
                "active_task_id": active.id,
            },
        )
    assert_heavy_apply_idle(db)

    replica_entries: list[dict[str, Any]] = []
    task = _enqueue_routing_apply_tasks(
        db,
        created_by_username=admin.username,
        replica_entries=replica_entries,
    )
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Применение маршрутизации уже выполняется",
        )

    payload = background_task_service.build_accepted_payload(
        task,
        "Маршрутизация запущена в фоне (sync + doall.sh)",
    )
    if replica_entries:
        payload["replica_tasks"] = replica_entries
    log_action(
        db,
        action="routing_apply_queued",
        user_id=admin.id,
        username=admin.username,
        remote_addr=ip_restriction_service.get_client_ip(request) if request is not None else None,
        details=f"task_id={getattr(task, 'id', None)}",
    )
    return payload
