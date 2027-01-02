import json
import re
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from app.models import NodeStatus, SyncStatus, UserRole, VpnType
from app.services.kresd_dns_choice import ResolverChoice

DATE_ONLY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _date_only_as_calendar_date(value: Any) -> Any:
    if isinstance(value, str):
        raw = value.strip()
        if DATE_ONLY_RE.fullmatch(raw):
            return date.fromisoformat(raw)
    return value


# Голая дата от старых сборок панели/CLI/бота означает конец этого дня в часовом поясе
# панели; роутер разворачивает её через resolve_access_until_input.
AccessUntilInput = Annotated[datetime | date, BeforeValidator(_date_only_as_calendar_date)]

# Значения публикации пишутся в .env и подставляются в конфиг nginx скриптами (sed): перевод строки
# добавил бы ключ в .env, а `;` и `{` — директивы в vhost.
_PUBLISH_HOSTNAME_RE = re.compile(
    r"(?=.{1,253}\Z)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*"
)
_PUBLISH_IPV4_RE = re.compile(r"(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}")
_PUBLISH_FILE_PATH_RE = re.compile(r"/[A-Za-z0-9._/@+-]+")
_PUBLISH_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PUBLISH_PORTAL_HOST_RE = re.compile(r"[A-Za-z0-9.:/-]+")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _publish_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    if _CONTROL_CHARS_RE.search(text):
        raise ValueError("Недопустимые символы")
    return text.strip() or None


SYNC_MODES: tuple[str, ...] = ("manual_full", "auto")


def normalize_sync_mode(value: Any) -> str:
    """Trim/case-normalize an HA sync mode; anything but the two real modes is an error.

    Storage keeps only ``manual_full``/``auto`` so a typo can never silently turn
    auto-replication off (`is_auto_sync_enabled` matches exactly ``auto``).
    """
    text = str(value or "").strip().lower()
    if text not in SYNC_MODES:
        raise ValueError(
            "Неизвестный режим синхронизации: ожидается manual_full или auto"
        )
    return text


def validate_publish_domain(value: Any) -> str | None:
    text = _publish_text(value)
    if text is None:
        return None
    host, sep, port = text.partition(":")
    if sep and not (port.isdigit() and 1 <= int(port) <= 65535):
        raise ValueError("Некорректный порт в домене")
    if not (_PUBLISH_HOSTNAME_RE.fullmatch(host) or _PUBLISH_IPV4_RE.fullmatch(host)):
        raise ValueError("Некорректный домен: ожидается имя вида panel.example.com или IPv4")
    return text


def validate_publish_portal_domain(value: Any) -> str | None:
    text = _publish_text(value)
    if text is None:
        return None
    if not _PUBLISH_PORTAL_HOST_RE.fullmatch(text):
        raise ValueError("Некорректный хост портала")
    return text


def validate_publish_email(value: Any) -> str | None:
    text = _publish_text(value)
    if text is None:
        return None
    if not _PUBLISH_EMAIL_RE.fullmatch(text):
        raise ValueError("Некорректный email")
    return text


def validate_publish_file_path(value: Any) -> str | None:
    text = _publish_text(value)
    if text is None:
        return None
    if not _PUBLISH_FILE_PATH_RE.fullmatch(text):
        raise ValueError("Путь должен быть абсолютным и без пробелов и спецсимволов")
    return text


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    web_session_id: str | None = None


class Login2FARequired(BaseModel):
    requires_2fa: bool = True
    temp_token: str
    passkey_available: bool = False
    totp_available: bool = False


class LoginRequest(BaseModel):
    username: str
    password: str
    captcha_id: str | None = None
    captcha_text: str | None = None


class Login2FARequest(BaseModel):
    temp_token: str
    code: str = Field(min_length=6, max_length=16)


class TwoFASetupRequest(BaseModel):
    current_password: str | None = Field(default=None, max_length=256)


class TwoFASetupResponse(BaseModel):
    secret: str
    otpauth_uri: str
    qr_data_url: str


class TwoFAEnableRequest(BaseModel):
    code: str = Field(min_length=6, max_length=8)
    current_password: str | None = Field(default=None, max_length=256)


class TwoFADisableRequest(BaseModel):
    code: str = Field(min_length=6, max_length=16)
    current_password: str | None = Field(default=None, max_length=256)


class TwoFAStatusResponse(BaseModel):
    enabled: bool
    backup_codes_remaining: int = 0


class TwoFABackupCodesResponse(BaseModel):
    backup_codes: list[str]


class PasskeyReauthRequest(BaseModel):
    current_password: str | None = Field(default=None, max_length=256)
    totp_code: str | None = Field(default=None, max_length=16)


class PasskeyRegisterOptionsResponse(BaseModel):
    options: dict[str, Any]


class PasskeyRegisterVerifyRequest(BaseModel):
    credential: dict[str, Any]
    session_key: str
    nickname: str | None = Field(default=None, max_length=128)
    current_password: str | None = Field(default=None, max_length=256)
    totp_code: str | None = Field(default=None, max_length=16)


class PasskeyAuthOptionsRequest(BaseModel):
    temp_token: str


class PasskeyAuthVerifyRequest(BaseModel):
    temp_token: str
    credential: dict[str, Any]
    session_key: str


class PasskeyCredentialResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nickname: str
    created_at: datetime
    last_used_at: datetime | None = None


class PasskeyListResponse(BaseModel):
    credentials: list[PasskeyCredentialResponse]
    count: int


class PasskeyRenameRequest(BaseModel):
    nickname: str = Field(min_length=1, max_length=128)


class NodeRotateKeyResponse(BaseModel):
    message: str
    node_id: int


class NodeMtlsStatusResponse(BaseModel):
    ready: bool
    writable: bool
    mtls_dir: str
    ca_cert: str
    panel_cert: str
    panel_key: str
    agent_certs_count: int = 0


class NodeTransportItem(BaseModel):
    id: str
    label: str
    available: bool


class NodeTransportsResponse(BaseModel):
    items: list[NodeTransportItem]


class NodeSshFields(BaseModel):
    ssh_host: str | None = Field(default=None, max_length=255)
    ssh_port: int | None = Field(default=None, ge=1, le=65535)
    ssh_username: str | None = Field(default=None, max_length=128)
    ssh_private_key: str | None = None
    ssh_passphrase: str | None = None
    ssh_remote_agent_host: str | None = Field(default=None, max_length=255)
    ssh_remote_agent_port: int | None = Field(default=None, ge=1, le=65535)
    ssh_host_key_fingerprint: str | None = Field(default=None, max_length=128)

    @field_validator(
        # transport живёт в наследниках, у базовой модели такого поля нет
        "transport",
        "ssh_host",
        "ssh_username",
        "ssh_private_key",
        "ssh_passphrase",
        "ssh_remote_agent_host",
        "ssh_host_key_fingerprint",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def _strip_ssh_strings(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value


class NodeTransportUpdate(NodeSshFields):
    transport: str
    # mTLS does not answer: the admin agrees to send the node API key over plain HTTP.
    confirm_plain_http: bool = False


class NodeSshHostKeyProbe(BaseModel):
    ssh_host: str = Field(min_length=1, max_length=255)
    ssh_port: int = Field(default=22, ge=1, le=65535)


class NodeSshHostKeyProbeResponse(BaseModel):
    fingerprint: str


class NodeTransportPreflightResponse(BaseModel):
    ok: bool
    current: str
    wanted: str
    message: str
    hint: str | None = None
    probe_status: str | None = None
    probe_error: str | None = None
    ssh_host_key_fingerprint: str | None = None
    requires_host_key_confirmation: bool = False
    requires_http_confirmation: bool = False


class NodeRemoteHostsBody(BaseModel):
    hosts: list[str] = Field(default_factory=list)
    apply_to_wireguard: bool = False


class NodeRemoteHostsResponse(BaseModel):
    hosts: list[str]
    warnings: list[str] = Field(default_factory=list)
    apply_to_wireguard: bool = False


class NodeAllowFirstRemoteHostResponse(BaseModel):
    added: bool
    host: str
    detail: str | None = None
    warnings: list[str] = Field(default_factory=list)
    apply_task_id: str | None = None


class NodeOpenVpnMultihomeBody(BaseModel):
    enabled: bool = False


class NodeOpenVpnMultihomeResponse(BaseModel):
    enabled: bool
    on_disk: bool | None = None
    warnings: list[str] = Field(default_factory=list)


class UserBase(BaseModel):
    username: str
    role: UserRole = UserRole.user
    theme: str = "dark"
    is_active: bool = True


class UserCreate(UserBase):
    password: str = Field(min_length=4)


class UserUpdate(BaseModel):
    role: UserRole | None = None
    theme: str | None = None
    is_active: bool | None = None
    access_until: AccessUntilInput | None = None
    password: str | None = Field(default=None, min_length=4)
    telegram_id: str | None = None
    config_quota: int | None = Field(default=None, ge=0, le=1000)
    can_create_configs: bool | None = None
    can_manage_configs: bool | None = None
    # Все личные напоминания абонента в Telegram сразу.
    tg_reminders_enabled: bool | None = None
    visible_vpn_profiles: dict | None = None
    panel_login_enabled: bool | None = None
    # Stage 3: лимит трафика пользователя (None — без ограничения).
    traffic_limit_bytes: int | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=2000)


class TelegramLinkedUser(BaseModel):
    id: int
    username: str
    role: UserRole
    telegram_id: str


class DeleteUserResponse(BaseModel):
    message: str
    # id фоновой задачи очистки; None — удаление выполнено сразу.
    task_id: str | None = None


class UserSuspendRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=200)
    show_reason: bool = False
    notify_telegram: bool = False


class UserResumeRequest(BaseModel):
    notify_telegram: bool = False


class UserExtendRequest(BaseModel):
    days: int = Field(ge=1, le=3650)


class UserHistoryEntry(BaseModel):
    id: int
    actor_username: str | None = None
    action: str
    details: str | None = None
    created_at: datetime


class UserDeletePreviewRequest(BaseModel):
    user_ids: list[int] = Field(min_length=1, max_length=200)
    mode: Literal["bulk", "individual"] = "bulk"


class BulkUsersRequest(BaseModel):
    delete_revision: str | None = Field(default=None, max_length=64)
    action: Literal["extend", "suspend", "resume", "set_traffic_limit", "delete"]
    user_ids: list[int] = Field(default_factory=list, max_length=200)
    days: int | None = Field(default=None, ge=1, le=3650)
    reason: str | None = Field(default=None, max_length=200)
    show_reason: bool = False
    notify_telegram: bool = False
    traffic_limit_bytes: int | None = Field(default=None, ge=0)
    # Обязательны для action="delete": число абонентов и слово-подтверждение.
    confirm_count: int | None = Field(default=None, ge=0)
    confirm_phrase: str | None = Field(default=None, max_length=32)


class BulkNotifyRequest(BaseModel):
    """Массовое сообщение выбранным абонентам (только с Telegram)."""

    user_ids: list[int] = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=1000)


class BulkUsersFailure(BaseModel):
    user_id: int
    username: str
    error: str


class BulkUsersResult(BaseModel):
    total: int
    succeeded: int
    pending: int = 0
    transferred: int = 0
    failed: list[BulkUsersFailure]
    warnings: list[str] = []
    # Массовые suspend/resume с notify_telegram: сколько получателей ушло в фоновую рассылку.
    notified: int = 0
    notify_task_id: str | None = None


class UserResponse(UserBase):
    id: int
    must_change_password: bool
    totp_enabled: bool = False
    access_until: datetime | None = None
    access_cascade_warning: str | None = None
    telegram_id: str | None = None
    config_quota: int | None = None
    can_create_configs: bool = True
    can_manage_configs: bool = False
    visible_vpn_profiles: dict | None = None
    panel_login_enabled: bool = True
    # Сводка режима предоставления конфигов (заполняется в списке абонентов GET /users).
    provision_state: str = "unmanaged"
    client_base_name: str | None = None
    # Фактическое имя конфигов владельца, когда плана нет (создан «из существующих»).
    owned_config_base_name: str | None = None
    plan_node_ids: list[int] = []
    plan_protocols: list[str] = []
    plan_config_count: int = 0
    active_task_id: str | None = None
    timezone: str = ""
    noc_daily_time: str = ""
    noc_weekly_dow: str = ""
    noc_weekly_time: str = ""
    created_at: datetime
    # Stage 3: приостановка и лимит трафика пользователя.
    suspended_at: datetime | None = None
    suspend_reason: str | None = None
    suspend_reason_visible: bool = False
    traffic_limit_bytes: int | None = None
    traffic_counter_reset_at: datetime | None = None
    traffic_limit_blocked: bool = False
    traffic_consumed_bytes: int = 0
    online: bool = False
    last_seen_at: datetime | None = None
    note: str | None = None

    model_config = {"from_attributes": True}

    @field_validator("visible_vpn_profiles", mode="before")
    @classmethod
    def _parse_visible_vpn_profiles(cls, value):
        # Single parser with the users list: the service normalization drops unknown
        # keys/values, so list and detail responses cannot disagree.
        from app.services.vpn_profile_visibility import parse_user_visible_vpn_profiles

        if value is None or value == "":
            return None
        raw = json.dumps(value) if isinstance(value, dict) else value
        return parse_user_visible_vpn_profiles(raw)


class ProvisionPlanItem(BaseModel):
    node_id: int
    node_label: str
    client_name: str
    vpn_type: str
    action: str  # create|delete|conflict|skipped
    reason: str | None = None
    config_id: int | None = None


class ProvisionPlanResponse(BaseModel):
    create: list[ProvisionPlanItem] = []
    delete: list[ProvisionPlanItem] = []
    conflict: list[ProvisionPlanItem] = []
    skipped: list[ProvisionPlanItem] = []
    blocked: bool = False
    block_reason: str | None = None


class UserProvisionedCreate(BaseModel):
    username: str
    client_base_name: str | None = None
    node_ids: list[int]
    protocols: list[str]
    config_count: int = Field(default=1, ge=1, le=20)
    config_quota: int | None = Field(default=None, ge=0, le=1000)
    traffic_limit_bytes: int | None = Field(default=None, ge=0)
    access_until: AccessUntilInput | None = None
    panel_login_enabled: bool = False
    password: str | None = None
    telegram_id: str | None = None


class UserFromExistingCreate(BaseModel):
    username: str
    config_ids: list[int] = []
    config_quota: int | None = Field(default=None, ge=0, le=1000)
    access_until: AccessUntilInput | None = None
    panel_login_enabled: bool = False
    password: str | None = None
    telegram_id: str | None = None


class UserProvisionSummary(BaseModel):
    id: int
    username: str
    role: str
    client_base_name: str | None = None
    # Фактическое имя конфигов владельца, когда плана нет.
    owned_config_base_name: str | None = None
    plan_config_indexes: list[int] | None = None
    desired_protocols: list[str] | None = None
    panel_login_enabled: bool = True
    provision_state: str = "unmanaged"
    access_until: datetime | None = None
    node_ids: list[int] = []
    config_quota: int | None = None
    # Права абонента на свои конфиги (панель и Telegram Mini App).
    can_create_configs: bool = True
    can_manage_configs: bool = False
    tg_reminders_enabled: bool = True
    # Stage 3: приостановка и лимит трафика.
    suspended_at: datetime | None = None
    suspend_reason: str | None = None
    suspend_reason_visible: bool = False
    traffic_limit_bytes: int | None = None
    traffic_counter_reset_at: datetime | None = None
    traffic_limit_blocked: bool = False
    traffic_consumed_bytes: int = 0
    online: bool = False
    telegram_id: str | None = None
    visible_vpn_profiles: dict | None = None
    note: str | None = None


class GraceHoldView(BaseModel):
    """Удержание после истечения срока (grace) — для шапки карточки абонента."""

    elapsed_months: int
    limit_months: int


class UserProvisionedResponse(BaseModel):
    user: UserProvisionSummary
    task_id: str


class UserFromExistingResponse(BaseModel):
    user: UserProvisionSummary
    assigned_config_ids: list[int] = []


class UserProvisioningUpdate(BaseModel):
    node_ids: list[int]
    protocols: list[str]
    plan_config_indexes: list[int]
    client_base_name: str | None = None
    confirm_deletions: bool = False


class ProvisioningConfigNode(BaseModel):
    node_id: int
    node_label: str
    vpn_type: str
    config_id: int | None = None
    blocked: bool = False
    blocked_until: datetime | None = None


class ProvisioningConfig(BaseModel):
    name: str
    nodes: list[ProvisioningConfigNode] = []


class UserProvisioningDesired(BaseModel):
    client_base_name: str | None = None
    plan_config_indexes: list[int] = []
    desired_protocols: list[str] = []
    node_ids: list[int] = []


class UserProvisioningSuggested(BaseModel):
    client_base_name: str | None = None
    plan_config_indexes: list[int] = []
    node_ids: list[int] = []
    protocols: list[str] = []


class UserProvisioningCard(BaseModel):
    user: UserProvisionSummary
    has_plan: bool
    desired: UserProvisioningDesired
    suggested: UserProvisioningSuggested | None = None
    plan: ProvisionPlanResponse
    configs: list[ProvisioningConfig] = []
    last_task: dict | None = None
    grace_hold: GraceHoldView | None = None


class BulkNodesScope(BaseModel):
    """Область массовой операции с серверами.

    ``all`` — все пользователи с планом, ``user_ids`` — выбранные в списке,
    ``filter`` — текущий фильтр списка пользователей.
    """

    mode: Literal["all", "user_ids", "filter"] = "all"
    user_ids: list[int] | None = None
    state: str | None = None
    q: str | None = None


class BulkNodesRequest(BaseModel):
    action: Literal["add", "remove", "replace"]
    node_id: int
    to_node_id: int | None = None
    scope: BulkNodesScope = Field(default_factory=BulkNodesScope)
    notify_telegram: bool = False
    note: str | None = Field(default=None, max_length=500)
    # Для «Убрать»/«Перенести» — имя сервера, введённое админом вручную.
    confirm_node_name: str | None = None


class BulkNodesPreviewItem(BaseModel):
    user_id: int
    username: str
    configs_create: int = 0
    configs_delete: int = 0
    expired: bool = False
    detail: str | None = None


class BulkNodesPreviewResponse(BaseModel):
    action: str
    node_id: int
    to_node_id: int | None = None
    node_label: str
    to_node_label: str | None = None
    affected: list[BulkNodesPreviewItem] = []
    skipped: dict[str, list[BulkNodesPreviewItem]] = {}
    without_telegram: list[BulkNodesPreviewItem] = []
    notify_text_preview: str | None = None
    configs_to_create: int = 0
    configs_to_delete: int = 0


class UserConfigAccessUpdate(BaseModel):
    config_groups: list[str] = []


class UserConfigAccessResponse(BaseModel):
    user_id: int
    config_groups: list[str] = []


class SelfServiceQuotaResponse(BaseModel):
    used: int
    limit: int | None = None
    remaining: int | None = None
    unlimited: bool = False
    subscription_expired: bool = False
    can_create: bool = True
    can_manage: bool = True
    create_rate_max: int | None = None
    create_rate_window_seconds: int | None = None


class VisibleVpnProfilesPolicy(BaseModel):
    routes: list[str] = Field(default_factory=list)
    protocols: list[str] = Field(default_factory=list)
    openvpn_groups: list[str] = Field(default_factory=list)
    awg2_tunnel_only: bool = True


class VisibleVpnProfilesDefaultResponse(BaseModel):
    policy: VisibleVpnProfilesPolicy


class VisibleVpnProfilesDefaultUpdate(BaseModel):
    policy: VisibleVpnProfilesPolicy


class EffectiveVisibleVpnProfilesResponse(BaseModel):
    policy: VisibleVpnProfilesPolicy
    inherited: bool = True


class UserGraceSettingsResponse(BaseModel):
    """Срок удержания конфигов после истечения доступа (месяцы, 0 — выключено)."""

    grace_months: int = 0
    allowed_months: list[int] = [0, 1, 2, 3, 6, 12]


class UserGraceSettingsUpdate(BaseModel):
    grace_months: int = Field(ge=0, le=12)


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=4)


class PasswordChangeResponse(BaseModel):
    message: str
    access_token: str


class ConfigEquipment(BaseModel):
    device: Literal["", "router", "desktop", "laptop", "phone", "tablet", "server", "tv", "nas", "other"] | None = None
    os: Literal[
        "", "Windows", "Linux", "macOS", "Android", "iOS", "iPadOS", "OpenWrt",
        "RouterOS", "KeeneticOS", "FreeBSD", "Android TV", "Другая",
    ] | None = None


class VpnConfigCreate(ConfigEquipment):
    client_name: str = Field(min_length=1, max_length=32, pattern=r"^[a-zA-Z0-9_-]+$")
    vpn_type: VpnType
    cert_expire_days: int | None = Field(default=3650, ge=1, le=3650)
    ttl: str | None = None
    description: str | None = None
    owner_id: int | None = None


class VpnConfigUpdate(ConfigEquipment):
    description: str | None = None
    cert_expire_days: int | None = Field(default=None, ge=1, le=3650)
    owner_id: int | None = None


class VpnConfigHaInfo(BaseModel):
    sync_group_id: int
    shared_domain: str
    shared_domain_wireguard: str | None = None
    node_count: int
    sync_status: SyncStatus
    sync_mode: str


class VpnConfigResponse(BaseModel):
    device: str | None = None
    os: str | None = None
    id: int
    client_name: str
    vpn_type: VpnType
    owner_id: int | None = None
    owner_username: str | None = None
    cert_expire_days: int | None
    cert_expires_at: datetime | None = None
    expires_at: datetime | None = None
    cert_days_left: int | None = None
    description: str | None
    created_at: datetime
    updated_at: datetime
    profile_files: list[dict[str, str]] = []
    tags: list["ConfigTagResponse"] = []
    ha: VpnConfigHaInfo | None = None
    ha_replicate_warning: str | None = None
    ha_sync_task_id: str | None = None
    cert_renew_warning: str | None = None
    local_ip: str | None = None
    # Абонент видит конфиги всех серверов; управлять ими можно только на активном узле панели.
    node_label: str | None = None
    on_active_node: bool = True

    model_config = {"from_attributes": True}


class VpnConfigAssignableItem(BaseModel):
    """Primary configs across all nodes — for admin «привязать существующие»."""

    id: int
    client_name: str
    vpn_type: VpnType
    node_id: int
    node_name: str
    owner_id: int | None = None
    owner_username: str | None = None
    owner_is_admin: bool = False
    description: str | None = None


class ConfigTagCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    color: str | None = Field(default="#6366f1", max_length=16)


class ConfigTagUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    color: str | None = Field(default=None, max_length=16)


class ConfigTagResponse(BaseModel):
    id: int
    name: str
    color: str | None = None
    config_count: int = 0

    model_config = {"from_attributes": True}


class ConfigTagsAssignRequest(BaseModel):
    tag_ids: list[int] = Field(default_factory=list)


class BulkConfigTarget(BaseModel):
    id: int
    client_name: str
    vpn_type: VpnType
    owner_id: int | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True, "frozen": True}


class BulkConfigSelection(BaseModel):
    node_id: int
    targets: list[BulkConfigTarget]


class BulkConfigOpRequest(BaseModel):
    expected: BulkConfigSelection | None = None
    operation: Literal["block_temp", "block_perm", "unblock", "delete", "renew_cert", "change_owner"]
    config_ids: list[int] = Field(default_factory=list)
    tag_ids: list[int] = Field(default_factory=list)
    block_days: int | None = Field(default=7, ge=1, le=3650)
    renew_cert_days: int | None = Field(default=3650, ge=1, le=3650)
    owner_id: int | None = None

    @model_validator(mode="after")
    def validate_change_owner(self) -> "BulkConfigOpRequest":
        if self.operation == "change_owner" and self.owner_id is None:
            raise ValueError("Для смены владельца укажите owner_id")
        if self.operation == "block_temp" and self.block_days is None:
            raise ValueError("Укажите срок блокировки")
        if self.operation == "renew_cert" and self.renew_cert_days is None:
            raise ValueError("Укажите срок сертификата")
        return self


class ActiveWebSessionResponse(BaseModel):
    session_id: str
    username: str
    remote_addr: str | None
    user_agent: str | None
    created_at: datetime
    last_seen_at: datetime
    is_current: bool = False

    model_config = {"from_attributes": True}


class BulkConfigOpQueuedResponse(BaseModel):
    task_id: str
    queued: bool = True
    status_url: str


class MonitoringService(BaseModel):
    name: str
    status: str
    active: bool
    description: str | None = None


class HaNodePresence(BaseModel):
    node_id: int
    node_name: str
    online: bool = True


class OpenVpnClient(BaseModel):
    common_name: str
    real_address: str
    virtual_address: str
    bytes_received: int
    bytes_sent: int
    connected_since: str
    connected_since_ts: int = 0
    profile: str | None = None
    data_source: str = "status_log"
    # OpenVPN 2.6+ per-session identity: two devices of one CN are separate sessions.
    client_id: str | None = None
    peer_id: str | None = None
    # OpenVPN 2.7+ reports the data channel cipher per session (AES-GCM, CHACHA20, …).
    cipher: str | None = None
    display_address: str | None = None
    client_ip: str | None = None
    city: str | None = None
    country: str | None = None
    isp: str | None = None
    location_label: str | None = None
    geo_label: str | None = None
    via_proxy: bool = False
    proxy_resolved: bool = False
    node_id: int | None = None
    node_name: str | None = None
    active_node_id: int | None = None
    active_node_name: str | None = None
    ha_nodes: list[HaNodePresence] = Field(default_factory=list)
    ha: VpnConfigHaInfo | None = None
    # Owner of the matching VpnConfig; ``None`` when the connection has no config
    # in the panel (legacy/orphan client) or the owner was removed.
    owner_id: int | None = None
    owner_username: str | None = None


class WireGuardPeer(BaseModel):
    interface: str
    public_key: str
    endpoint: str | None = None
    allowed_ips: str | None = None
    latest_handshake: str | None = None
    transfer_rx: int = 0
    transfer_tx: int = 0
    client_name: str | None = None
    display_address: str | None = None
    client_ip: str | None = None
    city: str | None = None
    country: str | None = None
    isp: str | None = None
    location_label: str | None = None
    geo_label: str | None = None
    via_proxy: bool = False
    proxy_resolved: bool = False
    node_id: int | None = None
    node_name: str | None = None
    active_node_id: int | None = None
    active_node_name: str | None = None
    ha_nodes: list[HaNodePresence] = Field(default_factory=list)
    ha: VpnConfigHaInfo | None = None
    owner_id: int | None = None
    owner_username: str | None = None


class MonitoringNodeSummary(BaseModel):
    node_id: int
    node_name: str
    status: str
    server_ip: str | None = None
    connected_openvpn: int = 0
    connected_wireguard: int = 0
    connected_amneziawg2: int = 0
    active_services: int = 0
    total_services: int = 0
    cpu_percent: float | None = None
    memory_percent: float | None = None
    total_traffic_bytes: int | None = None
    cidr_routes_count: int | None = None
    error: str | None = None
    health_score: int = 100
    health_level: Literal["ok", "warn", "critical"] = "ok"


class GeoRoutingNodeHint(BaseModel):
    node_id: int
    node_name: str
    status: str
    server_ip: str | None = None
    country: str | None = None
    city: str | None = None
    geo_label: str | None = None
    is_recommended: bool = False


class GeoRoutingHintResponse(BaseModel):
    client_ip: str | None = None
    client_country: str | None = None
    client_city: str | None = None
    client_geo_label: str | None = None
    recommended_node_id: int | None = None
    recommended_node_name: str | None = None
    hint_message: str | None = None
    nodes: list[GeoRoutingNodeHint] = Field(default_factory=list)


class OpenVpnGlobalStats(BaseModel):
    """Daemon-wide OpenVPN counters from ``GLOBAL_STATS``."""

    dco_enabled: bool | None = None
    max_bcast_mcast_queue: int | None = None


class MonitoringOverview(BaseModel):
    services: list[MonitoringService]
    openvpn_clients: list[OpenVpnClient]
    wireguard_peers: list[WireGuardPeer]
    amneziawg2_peers: list[WireGuardPeer] = Field(default_factory=list)
    server_ip: str | None = None
    timestamp: datetime
    node_id: int | None = None
    node_name: str | None = None
    openvpn_data_source: str = "status_log"
    openvpn_global_stats: OpenVpnGlobalStats | None = None
    scope: str = "node"
    nodes_summary: list[MonitoringNodeSummary] = Field(default_factory=list)
    nodes_online: int = 0
    nodes_total: int = 0
    total_connected_openvpn: int = 0
    total_connected_wireguard: int = 0
    total_connected_amneziawg2: int = 0
    served_from_cache: bool = False
    geoip_mode: Literal["local_mmdb", "ip_api", "none"] = "ip_api"
    ha_mode: Literal["dedupe", "raw"] = "dedupe"


class NocIncidentItem(BaseModel):
    id: str
    kind: str
    severity: Literal["info", "warning", "danger"]
    title: str
    detail: str | None = None
    # None: it is broken now, but nobody recorded since when.
    at: datetime | None = None
    href: str | None = None
    # Over: listed for history, not as a problem.
    resolved: bool = False


class NocIncidentsResponse(BaseModel):
    items: list[NocIncidentItem]
    generated_at: datetime


class ConnectionHistoryPoint(BaseModel):
    timestamp: datetime
    openvpn: int
    wireguard: int
    amneziawg2: int = 0
    total: int
    nodes_silent: int = 0


class ConnectionHistoryResponse(BaseModel):
    period: str
    sample_count: int
    scope: str = "node"
    ha_mode: str = "dedupe"
    points: list[ConnectionHistoryPoint]
    # Intervals without samples: the chart shows a break there.
    gaps: list[datetime] = []


class ResourceHistoryPoint(BaseModel):
    timestamp: datetime
    cpu_percent: float
    memory_percent: float
    memory_used_mb: int
    memory_total_mb: int
    disk_percent: float
    load_1: float | None = None
    load_5: float | None = None
    load_15: float | None = None


class ResourceHistoryResponse(BaseModel):
    node_id: int
    node_name: str
    period: str
    sample_count: int
    points: list[ResourceHistoryPoint]
    # Intervals without samples: the chart shows a break there.
    gaps: list[datetime] = []


class _PanelHostMetrics(BaseModel):
    timestamp: datetime
    backend_cpu_percent: float
    backend_memory_mb: int
    backend_workers: int
    nginx_memory_mb: int | None = None
    watchdog_memory_mb: int | None = None
    frontend_dev_memory_mb: int | None = None
    total_panel_memory_mb: int
    local_node_memory_mb: int = 0
    node_agent_memory_mb: int = 0
    managed_vpn_memory_mb: int = 0
    local_vpn_core_memory_mb: int = 0
    legacy_antizapret_memory_mb: int = 0
    total_stack_memory_mb: int = 0
    host_cpu_percent: float = 0.0
    host_memory_percent: float = 0.0
    host_memory_used_mb: int = 0
    host_memory_total_mb: int = 0
    host_disk_percent: float = 0.0
    host_load_1: float | None = None


class PanelResourceHistoryPoint(_PanelHostMetrics):
    pass


class PanelResourceHistoryResponse(BaseModel):
    period: str
    sample_count: int
    points: list[PanelResourceHistoryPoint]
    # Intervals without samples: the chart shows a break there.
    gaps: list[datetime] = []


class PanelResourceCurrentResponse(_PanelHostMetrics):
    backend_rss_mb: int
    local_node_on_host: bool = False
    stack_note: str = ""
    frontend_note: str
    host_hostname: str = ""
    host_uptime: str = ""


class AppSettingsResponse(BaseModel):
    theme: str
    timezone: str = ""
    noc_daily_time: str = ""
    noc_weekly_dow: str = ""
    noc_weekly_time: str = ""
    antizapret_path: str
    include_hosts: str = ""
    exclude_hosts: str = ""
    include_ips: str = ""
    exclude_ips: str = ""
    allow_ips: str = ""
    node_id: int | None = None
    node_name: str | None = None
    # Background doall + HA replicate after saving AntiZapret lists.
    apply_task_id: str | None = None


class AppSettingsUpdate(BaseModel):
    theme: str | None = None
    timezone: str | None = None
    noc_daily_time: str | None = None
    noc_weekly_dow: str | None = None
    noc_weekly_time: str | None = None
    include_hosts: str | None = None
    exclude_hosts: str | None = None
    include_ips: str | None = None
    exclude_ips: str | None = None
    allow_ips: str | None = None


class BackupLabel(BaseModel):
    comment: str = Field(default="", max_length=120)
    pinned: bool = False


class BackupEntry(BackupLabel):
    file_name: str
    size_bytes: int
    created_at: str
    components: list[str] = []
    summary: str = ""
    encrypted: bool = False
    # Node the lists and the AWG 2.0 layer were taken from, and the node of this panel it corresponds to.
    node_name: str | None = None
    restore_node_id: int | None = None
    skipped_nodes: list[str] = []
    warnings: list[str] = []
    restore_message: str | None = None
    restore_detail: dict[str, Any] | None = None


class PreRestoreSnapshotEntry(BaseModel):
    snapshot_id: str
    created_at: str
    size_bytes: int
    components: list[str] = []


class BackupCreateRequest(BackupLabel):
    include_configs: bool = False
    include_antizapret_backup: bool = False
    include_awg2_backup: bool = False
    send_to_telegram: bool = False


class BackupTestTelegramRequest(BaseModel):
    include_configs: bool = False
    include_antizapret_backup: bool = False
    include_awg2_backup: bool = False


class BackupRestoreCounts(BaseModel):
    current: dict[str, int]
    archive: dict[str, int]


class BackupRestoreRequest(BaseModel):
    file_name: str
    password: str | None = None
    # Where the lists and the AWG 2.0 layer go; omitted = the node they were taken from.
    node_id: int | None = None
    skip_node_layers: bool = False


class BackupSettingsResponse(BaseModel):
    auto_backup_enabled: bool = False
    auto_backup_days: int = 7
    telegram_on_backup: bool = False
    backup_az_enabled: bool = True
    backup_awg2_enabled: bool = True
    retention_count: int = 5
    backup_password_set: bool = False
    last_auto_backup_at: str | None = None
    last_auto_backup_error: str | None = None


class BackupSettingsUpdate(BaseModel):
    auto_backup_enabled: bool | None = None
    auto_backup_days: int | None = Field(default=None, ge=1, le=90)
    telegram_on_backup: bool | None = None
    backup_az_enabled: bool | None = None
    backup_awg2_enabled: bool | None = None
    retention_count: int | None = Field(default=None, ge=1, le=30)
    # Set a new password, or "" / null to clear. Omitted = leave unchanged.
    backup_password: str | None = None


class MonitorSettingsResponse(BaseModel):
    cpu_threshold: int = 90
    ram_threshold: int = 90
    interval_seconds: int = 60
    cooldown_minutes: int = 30
    sustained_seconds: int = 180


class MonitorSettingsUpdate(BaseModel):
    cpu_threshold: int | None = Field(default=None, ge=1, le=100)
    ram_threshold: int | None = Field(default=None, ge=1, le=100)
    interval_seconds: int | None = Field(default=None, ge=10, le=3600)
    cooldown_minutes: int | None = Field(default=None, ge=1, le=1440)
    sustained_seconds: int | None = Field(default=None, ge=0, le=3600)


class AlertMetricInfo(BaseModel):
    id: str
    label: str
    requires_node: bool = False
    unit: str = ""
    vpn_only: bool = False
    value: float | None = None
    node_values: dict[int, float] | None = None


class AlertRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    metric: str
    operator: str
    threshold: float
    node_id: int | None = None
    cooldown_minutes: int
    enabled: bool
    last_triggered_at: datetime | None = None
    active_since: datetime | None = None
    resolved_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AlertRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    metric: str
    operator: str = "gt"
    threshold: float = Field(ge=0, le=1_000_000_000)
    node_id: int | None = None
    cooldown_minutes: int = Field(default=30, ge=1, le=1440)
    enabled: bool = True


class AlertRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    metric: str | None = None
    operator: str | None = None
    threshold: float | None = Field(default=None, ge=0, le=1_000_000_000)
    node_id: int | None = None
    cooldown_minutes: int | None = Field(default=None, ge=1, le=1440)
    enabled: bool | None = None


class OpenVpnBufferGuardSettingsOut(BaseModel):
    node_id: int
    enabled: bool
    mode: str
    threshold_count: int
    window_seconds: int
    escalate_after_seconds: int
    cooldown_minutes: int
    temp_ban_minutes: int
    watch_units: list[str]
    recommended_threshold: int
    recommended_by_mode: dict[str, int]
    updated_at: datetime | None = None


class OpenVpnBufferGuardSettingsUpdate(BaseModel):
    node_id: int
    enabled: bool
    mode: str
    threshold_count: int = Field(ge=10, le=1_000_000)
    window_seconds: int = Field(ge=10, le=600)
    escalate_after_seconds: int = Field(ge=5, le=300)
    cooldown_minutes: int = Field(ge=1, le=1440)
    temp_ban_minutes: int = Field(ge=5, le=10_080)
    watch_units: list[str]


class OpenVpnBufferGuardEventOut(BaseModel):
    id: int
    node_id: int
    created_at: datetime
    unit: str
    common_name: str | None
    real_address: str | None
    error_count: int
    window_seconds: int
    mode: str
    actions: list[str]
    result: str
    detail: str | None
    manual: bool
    ban_expires_at: datetime | None


class DnsAaaaStateOut(BaseModel):
    antizapret: Literal["zero", "nodata", "custom"]
    vpn: Literal["zero", "nodata", "custom"]
    warnings: list[str] = []


class DnsAaaaUpdate(BaseModel):
    target: Literal["antizapret", "vpn"]
    nodata: bool


class DnsServersOption(BaseModel):
    value: str
    label: str


class DnsServersStateOut(BaseModel):
    """Выбор upstream DNS для резолверов AntiZapret (kresd.conf) активного узла."""

    supported: bool
    antizapret: str
    vpn: str
    custom_supported: bool = False
    custom: dict[str, list[str]] = Field(default_factory=dict)
    ipv6_disabled: bool = False
    applied_antizapret: str | None = None
    applied_vpn_dns: str | None = None
    antizapret_options: list[DnsServersOption] = []
    vpn_options: list[DnsServersOption] = []
    warnings: list[str] = []
    restarted: list[str] = []
    # Задача фонового обхода реплик HA; None — реплик нет или sync_mode=manual_full.
    ha_task_id: str | None = None


class DnsServersUpdate(ResolverChoice):
    pass


class OpenVpnProtocolState(BaseModel):
    unit: str
    enabled: bool | None = None


class OpenVpnPatchState(BaseModel):
    custom_binary: bool = False
    unit_exec: str | None = None
    in_use: bool = False


class OpenVpnAppliedState(BaseModel):
    unit: str
    enabled: bool | None = None
    ok: bool = True
    error: str | None = None


class OpenVpnTuningStateOut(BaseModel):
    """Состояние server conf OpenVPN: то, что setup.sh настраивает через sed и systemctl."""

    duplicate_cn: Literal["on", "off", "mixed", "unknown"] = "unknown"
    logs: Literal["on", "off", "mixed", "unknown"] = "unknown"
    # Намерение панели (nodes.openvpn_duplicate_cn / openvpn_detailed_logs); None — не задавали.
    duplicate_cn_desired: bool | None = None
    logs_desired: bool | None = None
    in_sync: bool = True
    # Заданное панелью расходится с конфигом узла: восстановление — явное действие админа.
    restore_needed: bool = False
    mtu_openvpn: int | Literal["mixed"] | None = None
    mtu_wireguard: int | Literal["mixed"] | None = None
    dco: Literal["on", "off", "mixed", "unknown"] = "unknown"
    patch: OpenVpnPatchState = OpenVpnPatchState()
    protocols: list[OpenVpnProtocolState] = []
    update_timer: bool | None = None
    confs: list[str] = []
    warnings: list[str] = []
    restarted: list[str] = []
    applied: list[OpenVpnAppliedState] = []
    patch_output: str | None = None
    # Задача фонового обхода реплик HA; None — реплик нет или sync_mode=manual_full.
    ha_task_id: str | None = None


class OpenVpnTuningUpdate(BaseModel):
    duplicate: bool
    logs: bool


class OpenVpnMtuUpdate(BaseModel):
    """MTU отдельно: OpenVPN (`tun-mtu`) и WireGuard (`MTU =`), хотя бы одно значение."""

    openvpn: int | None = Field(default=None, ge=1280, le=1420)
    wireguard: int | None = Field(default=None, ge=1280, le=1420)

    @model_validator(mode="after")
    def _at_least_one(self) -> "OpenVpnMtuUpdate":
        if self.openvpn is None and self.wireguard is None:
            raise ValueError("Укажите MTU OpenVPN и/или MTU WireGuard")
        return self


class OpenVpnDcoUpdate(BaseModel):
    enabled: bool


class OpenVpnProtocolsUpdate(BaseModel):
    units: dict[str, bool] = Field(min_length=1)


class OpenVpnPatchUpdate(BaseModel):
    algorithm: int = Field(ge=1, le=4)


class GeoIpStatusResponse(BaseModel):
    loaded: bool
    source: Literal["local", "ip-api"]
    city_mmdb_path: str | None = None
    asn_mmdb_path: str | None = None
    city_mmdb_exists: bool = False
    asn_mmdb_exists: bool = False
    city_bytes: int | None = None
    city_mtime: int | None = None
    city_version: int | None = None
    asn_version: int | None = None
    asn_bytes: int | None = None
    asn_mtime: int | None = None


class RetentionSettingsResponse(BaseModel):
    enabled: bool = True
    interval_hours: int = 24
    first_run: str = ""
    timezone: str = "UTC"
    pressure: bool = False
    threshold: int = 85
    notify: bool = True
    traffic_sample_retention_days: int = 90
    traffic_session_retention_days: int = 30
    action_log_retention_days: int = 365
    resource_metrics_retention_days: int = 30
    panel_resource_metrics_retention_days: int = 30


class RetentionSettingsUpdate(BaseModel):
    enabled: bool | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=168)
    first_run: str | None = Field(default=None, pattern=r"^(([01][0-9]|2[0-3]):[0-5][0-9])?$")
    timezone: str | None = Field(default=None, max_length=64)
    pressure: bool | None = None
    threshold: int | None = Field(default=None, ge=50, le=100)
    notify: bool | None = None
    traffic_sample_retention_days: int | None = Field(default=None, ge=1, le=3650)
    traffic_session_retention_days: int | None = Field(default=None, ge=1, le=3650)
    action_log_retention_days: int | None = Field(default=None, ge=1, le=3650)
    resource_metrics_retention_days: int | None = Field(default=None, ge=1, le=3650)
    panel_resource_metrics_retention_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str | None) -> str | None:
        from app.services.notify_time import _normalize_timezone_name

        if value is not None and _normalize_timezone_name(value) != value:
            raise ValueError("Неизвестный часовой пояс")
        return value


class CidrDbScheduleResponse(BaseModel):
    source: Literal["server", "github"] = "server"
    retry: bool = False
    notify: bool = False
    retry_at: datetime | None = None
    enabled: bool = True
    hour: int = 2
    minute: int = 30
    interval_days: int = 1
    refresh_time: str = "02:30"
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    timezone: str = "UTC"


class CidrDbScheduleUpdate(BaseModel):
    source: Literal["server", "github"] | None = None
    retry: bool | None = None
    notify: bool | None = None
    enabled: bool | None = None
    hour: int | None = Field(default=None, ge=0, le=23)
    minute: int | None = Field(default=None, ge=0, le=59)
    interval_days: int | None = Field(default=None, ge=1, le=90)
    refresh_time: str | None = None


class SecretRotationItemResponse(BaseModel):
    secret_id: str
    label: str
    description: str
    storage: str
    env_key: str | None = None
    env_path: str | None = None
    configured: bool
    masked_current: str
    auto_generate: bool
    requires_restart: bool
    requires_relogin: bool


class SecretRotationEnvChangePreview(BaseModel):
    path: str
    key: str
    masked_new_value: str


class SecretRotationPreviewResponse(BaseModel):
    secret_id: str
    label: str
    new_value: str
    masked_new_value: str
    masked_current: str
    preview_token: str
    confirm_phrase: str
    warnings: list[str]
    env_change: SecretRotationEnvChangePreview | None = None
    storage: str
    requires_relogin: bool
    requires_restart: bool


class SecretRotationPreviewRequest(BaseModel):
    secret_id: str
    value: str | None = None


class SecretRotationApplyRequest(BaseModel):
    secret_id: str
    new_value: str
    preview_token: str
    confirm: str = Field(min_length=1)


class SecretRotationApplyResponse(BaseModel):
    secret_id: str
    label: str
    message: str
    requires_relogin: bool
    next_steps: list[str]
    reencrypt_stats: dict[str, int] | None = None


class RouteBudgetInfo(BaseModel):
    available: bool = False
    source: str | None = None
    limit: int | None = None
    used: int | None = None
    node_used: int | None = None
    panel_used: int | None = None
    remaining: int | None = None
    original_total: int | None = None
    warning: str | None = None
    strategy: str | None = None
    task_id: str | None = None
    finished_at: str | None = None
    status: str | None = None
    message: str | None = None


class ChangelogSection(BaseModel):
    title: str
    items: list[str]


class ChangelogBlockResponse(BaseModel):
    version: str
    date: str = ""
    sections: list[ChangelogSection] = []


class LatestChangelogResponse(BaseModel):
    success: bool = True
    installed_version: str = ""
    version: str = ""
    date: str = ""
    sections: list[ChangelogSection] = []
    message: str = ""
    source: str = ""
    latest_release: ChangelogBlockResponse | None = None
    pending: ChangelogBlockResponse | None = None


class ServerConfigApplyRequest(BaseModel):
    steps: list[str] = Field(default_factory=list)


class SystemUpdateRequest(BaseModel):
    # Без готовой сборки интерфейса обновление начинается только с явным согласием на сборку на сервере.
    allow_local_build: bool = False


class SystemRebuildRequest(BaseModel):
    # Переустановка интерфейса на сервере с малым RAM/swap — только с явным согласием на сборку.
    allow_local_build: bool = False


class TelegramRelayNode(BaseModel):
    id: int
    name: str
    unavailable_reason: str | None = None


class TelegramRelayCheck(BaseModel):
    id: int
    name: str
    ok: bool
    error: str = ""


class TelegramSettingsResponse(BaseModel):
    bot_token_set: bool = False
    bot_username: str = ""
    auth_max_age_seconds: int = 300
    mini_app_url: str = ""
    chat_id: str = ""
    chat_ids: list[str] = Field(default_factory=list)
    notify_enabled: bool = False
    notify_on_backup: bool = False
    interactive_enabled: bool = False
    webhook_registered: bool = False
    webhook_secret_set: bool = False
    webhook_set_at: str = ""
    webhook_error: str = ""
    oidc_enabled: bool = False
    oidc_client_id: str = ""
    oidc_client_secret_set: bool = False
    oidc_callback_url: str = ""
    oidc_trusted_origin: str = ""
    legacy_login_enabled: bool = True
    auth_method: Literal["oidc", "legacy", "none"] = "legacy"
    login_ready: bool = False
    bot_command_rate_max: int = 30
    bot_command_rate_window_seconds: int = 60
    bot_command_rate_limit_enabled: bool = True
    relay_node_ids: list[int] = Field(default_factory=list)
    relay_nodes: list[TelegramRelayNode] = Field(default_factory=list)
    relay_last_ok_at: str = ""
    relay_last_error: str = ""
    relay_last_node: str = ""
    relay_check: list[TelegramRelayCheck] = Field(default_factory=list)
    accept_access_requests: bool = False
    pending_request_cap: int = 50


class TelegramRelayUpdate(BaseModel):
    node_ids: list[int] = Field(default_factory=list, max_length=10)

    @field_validator("node_ids")
    @classmethod
    def _unique(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise ValueError("Узел указан в списке дважды")
        return value


class TelegramSettingsUpdate(BaseModel):
    bot_token: str | None = None
    bot_username: str | None = None
    auth_max_age_seconds: int | None = Field(default=None, ge=30, le=86400)
    chat_id: str | None = None
    chat_ids: list[str] | None = None
    notify_enabled: bool | None = None
    notify_on_backup: bool | None = None
    interactive_enabled: bool | None = None
    auth_method: Literal["oidc", "legacy", "none"] | None = None
    oidc_enabled: bool | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    legacy_login_enabled: bool | None = None
    bot_command_rate_max: int | None = Field(default=None, ge=0, le=1000)
    bot_command_rate_window_seconds: int | None = Field(default=None, ge=10, le=3600)
    accept_access_requests: bool | None = None
    pending_request_cap: int | None = Field(default=None, ge=0, le=10000)


class SelfServiceLimitsResponse(BaseModel):
    quota_default: int
    create_rate_max: int
    create_rate_window_seconds: int
    require_password_change: bool


class SelfServiceLimitsUpdate(BaseModel):
    quota_default: int | None = Field(default=None, ge=0, le=1000)
    create_rate_max: int | None = Field(default=None, ge=0, le=100)
    create_rate_window_seconds: int | None = Field(default=None, ge=60, le=86400)
    require_password_change: bool | None = None


class TelegramLinkCodeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)


class TelegramLinkCodeResponse(BaseModel):
    code: str
    expires_in_seconds: int


class UserTrafficTotals(BaseModel):
    received: int = 0
    sent: int = 0
    bytes: int = 0
    received_vpn: int = 0
    sent_vpn: int = 0
    received_antizapret: int = 0
    sent_antizapret: int = 0
    sessions: int = 0
    period_bytes: int = 0
    period_received: int = 0
    period_sent: int = 0


class UserTrafficStatRow(BaseModel):
    node_id: int
    client_name: str
    vpn_type: str
    total_received: int = 0
    total_sent: int = 0
    total_bytes: int = 0
    total_received_vpn: int = 0
    total_sent_vpn: int = 0
    total_received_antizapret: int = 0
    total_sent_antizapret: int = 0
    total_sessions: int = 0
    period_bytes: int = 0
    period_received: int = 0
    period_sent: int = 0
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    daily: list[dict[str, Any]] = Field(default_factory=list)


class UserStatsResponse(BaseModel):
    user_id: int
    period_days: int
    rows: list[UserTrafficStatRow] = []
    totals: UserTrafficTotals = Field(default_factory=UserTrafficTotals)


class ConfigAccessOpRequest(BaseModel):
    op: Literal["block_temp", "block_perm", "unblock"]
    days: int | None = Field(default=None, ge=1, le=3650)


class TelegramBotInfoResponse(BaseModel):
    bot_username: str = ""
    bot_url: str = ""


class AdminNotifyEventItem(BaseModel):
    key: str
    label: str
    enabled: bool
    group: str = ""


class AdminNotifyGroupInfo(BaseModel):
    group: str
    title: str
    icon: str
    keys: list[str]


REMINDER_BOUNDS = {
    "access_days": (1, 90),
    "cert_days": (1, 90),
    "repeat_days": (1, 30),
    "traffic_percent": (50, 99),
}


def _reminder_field(name: str) -> Any:
    low, high = REMINDER_BOUNDS[name]
    return Field(ge=low, le=high)


class ReminderSettings(BaseModel):
    """Напоминания абонентам: за сколько дней, как часто повторять, порог лимита трафика клиента."""

    access_days: int = _reminder_field("access_days")
    cert_days: int = _reminder_field("cert_days")
    repeat_days: int = _reminder_field("repeat_days")
    traffic_percent: int = _reminder_field("traffic_percent")


class AdminNotifySettingsResponse(BaseModel):
    telegram_id: str = ""
    recipient_user_ids: list[int] = Field(default_factory=list)
    # Пустой recipient_user_ids означает «все привязанные администраторы» (старая
    # семантика telegram_recipients.filter_notify_recipients); флаг называет её явно.
    recipient_user_ids_all: bool = False
    notify_enabled: bool = False
    bot_token_set: bool = False
    events: list[AdminNotifyEventItem]
    groups: list[AdminNotifyGroupInfo] = Field(default_factory=list)
    node_offline_grace_seconds: int = 180
    # None — абоненту в Mini App настройки панели не показываются.
    user_reminders: ReminderSettings | None = None


class AdminNotifySettingsUpdate(BaseModel):
    telegram_id: str | None = None
    recipient_user_ids: list[int] | None = None
    recipient_user_ids_all: bool | None = None
    events: dict[str, bool] | None = None
    node_offline_grace_seconds: int | None = None
    user_reminders: ReminderSettings | None = None


class NocReportPreviewRequest(BaseModel):
    period: Literal["daily", "weekly"] = "daily"


class AdminNotifyEventTestRequest(BaseModel):
    event: str


class VpnNetworkEnvRow(BaseModel):
    label: str
    value: str
    mono: bool = True


class VpnNetworkPublishModeInfo(BaseModel):
    key: str
    title: str
    method: str | None = None
    description: str
    requires_domain: bool = False
    requires_email: bool = False
    requires_ssl_cert: bool = False
    uses_nginx_ports: bool = False
    uses_uvicorn_https_port: bool = False
    warning: str | None = None


class VpnNetworkSslCertSuggestion(BaseModel):
    cert: str
    key: str
    label: str
    source: str


class PublicationDecision(BaseModel):
    operation_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class PendingPublication(BaseModel):
    operation_id: str
    remaining_seconds: int
    access_url: str
    can_confirm: bool


class VpnNetworkPublishRequest(BaseModel):
    mode: str = Field(
        pattern=r"^(http_direct|nginx_le|nginx_selfsigned|nginx_custom|uvicorn_le|uvicorn_selfsigned|uvicorn_custom)$"
    )
    backend_port: int = Field(default=8000, ge=1, le=65535)
    domain: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    https_public_port: int = Field(default=443, ge=1, le=65535)
    http_acme_port: int = Field(default=80, ge=1, le=65535)
    ssl_cert: str | None = Field(default=None, max_length=1024)
    ssl_key: str | None = Field(default=None, max_length=1024)
    access_path: str | None = Field(default=None, max_length=255)
    nginx_subpath_integrate: bool = False
    configure_portal: bool = False
    portal_domain: str | None = Field(default=None, max_length=255)

    _domain = field_validator("domain", mode="before")(validate_publish_domain)
    _email = field_validator("email", mode="before")(validate_publish_email)
    _ssl_paths = field_validator("ssl_cert", "ssl_key", mode="before")(validate_publish_file_path)
    _portal_domain = field_validator("portal_domain", mode="before")(validate_publish_portal_domain)


class PortalPublishRequest(BaseModel):
    portal_domain: str = Field(min_length=1, max_length=255)
    email: str | None = Field(default=None, max_length=255)

    _portal_domain = field_validator("portal_domain", mode="before")(validate_publish_portal_domain)
    _email = field_validator("email", mode="before")(validate_publish_email)
    save_domain: bool = True


class PortalPublishStatusResponse(BaseModel):
    portal_domain: str = ""
    suggested_portal_domain: str = ""
    panel_domain: str = ""
    active_publish_mode: str | None = None
    portal_mode_supported: bool = True
    portal_mode_block_reason: str = ""
    portal_vhost_ok: bool = False
    portal_cert_ok: bool = False
    portal_ready: bool = False
    server_primary_ip: str | None = None
    dns_hint: str = ""
    warnings: list[str] = []
    portal_access_url: str = ""


class VpnNetworkSettingsResponse(BaseModel):
    mode_key: str
    mode_title: str
    bullet_points: list[str]
    internal_url: str
    primary_urls: list[dict[str, str]]
    env_rows: list[VpnNetworkEnvRow]
    backend_port: str
    nginx_setup_hint: str = "scripts/nginx-setup.sh"
    publish_modes: list[VpnNetworkPublishModeInfo] = []
    active_publish_mode: str | None = None
    known_ssl_cert: str | None = None
    known_ssl_key: str | None = None
    ssl_cert_suggestions: list[VpnNetworkSslCertSuggestion] = []
    nginx_installed: bool = False
    panel_restart_command: str = "sudo systemctl restart adminpanelaz"
    uvicorn_publish_warnings: list[str] = []
    shared_domain_foreign_vhost: bool = False
    shared_domain_status_openvpn: bool = False
    server_primary_ip: str | None = None
    az_vpn_hosts: list[str] = []
    az_vpn_conflict_hint: str | None = None
    suggested_portal_domain: str | None = None
    portal_domain: str | None = None
    portal_ready: bool | None = None
    portal_dns_hint: str | None = None


class VpnNetworkDomainSslStatusResponse(BaseModel):
    domain: str
    has_letsencrypt: bool
    cert: str | None = None
    key: str | None = None
    shared_domain_foreign_vhost: bool = False
    shared_domain_status_openvpn: bool = False
    az_vpn_host_conflict: bool = False
    az_vpn_hosts: list[str] = []
    az_vpn_conflict_message: str | None = None


class VpnNetworkPortStatusResponse(BaseModel):
    port: int
    status: str
    in_use: bool
    message: str
    listener: str | None = None


class CloudflareProxySettingsResponse(BaseModel):
    enabled: bool = False
    origin_lock_enabled: bool = False
    auto_update: bool = False
    interval_days: int = 7
    last_success_at: str | None = None
    last_hash: str | None = None
    last_error: str | None = None


class CloudflareProxySettingsUpdate(BaseModel):
    enabled: bool | None = None
    origin_lock_enabled: bool | None = None
    auto_update: bool | None = None
    interval_days: int | None = Field(default=None, ge=1, le=90)


class CloudflareProxyRefreshRequest(BaseModel):
    force: bool = False


class CloudflareProxyRefreshResponse(BaseModel):
    success: bool
    applied: bool = False
    forced: bool = False
    changed: bool = False
    hash: str | None = None
    message: str | None = None
    error: str | None = None
    state: CloudflareProxySettingsResponse


class DdnsSettingsResponse(BaseModel):
    provider: str = "none"
    domain: str = ""
    subdomain: str = ""
    hostname: str = ""
    username: str = ""
    token_configured: bool = False
    password_configured: bool = False
    token_masked: str = ""
    password_masked: str = ""
    timer_enabled: bool = False
    timer_active: bool = False
    timer_detail: str = ""
    config_path: str = "/etc/adminpanelaz/ddns.env"
    configured: bool = False


class DdnsSettingsUpdateRequest(BaseModel):
    provider: str = Field(pattern=r"^(none|duckdns|noip)$")
    subdomain: str | None = Field(default=None, max_length=128)
    token: str | None = Field(default=None, max_length=256)
    hostname: str | None = Field(default=None, max_length=255)
    username: str | None = Field(default=None, max_length=128)
    password: str | None = Field(default=None, max_length=256)
    enable_timer: bool = True
    run_update: bool = True


class DdnsActionResponse(BaseModel):
    message: str
    output: str | None = None
    settings: DdnsSettingsResponse


class ServiceRestartRequest(BaseModel):
    service_name: str


class VpnUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    node_id: int = Field(gt=0)
    backup_before_update: bool


class ServerRebootRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: int = Field(gt=0, strict=True)
    confirm: str
    execute_at: AwareDatetime | None = None

    @field_validator("execute_at", mode="before")
    @classmethod
    def explicit_timestamp(cls, value):
        # Only omission means "in 15 seconds"; null or a malformed date must never fall back to it.
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("Укажите дату и время с часовым поясом")
        return value


class ServerRebootPendingItem(BaseModel):
    reboot_id: str
    node_id: int
    node_name: str
    scheduled_by: str
    created_at: datetime
    execute_at: datetime
    delay_seconds: int
    warning: str | None = None


class ServerRebootScheduleResponse(ServerRebootPendingItem):
    message: str = "Перезагрузка ОС запланирована"


class ServerRebootPendingResponse(BaseModel):
    items: list[ServerRebootPendingItem]


class MessageResponse(BaseModel):
    message: str
    detail: Any | None = None
    task_id: str | None = None
    warnings: list[str] | None = None


class BackgroundTaskResponse(BaseModel):
    success: bool = True
    task_id: str
    task_type: str
    status: str
    message: str | None = None
    progress_percent: int = 0
    progress_stage: str | None = None
    output: str | None = None
    error: str | None = None
    result: Any | None = None
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    queued: bool | None = None
    status_url: str | None = None


class PresetBase(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    node_ids: list[int] = Field(default_factory=list)
    protocols: list[str] = Field(default_factory=list)
    config_count: int = Field(default=1, ge=1, le=20)
    config_quota: int | None = Field(default=None, ge=0, le=1000)
    traffic_limit_bytes: int | None = Field(default=None, ge=0)
    access_days: int | None = Field(default=None, ge=1)
    is_default: bool = False


class PresetCreate(PresetBase):
    pass


class PresetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    node_ids: list[int] | None = None
    protocols: list[str] | None = None
    config_count: int | None = Field(default=None, ge=1, le=20)
    config_quota: int | None = Field(default=None, ge=0, le=1000)
    traffic_limit_bytes: int | None = Field(default=None, ge=0)
    access_days: int | None = Field(default=None, ge=1)
    is_default: bool | None = None


class PresetResponse(PresetBase):
    id: int
    created_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("node_ids", "protocols", mode="before")
    @classmethod
    def _parse_json_list(cls, value: Any) -> Any:
        """ORM stores these as JSON strings; the API contract is a list."""
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except ValueError:
                return []
            return parsed if isinstance(parsed, list) else []
        return value


class AccessRequestResponse(BaseModel):
    reviewed_by_username: str | None = None
    id: int
    request_type: str
    user_id: int | None = None
    telegram_id: str
    telegram_username: str | None = None
    telegram_name: str | None = None
    requested_count: int = 1
    user_note: str | None = None
    status: str
    reviewed_by_id: int | None = None
    reviewed_at: datetime | None = None
    reject_reason: str | None = None
    delivered_at: datetime | None = None
    receipt_file_id: str | None = None
    access_cascade_warning: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class StorageCleanupRequest(BaseModel):
    selection: dict[str, int] = Field(min_length=1, max_length=5)
    at: datetime
    days_override: int | None = Field(default=None, ge=1, le=3650, strict=True)


class ThreadStatusUpdate(BaseModel):
    status: int = Field(ge=0, le=3)


class ThreadNoteCreate(BaseModel):
    text: str = Field(min_length=1, max_length=4096, pattern=r"\S")


class UserMessageOut(BaseModel):
    """Строка ленты чата абонент ↔ администратор."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    direction: str
    admin_id: int | None = None
    text: str
    created_at: datetime
    read_by_admin_at: datetime | None = None
    read_by_user_at: datetime | None = None
    reply_text: str | None = None
    attachment_name: str | None = None
    attachment_mime: str | None = None
    attachment_url: str | None = None


class MessageThreadOut(BaseModel):
    """Диалог в списке «Сообщения»: последнее сообщение и непрочитанные."""

    user_id: int
    username: str
    last_text: str
    last_at: datetime
    last_direction: str
    status: int = 0
    last_message_id: int
    unread_count: int


class SendMessageRequest(BaseModel):
    reply_to_id: int | None = Field(default=None, ge=1)
    text: str = Field(min_length=1, max_length=4096)


class MarkMessagesReadRequest(BaseModel):
    ids: list[int] | None = None


class SendMessageResult(BaseModel):
    message: UserMessageOut
    delivered: bool
    warning: str | None = None


class ApproveRequest(BaseModel):
    preset_id: int | None = None
    node_ids: list[int] | None = None
    protocols: list[str] | None = None
    config_count: int | None = Field(default=None, ge=1, le=20)
    # Одобрение с привязкой готовых конфигов вместо выпуска новых.
    config_ids: list[int] | None = None
    access_until: AccessUntilInput | None = None
    traffic_limit_bytes: int | None = Field(default=None, ge=0)
    username: str | None = Field(default=None, min_length=1, max_length=64)
    client_base_name: str | None = Field(default=None, max_length=64)
    config_quota: int | None = Field(default=None, ge=0, le=1000)
    panel_login_enabled: bool | None = None
    password: str | None = Field(default=None, max_length=256)
    count: int | None = Field(default=None, ge=1, le=20)
    days: int | None = Field(default=None, ge=1, le=3650)


class CooldownBlockedItem(BaseModel):
    telegram_id: str
    name: str
    request_type: str
    rejected_at: datetime
    until: datetime


class CooldownSettingsResponse(BaseModel):
    hours: int
    total: int = 0
    blocked: list[CooldownBlockedItem]


class CooldownSettingsUpdate(BaseModel):
    hours: int = Field(ge=0, le=720)


class CooldownReleaseRequest(BaseModel):
    telegram_id: str = Field(min_length=1, max_length=32)


class RejectRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=256)
    ban: bool = False


def _normalize_node_name(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("Имя узла не может быть пустым")
        return stripped
    return value


class NodeBase(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=9100, ge=1, le=65535)
    node_kind: str = Field(default="vpn", max_length=16)


class NodeCreate(NodeBase, NodeSshFields):
    _name = field_validator("name", mode="before")(_normalize_node_name)

    # Optional so proxy can default to 9101 when omitted (vpn keeps 9100).
    port: int | None = Field(default=None, ge=1, le=65535)
    api_key: str | None = Field(default=None, min_length=8)
    destination_ip: str | None = Field(default=None, max_length=64)
    linked_vpn_node_id: int | None = None
    # Connection method at create time (default HTTP). SSH needs credentials below.
    transport: str = Field(default="http", max_length=16)


class NodeUpdate(BaseModel):
    _name = field_validator("name", mode="before")(_normalize_node_name)

    name: str | None = Field(default=None, min_length=1, max_length=128)
    host: str | None = Field(default=None, min_length=1, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    api_key: str | None = Field(default=None, min_length=8)
    destination_ip: str | None = Field(default=None, max_length=64)
    linked_vpn_node_id: int | None = None
    portal_label: str | None = Field(default=None, max_length=128)


class NodeResponse(NodeBase):
    id: int
    status: NodeStatus
    is_local: bool
    transport: str = "http"
    mtls_enabled: bool = False
    ssh_host: str | None = None
    ssh_port: int = 22
    ssh_username: str | None = None
    ssh_key_configured: bool = False
    ssh_remote_agent_host: str | None = None
    ssh_remote_agent_port: int | None = None
    ssh_host_key_fingerprint: str | None = None
    destination_ip: str | None = None
    linked_vpn_node_id: int | None = None
    portal_label: str | None = None
    last_seen_at: datetime | None = None
    metadata: dict[str, Any] = {}
    awg2_installed: bool | None = None
    # The agent is older than the one shipped with this panel: some fixes do not work on the node yet.
    agent_outdated: bool = False
    duplicate_proxy_endpoint: bool = False
    # Filled in the node list only: the deletion dialog shows what disappears.
    client_count: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class NodeHealthResponse(BaseModel):
    node_id: int
    status: NodeStatus
    health: dict[str, Any] = {}
    last_seen_at: datetime | None = None


class ProxyDestinationBody(BaseModel):
    destination_ip: str = Field(min_length=7, max_length=64)


class ProxyStatusResponse(BaseModel):
    installed: bool
    destination_ip: str | None = None
    detail: str | None = None
    # PUT /proxy/destination only: did netfilter-persistent save the rules for reboot.
    # None = agent did not report it (older proxy_agent).
    persisted: bool | None = None
    warn: str | None = None


class ActiveNodeResponse(BaseModel):
    node: NodeResponse
    active: bool = True
    ha: "NodeHaContext | None" = None
    # Node regular users work with; an admin may look at another one. None for non-admins.
    default_node_id: int | None = None


class NodeHaContext(BaseModel):
    sync_group_id: int | None = None
    group_name: str | None = None
    shared_domain: str | None = None
    shared_domain_wireguard: str | None = None
    role: str
    primary_node_id: int | None = None
    primary_node_name: str | None = None
    sync_mode: str | None = None
    sync_status: SyncStatus


class NodeUpdateRequest(BaseModel):
    pass


class NodeUpdateRollRequest(BaseModel):
    node_ids: list[int]


class NodeUpdatesResponse(BaseModel):
    node_id: int
    agent: dict[str, Any] = {}


class NodeUpdateResult(BaseModel):
    node_id: int
    success: bool
    message: str
    restarting: bool = False
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    detail: dict[str, Any] = {}
    errors: list[str] = []


class NodeSyncGroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    shared_domain: str = Field(min_length=1, max_length=255)
    # Empty / omitted → same as shared_domain (OPENVPN_HOST) for WIREGUARD_HOST.
    shared_domain_wireguard: str | None = Field(default=None, max_length=255)
    primary_node_id: int = Field(ge=1)
    replica_node_ids: list[int] = Field(min_length=1)
    sync_mode: Literal["auto", "manual_full"] = "manual_full"


class NodeSyncGroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    shared_domain: str | None = Field(default=None, min_length=1, max_length=255)
    shared_domain_wireguard: str | None = Field(default=None, max_length=255)
    primary_node_id: int | None = Field(default=None, ge=1)
    replica_node_ids: list[int] | None = None
    sync_mode: Literal["auto", "manual_full"] | None = None


class OpenVpnProfileCertIssue(BaseModel):
    client_name: str
    path: str | None = None
    filename: str | None = None
    serial_hex: str | None = None
    status: str


class OpenVpnProfileCertsVerify(BaseModel):
    ready: bool
    primary_issues: list[OpenVpnProfileCertIssue] = []
    replica_issues: dict[str, list[OpenVpnProfileCertIssue]] = {}


class NodeSyncMismatch(BaseModel):
    kind: str
    only_primary: list[str] = []
    only_replica: list[str] = []
    changed_files: list[str] = []
    path: str | None = None
    primary: str | None = None
    replica: str | None = None
    detail: str | None = None
    issues: list[OpenVpnProfileCertIssue] = []


class NodeSyncReplicaVerifyResult(BaseModel):
    node_id: int
    node_name: str | None = None
    online: bool = True
    mismatches: list[NodeSyncMismatch] = []


class NodeSyncFileDetailNote(BaseModel):
    node_id: int
    node_name: str | None = None
    detail: str


class NodeSyncPolicyDifference(BaseModel):
    node_id: int
    node_name: str | None = None
    clients: list[str] = []


class NodeSyncVerifyResponse(BaseModel):
    ready: bool
    shared_domain: str
    shared_domain_wireguard: str | None = None
    primary_node_id: int
    replicas: list[NodeSyncReplicaVerifyResult] = []
    summary: str = ""
    openvpn_profile_certs: OpenVpnProfileCertsVerify | None = None
    file_detail_unavailable: list[NodeSyncFileDetailNote] = []
    # manual_full: blocks, terms and limits are not copied by themselves, so this is a warning.
    policy_differences: list[NodeSyncPolicyDifference] = []
    auto_heal_failures: int | None = None


class NodeSyncGroupMember(BaseModel):
    node_id: int
    node_name: str | None = None
    role: str
    host: str | None = None
    online: bool = False
    status: str = "unknown"
    client_count: int = 0


class NodeSyncGroupResponse(BaseModel):
    id: int
    name: str
    shared_domain: str
    shared_domain_wireguard: str | None = None
    primary_node_id: int
    primary_node_name: str | None = None
    replica_node_ids: list[int] = []
    replica_node_names: list[str] = []
    members: list[NodeSyncGroupMember] = []
    ready: bool | None = None
    warnings: list[str] = []
    sync_mode: str
    sync_status: SyncStatus
    awaiting_first_sync: bool = False
    last_sync_at: datetime | None = None
    last_verify_at: datetime | None = None
    last_sync_task_id: str | None = None
    last_sync_error: str | None = None
    last_verify_result: NodeSyncVerifyResponse | None = None
    created_at: datetime
    updated_at: datetime


class NodeSyncGroupStatusResponse(BaseModel):
    group_id: int
    sync_status: SyncStatus
    last_sync_at: datetime | None = None
    last_verify_at: datetime | None = None
    last_sync_task_id: str | None = None
    last_sync_error: str | None = None
    progress_percent: int | None = None
    progress_stage: str | None = None


class NodeSyncPushFullResponse(BaseModel):
    task_id: str
    group_id: int
    message: str
    queued: bool = True
    status_url: str | None = None


class CidrProviderInfo(BaseModel):
    filename: str
    name: str
    description: str = ""
    category: str = ""
    enabled: bool = False
    has_source: bool = False
    cidr_count: int = 0


class RouteStatsInfo(BaseModel):
    config_include_total: int = 0
    config_include_per_file: dict[str, int] = {}
    result_route_ips_count: int = 0
    result_route_ips_exists: bool = False


class RoutingOverview(BaseModel):
    providers: list[CidrProviderInfo]
    route_stats: RouteStatsInfo
    list_dir: str = ""
    config_dir: str = ""
    timestamp: datetime | None = None
    node_id: int | None = None
    node_name: str | None = None


class AntizapretSettingOption(BaseModel):
    value: str
    label: str


class AntizapretSettingFieldSchema(BaseModel):
    key: str
    html_id: str
    type: Literal["flag", "string", "choice", "number"]
    env: str
    param_label: str = ""
    title: str = ""
    description: str = ""
    options: list[AntizapretSettingOption] | None = None
    min: int | None = None
    max: int | None = None
    placeholder: str | None = None


class AntizapretSettingsResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    settings: dict[str, str]
    restart_keys: list[str] = Field(default_factory=list)
    param_schema: list[AntizapretSettingFieldSchema] = Field(alias="schema")
    node_id: int | None = None
    node_name: str | None = None


class AntizapretSettingsUpdateResponse(BaseModel):
    success: bool = True
    message: str
    changes: int
    needs_apply: bool
    warnings: list[str] = Field(default_factory=list)
    antizapret_restarted: bool = False


class WarperHealthResponse(BaseModel):
    installed: bool
    active: bool = False
    version: str | None = None
    conflict_antizapret_warp: bool = False
    antizapret_warp_mode: str | None = None
    vpn_warp_mode: str | None = None
    update_pending: bool = False
    dns_patch_orphaned: bool = False
    health_error: str | None = None
    warper_bin: bool | None = None
    warper_script: bool | None = None
    warper_api: bool | None = None
    missing_components: list[str] = Field(default_factory=list)
    node_id: int | None = None
    node_name: str | None = None
    node_host: str | None = None


class WarperStatusResponse(BaseModel):
    status: dict
    node_id: int | None = None
    node_name: str | None = None


class WarperDomainItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    domain: str | None = None
    name: str | None = None
    type: str | None = None
    status: str | None = None


class WarperDomainCreate(BaseModel):
    domain: str = Field(..., min_length=1)


class WarperDomainListsStatus(BaseModel):
    model_config = ConfigDict(extra="allow")

    gemini: bool = False
    chatgpt: bool = False


class WarperDomainsResponse(BaseModel):
    domains: list[WarperDomainItem | dict]
    lists: WarperDomainListsStatus = Field(default_factory=WarperDomainListsStatus)
    user_text: str | None = None
    node_id: int | None = None
    node_name: str | None = None


class WarperDoctorRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    node_id: int
    created_at: datetime
    version: str | None
    source: Literal["manual"]
    ok: int
    warn: int
    error: int
    info: int


class WarperDoctorResponse(BaseModel):
    items: list[dict]
    passed: bool | None = None
    summary: dict[str, int] | None = None
    history_saved: bool = False
    node_id: int | None = None
    node_name: str | None = None


class WarperExitResponse(BaseModel):
    data: dict | list | str | None
    message: str
    node_id: int
    node_name: str


class WarperActionResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    message: str | None = None
    success: bool | None = None
    node_id: int | None = None
    node_name: str | None = None


class WarperDomainListToggle(BaseModel):
    enable: bool


class WarperIpRangeCreate(BaseModel):
    cidr: str = Field(..., min_length=1)


class WarperIpRangesResponse(BaseModel):
    ranges: list[str | dict]
    content: str | None = None
    node_id: int | None = None
    node_name: str | None = None


class WarperIpRangeModeUpdate(BaseModel):
    mode: str = Field(..., min_length=1)


class WarperIpExportUpdate(BaseModel):
    enable: bool


class WarperTrafficResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    data: dict = Field(default_factory=dict)
    node_id: int | None = None
    node_name: str | None = None


class WarperLogsResponse(BaseModel):
    lines: list[str] = Field(default_factory=list)
    node_id: int | None = None
    node_name: str | None = None


class WarperModeResponse(BaseModel):
    mode: dict = Field(default_factory=dict)
    node_id: int | None = None
    node_name: str | None = None


class WarperToggleRequest(BaseModel):
    # Желаемое состояние; None — прежний «переключить» для старых клиентов.
    enable: bool | None = None


class WarperMtuUpdate(BaseModel):
    mtu: int = Field(..., ge=1280, le=1500)


class WarperLogLevelUpdate(BaseModel):
    level: str = Field(..., min_length=1)


class WarperTextContentResponse(BaseModel):
    content: str = ""
    node_id: int | None = None
    node_name: str | None = None


class WarperTextSaveRequest(BaseModel):
    text: str = ""


class WarperSettingsOptionsResponse(BaseModel):
    warp_keys: list[str] = Field(default_factory=list)
    warp_key_items: list[dict] = Field(default_factory=list)
    wg_configs: list[str] = Field(default_factory=list)
    ovpn_configs: list[dict] = Field(default_factory=list)
    node_id: int | None = None
    node_name: str | None = None


class WarperModeWarpUpdate(BaseModel):
    key_source: str | None = None


class WarperModeSlaveUpdate(BaseModel):
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    key: str | None = None
    link: str | None = None

    @model_validator(mode="after")
    def _link_or_host(self) -> "WarperModeSlaveUpdate":
        if (self.link or "").strip():
            return self
        if not (self.host or "").strip() or not (self.key or "").strip() or self.port is None:
            raise ValueError("Укажите ссылку ss:// или host, port и key")
        return self


class WarperModeWgUpdate(BaseModel):
    config_path: str = Field(..., min_length=1)


class WarperModeLinkUpdate(BaseModel):
    link: str = Field(..., min_length=1, max_length=4096)


class WarperModeOpenVpnUpdate(BaseModel):
    config_path: str = Field(..., min_length=1)
    username: str | None = None
    password: str | None = None


class WarperOvpnConfigRequest(BaseModel):
    config_path: str = Field(..., min_length=1)


class WarperFullVpnUpdate(BaseModel):
    enable: bool


class WarperEnableUpdate(BaseModel):
    enable: bool


class WarperResolveCleanRequest(BaseModel):
    domain: str | None = None


class WarperAutoResolveResponse(BaseModel):
    enabled: bool = False
    node_id: int | None = None
    node_name: str | None = None


class WarperIpRoutesResponse(BaseModel):
    routes: list[str] = Field(default_factory=list)
    node_id: int | None = None
    node_name: str | None = None


class WarperSubnetsResponse(BaseModel):
    subnets: dict[str, str] = Field(default_factory=dict)
    node_id: int | None = None
    node_name: str | None = None


class WarperSingboxStatusResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    active: bool = False
    enabled: bool = False
    state: str | None = None
    version: str | None = None
    log_level: str | None = None
    mtu: int | None = None
    node_id: int | None = None
    node_name: str | None = None


class WarperSubnetUpdate(BaseModel):
    subnet: str = Field(..., min_length=1)


class WarperCatalogNameRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)


class WarperCatalogSearchResponse(BaseModel):
    items: list[dict] = Field(default_factory=list)
    node_id: int | None = None
    node_name: str | None = None


class WarperCatalogShowResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str = ""
    count: int = 0
    domains: list[str] = Field(default_factory=list)
    node_id: int | None = None
    node_name: str | None = None


class WarperCatalogInstalledResponse(BaseModel):
    items: list[dict] = Field(default_factory=list)
    node_id: int | None = None
    node_name: str | None = None


class WarperUpdatesCheckResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    current: str | None = None
    remote: str | None = None
    update_available: bool = False
    update_pending: bool = False
    error: str | None = None
    message: str | None = None
    node_id: int | None = None
    node_name: str | None = None
    node_host: str | None = None


class TrafficHaNodeBreakdown(BaseModel):
    node_id: int
    node_name: str
    has_period_samples: bool | None = None
    total_bytes: int = 0
    traffic_period: int = 0
    is_active: bool = False


class TrafficClientRow(BaseModel):
    common_name: str
    protocol_type: str
    has_period_samples: bool | None = None
    total_received: int = 0
    total_sent: int = 0
    total_bytes: int = 0
    total_received_vpn: int = 0
    total_sent_vpn: int = 0
    total_bytes_vpn: int = 0
    total_received_antizapret: int = 0
    total_sent_antizapret: int = 0
    total_bytes_antizapret: int = 0
    traffic_period: int = 0
    period_received: int = 0
    period_sent: int = 0
    total_sessions: int = 0
    first_seen_at: str | None = None
    last_seen_at: str | None = None
    is_active: bool = False
    ha: VpnConfigHaInfo | None = None
    ha_aggregated: bool = False
    ha_node_breakdown: list[TrafficHaNodeBreakdown] | None = None
    owner_id: int | None = None
    owner_username: str | None = None


class TrafficSummary(BaseModel):
    users_count: int = 0
    active_users_count: int = 0
    total_received: int = 0
    total_sent: int = 0
    total_received_vpn: int = 0
    total_sent_vpn: int = 0
    total_received_antizapret: int = 0
    total_sent_antizapret: int = 0
    period_received: int = 0
    period_sent: int = 0
    latest_sample_at: str | None = None
    db_age_seconds: int | None = None
    db_is_stale: bool = False


class TrafficHaContext(BaseModel):
    sync_group_id: int
    group_name: str
    shared_domain: str
    node_count: int
    member_node_ids: list[int]
    # Legacy-поле: всегда "sum", backend его не вычисляет, frontend не читает (dead-code-audit §1.4).
    aggregation_mode: str = "sum"


class TrafficOverview(BaseModel):
    rows: list[TrafficClientRow]
    summary: TrafficSummary
    timestamp: datetime
    node_id: int | None = None
    node_name: str | None = None
    ha_context: TrafficHaContext | None = None
    period_mode: str = "preset"
    period: str | None = "30d"
    from_date: str | None = None
    to_date: str | None = None
    retention_days: int = 90


class TrafficNeverConnectedRow(BaseModel):
    common_name: str
    protocol_type: str
    created_at: str | None = None
    config_id: int | None = None
    owner_id: int | None = None
    owner_username: str | None = None


class TrafficNeverConnectedSummary(BaseModel):
    users_count: int = 0
    rows_count: int = 0


class TrafficNeverConnectedResponse(BaseModel):
    rows: list[TrafficNeverConnectedRow]
    summary: TrafficNeverConnectedSummary
    timestamp: datetime
    node_id: int | None = None
    node_name: str | None = None


class TrafficSessionSourceRow(BaseModel):
    client_ip: str
    display_address: str | None = None
    city: str | None = None
    country: str | None = None
    isp: str | None = None
    location_label: str | None = None
    geo_label: str | None = None
    sessions_count: int = 0
    virtual_addresses: list[str] = Field(default_factory=list)
    total_bytes: int = 0
    first_seen_at: str | None = None
    last_seen_at: str | None = None
    is_active: bool = False
    share_percent: float = 0.0


class TrafficSessionItem(BaseModel):
    profile: str = "unknown"
    real_address: str | None = None
    virtual_address: str | None = None
    connected_since_at: str | None = None
    last_seen_at: str | None = None
    ended_at: str | None = None
    duration_seconds: int | None = None
    bytes_received: int = 0
    bytes_sent: int = 0
    total_bytes: int = 0
    is_active: bool = False
    node_id: int | None = None
    node_name: str | None = None


class TrafficSessionNodeSummary(BaseModel):
    node_id: int
    node_name: str
    sessions_count: int = 0
    total_bytes: int = 0
    is_active: bool = False


class TrafficClientSessionsResponse(BaseModel):
    client: str
    protocol_filter: str = "all"
    total_sessions: int = 0
    unique_sources: int = 0
    sources_total: int = 0
    sources_truncated: int = 0
    unique_virtual_addresses: int = 0
    by_source: list[TrafficSessionSourceRow] = Field(default_factory=list)
    # Устарело: всегда пусто начиная с 2.27.3, оставлено на один релиз для внешних
    # потребителей; удалить в 2.28.
    recent_sessions: list[TrafficSessionItem] = Field(default_factory=list)
    node_id: int | None = None
    node_name: str | None = None
    ha_aggregated: bool = False
    nodes: list[TrafficSessionNodeSummary] | None = None


class Awg2ObfuscationApply(BaseModel):
    preset: Literal["router", "low", "medium", "high", "paranoid"]
    template: Literal["quic", "tls", "web", "voip", "dns", "mixed"]
    mtu: int | None = Field(default=None, ge=576, le=1500)
    host: str | None = Field(default=None, max_length=253)
    fp: Literal["chrome", "firefox", "safari"] | None = None


class Awg2RoutesRefresh(BaseModel):
    dry_run: bool = False
    only: list[str] | None = Field(default=None, max_length=200)


class StreamTicketRequest(BaseModel):
    stream: Literal[
        "monitoring", "warper_update", "awg2_install", "server_monitor", "notifications"
    ]


class StreamTicketResponse(BaseModel):
    ticket: str
    expires_in_seconds: int


class NotificationDetailsEntry(BaseModel):
    label: str
    value: str


class NotificationStateOut(BaseModel):
    read: bool
    hidden: bool
    snoozed_until: str | None = None


class NotificationCategoryCount(BaseModel):
    total: int
    unread: int


class NotificationCounts(BaseModel):
    unread: int
    attention: int
    snoozed: int
    hidden: int
    by_category: dict[str, NotificationCategoryCount]


class NotificationPreferences(BaseModel):
    categories: dict[str, bool]


class NotificationPreferencesUpdate(BaseModel):
    categories: dict[str, bool]


class BellNotifyAdmin(BaseModel):
    user_id: int
    username: str
    categories: dict[str, bool]


class BellNotifyAdminsResponse(BaseModel):
    admins: list[BellNotifyAdmin]


class NotificationItem(BaseModel):
    id: int
    category: str
    level: str
    event_type: str
    title: str
    message: str
    created_at: str
    # Поле не было объявлено, и response_model молча вырезал его из ответа —
    # из-за этого переход по конкретной заявке на фронтенде не срабатывал никогда.
    action_payload: dict[str, Any] | None = None
    details: list[NotificationDetailsEntry] = []
    state: NotificationStateOut


class NotificationsListResponse(BaseModel):
    items: list[NotificationItem]
    unread_count: int
    pending_requests_count: int
    counts: NotificationCounts


class NotificationStateUpdate(BaseModel):
    read: bool | None = None
    hidden: bool | None = None
    snoozed_until: datetime | None = None


class NotificationStateResponse(BaseModel):
    state: NotificationStateOut


class MarkReadRequest(BaseModel):
    up_to_id: int | None = Field(default=None, ge=1)
    category: str | None = None
    level: Literal["info", "warning", "error"] | None = None
    unread_only: bool = False
    q: str | None = Field(default=None, max_length=100)
    hidden_only: bool = False
    all_enabled: bool = False


class MarkReadResponse(BaseModel):
    ok: bool = True


class PortalAppLinksUpdate(BaseModel):
    """Переопределения ссылок на приложения в клиентском портале (Fider #41)."""

    links: dict[str, dict[str, str | None]] = Field(default_factory=dict)


class PortalAppLinksResponse(BaseModel):
    links: dict[str, dict[str, str]] = Field(default_factory=dict)
    # Официальные ссылки — плейсхолдеры карточки настроек.
    defaults: dict[str, dict[str, str]] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
