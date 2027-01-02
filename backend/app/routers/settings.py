import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_admin
from app.config import get_settings as load_app_config
from app.database import get_db
from app.models import User
from app.schemas import (
    AppSettingsResponse,
    AppSettingsUpdate,
    MonitorSettingsResponse,
    MonitorSettingsUpdate,
    RetentionSettingsResponse,
    StorageCleanupRequest,
    RetentionSettingsUpdate,
    SelfServiceLimitsResponse,
    SelfServiceLimitsUpdate,
    UserGraceSettingsResponse,
    UserGraceSettingsUpdate,
    VisibleVpnProfilesDefaultResponse,
    VisibleVpnProfilesDefaultUpdate,
    VisibleVpnProfilesPolicy,
)
from app.services.admin_notify import admin_notify_service
from app.services.env_file import RETENTION_ENV_PREFIXES, EnvFileService, adopt_env_file_settings
from app.services.file_editor import EDITABLE_FILES, normalize_edit_file
from app.services.node_manager import get_active_adapter, get_active_node, get_node_antizapret_path
from app.services.config_apply_queue import enqueue_doall_and_replicate
from app.services.node_sync.groups import require_ha_primary_for_config_ops
from app.services.noc_schedule import parse_cron_dow, parse_hhmm
from app.services.notify_time import (
    _normalize_timezone_name,
    get_client_timezone_from_request,
    remember_client_timezone,
)
from app.services.self_service import get_self_service_limits, set_self_service_limits
from app.services.user_grace import ALLOWED_MONTHS, get_grace_months, set_grace_months
from app.services.vpn_profile_visibility import (
    get_default_visible_vpn_profiles,
    set_default_visible_vpn_profiles,
)
router = APIRouter(prefix="/settings", tags=["settings"])
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


_CONFIG_FILE_NAMES = (
    "include-hosts.txt",
    "exclude-hosts.txt",
    "include-ips.txt",
    "exclude-ips.txt",
    "allow-ips.txt",
)

_SETTINGS_FIELD_TO_FILE_KEY: dict[str, str] = {
    "include_hosts": "include_hosts",
    "exclude_hosts": "exclude_hosts",
    "include_ips": "include_ips",
    "exclude_ips": "exclude_ips",
    "allow_ips": "allow_ips",
}


def _settings_response(
    current_user: User,
    *,
    db: Session,
    is_admin: bool,
    node,
    file_contents: dict[str, str],
    apply_task_id: str | None,
) -> AppSettingsResponse:
    """Build the payload from values already known to the caller (no node reads)."""
    return AppSettingsResponse(
        theme=current_user.theme,
        timezone=current_user.timezone,
        noc_daily_time=current_user.noc_daily_time,
        noc_weekly_dow=current_user.noc_weekly_dow,
        noc_weekly_time=current_user.noc_weekly_time,
        antizapret_path=str(get_node_antizapret_path(db)) if is_admin else "",
        include_hosts=file_contents.get("include-hosts.txt", ""),
        exclude_hosts=file_contents.get("exclude-hosts.txt", ""),
        include_ips=file_contents.get("include-ips.txt", ""),
        exclude_ips=file_contents.get("exclude-ips.txt", ""),
        allow_ips=file_contents.get("allow-ips.txt", ""),
        node_id=node.id,
        node_name=node.name,
        apply_task_id=apply_task_id,
    )


@router.get("", response_model=AppSettingsResponse)
def get_settings(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    apply_task_id: str | None = None,
):
    is_admin = current_user.role.value == "admin"
    node = get_active_node(db)
    file_contents: dict[str, str] = {}
    if is_admin:
        adapter = get_active_adapter(db)
        file_contents = {name: adapter.read_config_file(name) for name in _CONFIG_FILE_NAMES}

    return _settings_response(
        current_user,
        db=db,
        is_admin=is_admin,
        node=node,
        file_contents=file_contents,
        apply_task_id=apply_task_id,
    )


@router.patch("", response_model=AppSettingsResponse)
def update_settings(
    payload: AppSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    config_changed = False
    apply_task_id: str | None = None
    node = get_active_node(db)

    if payload.theme is not None:
        current_user.theme = payload.theme
        db.add(current_user)

    if payload.timezone is not None:
        tz_raw = payload.timezone.strip()
        if tz_raw == "":
            current_user.timezone = ""
        else:
            normalized = _normalize_timezone_name(tz_raw)
            if normalized is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Неизвестный часовой пояс: {tz_raw}",
                )
            current_user.timezone = normalized
        db.add(current_user)
        # Keep last-seen browser TZ for Telegram when profile is "follow browser".
        remember_client_timezone(
            db,
            current_user,
            get_client_timezone_from_request(request),
            commit=False,
        )

    noc_fields_present = any(
        v is not None
        for v in [payload.noc_daily_time, payload.noc_weekly_dow, payload.noc_weekly_time]
    )
    if noc_fields_present:
        if current_user.role.value != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Только администратор может менять расписание NOC-сводок",
            )
        if payload.noc_daily_time is not None:
            raw = payload.noc_daily_time.strip()
            if raw and parse_hhmm(raw) is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Некорректное время ежедневной NOC-сводки",
                )
            current_user.noc_daily_time = raw
        if payload.noc_weekly_time is not None:
            raw = payload.noc_weekly_time.strip()
            if raw and parse_hhmm(raw) is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Некорректное время еженедельной NOC-сводки",
                )
            current_user.noc_weekly_time = raw
        if payload.noc_weekly_dow is not None:
            raw = payload.noc_weekly_dow.strip()
            if raw and parse_cron_dow(raw) is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Некорректный день недели для NOC-сводки",
                )
            current_user.noc_weekly_dow = raw
        db.add(current_user)

    lists_sent = any(getattr(payload, name) is not None for name in _SETTINGS_FIELD_TO_FILE_KEY)
    # Theme and timezone belong to the user, not to the node: a replica must not refuse them.
    if current_user.role.value == "admin" and lists_sent:
        require_ha_primary_for_config_ops(db)
        adapter = get_active_adapter(db)
        changed_file_keys: list[str] = []
        content_overrides: dict[str, str] = {}
        payload_fields = payload.model_dump(exclude_unset=True)
        # All lists are checked before the first one is written.
        file_texts = {
            field_name: normalize_edit_file(file_key, payload_fields[field_name])
            for field_name, file_key in _SETTINGS_FIELD_TO_FILE_KEY.items()
            if payload_fields.get(field_name) is not None
        }
        for field_name, file_key in _SETTINGS_FIELD_TO_FILE_KEY.items():
            if field_name not in file_texts:
                continue
            content = file_texts[field_name]
            adapter.write_config_file(EDITABLE_FILES[file_key], content)
            changed_file_keys.append(file_key)
            content_overrides[file_key] = content
            config_changed = True

        if config_changed:
            task = enqueue_doall_and_replicate(
                node_id=node.id,
                file_keys=changed_file_keys,
                content_overrides=content_overrides,
                created_by_username=current_user.username,
                run_doall=True,
                run_replicate=True,
                queued_message="Списки AntiZapret сохранены — doall в фоне…",
            )
            apply_task_id = task.id
            admin_notify_service.send_settings_change(
                db,
                actor_username=current_user.username,
                settings_key="settings_run_doall",
                details=f"queued:{task.id}",
                node_id=node.id,
                node_name=node.name,
                client_timezone=get_client_timezone_from_request(request),
            )
        # Ответ собирается из записанного здесь: второй поход на узел за теми же
        # пятью файлами не нужен (core-04-F13). Не переданные списки — пустые.
        file_contents = {EDITABLE_FILES[key]: content for key, content in content_overrides.items()}
    else:
        file_contents = {}
        if any(
            v is not None
            for v in [payload.include_hosts, payload.exclude_hosts, payload.include_ips, payload.exclude_ips, payload.allow_ips]
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Только администратор может менять списки AntiZapret")

    db.commit()
    db.refresh(current_user)
    return _settings_response(
        current_user,
        db=db,
        is_admin=current_user.role.value == "admin",
        node=node,
        file_contents=file_contents,
        apply_task_id=apply_task_id,
    )


@router.post("/recreate-profiles", status_code=status.HTTP_202_ACCEPTED)
def recreate_profiles(
    request: Request = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    from app.services import admin_maintenance_operations
    from app.services.admin_action_context import actor_from_request

    return admin_maintenance_operations.recreate_profiles(db, actor_from_request(admin, request))


@router.get("/monitor", response_model=MonitorSettingsResponse)
def get_monitor_settings(_: User = Depends(require_admin)):
    from app.services import admin_maintenance_operations

    return admin_maintenance_operations.get_monitor_settings()


@router.patch("/monitor", response_model=MonitorSettingsResponse)
def update_monitor_settings(
    payload: MonitorSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    from app.services import admin_maintenance_operations
    from app.services.admin_action_context import actor_from_request

    return admin_maintenance_operations.update_monitor_settings(
        db, payload, actor_from_request(admin, request)
    )


@router.get("/maintenance/history")
def get_maintenance_history(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    from app.services.admin_maintenance_operations import maintenance_history

    return maintenance_history(db)


@router.get("/storage")
def storage_overview(db: Session = Depends(get_db), _: User = Depends(require_admin),
                     days_override: int | None = Query(None, ge=1, le=3650)):
    from app.services.retention import storage_report

    adopt_env_file_settings(RETENTION_ENV_PREFIXES, ENV_FILE)
    return storage_report(db, days_override)


@router.post("/storage/cleanup")
def storage_cleanup(payload: StorageCleanupRequest, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    from app.services.retention import manual_cleanup_result

    adopt_env_file_settings(RETENTION_ENV_PREFIXES, ENV_FILE)
    return manual_cleanup_result(db, payload, admin)


@router.get("/retention", response_model=RetentionSettingsResponse)
def get_retention_settings(_: User = Depends(require_admin)):
    adopt_env_file_settings(RETENTION_ENV_PREFIXES, ENV_FILE)
    cfg = load_app_config()
    return RetentionSettingsResponse(
        enabled=cfg.retention_enabled,
        interval_hours=cfg.retention_interval_hours,
        first_run=cfg.retention_first_run,
        timezone=cfg.retention_timezone,
        pressure=cfg.retention_pressure,
        threshold=cfg.retention_threshold,
        notify=cfg.retention_notify,
        traffic_sample_retention_days=cfg.traffic_sample_retention_days,
        traffic_session_retention_days=cfg.traffic_session_retention_days,
        action_log_retention_days=cfg.action_log_retention_days,
        resource_metrics_retention_days=cfg.resource_metrics_retention_days,
        panel_resource_metrics_retention_days=cfg.panel_resource_metrics_retention_days,
    )


@router.patch("/retention", response_model=RetentionSettingsResponse)
def update_retention_settings(
    payload: RetentionSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    env_service = EnvFileService(ENV_FILE)

    for field in ("timezone", "first_run", "threshold", "pressure", "notify"):
        value = getattr(payload, field)
        if value is not None:
            key = "RETENTION_" + field.upper()
            raw = str(value).lower() if isinstance(value, bool) else str(value)
            env_service.set_env_value(key, raw)
            os.environ[key] = raw
    if payload.enabled is not None:
        env_service.set_env_value("RETENTION_ENABLED", "true" if payload.enabled else "false")
        os.environ["RETENTION_ENABLED"] = "true" if payload.enabled else "false"
    if payload.interval_hours is not None:
        env_service.set_env_value("RETENTION_INTERVAL_HOURS", str(payload.interval_hours))
        os.environ["RETENTION_INTERVAL_HOURS"] = str(payload.interval_hours)
    if payload.traffic_sample_retention_days is not None:
        env_service.set_env_value("TRAFFIC_SAMPLE_RETENTION_DAYS", str(payload.traffic_sample_retention_days))
        os.environ["TRAFFIC_SAMPLE_RETENTION_DAYS"] = str(payload.traffic_sample_retention_days)
    if payload.traffic_session_retention_days is not None:
        env_service.set_env_value("TRAFFIC_SESSION_RETENTION_DAYS", str(payload.traffic_session_retention_days))
        os.environ["TRAFFIC_SESSION_RETENTION_DAYS"] = str(payload.traffic_session_retention_days)
    if payload.action_log_retention_days is not None:
        env_service.set_env_value("ACTION_LOG_RETENTION_DAYS", str(payload.action_log_retention_days))
        os.environ["ACTION_LOG_RETENTION_DAYS"] = str(payload.action_log_retention_days)
    if payload.resource_metrics_retention_days is not None:
        env_service.set_env_value("RESOURCE_METRICS_RETENTION_DAYS", str(payload.resource_metrics_retention_days))
        os.environ["RESOURCE_METRICS_RETENTION_DAYS"] = str(payload.resource_metrics_retention_days)
    if payload.panel_resource_metrics_retention_days is not None:
        env_service.set_env_value(
            "PANEL_RESOURCE_METRICS_RETENTION_DAYS",
            str(payload.panel_resource_metrics_retention_days),
        )
        os.environ["PANEL_RESOURCE_METRICS_RETENTION_DAYS"] = str(payload.panel_resource_metrics_retention_days)

    load_app_config.cache_clear()
    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="settings_retention_update",
        client_timezone=get_client_timezone_from_request(request),
    )
    from app.services.action_log import log_action

    saved = get_retention_settings(admin)
    schedule = f"{saved.first_run or 'сразу'} {saved.timezone}, каждые {saved.interval_hours} ч"
    log_action(db, action="storage_policy", username=admin.username, user_id=admin.id, details=(
        f"Автоочистка: {schedule if saved.enabled else 'выключена'}. "
        f"Порог: {str(saved.threshold) + '%' if saved.pressure else 'выключен'}. "
        f"Оповещения: {'да' if saved.notify else 'нет'}. Сроки (дн.): трафик {saved.traffic_sample_retention_days}, "
        f"сессии {saved.traffic_session_retention_days}, журнал {saved.action_log_retention_days}, "
        f"метрики узлов {saved.resource_metrics_retention_days}, панели {saved.panel_resource_metrics_retention_days}."
    ))
    return saved


@router.get("/user-vpn-visibility-default", response_model=VisibleVpnProfilesDefaultResponse)
def get_user_vpn_visibility_default(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    policy = get_default_visible_vpn_profiles(db)
    return VisibleVpnProfilesDefaultResponse(policy=VisibleVpnProfilesPolicy(**policy))


@router.put("/user-vpn-visibility-default", response_model=VisibleVpnProfilesDefaultResponse)
def put_user_vpn_visibility_default(
    payload: VisibleVpnProfilesDefaultUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    policy = set_default_visible_vpn_profiles(db, payload.policy.model_dump())
    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="user_visible_vpn_profiles_default",
        client_timezone=get_client_timezone_from_request(request),
    )
    return VisibleVpnProfilesDefaultResponse(policy=VisibleVpnProfilesPolicy(**policy))


@router.get("/user-grace", response_model=UserGraceSettingsResponse)
def get_user_grace_settings(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Срок удержания конфигов после истечения доступа (месяцы; 0 — выключено)."""
    return UserGraceSettingsResponse(
        grace_months=get_grace_months(db),
        allowed_months=sorted(ALLOWED_MONTHS),
    )


@router.patch("/user-grace", response_model=UserGraceSettingsResponse)
def update_user_grace_settings(
    payload: UserGraceSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    try:
        months = set_grace_months(db, payload.grace_months)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.commit()
    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="inactive_user_grace_period_months",
        details=f"grace_months={months}",
        client_timezone=get_client_timezone_from_request(request),
    )
    return UserGraceSettingsResponse(grace_months=months, allowed_months=sorted(ALLOWED_MONTHS))


@router.get("/self-service", response_model=SelfServiceLimitsResponse)
def get_self_service_limits_settings(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    return SelfServiceLimitsResponse(**get_self_service_limits(db))


@router.patch("/self-service", response_model=SelfServiceLimitsResponse)
def update_self_service_limits_settings(
    payload: SelfServiceLimitsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    before = get_self_service_limits(db)
    after = set_self_service_limits(db, **payload.model_dump(exclude_none=True))
    db.commit()
    changed = " ".join(f"{key}={before[key]}→{after[key]}" for key in after if before[key] != after[key])
    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="settings_self_service_limits_update",
        details=changed or None,
        client_timezone=get_client_timezone_from_request(request),
    )
    return SelfServiceLimitsResponse(**after)
