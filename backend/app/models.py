import enum
import json
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.database import Base
from app.cidr_models import ProviderCidr  # noqa: F401 — re-export for backward-compatible imports


class UserRole(str, enum.Enum):
    admin = "admin"
    user = "user"


class VpnType(str, enum.Enum):
    openvpn = "openvpn"
    wireguard = "wireguard"
    amneziawg2 = "amneziawg2"


DEFAULT_TG_NOTIFY_EVENTS: dict[str, bool] = {
    "login_success": True,
    "login_failed": True,
    "tg_unlinked": True,
    "config_create": True,
    "config_delete": True,
    "user_create": True,
    "user_delete": True,
    "client_ban": True,
    "traffic_limit": True,
    "cert_expiry_reminder": True,
    "access_expiry_reminder": True,
    "traffic_limit_reminder": True,
    "temp_block_reminder": True,
    "user_cert_expiry_reminder": False,
    "user_access_expiry_reminder": False,
    "user_traffic_limit_reminder": False,
    "user_temp_block_reminder": False,
    "settings_change": True,
    "high_cpu": True,
    "high_ram": True,
    "node_offline": True,
    "node_sync_drift": True,
    "cidr_deploy_failed": True,
    "cidr_ingest_partial": True,
    "cidr_rollback_failed": True,
    "noc_report": True,
    "alert_rule": True,
    "openvpn_buffer_guard_triggered": True,
    "bulk_user_nodes": True,
    "access_request": True,
    "user_message": True,
    "unlock_redeem": True,
    "user_grace_cleanup": True,
}

# Категории колокольчика в панели. Единственный источник правды для API и фильтра ленты.
BELL_NOTIFY_CATEGORIES: tuple[str, ...] = ("requests", "security", "nodes", "services", "tasks")

# Event split out of an older one: until the user saves prefs again, it follows the old event,
# so a muted "settings_change" keeps HA drift muted after the split.
TG_NOTIFY_EVENT_INHERITS: dict[str, str] = {
    "node_sync_drift": "settings_change",
    "user_grace_cleanup": "access_request",
}


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(Enum(UserRole), default=UserRole.user)
    theme: Mapped[str] = mapped_column(String(16), default="dark")
    timezone: Mapped[str] = mapped_column(String(64), default="")
    # Last X-Client-Timezone from the browser; used for TG when timezone is empty ("follow browser").
    last_client_timezone: Mapped[str] = mapped_column(String(64), default="")
    noc_daily_time: Mapped[str] = mapped_column(String(5), default="")
    noc_weekly_dow: Mapped[str] = mapped_column(String(1), default="")
    noc_weekly_time: Mapped[str] = mapped_column(String(5), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    totp_secret_encrypted: Mapped[str | None] = mapped_column(String(512), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_backup_codes_encrypted: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    totp_last_used_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    telegram_id: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True, index=True)
    tg_notify_events: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    bell_notify_categories: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    config_quota: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    can_create_configs: Mapped[bool] = mapped_column(Boolean, default=False)
    can_manage_configs: Mapped[bool] = mapped_column(Boolean, default=False)
    visible_vpn_profiles: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    access_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    client_base_name: Mapped[str | None] = mapped_column(String(28), nullable=True)
    plan_config_indexes: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list[int]
    desired_protocols: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list[str]
    panel_login_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    provision_state: Mapped[str] = mapped_column(String(16), default="unmanaged")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_read_notification_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Stage 3: admin suspend/resume + per-user traffic limit.
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    suspend_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    suspend_reason_visible: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0"
    )
    traffic_limit_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    traffic_counter_reset_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Usage since the reset, added by the traffic collector: statistics are pruned and configs are deleted.
    traffic_used_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    # Chat abonent ↔ admin: время входа в режим переписки (None — режим выключен).
    chat_mode_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    traffic_limit_blocked: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0"
    )
    # Stage 4: баннер портала для пользователей без привязанного Telegram.
    portal_banner_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    portal_banner_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    vpn_configs: Mapped[list["VpnConfig"]] = relationship(back_populates="owner")
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(back_populates="user")
    webauthn_credentials: Mapped[list["WebAuthnCredential"]] = relationship(back_populates="user")

    @validates("traffic_counter_reset_at")
    def _restart_traffic_counter(self, _key: str, value: datetime | None) -> datetime | None:
        self.traffic_used_bytes = 0
        return value

    def get_tg_notify_events(self) -> dict[str, bool]:
        try:
            stored = json.loads(self.tg_notify_events or "{}")
        except (ValueError, TypeError):
            return {}
        # Valid JSON of the wrong shape (e.g. ["login_success"]) must not reach dict lookups.
        return stored if isinstance(stored, dict) else {}

    def has_tg_notify_event(self, event_type: str) -> bool:
        events = self.get_tg_notify_events()
        if not events:
            return bool(DEFAULT_TG_NOTIFY_EVENTS.get(event_type, False))
        return _stored_tg_notify_event(events, event_type)

    def merged_tg_notify_events(self) -> dict[str, bool]:
        stored = self.get_tg_notify_events()
        if not stored:
            return dict(DEFAULT_TG_NOTIFY_EVENTS)
        return {key: _stored_tg_notify_event(stored, key) for key in DEFAULT_TG_NOTIFY_EVENTS}

    def bell_categories(self) -> dict[str, bool]:
        """Пять категорий колокольчика; отсутствующий ключ — включён.

        Пустое поле и битый JSON читаются как «всё включено»: старые записи и
        ручная правка БД ленту не ломают.
        """
        try:
            stored = json.loads(self.bell_notify_categories or "{}")
        except (ValueError, TypeError):
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        return {key: bool(stored.get(key, True)) for key in BELL_NOTIFY_CATEGORIES}


def _stored_tg_notify_event(stored: dict[str, bool], event_type: str) -> bool:
    if event_type in stored:
        return bool(stored[event_type])
    parent = TG_NOTIFY_EVENT_INHERITS.get(event_type)
    if parent and parent in stored:
        return bool(stored[parent])
    return bool(DEFAULT_TG_NOTIFY_EVENTS.get(event_type, False))


class UserNodeAssignment(Base):
    __tablename__ = "user_node_assignments"
    __table_args__ = (UniqueConstraint("user_id", "node_id", name="uq_user_node_assignment"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    family_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)

    user: Mapped["User"] = relationship(back_populates="refresh_tokens")


class ActiveWebSession(Base):
    __tablename__ = "active_web_session"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    username: Mapped[str] = mapped_column(String(80), index=True)
    remote_addr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class VpnConfig(Base):
    __tablename__ = "vpn_configs"
    __table_args__ = (
        UniqueConstraint("node_id", "client_name", "vpn_type", name="uq_node_client_vpn_type"),
        # Covers quota counts and «my clients»: filter by owner over real (non-herald) configs.
        Index("ix_vpn_configs_owner_active", "owner_id", "ha_primary_config_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    client_name: Mapped[str] = mapped_column(String(32), index=True)
    vpn_type: Mapped[VpnType] = mapped_column(Enum(VpnType))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # Validity the certificate was issued for; `cert_expires_at` is the real notAfter (naive UTC).
    cert_expire_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cert_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    device: Mapped[str | None] = mapped_column(String(32), nullable=True)
    os: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sync_group_id: Mapped[int | None] = mapped_column(ForeignKey("node_sync_groups.id"), nullable=True, index=True)
    ha_primary_config_id: Mapped[int | None] = mapped_column(ForeignKey("vpn_configs.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    owner: Mapped["User"] = relationship(back_populates="vpn_configs")
    tag_links: Mapped[list["VpnConfigTagLink"]] = relationship(
        back_populates="vpn_config",
        cascade="all, delete-orphan",
    )


class ConfigTag(Base):
    __tablename__ = "config_tags"
    __table_args__ = (UniqueConstraint("node_id", "name", name="uq_config_tag_node_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    name: Mapped[str] = mapped_column(String(64), index=True)
    color: Mapped[str | None] = mapped_column(String(16), nullable=True, default="#6366f1")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    links: Mapped[list["VpnConfigTagLink"]] = relationship(
        back_populates="tag",
        cascade="all, delete-orphan",
    )


class VpnConfigTagLink(Base):
    __tablename__ = "vpn_config_tag_links"
    __table_args__ = (UniqueConstraint("vpn_config_id", "tag_id", name="uq_config_tag_link"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vpn_config_id: Mapped[int] = mapped_column(
        ForeignKey("vpn_configs.id", ondelete="CASCADE"),
        index=True,
    )
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("config_tags.id", ondelete="CASCADE"),
        index=True,
    )

    vpn_config: Mapped["VpnConfig"] = relationship(back_populates="tag_links")
    tag: Mapped["ConfigTag"] = relationship(back_populates="links")


class ClientTemplate(Base):
    """Feature removed; rows of old databases stay until their node is deleted."""

    __tablename__ = "client_templates"
    __table_args__ = (UniqueConstraint("node_id", "name", name="uq_client_template_node_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    vpn_type: Mapped[VpnType] = mapped_column(Enum(VpnType))
    cert_expire_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    traffic_limit_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    traffic_limit_unit: Mapped[str | None] = mapped_column(String(8), nullable=True)
    traffic_limit_period_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    description_template: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class NodeStatus(str, enum.Enum):
    online = "online"
    offline = "offline"
    unknown = "unknown"


class SyncStatus(str, enum.Enum):
    unknown = "unknown"
    synced = "synced"
    pending = "pending"
    failed = "failed"
    # Files reached the replica, but its WireGuard / AWG2 runtime did not take them.
    drift = "drift"


class NodeSyncGroup(Base):
    __tablename__ = "node_sync_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    # OpenVPN host (OPENVPN_HOST); also the legacy single shared domain for badges/DNS.
    shared_domain: Mapped[str] = mapped_column(String(255))
    # WireGuard/AmneziaWG host (WIREGUARD_HOST). Empty → same as shared_domain.
    shared_domain_wireguard: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)
    primary_node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    replica_node_ids: Mapped[str] = mapped_column(Text, default="[]")
    sync_mode: Mapped[str] = mapped_column(String(32), default="manual_full")
    sync_status: Mapped[SyncStatus] = mapped_column(Enum(SyncStatus), default=SyncStatus.unknown)
    # New or changed membership: nothing is sent to the replicas until a full sync succeeds.
    awaiting_first_sync: Mapped[bool] = mapped_column(Boolean, default=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_verify_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_sync_task_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_sync_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_verify_result: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ReplicaPendingChange(Base):
    """DNS / OpenVPN tuning change of the primary that a replica has not confirmed yet."""

    __tablename__ = "replica_pending_changes"
    __table_args__ = (
        UniqueConstraint("group_id", "node_id", "operation", name="uq_replica_pending_change"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(Integer)
    node_id: Mapped[int] = mapped_column(Integer)
    operation: Mapped[str] = mapped_column(String(32))
    params: Mapped[str] = mapped_column(Text)
    # Grows with every new choice, so a finished attempt cannot remove a newer one.
    revision: Mapped[int] = mapped_column(Integer, default=1)
    # Empty until an attempt fails.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Node(Base):
    __tablename__ = "nodes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    portal_label: Mapped[str | None] = mapped_column(String(128), nullable=True, default=None)
    host: Mapped[str] = mapped_column(String(255))
    port: Mapped[int] = mapped_column(Integer, default=9100)
    api_key_hash: Mapped[str] = mapped_column(String(255), default="")
    api_key_encrypted: Mapped[str] = mapped_column(String(512), default="")
    # Saved before the agent is told, so a lost reply cannot strand the node on an unknown key.
    api_key_pending_encrypted: Mapped[str] = mapped_column(String(512), default="")
    status: Mapped[NodeStatus] = mapped_column(Enum(NodeStatus), default=NodeStatus.unknown)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_local: Mapped[bool] = mapped_column(Boolean, default=False)
    mtls_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    transport: Mapped[str] = mapped_column(String(16), default="http")
    ssh_host: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)
    ssh_port: Mapped[int] = mapped_column(Integer, default=22)
    ssh_username: Mapped[str | None] = mapped_column(String(128), nullable=True, default=None)
    ssh_private_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    ssh_passphrase_encrypted: Mapped[str] = mapped_column(Text, default="")
    ssh_remote_agent_host: Mapped[str] = mapped_column(String(255), default="127.0.0.1")
    ssh_remote_agent_port: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    ssh_host_key: Mapped[str] = mapped_column(Text, default="")
    node_kind: Mapped[str] = mapped_column(String(16), default="vpn")
    destination_ip: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    linked_vpn_node_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("nodes.id"), nullable=True, default=None, index=True
    )
    node_metadata: Mapped[str] = mapped_column(Text, default="{}")
    openvpn_remote_hosts: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    # When True, saving remotes also writes hosts[0] to WIREGUARD_HOST (GubernievS proxy.sh).
    wireguard_use_first_remote: Mapped[bool] = mapped_column(Boolean, default=False)
    openvpn_multihome: Mapped[bool] = mapped_column(Boolean, default=False)
    # Panel intent for server conf tuning (None = никогда не задавали из панели).
    openvpn_duplicate_cn: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    openvpn_detailed_logs: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # HA replica got a new OpenVPN server identity on disk; running servers still use the old one.
    openvpn_restart_pending: Mapped[bool] = mapped_column(Boolean, default=False)
    # Built-in client templates were added once; templates deleted later are not re-created.
    client_templates_seeded: Mapped[bool] = mapped_column(Boolean, default=False)
    # Key age for automatic rotation; updated_at moves on every health check.
    api_key_rotated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class WarperDoctorRun(Base):
    """Only numeric outcomes, never raw doctor output or proxy configuration."""

    __tablename__ = "warper_doctor_runs"
    __table_args__ = (Index("ix_warper_doctor_node_time", "node_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"))
    node_created_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    version: Mapped[str | None] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(16))
    ok: Mapped[int] = mapped_column(Integer)
    warn: Mapped[int] = mapped_column(Integer)
    error: Mapped[int] = mapped_column(Integer)
    info: Mapped[int] = mapped_column(Integer)


class AppSetting(Base):
    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    value: Mapped[str] = mapped_column(Text, default="")


class TrafficSessionState(Base):
    __tablename__ = "traffic_session_state"
    __table_args__ = (
        Index("uq_traffic_session_state_node_session", "node_id", "session_key", unique=True),
        Index("ix_traffic_session_state_node_active", "node_id", sqlite_where=text("is_active = 1")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    session_key: Mapped[str] = mapped_column(String(512), index=True)
    profile: Mapped[str] = mapped_column(String(64), default="unknown")
    common_name: Mapped[str] = mapped_column(String(128), index=True)
    real_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    virtual_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    connected_since_ts: Mapped[int] = mapped_column(Integer, default=0)
    last_bytes_received: Mapped[int] = mapped_column(Integer, default=0)
    last_bytes_sent: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class UserTrafficStatProtocol(Base):
    __tablename__ = "user_traffic_stat_protocol"
    __table_args__ = (UniqueConstraint("node_id", "common_name", "protocol_type", name="uq_traffic_node_client_proto"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    common_name: Mapped[str] = mapped_column(String(128), index=True)
    protocol_type: Mapped[str] = mapped_column(String(16), default="openvpn")
    total_received: Mapped[int] = mapped_column(Integer, default=0)
    total_sent: Mapped[int] = mapped_column(Integer, default=0)
    total_received_vpn: Mapped[int] = mapped_column(Integer, default=0)
    total_sent_vpn: Mapped[int] = mapped_column(Integer, default=0)
    total_received_antizapret: Mapped[int] = mapped_column(Integer, default=0)
    total_sent_antizapret: Mapped[int] = mapped_column(Integer, default=0)
    total_sessions: Mapped[int] = mapped_column(Integer, default=0)
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class WgAccessPolicy(Base):
    __tablename__ = "wg_access_policy"
    __table_args__ = (UniqueConstraint("node_id", "client_name", name="uq_wg_access_node_client"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    client_name: Mapped[str] = mapped_column(String(64), index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    is_temp_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    is_permanent_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    block_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    block_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    block_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    block_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    traffic_limit_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    traffic_limit_period_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # A block or unblock the node has not confirmed: the next policy sync repeats it.
    runtime_pending: Mapped[bool | None] = mapped_column(Boolean, default=False, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AmneziaWg2AccessPolicy(Base):
    __tablename__ = "amneziawg2_access_policies"
    __table_args__ = (UniqueConstraint("node_id", "client_name", name="uq_awg2_access_node_client"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    client_name: Mapped[str] = mapped_column(String(64), index=True)
    access_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    is_temp_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    is_permanent_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    block_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    block_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    block_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    block_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    traffic_limit_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    traffic_limit_period_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # A block or unblock the node has not confirmed: the next policy sync repeats it.
    runtime_pending: Mapped[bool | None] = mapped_column(Boolean, default=False, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class OpenVpnAccessPolicy(Base):
    __tablename__ = "openvpn_access_policy"
    __table_args__ = (UniqueConstraint("node_id", "client_name", name="uq_ovpn_access_node_client"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    client_name: Mapped[str] = mapped_column(String(64), index=True)
    access_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    is_temp_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    is_permanent_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    block_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    block_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    block_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    block_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Disconnect-kick cooldown: the name stays in banned_clients until this moment.
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    traffic_limit_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    traffic_limit_period_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class TrafficLimitNotifyState(Base):
    """Traffic-limit block state the admin was last told about, per client."""

    __tablename__ = "traffic_limit_notify_state"
    __table_args__ = (
        UniqueConstraint("node_id", "protocol", "client_name", name="uq_traffic_limit_notify_state"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    protocol: Mapped[str] = mapped_column(String(16))
    client_name: Mapped[str] = mapped_column(String(64))
    traffic_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    last_period_start: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notified_block_period: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notified_unblock_period: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class UnlockCode(Base):
    __tablename__ = "unlock_codes"
    __table_args__ = (
        UniqueConstraint("code", name="uq_unlock_codes_code"),
        CheckConstraint("length(code) BETWEEN 8 AND 32", name="ck_unlock_codes_code_len"),
        CheckConstraint("mode IN ('single', 'multi')", name="ck_unlock_codes_mode"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), index=True)
    grant_days: Mapped[int] = mapped_column(Integer)
    protocols: Mapped[str] = mapped_column(Text, default="[]")
    mode: Mapped[str] = mapped_column(String(8))
    max_redemptions: Mapped[int] = mapped_column(Integer)
    redemption_count: Mapped[int] = mapped_column(Integer, default=0)
    allowed_client_names: Mapped[str] = mapped_column(Text, default="[]")
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    code_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    comment: Mapped[str | None] = mapped_column(String(128), nullable=True)

    redemptions: Mapped[list["UnlockCodeRedemption"]] = relationship(
        back_populates="code",
        cascade="all, delete-orphan",
    )


class UnlockCodeRedemption(Base):
    __tablename__ = "unlock_code_redemptions"
    __table_args__ = (
        Index(
            "uq_unlock_code_redemptions_code_user",
            "code_id",
            "user_id",
            unique=True,
            sqlite_where=text("user_id IS NOT NULL"),
        ),
        Index(
            "uq_unlock_code_redemptions_code_client_node_orphan",
            "code_id",
            "client_name",
            "node_id",
            unique=True,
            sqlite_where=text("user_id IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code_id: Mapped[int] = mapped_column(ForeignKey("unlock_codes.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    client_name: Mapped[str] = mapped_column(String(64), index=True)
    # Owner-scoped redemptions are kept when the last node is deleted (node_id becomes NULL).
    node_id: Mapped[int | None] = mapped_column(ForeignKey("nodes.id"), index=True, nullable=True)
    redeemed_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    code: Mapped["UnlockCode"] = relationship(back_populates="redemptions")
    user: Mapped[User | None] = relationship()
    node: Mapped["Node | None"] = relationship()


class ClientPortalToken(Base):
    """Permanent shareable client portal link (Remnawave-style), keyed by node + client_name."""

    __tablename__ = "client_portal_tokens"
    __table_args__ = (
        UniqueConstraint("token", name="uq_client_portal_token"),
        # One non-revoked link per client on a node (SQLite partial unique index).
        Index(
            "uq_client_portal_tokens_active_node_client",
            "node_id",
            "client_name",
            unique=True,
            sqlite_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    client_name: Mapped[str] = mapped_column(String(32), index=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class UserPortalToken(Base):
    """Permanent shareable portal link for all clients owned by a user."""

    __tablename__ = "user_portal_tokens"
    __table_args__ = (
        UniqueConstraint("token", name="uq_user_portal_token"),
        Index(
            "uq_user_portal_tokens_active_user",
            "user_id",
            unique=True,
            sqlite_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class UserConfigAccess(Base):
    __tablename__ = "user_config_access"
    __table_args__ = (UniqueConstraint("user_id", "config_group", name="uq_user_config_group"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    config_group: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class UserActionLog(Base):
    __tablename__ = "user_action_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(64))
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    remote_addr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class NodeResourceSample(Base):
    __tablename__ = "node_resource_sample"
    __table_args__ = (Index("ix_node_resource_sample_node_created", "node_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    cpu_percent: Mapped[float] = mapped_column(Float, default=0.0)
    memory_percent: Mapped[float] = mapped_column(Float, default=0.0)
    memory_used_mb: Mapped[int] = mapped_column(Integer, default=0)
    memory_total_mb: Mapped[int] = mapped_column(Integer, default=0)
    disk_percent: Mapped[float] = mapped_column(Float, default=0.0)
    load_1: Mapped[float | None] = mapped_column(Float, nullable=True)
    load_5: Mapped[float | None] = mapped_column(Float, nullable=True)
    load_15: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class ConnectionCountSample(Base):
    __tablename__ = "connection_count_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    openvpn_count: Mapped[int] = mapped_column(Integer, default=0)
    wireguard_count: Mapped[int] = mapped_column(Integer, default=0)
    amneziawg2_count: Mapped[int] = mapped_column(Integer, default=0)
    openvpn_deduped_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wireguard_deduped_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amneziawg2_deduped_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


PANEL_SAMPLE_SOURCE_FULL = "panel_full"
PANEL_SAMPLE_SOURCE_HOST = "host_snapshot"


def _panel_sample_source(context) -> str:
    params = context.get_current_parameters() or {}
    if params.get("source"):
        return str(params["source"])
    has_backend = any(
        params.get(key)
        for key in ("backend_memory_mb", "backend_workers", "total_panel_memory_mb")
    )
    has_host = bool(params.get("host_cpu_percent") or params.get("host_memory_percent"))
    if has_host and not has_backend:
        return PANEL_SAMPLE_SOURCE_HOST
    return PANEL_SAMPLE_SOURCE_FULL


class PanelResourceSample(Base):
    __tablename__ = "panel_resource_sample"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(
        String(32),
        default=_panel_sample_source,
        server_default=PANEL_SAMPLE_SOURCE_FULL,
    )
    backend_cpu_percent: Mapped[float] = mapped_column(Float, default=0.0)
    backend_memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    backend_workers: Mapped[int] = mapped_column(Integer, default=0)
    nginx_memory_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    watchdog_memory_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frontend_dev_memory_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_panel_memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    local_node_memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    node_agent_memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    managed_vpn_memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    local_vpn_core_memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    legacy_antizapret_memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    total_stack_memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    host_cpu_percent: Mapped[float] = mapped_column(Float, default=0.0)
    host_memory_percent: Mapped[float] = mapped_column(Float, default=0.0)
    host_memory_used_mb: Mapped[int] = mapped_column(Integer, default=0)
    host_memory_total_mb: Mapped[int] = mapped_column(Integer, default=0)
    host_disk_percent: Mapped[float] = mapped_column(Float, default=0.0)
    host_load_1: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class UserTrafficSample(Base):
    __tablename__ = "user_traffic_sample"
    __table_args__ = (
        Index("ix_user_traffic_sample_node_created", "node_id", "created_at"),
        Index(
            "ix_user_traffic_sample_node_client_created",
            "node_id",
            "common_name",
            "protocol_type",
            "created_at",
            "delta_received",
            "delta_sent",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"))
    common_name: Mapped[str] = mapped_column(String(128))
    network_type: Mapped[str] = mapped_column(String(16), default="vpn")
    protocol_type: Mapped[str] = mapped_column(String(16), default="openvpn")
    delta_received: Mapped[int] = mapped_column(Integer, default=0)
    delta_sent: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class ProviderMeta(Base):
    __tablename__ = "provider_meta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    cidr_count: Mapped[int] = mapped_column(Integer, default=0)
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    refresh_status: Mapped[str] = mapped_column(String(16), default="never")
    refresh_error: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_used: Mapped[str | None] = mapped_column(String(128), nullable=True)
    expected_asn_min: Mapped[int] = mapped_column(Integer, default=0)
    asn_count: Mapped[int] = mapped_column(Integer, default=0)
    active_asn_count: Mapped[int] = mapped_column(Integer, default=0)
    anomaly_level: Mapped[str] = mapped_column(String(16), default="none", index=True)
    anomaly_reason: Mapped[str | None] = mapped_column(String(512), nullable=True)


class ProviderAsn(Base):
    __tablename__ = "provider_asn"
    __table_args__ = (
        UniqueConstraint("provider_key", "asn", name="uq_provider_asn_key_asn"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_key: Mapped[str] = mapped_column(String(64), index=True)
    asn: Mapped[int] = mapped_column(Integer, index=True)
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    error: Mapped[str | None] = mapped_column(String(512), nullable=True)
    prefix_count: Mapped[int] = mapped_column(Integer, default=0)
    discovered_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class ProviderManualCidr(Base):
    """CIDR typed in by the user: a refresh of the provider pool must not lose it."""

    __tablename__ = "provider_manual_cidr"
    __table_args__ = (
        UniqueConstraint("provider_key", "cidr", name="uq_provider_manual_cidr_key_cidr"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_key: Mapped[str] = mapped_column(String(64))
    cidr: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ProviderAsnSnapshot(Base):
    __tablename__ = "provider_asn_snapshot"
    __table_args__ = (
        UniqueConstraint("refresh_log_id", "provider_key", "asn", name="uq_provider_asn_snapshot"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    refresh_log_id: Mapped[int] = mapped_column(ForeignKey("cidr_db_refresh_log.id"), index=True)
    provider_key: Mapped[str] = mapped_column(String(64), index=True)
    asn: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    prefix_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class CidrDbRefreshLog(Base):
    __tablename__ = "cidr_db_refresh_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="running")
    providers_updated: Mapped[int] = mapped_column(Integer, default=0)
    providers_failed: Mapped[int] = mapped_column(Integer, default=0)
    total_cidrs: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(512), nullable=True)
    triggered_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class AntifilterCidr(Base):
    __tablename__ = "antifilter_cidr"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cidr: Mapped[str] = mapped_column(String(50), unique=True, index=True)


class AntifilterMeta(Base):
    __tablename__ = "antifilter_meta"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cidr_count: Mapped[int] = mapped_column(Integer, default=0)
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    refresh_status: Mapped[str] = mapped_column(String(16), default="never")
    refresh_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class UserReminderLog(Base):
    """Dedup log for self-service user reminders (max once per 24h per event key)."""

    __tablename__ = "user_reminder_logs"
    __table_args__ = (
        UniqueConstraint("user_id", "reminder_type", "dedup_key", name="uq_user_reminder_dedup"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    reminder_type: Mapped[str] = mapped_column(String(32), index=True)
    dedup_key: Mapped[str] = mapped_column(String(128))
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class BackgroundTask(Base):
    __tablename__ = "background_task"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    task_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", index=True)
    created_by_username: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    message: Mapped[str | None] = mapped_column(String(255), nullable=True)
    input: Mapped[str | None] = mapped_column(Text, nullable=True)
    output: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    progress_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress_stage: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # process_identity token of the worker running the task.
    owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    subject_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)


class WebAuthnCredential(Base):
    __tablename__ = "webauthn_credentials"
    __table_args__ = (UniqueConstraint("credential_id", name="uq_webauthn_credential_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    credential_id: Mapped[str] = mapped_column(String(512), index=True)
    public_key: Mapped[str] = mapped_column(Text)
    sign_count: Mapped[int] = mapped_column(Integer, default=0)
    transports: Mapped[str | None] = mapped_column(Text, nullable=True)
    aaguid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nickname: Mapped[str] = mapped_column(String(128), default="Passkey")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped["User"] = relationship(back_populates="webauthn_credentials")


class AlertRuleOperator(str, enum.Enum):
    gt = "gt"
    gte = "gte"
    lt = "lt"
    lte = "lte"
    eq = "eq"


class AlertRuleMetric(str, enum.Enum):
    ovpn_online_total = "ovpn_online_total"
    wg_online_total = "wg_online_total"
    awg2_online_total = "awg2_online_total"
    nodes_online = "nodes_online"
    nodes_offline = "nodes_offline"
    node_offline_seconds = "node_offline_seconds"
    traffic_collector_lag_seconds = "traffic_collector_lag_seconds"
    cpu_sustained = "cpu_sustained"
    disk_free = "disk_free"
    connections_drop = "connections_drop"
    ha_error = "ha_error"
    proxy_offline = "proxy_offline"
    cert_days = "cert_days"
    backup_age = "backup_age"


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    metric: Mapped[AlertRuleMetric] = mapped_column(Enum(AlertRuleMetric))
    operator: Mapped[AlertRuleOperator] = mapped_column(Enum(AlertRuleOperator), default=AlertRuleOperator.gt)
    threshold: Mapped[float] = mapped_column(Float)
    node_id: Mapped[int | None] = mapped_column(ForeignKey("nodes.id"), nullable=True, index=True)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=30)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_triggered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Set while the condition holds; empty means the rule is back to normal.
    active_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class OpenVpnBufferGuardMode(str, enum.Enum):
    notify = "notify"
    kill = "kill"
    kill_restart = "kill_restart"
    kill_restart_temp_ban = "kill_restart_temp_ban"


class OpenVpnBufferGuardSettings(Base):
    __tablename__ = "openvpn_buffer_guard_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), unique=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mode: Mapped[str] = mapped_column(String(32), default=OpenVpnBufferGuardMode.notify.value)
    threshold_count: Mapped[int] = mapped_column(Integer, default=40)
    window_seconds: Mapped[int] = mapped_column(Integer, default=60)
    escalate_after_seconds: Mapped[int] = mapped_column(Integer, default=30)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=15)
    temp_ban_minutes: Mapped[int] = mapped_column(Integer, default=60)
    watch_units_json: Mapped[str] = mapped_column(Text, default='["antizapret-udp","vpn-udp"]')
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class OpenVpnBufferGuardEvent(Base):
    __tablename__ = "openvpn_buffer_guard_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    unit: Mapped[str] = mapped_column(String(64))
    common_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    real_address: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    window_seconds: Mapped[int] = mapped_column(Integer, default=60)
    mode: Mapped[str] = mapped_column(String(32))
    actions_json: Mapped[str] = mapped_column(Text, default="[]")
    result: Mapped[str] = mapped_column(String(32), default="failed")
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    ban_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class WebhookDelivery(Base):
    __tablename__ = "webhook_delivery"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_action: Mapped[str] = mapped_column(String(64), index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    url: Mapped[str] = mapped_column(String(512))
    destination_type: Mapped[str] = mapped_column(String(16), default="http", index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ServerRebootRecord(Base):
    """Scheduled OS reboot, shared by uvicorn workers; the timer lives in the scheduling worker."""

    __tablename__ = "server_reboot_requests"
    __table_args__ = (
        Index(
            "uq_server_reboot_requests_active_node",
            "node_id",
            unique=True,
            sqlite_where=text("status IN ('pending', 'executing')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    node_id: Mapped[int] = mapped_column(Integer, nullable=False)
    node_name: Mapped[str] = mapped_column(String(255), nullable=False)
    scheduled_by: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    execute_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    # process_identity token of the worker holding the timer.
    owner: Mapped[str | None] = mapped_column(String(64), nullable=True)


class TelegramProcessedUpdate(Base):
    __tablename__ = "telegram_processed_updates"

    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class SharedState(Base):
    """Short-lived state every uvicorn worker must see (bot dialogs, OIDC login state)."""

    __tablename__ = "shared_state"

    namespace: Mapped[str] = mapped_column(String(32), primary_key=True)
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class AdminPanelNotification(Base):
    __tablename__ = "admin_panel_notifications"
    __table_args__ = (
        Index("ix_admin_panel_notifications_category_id", "category", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(16), index=True)
    level: Mapped[str] = mapped_column(String(16), default="info")
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text, default="")
    action_payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class AdminPanelNotificationState(Base):
    """Личное состояние уведомления у админа: прочитано / скрыто / отложено.

    Строка создаётся только при действии. «Непрочитано» по умолчанию выражает
    ``users.last_read_notification_id``, поэтому бэкфилл не нужен.
    """

    __tablename__ = "admin_panel_notification_states"
    __table_args__ = (UniqueConstraint("user_id", "notification_id", name="uq_apns_user_notification"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    notification_id: Mapped[int] = mapped_column(
        ForeignKey("admin_panel_notifications.id", ondelete="CASCADE"), index=True
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=True
    )


class ProvisioningPreset(Base):
    __tablename__ = "provisioning_presets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    node_ids: Mapped[str] = mapped_column(Text, default="[]")
    protocols: Mapped[str] = mapped_column(Text, default="[]")
    config_count: Mapped[int] = mapped_column(Integer, default=1)
    config_quota: Mapped[int | None] = mapped_column(Integer, nullable=True)
    traffic_limit_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    access_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class UserAccessRequest(Base):
    __tablename__ = "user_access_requests"
    __table_args__ = (
        Index(
            "uq_pending_request_per_tg_type",
            "telegram_id",
            "request_type",
            unique=True,
            sqlite_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_type: Mapped[str] = mapped_column(String(16), index=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    telegram_id: Mapped[str] = mapped_column(String(32), index=True)
    telegram_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    telegram_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    requested_count: Mapped[int] = mapped_column(Integer, default=1)
    user_note: Mapped[str | None] = mapped_column(String(256), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    admin_message_refs: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    # Админ снял 24-часовой кулдаун после отказа (заявку отклонили случайно).
    cooldown_waived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    receipt_file_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class MessageThreadState(Base):
    __tablename__ = "message_thread_state"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[int] = mapped_column(Integer, default=0)


class MessageThreadNote(Base):
    __tablename__ = "message_thread_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    author: Mapped[str] = mapped_column(String(128))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class UserMessage(Base):
    """Сообщение чата абонент ↔ администратор.

    ``direction="in"`` — написал абонент, ``"out"`` — ответил администратор.
    ``telegram_message_id`` защищает от повторной доставки одного апдейта Telegram.
    """

    __tablename__ = "user_messages"
    reply_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    __table_args__ = (
        Index("ix_user_messages_user_created", "user_id", "created_at"),
        Index(
            "ix_user_messages_unread",
            "user_id",
            sqlite_where=text("direction = 'in' AND read_by_admin_at IS NULL"),
        ),
        Index(
            "ix_user_messages_unread_for_user",
            "user_id",
            sqlite_where=text("direction = 'out' AND read_by_user_at IS NULL"),
        ),
        Index(
            "uq_user_messages_tg",
            "user_id",
            "telegram_message_id",
            unique=True,
            sqlite_where=text("telegram_message_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    direction: Mapped[str] = mapped_column(String(8))
    admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    text: Mapped[str] = mapped_column(Text)
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Фото в переписке (чек оплаты): Telegram file_id, отдаётся через прокси панели.
    attachment_file_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    read_by_admin_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Абонент прочитал ответ администратора в Mini App.
    read_by_user_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    attachment: Mapped["UserMessageAttachment | None"] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, uselist=False
    )


class MessageSendReceipt(Base):
    """Одна попытка доставки на сохранённый ответ. Срок жизни — как у сообщения."""

    __tablename__ = "message_send_receipts"

    admin_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    message_id: Mapped[int] = mapped_column(ForeignKey("user_messages.id", ondelete="CASCADE"), unique=True)
    delivered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    warning: Mapped[str | None] = mapped_column(Text, nullable=True)


class UserMessageAttachment(Base):
    """Файл ответа. Лента загружает метаданные, содержимое только при скачивании."""

    __tablename__ = "user_message_attachments"

    message_id: Mapped[int] = mapped_column(ForeignKey("user_messages.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    mime: Mapped[str] = mapped_column(String(80))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class UserMessageCard(Base):
    """Карточка «новое сообщение» в Telegram: reply на неё = ответ абоненту."""

    __tablename__ = "user_message_cards"
    __table_args__ = (
        Index("uq_user_message_cards_tg", "admin_chat_id", "message_id", unique=True),
        Index("ix_user_message_cards_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_chat_id: Mapped[str] = mapped_column(String(32))
    message_id: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TelegramWidget(Base):
    """Сообщение-виджет Telegram (Bot API 10.4) и его владелец.

    ``kind`` — тип карточки (``access_request``), ``ref_id`` — id связанной заявки.
    ``last_state`` — последнее записанное состояние, чтобы не редактировать
    неизменённое сообщение (Telegram отвечает ``message is not modified``).
    """

    __tablename__ = "telegram_widgets"
    __table_args__ = (
        Index("uq_telegram_widgets_message", "chat_id", "message_id", unique=True),
        Index("ix_telegram_widgets_tg_kind", "telegram_id", "kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(32))
    message_id: Mapped[int] = mapped_column(BigInteger)
    telegram_id: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(32))
    ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_state: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class TelegramRequestBan(Base):
    __tablename__ = "telegram_request_bans"

    telegram_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    banned_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    note: Mapped[str | None] = mapped_column(String(256), nullable=True)


class TelegramUserArchive(Base):
    __tablename__ = "telegram_user_archive"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[str] = mapped_column(String(32), index=True)
    username: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    last_access_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_term_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
