import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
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
from app.services.env_file import EnvFileService
from app.services.file_editor import EDITABLE_FILES
from app.services.node_manager import get_active_adapter, get_active_node, get_node_antizapret_path
from app.services.background_tasks import assert_heavy_apply_idle, background_task_service
from app.services.config_apply_queue import enqueue_doall_and_replicate, enqueue_recreate_profiles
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


def _read_config_files_parallel(adapter, filenames: tuple[str, ...]) -> dict[str, str]:
    with ThreadPoolExecutor(max_workers=len(filenames)) as pool:
        contents = list(pool.map(adapter.read_config_file, filenames))
    return dict(zip(filenames, contents, strict=True))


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
        file_contents = _read_config_files_parallel(get_active_adapter(db), _CONFIG_FILE_NAMES)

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

    if current_user.role.value == "admin":
        require_ha_primary_for_config_ops(db)
        adapter = get_active_adapter(db)
        changed_file_keys: list[str] = []
        content_overrides: dict[str, str] = {}
        payload_fields = payload.model_dump(exclude_unset=True)
        for field_name, file_key in _SETTINGS_FIELD_TO_FILE_KEY.items():
            if field_name not in payload_fields:
                continue
            content = payload_fields[field_name]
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
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    require_ha_primary_for_config_ops(db)
    assert_heavy_apply_idle(db)
    node = get_active_node(db)
    task = enqueue_recreate_profiles(node_id=node.id, created_by_username=admin.username)
    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="settings_run_doall",
        details=f"recreate_profiles queued:{task.id}",
        node_id=node.id,
        node_name=node.name,
        client_timezone=get_client_timezone_from_request(request),
    )
    return background_task_service.build_accepted_payload(
        task, "Пересоздание профилей запущено в фоне."
    )


@router.get("/monitor", response_model=MonitorSettingsResponse)
def get_monitor_settings(_: User = Depends(require_admin)):
    cfg = load_app_config()
    return MonitorSettingsResponse(
        cpu_threshold=cfg.monitor_cpu_threshold,
        ram_threshold=cfg.monitor_ram_threshold,
        interval_seconds=cfg.monitor_check_interval_seconds,
        cooldown_minutes=cfg.monitor_cooldown_minutes,
        sustained_seconds=cfg.monitor_sustained_seconds,
    )


@router.patch("/monitor", response_model=MonitorSettingsResponse)
def update_monitor_settings(
    payload: MonitorSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    env_service = EnvFileService(ENV_FILE)
    cfg = load_app_config()
    cpu = payload.cpu_threshold if payload.cpu_threshold is not None else cfg.monitor_cpu_threshold
    ram = payload.ram_threshold if payload.ram_threshold is not None else cfg.monitor_ram_threshold
    interval = payload.interval_seconds if payload.interval_seconds is not None else cfg.monitor_check_interval_seconds
    cooldown = payload.cooldown_minutes if payload.cooldown_minutes is not None else cfg.monitor_cooldown_minutes
    sustained = (
        payload.sustained_seconds
        if payload.sustained_seconds is not None
        else cfg.monitor_sustained_seconds
    )

    env_values = {
        "MONITOR_CPU_THRESHOLD": str(cpu),
        "MONITOR_RAM_THRESHOLD": str(ram),
        "MONITOR_CHECK_INTERVAL_SECONDS": str(interval),
        "MONITOR_COOLDOWN_MINUTES": str(cooldown),
        "MONITOR_SUSTAINED_SECONDS": str(sustained),
    }
    for key, value in env_values.items():
        env_service.set_env_value(key, value)
    os.environ.update(env_values)
    load_app_config.cache_clear()

    admin_notify_service.send_settings_change(
        db,
        actor_username=admin.username,
        settings_key="settings_monitor_update",
        details=f"cpu={cpu}% ram={ram}% interval={interval}s cooldown={cooldown}min sustained={sustained}s",
        client_timezone=get_client_timezone_from_request(request),
    )
    updated = load_app_config()
    return MonitorSettingsResponse(
        cpu_threshold=updated.monitor_cpu_threshold,
        ram_threshold=updated.monitor_ram_threshold,
        interval_seconds=updated.monitor_check_interval_seconds,
        cooldown_minutes=updated.monitor_cooldown_minutes,
        sustained_seconds=updated.monitor_sustained_seconds,
    )


@router.get("/retention", response_model=RetentionSettingsResponse)
def get_retention_settings(_: User = Depends(require_admin)):
    cfg = load_app_config()
    return RetentionSettingsResponse(
        enabled=cfg.retention_enabled,
        interval_hours=cfg.retention_interval_hours,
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
    updated = load_app_config()
    return RetentionSettingsResponse(
        enabled=updated.retention_enabled,
        interval_hours=updated.retention_interval_hours,
        traffic_sample_retention_days=updated.traffic_sample_retention_days,
        traffic_session_retention_days=updated.traffic_session_retention_days,
        action_log_retention_days=updated.action_log_retention_days,
        resource_metrics_retention_days=updated.resource_metrics_retention_days,
        panel_resource_metrics_retention_days=updated.panel_resource_metrics_retention_days,
    )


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
