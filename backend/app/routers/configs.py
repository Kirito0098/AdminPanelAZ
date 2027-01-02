import json
import time

from datetime import datetime

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.services.plural import CLIENTS, plural_ru
from app.auth import get_current_user, require_admin, tg_mini_token_allowed
from app.database import get_db
from app.models import Node, NodeSyncGroup, User, UserRole, VpnConfig, VpnType
from app.schemas import (
    ConfigTagResponse,
    EffectiveVisibleVpnProfilesResponse,
    MessageResponse,
    SelfServiceQuotaResponse,
    VisibleVpnProfilesPolicy,
    VpnConfigAssignableItem,
    VpnConfigCreate,
    VpnConfigHaInfo,
    VpnConfigResponse,
    VpnConfigUpdate,
)
from app.services.action_log import log_action
from app.services.self_service import (
    awg2_ttl_for_actor,
    build_quota_payload,
    enforce_user_can_create_config,
    openvpn_cert_days_for_actor,
)
from app.services.client_portal import revoke_client_portal_links
from app.services.config_access import can_mutate_config, can_view_config, list_accessible_configs
from app.services.client_names import validate_new_client_name
from app.services.config_management import delete_managed_config, update_managed_config
from app.services.config_provisioning import provision_config
from app.services.user_provisioning import is_in_plan_config, user_has_plan
from app.services.background_tasks import background_task_service
from app.services.config_csv_ops import (
    enqueue_config_csv_import,
    iter_config_export_csv,
    parse_import_csv,
    run_config_csv_import,
    should_import_async,
)
from app.services.config_tags import get_tags_for_configs, resolve_config_ids_by_tags
from app.services.file_download import attachment_response
from app.services.client_portal import portal_node_label
from app.services.feature_guards import get_feature_service, module_disabled_message, require_vpn_type
from app.services.ip_restriction import ip_restriction_service
from app.services.node_adapter import NodeAdapter
from app.services.client_local_ip import build_client_local_ip_map
from app.services.config_import import (
    ConfigSyncRemovalNotConfirmed,
    format_config_disk_sync_message,
    import_clients_from_disk,
    list_unmanaged_clients,
)
from app.services.node_manager import get_active_adapter, get_active_node, get_adapter_for_node
from app.services.node_sync.client_sync import (
    enqueue_maybe_replicate_cert_renew,
    maybe_replicate_config_metadata,
)
from app.services.node_sync.groups import (
    build_ha_metadata,
    find_sync_group_containing_node,
    require_ha_primary_for_client_ops,
)
from app.services.openvpn_cert import days_remaining_until, refresh_config_cert_expiry, revoke_superseded_client_certs
from app.services.openvpn_profile_repair import finalize_openvpn_profiles_after_add
from app.services.openvpn_group import (
    filter_openvpn_profile_files,
    list_openvpn_groups,
    set_user_openvpn_group,
)
from app.services.profile_delivery import load_node_remote_hosts, read_profile_files_for_delivery
from app.services.profile_download_name import build_profile_download_filename, enrich_profile_files
from app.services.profile_files import profile_files_batch_key
from app.services.vpn_profile_visibility import (
    POLICY_GROUP_TO_SETTING,
    allowed_openvpn_group_options,
    allowed_openvpn_groups,
    enforce_can_create_vpn_type,
    filter_profile_files,
    parse_user_visible_vpn_profiles,
    profile_file_allowed,
    resolve_effective_visible_vpn_profiles,
    resolve_openvpn_group_for_user,
)

router = APIRouter(prefix="/configs", tags=["configs"])

# Один общий бюджет на последовательный обход клиентов, когда batch-маршрута у агента нет.
PROFILE_FILES_FALLBACK_BUDGET_S = 20.0
MAX_CONFIG_CSV_IMPORT_BYTES = 10 * 1024 * 1024

# Коды node_link_errors: узел недоступен/занят — повтор по одному клиенту только умножает ожидание.
_NODE_LINK_ERROR_CODES = frozenset(
    {"node_unreachable", "node_timeout", "node_busy", "node_auth", "node_tls_mismatch"}
)


def _is_node_link_error(exc: HTTPException) -> bool:
    detail = exc.detail
    return isinstance(detail, dict) and str(detail.get("code") or "") in _NODE_LINK_ERROR_CODES


def _local_ip_for_config(db: Session, config: VpnConfig, adapter: NodeAdapter | None = None) -> str | None:
    try:
        node_adapter = adapter or get_active_adapter(db)
        active = get_active_node(db)
        mapping = build_client_local_ip_map(
            node_adapter,
            db,
            node_id=active.id,
            configs=[config],
        )
        return mapping.get(config.client_name.strip().lower())
    except Exception:
        return None


def _active_node_id(db: Session) -> int:
    return get_active_node(db).id


def _remote_addr(request: Request | None) -> str | None:
    if request is None:
        return None
    return ip_restriction_service.get_client_ip(request)


def _scoped_config_node_id(db: Session) -> int:
    active_node = get_active_node(db)
    group, _role = find_sync_group_containing_node(db, active_node.id)
    return group.primary_node_id if group else active_node.id


def _scoped_config_query(db: Session, query=None):
    base = query if query is not None else db.query(VpnConfig)
    return base.filter(
        VpnConfig.node_id == _scoped_config_node_id(db),
        VpnConfig.ha_primary_config_id.is_(None),
    )


def _get_config_for_active_node(db: Session, config_id: int) -> VpnConfig | None:
    config = db.get(VpnConfig, config_id)
    if not config or config.ha_primary_config_id is not None:
        return None
    active_node = get_active_node(db)
    group, _role = find_sync_group_containing_node(db, active_node.id)
    if group:
        if config.node_id == group.primary_node_id:
            return config
        return None
    if config.node_id == active_node.id:
        return config
    return None


def _get_config_for_viewer(db: Session, current_user: User, config_id: int) -> VpnConfig | None:
    config = _get_config_for_active_node(db, config_id)
    if config is not None or current_user.role == UserRole.admin:
        return config
    return (
        db.query(VpnConfig)
        .filter(
            VpnConfig.id == config_id,
            VpnConfig.owner_id == current_user.id,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .first()
    )


def _ha_info_for_config(
    db: Session,
    config: VpnConfig,
    *,
    ha_groups: dict[int, NodeSyncGroup] | None = None,
) -> VpnConfigHaInfo | None:
    if not config.sync_group_id:
        return None
    if ha_groups is not None:
        group = ha_groups.get(config.sync_group_id)
    else:
        group = db.get(NodeSyncGroup, config.sync_group_id)
    meta = build_ha_metadata(group)
    if not meta:
        return None
    return VpnConfigHaInfo(**meta)


def _can_access_config(user: User, config: VpnConfig, db: Session | None = None) -> bool:
    """View access: owned ∪ whitelist (admin unrestricted)."""
    if db is None:
        if user.role == UserRole.admin:
            return True
        return config.owner_id == user.id
    return can_view_config(user, config, db)


def _to_response(
    config: VpnConfig,
    db: Session,
    include_files: bool = False,
    *,
    openvpn_group: str | None = None,
    adapter: NodeAdapter | None = None,
    profile_files: list[dict[str, str]] | None = None,
    tags: list[ConfigTagResponse] | None = None,
    ha_replicate_warning: str | None = None,
    ha_sync_task_id: str | None = None,
    cert_renew_warning: str | None = None,
    visibility_policy: dict | None = None,
    local_ip: str | None = None,
    viewer: User | None = None,
    owners: dict[int, User] | None = None,
    ha_groups: dict[int, NodeSyncGroup] | None = None,
    node_label: str | None = None,
    on_active_node: bool = True,
) -> VpnConfigResponse:
    if owners is not None:
        owner = owners.get(config.owner_id)
    else:
        owner = db.query(User).filter(User.id == config.owner_id).first()
    # C7: owner id/username only for admin or the owner (grantee sees neither).
    # No viewer (internal callers) → keep fields; API paths always pass current_user.
    show_owner = viewer is None or (
        viewer.role == UserRole.admin or (owner is not None and owner.id == viewer.id)
    )
    files: list[dict[str, str]] = []
    if include_files:
        if profile_files is not None:
            files = profile_files
        else:
            node_adapter = adapter or get_active_adapter(db)
            files = node_adapter.get_profile_files(config.client_name, config.vpn_type)
        if config.vpn_type == VpnType.openvpn and openvpn_group:
            files = filter_openvpn_profile_files(files, openvpn_group)
        if visibility_policy is not None:
            files = filter_profile_files(files, visibility_policy)
        if files:
            files = enrich_profile_files(config.client_name, files)
    return VpnConfigResponse(
        id=config.id,
        client_name=config.client_name,
        vpn_type=config.vpn_type,
        owner_id=config.owner_id if show_owner else None,
        owner_username=(owner.username if owner else None) if show_owner else None,
        cert_expire_days=config.cert_expire_days,
        cert_expires_at=config.cert_expires_at,
        expires_at=config.expires_at,
        cert_days_left=days_remaining_until(config.cert_expires_at),
        description=config.description,
        device=config.device if show_owner else None,
        os=config.os if show_owner else None,
        created_at=config.created_at,
        updated_at=config.updated_at,
        profile_files=files,
        tags=tags or [],
        ha=(
            _ha_info_for_config(db, config, ha_groups=ha_groups)
            if ha_groups is not None
            else _ha_info_for_config(db, config)
        ),
        ha_replicate_warning=ha_replicate_warning,
        ha_sync_task_id=ha_sync_task_id,
        cert_renew_warning=cert_renew_warning,
        local_ip=local_ip,
        node_label=node_label,
        on_active_node=on_active_node,
    )


def _list_accessible_configs(db: Session, current_user: User) -> list[VpnConfig]:
    """Админ работает с активным узлом; абонент узел не переключает и видит свои конфиги на всех.

    Доп. доступ выдан по имени без узла, поэтому действует только на активном: на другом
    узле то же имя может быть у чужого клиента.
    """
    if current_user.role == UserRole.admin:
        query = _scoped_config_query(db)
    else:
        query = db.query(VpnConfig).filter(
            VpnConfig.ha_primary_config_id.is_(None),
            or_(VpnConfig.owner_id == current_user.id, VpnConfig.node_id == _scoped_config_node_id(db)),
        )
    return list_accessible_configs(db, current_user, query)


def _owners_for_configs(db: Session, configs: list[VpnConfig]) -> dict[int, User]:
    """Owners of a whole page in one query, so response rows resolve them from memory."""
    owner_ids = {config.owner_id for config in configs if config.owner_id is not None}
    if not owner_ids:
        return {}
    return {user.id: user for user in db.query(User).filter(User.id.in_(owner_ids)).all()}


def _sync_groups_for_configs(db: Session, configs: list[VpnConfig]) -> dict[int, NodeSyncGroup]:
    group_ids = {config.sync_group_id for config in configs if config.sync_group_id is not None}
    if not group_ids:
        return {}
    rows = db.query(NodeSyncGroup).filter(NodeSyncGroup.id.in_(group_ids)).all()
    return {group.id: group for group in rows}


def _fetch_profile_files_map(
    adapter: NodeAdapter,
    configs: list[VpnConfig],
    *,
    openvpn_group: str | None = None,
    visibility_policy: dict | None = None,
) -> dict[int, list[dict[str, str]]]:
    if not configs:
        return {}

    clients = [(c.client_name, c.vpn_type) for c in configs]
    files_by_key: dict[str, list[dict[str, str]]] = {}
    fallback_allowed = True
    try:
        files_by_key = adapter.get_profile_files_batch(clients) or {}
    except HTTPException as exc:
        # Узел недоступен/занят/не принял ключ — это уже классифицированная ошибка узла.
        # Повтор по одному клиенту дал бы пустые профили после минут ожидания.
        if _is_node_link_error(exc):
            raise
        # Старый агент без batch-маршрута: 404/405 — повод спросить профили по одному.
        fallback_allowed = exc.status_code in (
            status.HTTP_404_NOT_FOUND,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
    except Exception:  # noqa: BLE001 - неизвестный сбой batch не должен множить запросы к узлу
        fallback_allowed = False

    missing = [
        c
        for c in configs
        if profile_files_batch_key(c.client_name, c.vpn_type) not in files_by_key
    ]
    if missing and fallback_allowed:
        # Агент сериализует запросы на host:port, поэтому идём по одному и с общим бюджетом.
        deadline = time.monotonic() + PROFILE_FILES_FALLBACK_BUDGET_S
        for config in missing:
            if time.monotonic() >= deadline:
                break
            key = profile_files_batch_key(config.client_name, config.vpn_type)
            try:
                files_by_key[key] = adapter.get_profile_files(config.client_name, config.vpn_type)
            except Exception:  # noqa: BLE001 - без профилей остаётся остальная карточка конфига
                files_by_key[key] = []

    result: dict[int, list[dict[str, str]]] = {}
    for config in configs:
        key = profile_files_batch_key(config.client_name, config.vpn_type)
        files = list(files_by_key.get(key, []))
        if config.vpn_type == VpnType.openvpn and openvpn_group:
            files = filter_openvpn_profile_files(files, openvpn_group)
        if visibility_policy is not None:
            files = filter_profile_files(files, visibility_policy)
        result[config.id] = enrich_profile_files(config.client_name, files)
    return result


def _profile_files_by_node(
    db: Session,
    configs: list[VpnConfig],
    *,
    openvpn_group: str | None,
    visibility_policy: dict | None,
) -> dict[int, list[dict[str, str]]]:
    """Файлы с узла каждого конфига; молчащий чужой узел не прячет файлы остальных."""
    scoped_node_id = _scoped_config_node_id(db)
    by_node: dict[int, list[VpnConfig]] = {}
    for config in configs:
        by_node.setdefault(config.node_id, []).append(config)
    result: dict[int, list[dict[str, str]]] = {}
    for node_id, node_configs in by_node.items():
        try:
            adapter = get_active_adapter(db) if node_id == scoped_node_id else get_adapter_for_node(db.get(Node, node_id))
            result.update(
                _fetch_profile_files_map(
                    adapter, node_configs, openvpn_group=openvpn_group, visibility_policy=visibility_policy
                )
            )
        except HTTPException:
            if len(by_node) == 1:
                raise
    return result


def _viewer_visibility_policy(db: Session, current_user: User) -> dict:
    return resolve_effective_visible_vpn_profiles(db, current_user)


def _require_profile_path_allowed(
    db: Session,
    current_user: User,
    config: VpnConfig,
    path: str,
    *,
    adapter: NodeAdapter | None = None,
) -> None:
    if current_user.role == UserRole.admin:
        return
    node_adapter = adapter or get_active_adapter(db)
    files = node_adapter.get_profile_files(config.client_name, config.vpn_type)
    match = next((item for item in files if item.get("path") == path), None)
    if match is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Файл профиля недоступен")
    policy = _viewer_visibility_policy(db, current_user)
    if not profile_file_allowed(
        policy,
        protocol=match.get("protocol", ""),
        variant=match.get("variant", ""),
        path=match.get("path", path),
        kind=match.get("kind", ""),
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Файл профиля недоступен")


@router.get("/quota", response_model=SelfServiceQuotaResponse)
@tg_mini_token_allowed
def get_config_quota(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return SelfServiceQuotaResponse(**build_quota_payload(db, current_user))


@router.get("/visible-vpn-profiles", response_model=EffectiveVisibleVpnProfilesResponse)
def get_visible_vpn_profiles(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    policy = resolve_effective_visible_vpn_profiles(db, current_user)
    inherited = (
        current_user.role == UserRole.admin
        or parse_user_visible_vpn_profiles(getattr(current_user, "visible_vpn_profiles", None)) is None
    )
    return EffectiveVisibleVpnProfilesResponse(
        policy=VisibleVpnProfilesPolicy(**policy),
        inherited=inherited,
    )


@router.get("/unmanaged")
def get_unmanaged_clients(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> list[dict[str, str]]:
    """Клиенты активного узла, которых нет в панели."""
    return list_unmanaged_clients(db, get_active_node(db))


@router.get("/assignable", response_model=list[VpnConfigAssignableItem])
def list_assignable_configs(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """Все primary-конфиги по всем узлам — для привязки при создании абонента."""
    rows = (
        db.query(VpnConfig, Node, User)
        .outerjoin(Node, Node.id == VpnConfig.node_id)
        .outerjoin(User, User.id == VpnConfig.owner_id)
        .filter(VpnConfig.ha_primary_config_id.is_(None))
        .order_by(VpnConfig.client_name.asc(), VpnConfig.node_id.asc(), VpnConfig.vpn_type.asc())
        .all()
    )
    out: list[VpnConfigAssignableItem] = []
    for config, node, owner in rows:
        out.append(
            VpnConfigAssignableItem(
                id=config.id,
                client_name=config.client_name,
                vpn_type=config.vpn_type,
                node_id=config.node_id,
                node_name=(node.name if node is not None else f"node-{config.node_id}"),
                owner_id=config.owner_id,
                owner_username=owner.username if owner is not None else None,
                owner_is_admin=bool(owner is not None and owner.role == UserRole.admin),
                description=config.description,
            )
        )
    return out


@router.get("", response_model=list[VpnConfigResponse])
def list_configs(
    include_files: bool = Query(False, description="Загружать список файлов профилей с узла"),
    tag_ids: list[int] = Query(default=[], description="Фильтр по тегам (OR)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    visibility_policy = _viewer_visibility_policy(db, current_user)
    openvpn_group = resolve_openvpn_group_for_user(db, current_user)
    configs = _list_accessible_configs(db, current_user)
    if tag_ids:
        matched = {
            config_id
            for node_id in {c.node_id for c in configs}
            for config_id in resolve_config_ids_by_tags(db, node_id, tag_ids)
        }
        configs = [c for c in configs if c.id in matched]
    adapter = get_active_adapter(db) if include_files else None
    files_map: dict[int, list[dict[str, str]]] = {}
    if include_files and configs:
        files_map = _profile_files_by_node(
            db,
            configs,
            openvpn_group=openvpn_group,
            visibility_policy=visibility_policy,
        )
    tags_map = get_tags_for_configs(db, [c.id for c in configs]) if configs else {}
    owners = _owners_for_configs(db, configs)
    ha_groups = _sync_groups_for_configs(db, configs)
    # У администратора в списке только активный узел: подписи и лишние запросы ему не нужны.
    here_ids = {c.id for c in configs}
    node_labels: dict[int, str] = {}
    if current_user.role != UserRole.admin and configs:
        scoped_node_id = _scoped_config_node_id(db)
        here_ids = {c.id for c in configs if c.node_id == scoped_node_id}
        node_labels = {
            node.id: portal_node_label(node)
            for node in db.query(Node).filter(Node.id.in_({c.node_id for c in configs})).all()
        }
    here = [c for c in configs if c.id in here_ids]
    local_ip_map: dict[str, str] = {}
    if here:
        try:
            ip_adapter = adapter or get_active_adapter(db)
            active = get_active_node(db)
            local_ip_map = build_client_local_ip_map(
                ip_adapter,
                db,
                node_id=active.id,
                configs=here,
            )
        except Exception:
            local_ip_map = {}
    return [
        _to_response(
            c,
            db,
            include_files=include_files,
            openvpn_group=openvpn_group,
            adapter=adapter,
            profile_files=files_map.get(c.id, []) if include_files else None,
            visibility_policy=visibility_policy,
            tags=[
                ConfigTagResponse(id=t.id, name=t.name, color=t.color)
                for t in tags_map.get(c.id, [])
            ],
            local_ip=local_ip_map.get(c.client_name.strip().lower()) if c.id in here_ids else None,
            viewer=current_user,
            owners=owners,
            ha_groups=ha_groups,
            node_label=node_labels.get(c.node_id),
            on_active_node=c.id in here_ids,
        )
        for c in configs
    ]


@router.get("/profile-files")
def list_profile_files(
    ids: str = Query("", description="ID конфигураций через запятую; пусто — все доступные"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    visibility_policy = _viewer_visibility_policy(db, current_user)
    openvpn_group = resolve_openvpn_group_for_user(db, current_user)
    configs = _list_accessible_configs(db, current_user)
    if ids.strip():
        try:
            id_set = {int(part.strip()) for part in ids.split(",") if part.strip()}
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ids должен содержать целые числа через запятую",
            ) from exc
        configs = [c for c in configs if c.id in id_set]

    files_map = _profile_files_by_node(
        db,
        configs,
        openvpn_group=openvpn_group,
        visibility_policy=visibility_policy,
    )
    return {str(config_id): files for config_id, files in files_map.items()}


class OpenVpnGroupUpdate(BaseModel):
    group: str


@router.get("/openvpn-group")
def get_openvpn_group(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    policy = resolve_effective_visible_vpn_profiles(db, current_user)
    group = resolve_openvpn_group_for_user(db, current_user)
    if current_user.role == UserRole.admin:
        options = list_openvpn_groups()
    else:
        options = [{"key": o["key"], "label": o["label"]} for o in allowed_openvpn_group_options(policy)]
    return {
        "group": group,
        "options": options,
    }


@router.put("/openvpn-group")
def put_openvpn_group(
    payload: OpenVpnGroupUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    policy = resolve_effective_visible_vpn_profiles(db, current_user)
    if current_user.role != UserRole.admin:
        allowed = {POLICY_GROUP_TO_SETTING[k] for k in allowed_openvpn_groups(policy)}
        if payload.group not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Выбранная группа OpenVPN недоступна по политике видимости",
            )
    group = set_user_openvpn_group(db, current_user.id, payload.group)
    if current_user.role == UserRole.admin:
        options = list_openvpn_groups()
    else:
        options = [{"key": o["key"], "label": o["label"]} for o in allowed_openvpn_group_options(policy)]
    return {"group": group, "options": options}


@router.get("/export")
def export_configs_csv(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    node_id = _scoped_config_node_id(db)
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    filename = f"vpn-configs-node{node_id}-{stamp}.csv"
    return StreamingResponse(
        iter_config_export_csv(db, node_id=node_id),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import")
def import_configs_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    request: Request = None,
):
    require_ha_primary_for_client_ops(db)
    node_id = _active_node_id(db)
    too_large_message = (
        f"Размер файла больше {MAX_CONFIG_CSV_IMPORT_BYTES // (1024 * 1024)} МБ — "
        "разделите импорт на несколько файлов"
    )
    if file.size is not None and int(file.size) > MAX_CONFIG_CSV_IMPORT_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=too_large_message)
    content = file.file.read(MAX_CONFIG_CSV_IMPORT_BYTES + 1)
    if len(content) > MAX_CONFIG_CSV_IMPORT_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=too_large_message)
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Файл пуст")
    try:
        rows = parse_import_csv(content)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if should_import_async(len(rows)):
        task_id = enqueue_config_csv_import(rows=rows, node_id=node_id, actor=admin)
        task = background_task_service.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Не удалось создать задачу")
        log_action(
            db,
            action="config_import",
            user_id=admin.id,
            username=admin.username,
            remote_addr=_remote_addr(request),
            details=f"rows={len(rows)}, task={task_id}, async=true",
        )
        return background_task_service.build_accepted_payload(
            task,
            f"Импорт поставлен в очередь: {plural_ru(len(rows), CLIENTS)}",
        )

    result = run_config_csv_import(
        rows=rows,
        node_id=node_id,
        actor_username=admin.username,
        default_owner_id=admin.id,
    )
    log_action(
        db,
        action="config_import",
        user_id=admin.id,
        username=admin.username,
        remote_addr=_remote_addr(request),
        details=f"rows={len(rows)}, {result['message']}",
    )
    return {"success": True, "async": False, "message": result["message"], "result": json.loads(result["output"])}


@router.post("", response_model=VpnConfigResponse, status_code=status.HTTP_201_CREATED)
@tg_mini_token_allowed
def create_config(
    payload: VpnConfigCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    request: Request = None,
):
    # D3: пользователь с планом создаёт конфиги только через «Мои конфиги»
    # (Mini App / /me/plan-configs) или через администратора.
    if current_user.role != UserRole.admin and user_has_plan(current_user):
        provisioning_enabled = get_feature_service().is_enabled("user_provisioning")
        if provisioning_enabled:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Добавьте конфиг через Мои конфиги или запросите у админа",
            )
    enforce_user_can_create_config(db, current_user)
    require_ha_primary_for_client_ops(db)
    owner_id = payload.owner_id if current_user.role == UserRole.admin and payload.owner_id else current_user.id
    owner = db.query(User).filter(User.id == owner_id).first()
    if not owner:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Владелец не найден")

    node_id = _active_node_id(db)
    existing = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.node_id == node_id,
            VpnConfig.client_name == payload.client_name,
            VpnConfig.vpn_type == payload.vpn_type,
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Конфигурация уже существует")
    try:
        validate_new_client_name(
            db, node_id=node_id, client_name=payload.client_name, owner_id=owner_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    require_vpn_type(payload.vpn_type.value, service=get_feature_service())
    enforce_can_create_vpn_type(db, current_user, payload.vpn_type)
    cert_days = openvpn_cert_days_for_actor(current_user, payload.cert_expire_days)
    ttl = awg2_ttl_for_actor(current_user, payload.ttl)

    node = get_active_node(db)
    adapter = get_active_adapter(db)
    try:
        config, ha_replicate_warning, ha_sync_task_id = provision_config(
            db,
            node=node,
            client_name=payload.client_name,
            vpn_type=payload.vpn_type,
            owner=owner,
            actor=current_user,
            notify=True,
            cert_expire_days=cert_days if payload.vpn_type == VpnType.openvpn else payload.cert_expire_days,
            ttl=ttl,
            description=payload.description,
            device=payload.device or None,
            os=payload.os or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    log_action(
        db,
        action="config_create",
        user_id=current_user.id,
        username=current_user.username,
        remote_addr=_remote_addr(request),
        details=f"id={config.id}, client={config.client_name}, type={config.vpn_type.value}, owner={config.owner_id}",
    )
    return _to_response(
        config,
        db,
        include_files=True,
        adapter=adapter,
        ha_replicate_warning=ha_replicate_warning,
        ha_sync_task_id=ha_sync_task_id,
        visibility_policy=_viewer_visibility_policy(db, current_user),
        openvpn_group=resolve_openvpn_group_for_user(db, current_user),
        local_ip=_local_ip_for_config(db, config, adapter),
        viewer=current_user,
    )


@router.get("/{config_id}/profile-file")
def download_profile_file(
    config_id: int,
    path: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Скачать файл профиля: владелец, администратор или тот, кому выдан доступ к клиенту."""
    if not get_feature_service().is_enabled("qr_downloads"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=module_disabled_message("qr_downloads"))
    config = _get_config_for_viewer(db, current_user, config_id)
    if config is None or not can_view_config(current_user, config, db):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Конфигурация не найдена")
    adapter = get_adapter_for_node(db.get(Node, config.node_id))
    _require_profile_path_allowed(db, current_user, config, path, adapter=adapter)
    content = read_profile_files_for_delivery(adapter, [path], load_node_remote_hosts(db, config.node_id))[0]
    return attachment_response(content, build_profile_download_filename(config.client_name, path=path))


@router.get("/{config_id}", response_model=VpnConfigResponse)
@tg_mini_token_allowed
def get_config(
    config_id: int,
    include_files: bool = Query(True, description="Загружать список файлов профилей с узла"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    config = _get_config_for_active_node(db, config_id)
    if not config or not _can_access_config(current_user, config, db):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Конфигурация не найдена")
    return _to_response(
        config,
        db,
        include_files=include_files,
        visibility_policy=_viewer_visibility_policy(db, current_user),
        openvpn_group=resolve_openvpn_group_for_user(db, current_user),
        local_ip=_local_ip_for_config(db, config),
        viewer=current_user,
    )


@router.patch("/{config_id}", response_model=VpnConfigResponse)
@tg_mini_token_allowed
def update_config(
    config_id: int,
    payload: VpnConfigUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    request: Request = None,
):
    config = _get_config_for_active_node(db, config_id)
    if not config or not _can_access_config(current_user, config, db):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Конфигурация не найдена")
    ha_sync_task_id, cert_renew_warning = update_managed_config(
        db,
        config=config,
        actor=current_user,
        payload=payload,
        guard_node=get_active_node(db),
        request=request,
    )
    return _to_response(
        config,
        db,
        include_files=True,
        visibility_policy=_viewer_visibility_policy(db, current_user),
        openvpn_group=resolve_openvpn_group_for_user(db, current_user),
        local_ip=_local_ip_for_config(db, config),
        viewer=current_user,
        ha_sync_task_id=ha_sync_task_id,
        cert_renew_warning=cert_renew_warning,
    )


@router.delete("/{config_id}", response_model=MessageResponse)
@tg_mini_token_allowed
def delete_config(
    config_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    config = _get_config_for_active_node(db, config_id)
    if not config or not _can_access_config(current_user, config, db):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Конфигурация не найдена")
    client_name = delete_managed_config(
        db, config=config, actor=current_user, guard_node=get_active_node(db), request=request
    )
    return MessageResponse(message=f"Клиент '{client_name}' удалён")


@router.post("/sync", response_model=MessageResponse)
def sync_from_antizapret(
    confirm_removed: Annotated[int, Query(ge=0, description="Сколько удалений из панели подтвердил человек")] = 0,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    request: Request = None,
):
    """Синхронизация клиентов AntiZapret с базой данных (импорт с диска и удаление устаревших записей)."""
    require_ha_primary_for_client_ops(db)
    owner = db.query(User).filter(User.role == UserRole.admin).first()
    if not owner:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Администратор не найден")

    try:
        result = import_clients_from_disk(db, get_active_node(db), owner.id, max_removals=confirm_removed)
    except ConfigSyncRemovalNotConfirmed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "sync_removes_clients", "message": exc.message, "count": exc.count},
        ) from exc
    log_action(
        db,
        action="config_sync",
        user_id=admin.id,
        username=admin.username,
        remote_addr=_remote_addr(request),
        details=f"imported={result.imported}, removed={result.removed}",
    )
    return MessageResponse(message=format_config_disk_sync_message(result))
