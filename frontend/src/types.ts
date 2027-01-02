export type UserRole = 'admin' | 'user'
export type VpnType = 'openvpn' | 'wireguard' | 'amneziawg2'
export type NodeStatus = 'online' | 'offline' | 'unknown'
export type NodeKind = 'vpn' | 'proxy'
export type NodeTransportId = 'http' | 'mtls' | 'ssh'

export interface NodeTransportOption {
  id: NodeTransportId
  label: string
  available: boolean
}

export interface NodeTransportSshFields {
  ssh_host?: string | null
  ssh_port?: number | null
  ssh_username?: string | null
  ssh_private_key?: string | null
  ssh_passphrase?: string | null
  ssh_remote_agent_host?: string | null
  ssh_remote_agent_port?: number | null
  ssh_host_key_fingerprint?: string | null
}

export interface NodeTransportPatchBody extends NodeTransportSshFields {
  transport: NodeTransportId
  confirm_plain_http?: boolean
}

export interface NodeTransportPreflightResult {
  ok: boolean
  current: string
  wanted: string
  message: string
  hint?: string | null
  probe_status?: string | null
  probe_error?: string | null
  ssh_host_key_fingerprint?: string | null
  requires_host_key_confirmation?: boolean
  requires_http_confirmation?: boolean
}

export interface Node {
  id: number
  agent_outdated?: boolean
  name: string
  portal_label?: string | null
  host: string
  port: number
  status: NodeStatus
  is_local: boolean
  transport?: NodeTransportId | (string & {})
  mtls_enabled: boolean
  ssh_host?: string | null
  ssh_port?: number | null
  ssh_username?: string | null
  ssh_key_configured?: boolean
  ssh_remote_agent_host?: string | null
  ssh_remote_agent_port?: number | null
  ssh_host_key_fingerprint?: string | null
  node_kind?: NodeKind | (string & {})
  destination_ip?: string | null
  linked_vpn_node_id?: number | null
  last_seen_at?: string | null
  awg2_installed?: boolean | null
  /** Только в списке узлов. */
  client_count?: number
  metadata: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface ProxyStatusResponse {
  installed: boolean
  destination_ip?: string | null
  detail?: string | null
  /** PUT /proxy/destination: null/undefined — старый агент не сообщает результат сохранения. */
  persisted?: boolean | null
  warn?: string | null
}

export interface ActiveNode {
  node: Node
  active: boolean
  ha?: NodeHaContext | null
  /** Узел обычных пользователей, бота и Mini App; только для администратора. */
  default_node_id?: number | null
}

export interface HaGroupBase {
  sync_group_id: number
  shared_domain: string
}

export type HaSyncMode = 'auto' | 'manual_full'

export interface NodeHaContext extends HaGroupBase {
  group_name: string
  shared_domain_wireguard?: string | null
  role: 'primary' | 'replica'
  primary_node_id: number
  primary_node_name?: string | null
  sync_mode: HaSyncMode
  sync_status: SyncStatus
}

export type SyncStatus = 'unknown' | 'synced' | 'pending' | 'failed' | 'drift'

export interface NodeSyncMismatch {
  kind: string
  only_primary?: string[]
  only_replica?: string[]
  changed_files?: string[]
  path?: string | null
  primary?: string | null
  replica?: string | null
  detail?: string | null
  issues?: OpenVpnProfileCertIssue[]
}

export interface OpenVpnProfileCertIssue {
  client_name: string
  path: string
  filename: string
  serial_hex?: string | null
  status: string
}

interface OpenVpnProfileCertsVerify {
  ready: boolean
  primary_issues: OpenVpnProfileCertIssue[]
  replica_issues: Record<string, OpenVpnProfileCertIssue[]>
}

interface NodeSyncReplicaVerifyResult {
  node_id: number
  node_name?: string | null
  online: boolean
  mismatches: NodeSyncMismatch[]
}

export interface NodeSyncFileDetailNote {
  node_id: number
  node_name?: string | null
  detail: string
}

export interface NodeSyncVerifyResult {
  ready: boolean
  shared_domain: string
  shared_domain_wireguard?: string | null
  primary_node_id: number
  replicas: NodeSyncReplicaVerifyResult[]
  summary: string
  openvpn_profile_certs?: OpenVpnProfileCertsVerify
  file_detail_unavailable?: NodeSyncFileDetailNote[]
  /** Ручной режим: на реплике другие блокировки или сроки у этих клиентов. */
  policy_differences?: { node_id: number; node_name?: string | null; clients: string[] }[]
}

interface NodeSyncGroupMember {
  node_id: number
  node_name?: string | null
  role: 'primary' | 'replica'
  host?: string | null
  online: boolean
  status: string
  client_count: number
}

export interface NodeSyncGroup {
  id: number
  name: string
  /** OpenVPN host (OPENVPN_HOST). */
  shared_domain: string
  /** WireGuard/AmneziaWG host (WIREGUARD_HOST). Empty/null → same as shared_domain. */
  shared_domain_wireguard?: string | null
  primary_node_id: number
  primary_node_name?: string | null
  replica_node_ids: number[]
  replica_node_names: string[]
  members?: NodeSyncGroupMember[]
  ready?: boolean | null
  sync_mode: HaSyncMode
  sync_status: SyncStatus
  /** Полной синхронизации ещё не было: на реплику ничего не отправляется. */
  awaiting_first_sync?: boolean
  last_sync_at?: string | null
  last_verify_at?: string | null
  last_sync_task_id?: string | null
  last_sync_error?: string | null
  last_verify_result?: NodeSyncVerifyResult | null
  /** Partial replication failures from API (when returned). */
  warnings?: string[]
  created_at: string
  updated_at: string
}

export interface NodeMtlsStatus {
  ready: boolean
  writable: boolean
  mtls_dir: string
  ca_cert: string
  panel_cert: string
  panel_key: string
  agent_certs_count: number
}

export interface User {
  id: number
  username: string
  role: UserRole
  theme: string
  is_active: boolean
  access_until?: string | null
  access_cascade_warning?: string | null
  must_change_password: boolean
  totp_enabled?: boolean
  telegram_id?: string | null
  config_quota?: number | null
  can_create_configs?: boolean
  can_manage_configs?: boolean
  visible_vpn_profiles?: VisibleVpnProfilesPolicy | null
  timezone?: string
  noc_daily_time?: string
  noc_weekly_dow?: string
  noc_weekly_time?: string
  created_at: string
  /** Режим предоставления конфигов (unmanaged / pending / partial / ok). */
  provision_state?: string
  client_base_name?: string | null
  /** Фактическое имя конфигов владельца, когда плана нет. */
  owned_config_base_name?: string | null
  panel_login_enabled?: boolean
  plan_node_ids?: number[]
  plan_protocols?: string[]
  plan_config_count?: number
  active_task_id?: string | null
  /** Stage 3: админская приостановка доступа. */
  suspended_at?: string | null
  suspend_reason?: string | null
  suspend_reason_visible?: boolean
  /** Stage 3: общий лимит трафика пользователя (null — без ограничения). */
  traffic_limit_bytes?: number | null
  traffic_counter_reset_at?: string | null
  traffic_limit_blocked?: boolean
  traffic_consumed_bytes?: number
  online?: boolean
  last_seen_at?: string | null
  note?: string | null
}

/** Состояние закрытого доступа для портала и Mini App (спека 7.4). */
type ClosedAccessState = 'suspended' | 'traffic_limit' | 'expired' | 'expiring'

export interface ClosedAccessView {
  state: ClosedAccessState
  reason: string | null
  access_until: string | null
  /** Stage 2: приём заявок на продление включён. */
  requests_enabled?: boolean
  /** Ссылка на бота для «Написать администратору». */
  contact_url?: string | null
  /** Модуль «Сообщения абонентов» включён: кнопки чата в Mini App можно показывать. */
  messaging_enabled?: boolean
}

/** ClosedAccessView плюс «открытое» состояние: срок, трафик, приостановка. */
export interface TgMeStatus {
  access_until: string | null
  access_days_left: number | null
  access_expired: boolean
  suspended: boolean
  suspend_reason: string | null
  traffic_limit_bytes: number | null
  traffic_consumed_bytes: number | null
  traffic_bytes_left: number | null
  traffic_limit_exceeded: boolean
}

/** Имя плана самосервиса: имя и его индекс для удаления. */
export interface TgMePlanName {
  index: number
  name: string
}

/** Удержание конфигов после истечения срока (grace). */
interface GraceHold {
  elapsed_months: number
  limit_months: number
}

/** Настройка grace-периода (месяцы удержания после истечения доступа). */
export interface UserGraceSettings {
  grace_months: number
  allowed_months: number[]
}

export interface UserUpdatePayload {
  role?: UserRole
  theme?: string
  is_active?: boolean
  access_until?: string | null
  password?: string
  telegram_id?: string | null
  config_quota?: number | null
  can_create_configs?: boolean
  can_manage_configs?: boolean
  tg_reminders_enabled?: boolean
  visible_vpn_profiles?: VisibleVpnProfilesPolicy | null
  panel_login_enabled?: boolean
  /** Stage 3: лимит трафика пользователя (null — снять ограничение). */
  traffic_limit_bytes?: number | null
  note?: string | null
}

export interface ClientAccessUntilResponse {
  access_until: string | null
}

export interface ClientAccessUntilConflictPayload {
  code: string
  user_access_until: string | null
  client_access_until: string | null
}

export interface SyncClientAccessUntilResponse {
  client_name: string
  targets: number
  protocols: string[]
  synced: number
  access_until: string | null
}

export interface VisibleVpnProfilesPolicy {
  routes: string[]
  protocols: string[]
  openvpn_groups: string[]
  /** AmneziaWG 2.0: true = только .conf (скрыть .vpn / -vpnuri.txt). Нет в старом JSON → true. */
  awg2_tunnel_only?: boolean
}

export interface VisibleVpnProfilesDefaultResponse {
  policy: VisibleVpnProfilesPolicy
}

export interface SelfServiceLimits {
  quota_default: number
  create_rate_max: number
  create_rate_window_seconds: number
  require_password_change: boolean
}

export interface EffectiveVisibleVpnProfilesResponse {
  policy: VisibleVpnProfilesPolicy
  inherited: boolean
}

export interface SelfServiceQuota {
  used: number
  limit: number | null
  remaining: number | null
  unlimited: boolean
  subscription_expired?: boolean
  can_create: boolean
  can_manage?: boolean
  create_rate_max?: number | null
  create_rate_window_seconds?: number | null
}

export interface ConfigTag {
  id: number
  name: string
  color?: string | null
  config_count?: number
}

export interface ActiveWebSession {
  session_id: string
  username: string
  remote_addr?: string | null
  user_agent?: string | null
  created_at: string
  last_seen_at: string
  is_current: boolean
}

export interface VpnConfigHaInfo extends HaGroupBase {
  shared_domain_wireguard?: string | null
  node_count: number
  sync_status: SyncStatus
  sync_mode: HaSyncMode
}

export interface VpnConfig {
  device?: string | null
  os?: string | null
  id: number
  client_name: string
  vpn_type: VpnType
  owner_id: number | null
  owner_username?: string | null
  /** Validity the certificate was issued for — not the remaining time. */
  cert_expire_days?: number | null
  cert_expires_at?: string | null
  expires_at?: string | null
  cert_days_left?: number | null
  description?: string | null
  created_at: string
  updated_at: string
  tags?: ConfigTag[]
  ha?: VpnConfigHaInfo | null
  ha_replicate_warning?: string | null
  /** Background HA client sync task id when create/renew was queued. */
  ha_sync_task_id?: string | null
  /** Set when a renewed certificate could not revoke the superseded ones. */
  cert_renew_warning?: string | null
  /** Сервер конфига и можно ли им управлять: абонент видит конфиги всех серверов. */
  node_label?: string | null
  on_active_node?: boolean
  /** Issued VPN tunnel IP (WireGuard AllowedIPs / OpenVPN virtual address). */
  local_ip?: string | null
  profile_files: Array<{
    protocol: string
    variant: string
    filename: string
    path: string
    download_filename?: string
  }>
}

export interface MonitoringService {
  name: string
  status: string
  active: boolean
  description?: string | null
}

export interface HaNodePresence {
  node_id: number
  node_name: string
  online: boolean
}

export interface OpenVpnClient {
  common_name: string
  real_address: string
  virtual_address: string
  bytes_received: number
  bytes_sent: number
  connected_since: string
  connected_since_ts?: number
  profile?: string | null
  data_source?: string
  /** OpenVPN 2.6+ per-session id (client-kill <CID>): one device, not the whole CN. */
  client_id?: string | null
  peer_id?: string | null
  /** OpenVPN 2.7+ data channel cipher; non-AEAD values are a warning sign. */
  cipher?: string | null
  display_address?: string | null
  client_ip?: string | null
  city?: string | null
  country?: string | null
  isp?: string | null
  location_label?: string | null
  geo_label?: string | null
  node_id?: number | null
  node_name?: string | null
  active_node_id?: number | null
  active_node_name?: string | null
  ha_nodes?: HaNodePresence[]
  ha?: VpnConfigHaInfo | null
  /** Endpoint IP is a known proxy node */
  via_proxy?: boolean
  /** Mapping found → home IP used for display/geo */
  proxy_resolved?: boolean
  /** Owner of the matching config; null for clients without a panel config */
  owner_id?: number | null
  owner_username?: string | null
}

export interface WireGuardPeer {
  interface: string
  public_key: string
  endpoint?: string | null
  allowed_ips?: string | null
  latest_handshake?: string | null
  transfer_rx: number
  transfer_tx: number
  client_name?: string | null
  display_address?: string | null
  client_ip?: string | null
  city?: string | null
  country?: string | null
  isp?: string | null
  location_label?: string | null
  geo_label?: string | null
  node_id?: number | null
  node_name?: string | null
  active_node_id?: number | null
  active_node_name?: string | null
  ha_nodes?: HaNodePresence[]
  ha?: VpnConfigHaInfo | null
  /** Endpoint IP is a known proxy node */
  via_proxy?: boolean
  /** Mapping found → home IP used for display/geo */
  proxy_resolved?: boolean
  /** Owner of the matching config; null for peers without a panel config */
  owner_id?: number | null
  owner_username?: string | null
}

export interface MonitoringNodeSummary {
  node_id: number
  node_name: string
  status: string
  server_ip?: string | null
  connected_openvpn: number
  connected_wireguard: number
  connected_amneziawg2?: number
  active_services: number
  total_services: number
  cpu_percent?: number | null
  memory_percent?: number | null
  total_traffic_bytes?: number | null
  cidr_routes_count?: number | null
  error?: string | null
  health_score?: number
  health_level?: 'ok' | 'warn' | 'critical'
}

interface GeoRoutingNodeHint {
  node_id: number
  node_name: string
  status: string
  server_ip?: string | null
  country?: string | null
  city?: string | null
  geo_label?: string | null
  is_recommended: boolean
}

export interface GeoRoutingHint {
  client_ip?: string | null
  client_country?: string | null
  client_city?: string | null
  client_geo_label?: string | null
  recommended_node_id?: number | null
  recommended_node_name?: string | null
  hint_message?: string | null
  nodes: GeoRoutingNodeHint[]
}

export interface MonitoringOverview {
  services: MonitoringService[]
  openvpn_clients: OpenVpnClient[]
  wireguard_peers: WireGuardPeer[]
  amneziawg2_peers?: WireGuardPeer[]
  server_ip?: string | null
  timestamp: string
  node_id?: number | null
  node_name?: string | null
  openvpn_data_source?: string
  /** Daemon-wide OpenVPN counters (GLOBAL_STATS): DCO state and bcast/mcast queue. */
  openvpn_global_stats?: {
    dco_enabled: boolean | null
    max_bcast_mcast_queue: number | null
  } | null
  scope?: 'node' | 'all'
  nodes_summary?: MonitoringNodeSummary[]
  nodes_online?: number
  nodes_total?: number
  total_connected_openvpn?: number
  total_connected_wireguard?: number
  total_connected_amneziawg2?: number
  served_from_cache?: boolean
  geoip_mode?: 'local_mmdb' | 'ip_api' | 'none'
  ha_mode?: 'dedupe' | 'raw'
}

export interface NocIncidentItem {
  id: string
  kind: string
  severity: 'info' | 'warning' | 'danger'
  title: string
  detail?: string | null
  /** null: сломано сейчас, но с какого времени — неизвестно. */
  at?: string | null
  href?: string | null
  resolved?: boolean
}

export interface NocIncidentsResponse {
  items: NocIncidentItem[]
  generated_at: string
}

export interface ConnectionHistoryPoint {
  timestamp: string
  openvpn: number
  wireguard: number
  amneziawg2?: number
  total: number
  /** Сколько узлов не ответили: сумма неполная. */
  nodes_silent?: number
}

export interface ConnectionHistoryResponse {
  period: string
  sample_count: number
  scope: string
  ha_mode?: 'dedupe' | 'raw'
  points: ConnectionHistoryPoint[]
  gaps?: string[]
}

export interface OpenVpnEventProfile {
  profile: string
  source_name: string
  exists: boolean
  updated_at_ts: number
  line_count: number
  recent_lines: string[]
}

export interface AppSettings {
  theme: string
  timezone?: string
  noc_daily_time?: string
  noc_weekly_dow?: string
  noc_weekly_time?: string
  antizapret_path: string
  include_hosts: string
  exclude_hosts: string
  include_ips: string
  exclude_ips: string
  allow_ips: string
  node_id?: number | null
  node_name?: string | null
  apply_task_id?: string | null
}

export interface DashboardSummary {
  total_configs: number
  openvpn_configs: number
  wireguard_configs: number
  amneziawg2_configs: number
  connected_openvpn: number
  connected_wireguard: number
  connected_amneziawg2: number
  active_services: number
  total_services: number
  server_ip?: string | null
  node_name?: string | null
}

export interface BackupRestoreDetail {
  snapshot_id?: string
  warnings?: string[]
  hint?: string
  restart_scheduled?: boolean
  portal_reprovision_needed?: boolean
  [key: string]: unknown
}

export interface BackupRestoreResponse {
  message: string
  detail?: BackupRestoreDetail | null
}

export interface BackupEntry {
  comment?: string
  pinned?: boolean
  file_name: string
  size_bytes: number
  created_at: string
  components: string[]
  summary: string
  /** Архив под паролем (.tar.gz.enc): панель спросит пароль при восстановлении. */
  encrypted?: boolean
  /** Узел, с которого сняты списки AntiZapret и слой AWG 2.0. */
  node_name?: string | null
  /** Тот же узел в этой панели; null — выбирает администратор. */
  restore_node_id?: number | null
  /** VPN-узлы, чьи списки и слой AWG 2.0 в копию не вошли. */
  skipped_nodes?: string[]
  /** Что не вошло в только что созданную копию. */
  warnings?: string[]
  restore_message?: string | null
  restore_detail?: BackupRestoreDetail | null
}

export interface PreRestoreSnapshot {
  snapshot_id: string
  created_at: string
  size_bytes: number
  components: string[]
}

export interface BackupSettings {
  auto_backup_enabled: boolean
  auto_backup_days: number
  telegram_on_backup: boolean
  backup_az_enabled: boolean
  backup_awg2_enabled: boolean
  retention_count: number
  backup_password_set: boolean
  last_auto_backup_at?: string | null
  last_auto_backup_error?: string | null
}

export interface MonitorSettings {
  cpu_threshold: number
  ram_threshold: number
  interval_seconds: number
  cooldown_minutes: number
  sustained_seconds: number
}

export interface AlertMetricInfo {
  id: string
  label: string
  requires_node: boolean
  unit?: string
  vpn_only?: boolean
  value?: number | null
  node_values?: Record<string, number> | null
}

export interface AlertRule {
  id: number
  name: string
  metric: string
  operator: string
  threshold: number
  node_id: number | null
  cooldown_minutes: number
  enabled: boolean
  last_triggered_at: string | null
  active_since?: string | null
  resolved_at?: string | null
  created_at: string
  updated_at: string
}

export interface AlertRuleCreatePayload {
  name: string
  metric: string
  operator?: string
  threshold: number
  node_id?: number | null
  cooldown_minutes?: number
  enabled?: boolean
}

export interface RetentionSettings {
  enabled: boolean
  interval_hours: number
  first_run?: string
  timezone?: string
  pressure?: boolean
  threshold?: number
  notify?: boolean
  traffic_sample_retention_days: number
  traffic_session_retention_days: number
  action_log_retention_days: number
  resource_metrics_retention_days: number
  panel_resource_metrics_retention_days: number
}

export interface GeoIpStatus {
  loaded: boolean
  source: 'local' | 'ip-api'
  city_mmdb_path: string | null
  asn_mmdb_path: string | null
  city_mmdb_exists: boolean
  asn_mmdb_exists: boolean
  city_bytes?: number | null
  city_mtime?: number | null
  city_version?: number | null
  asn_version?: number | null
  asn_bytes?: number | null
  asn_mtime?: number | null
}

export interface RouteBudgetInfo {
  available: boolean
  /** node — фактический route-ips.txt узла, estimate — из задачи оценки, artifacts — по AP-*-include-ips.txt на контроллере. */
  source?: 'node' | 'estimate' | 'artifacts' | null
  limit?: number | null
  used?: number | null
  /** Маршруты из route-ips.txt на узле (source === 'node'). */
  node_used?: number | null
  /** Сколько собрала панель по артефактам контроллера. */
  panel_used?: number | null
  remaining?: number | null
  original_total?: number | null
  warning?: string | null
  strategy?: string | null
  task_id?: string | null
  finished_at?: string | null
  status?: string | null
  message?: string | null
}

export interface ScenarioPresetImpact {
  ram?: string
  cpu_disk?: string
  note?: string
}

export interface ScenarioPresetItem {
  key: string
  label: string
  description: string
  recommended_ram_gb?: number | null
  panel_mb_delta?: number | null
  active: boolean
  impact?: ScenarioPresetImpact
  workers_disabled?: string[]
  required?: string[]
  required_labels?: string[]
}

export interface ScenarioResolved {
  key: string
  label: string
  is_custom: boolean
  based_on: string
  changed_count: number
  badge_label: string
  last_applied: string
  base_label?: string
  locks_active?: boolean
  required?: string[]
  required_labels?: string[]
}

export interface ScenarioPresetsResponse {
  current_preset: string
  last_applied: string
  resolved: ScenarioResolved
  requires_restart: boolean
  items: ScenarioPresetItem[]
}

export interface ScenarioPresetPreview {
  preset: string
  label: string
  will_enable: string[]
  will_disable: string[]
  will_enable_keys: string[]
  will_disable_keys: string[]
  settings_changes: Record<string, { from: number; to: number }>
  summary_ru: string
  required_keys?: string[]
  required_labels?: string[]
  workers_disabled: string[]
  impact?: ScenarioPresetImpact
}

interface ChangelogSection {
  title: string
  items: string[]
}

export interface ChangelogBlock {
  version: string
  date?: string
  sections?: ChangelogSection[]
}

export interface LatestChangelog {
  /** Последняя версия в CHANGELOG установленного кода. */
  installed_version?: string
  success: boolean
  version?: string
  date?: string
  sections?: ChangelogSection[]
  message?: string
  source?: string
  latest_release?: ChangelogBlock | null
  pending?: ChangelogBlock | null
}

export interface TelegramRelayCheck {
  id: number
  name: string
  ok: boolean
  error: string
}

export interface TelegramSettings {
  bot_token_set: boolean
  bot_username: string
  auth_max_age_seconds: number
  mini_app_url: string
  chat_id: string
  chat_ids: string[]
  notify_enabled: boolean
  notify_on_backup: boolean
  interactive_enabled: boolean
  webhook_registered: boolean
  webhook_secret_set: boolean
  webhook_set_at: string
  webhook_error?: string
  oidc_enabled: boolean
  oidc_client_id: string
  oidc_client_secret_set: boolean
  oidc_callback_url: string
  oidc_trusted_origin: string
  legacy_login_enabled: boolean
  auth_method: 'oidc' | 'legacy' | 'none'
  login_ready: boolean
  bot_command_rate_max: number
  bot_command_rate_window_seconds: number
  bot_command_rate_limit_enabled: boolean
  relay_node_ids: number[]
  relay_nodes: { id: number; name: string; unavailable_reason: string | null }[]
  relay_last_ok_at: string
  relay_last_error: string
  relay_last_node: string
  relay_check: TelegramRelayCheck[]
  accept_access_requests: boolean
  pending_request_cap: number
}

export interface TelegramLinkCodeResponse {
  code: string
  expires_in_seconds: number
}
export interface TelegramBotInfo {
  bot_username: string
  bot_url: string
}

export interface AdminNotifyEventItem {
  key: string
  label: string
  enabled: boolean
  group?: string
}

export interface AdminNotifyGroupInfo {
  group: string
  title: string
  icon: string
  keys: string[]
}

/** Напоминания абонентам: за сколько дней, как часто повторять, порог лимита трафика. */
export interface ReminderSettings {
  access_days: number
  cert_days: number
  repeat_days: number
  traffic_percent: number
}

export interface AdminNotifySettings {
  telegram_id: string
  recipient_user_ids: number[]
  /** Пустой recipient_user_ids = «все привязанные администраторы» (серверная семантика). */
  recipient_user_ids_all: boolean
  notify_enabled: boolean
  bot_token_set: boolean
  events: AdminNotifyEventItem[]
  groups?: AdminNotifyGroupInfo[]
  node_offline_grace_seconds: number
  user_reminders?: ReminderSettings | null
}

/** GET /users/telegram-linked — минимальная строка для страницы Telegram. */
export interface TelegramLinkedUser {
  id: number
  username: string
  role: UserRole
  telegram_id: string
}

export interface TgMiniAuthResponse {
  access_token: string
  token_type: string
  telegram_id: string
}

export interface TgMiniPublicConfig {
  accept_access_requests?: boolean
  bot_username: string | null
  bot_configured: boolean
}

export type InstallPlatform = 'ios' | 'mac' | 'windows' | 'android' | 'linux'

export interface TgMiniConfig {
  id: number
  client_name: string
  vpn_type: VpnType
  owner_username?: string | null
  is_mine?: boolean
  owner_telegram_linked?: boolean
}

export interface TgMiniConfigFile {
  path: string
  filename?: string
  download_filename?: string
  protocol?: string
  variant?: string
}

export interface TgMeConfigNode {
  node_id: number
  node_label: string
  vpn_type: VpnType
  config_id: number
}

/** Свой конфиг в Mini App: без владельца и служебных полей панели. */
export type TgMeConfigDetails = Pick<
  VpnConfig,
  | 'id'
  | 'client_name'
  | 'vpn_type'
  | 'description'
  | 'cert_expire_days'
  | 'cert_expires_at'
  | 'cert_days_left'
  | 'cert_renew_warning'
>

export interface TgMeConfig {
  name: string
  nodes: TgMeConfigNode[]
}

export interface TgMiniSettings {
  server_ip: string | null
  bot_configured: boolean
  user_id: number
  username: string
  role: string
  theme: 'light' | 'dark'
  /** Часовой пояс панели для пользователя; нет у старого бэкенда. */
  timezone?: string | null
  visible_vpn_profiles?: VisibleVpnProfilesPolicy
  can_manage_configs?: boolean
}

export interface TgMiniNode {
  id: number
  name: string
  host: string
  port: number
  status: NodeStatus
  is_local: boolean
  transport: string
  mtls_enabled: boolean
  node_kind?: string | null
  is_active: boolean
  /** HA role when the node belongs to a sync group: primary or replica. */
  ha_role?: 'primary' | 'replica' | null
  /** Primary node name for a replica. */
  ha_primary_name?: string | null
  last_seen_at?: string | null
  metadata: Record<string, unknown>
}

export interface TgMiniNodesResponse {
  active_node_id: number | null
  nodes: TgMiniNode[]
}

export interface TgMiniNodeActionResponse {
  node: TgMiniNode
  health: Record<string, unknown>
}

interface VpnNetworkEnvRow {
  label: string
  value: string
  mono: boolean
}

export interface VpnNetworkPublishMode {
  key: string
  title: string
  method?: string | null
  description: string
  requires_domain: boolean
  requires_email: boolean
  requires_ssl_cert?: boolean
  uses_nginx_ports?: boolean
  uses_uvicorn_https_port?: boolean
  warning: string | null
}

export interface VpnNetworkSslCertSuggestion {
  cert: string
  key: string
  label: string
  source: string
}

export interface VpnNetworkDomainSslStatus {
  domain: string
  has_letsencrypt: boolean
  cert?: string | null
  key?: string | null
  shared_domain_foreign_vhost?: boolean
  shared_domain_status_openvpn?: boolean
  az_vpn_host_conflict?: boolean
  az_vpn_hosts?: string[]
  az_vpn_conflict_message?: string | null
}

export type VpnNetworkPortRole = 'backend' | 'nginx_https' | 'nginx_http'

export interface VpnNetworkPortStatus {
  port: number
  status: 'free' | 'panel' | 'nginx' | 'other' | 'unknown'
  in_use: boolean
  message: string
  listener?: string | null
}

export interface VpnNetworkSettings {
  mode_key: string
  mode_title: string
  bullet_points: string[]
  internal_url: string
  primary_urls: Array<{ label: string; url: string }>
  env_rows: VpnNetworkEnvRow[]
  backend_port: string
  nginx_setup_hint: string
  publish_modes: VpnNetworkPublishMode[]
  active_publish_mode?: string | null
  known_ssl_cert?: string | null
  known_ssl_key?: string | null
  ssl_cert_suggestions?: VpnNetworkSslCertSuggestion[]
  nginx_installed?: boolean
  panel_restart_command?: string
  uvicorn_publish_warnings?: string[]
  shared_domain_foreign_vhost?: boolean
  shared_domain_status_openvpn?: boolean
  server_primary_ip?: string | null
  az_vpn_hosts?: string[]
  az_vpn_conflict_hint?: string | null
  suggested_portal_domain?: string | null
  portal_domain?: string | null
  portal_ready?: boolean | null
  portal_dns_hint?: string | null
}

export interface PortalPublishStatus {
  portal_domain: string
  suggested_portal_domain: string
  panel_domain: string
  active_publish_mode?: string | null
  portal_mode_supported?: boolean
  portal_mode_block_reason?: string
  portal_vhost_ok: boolean
  portal_cert_ok: boolean
  portal_ready: boolean
  server_primary_ip?: string | null
  dns_hint: string
  warnings: string[]
  portal_access_url: string
}

interface ClientPortalLinkResponse {
  kind?: 'client'
  token: string
  node_id?: number
  client_name: string
  url: string
  revoked: boolean
  expires_at?: string | null
}

interface UserPortalLinkResponse {
  kind: 'user'
  token: string
  user_id: number
  url: string
  revoked: boolean
  expires_at?: string | null
}

export type PortalLinkResponse = ClientPortalLinkResponse | UserPortalLinkResponse

export type VpnNetworkPublishModeKey =
  | 'http_direct'
  | 'nginx_le'
  | 'nginx_selfsigned'
  | 'nginx_custom'
  | 'uvicorn_le'
  | 'uvicorn_selfsigned'
  | 'uvicorn_custom'

export interface VpnNetworkPublishPayload {
  mode: VpnNetworkPublishModeKey
  backend_port: number
  domain?: string | null
  email?: string | null
  https_public_port: number
  http_acme_port: number
  ssl_cert?: string | null
  ssl_key?: string | null
  access_path?: string | null
  nginx_subpath_integrate?: boolean
  configure_portal?: boolean
  portal_domain?: string | null
}

export type DdnsProvider = 'none' | 'duckdns' | 'noip'

export interface DdnsSettings {
  provider: DdnsProvider
  domain: string
  subdomain: string
  hostname: string
  username: string
  token_configured: boolean
  password_configured: boolean
  token_masked: string
  password_masked: string
  timer_enabled: boolean
  timer_active: boolean
  timer_detail: string
  config_path: string
  configured: boolean
}

export interface DdnsSettingsUpdatePayload {
  provider: DdnsProvider
  subdomain?: string | null
  token?: string | null
  hostname?: string | null
  username?: string | null
  password?: string | null
  enable_timer?: boolean
  run_update?: boolean
}

export interface DdnsActionResponse {
  message: string
  output?: string | null
  settings: DdnsSettings
}

export interface CloudflareProxySettings {
  enabled: boolean
  origin_lock_enabled: boolean
  auto_update: boolean
  interval_days: number
  last_success_at: string | null
  last_hash: string | null
  last_error: string | null
}

export interface CloudflareProxySettingsUpdatePayload {
  enabled?: boolean
  origin_lock_enabled?: boolean
  auto_update?: boolean
  interval_days?: number
}

export interface CloudflareProxyRefreshResponse {
  success: boolean
  applied: boolean
  forced: boolean
  changed: boolean
  hash: string | null
  message: string | null
  error: string | null
  state: CloudflareProxySettings
}

/** CIDR и ASN, добавленные вручную к провайдеру: обновление базы их не удаляет. */
export interface ManualCidrEntries {
  provider_key: string
  cidrs: string[]
  asns: number[]
}

export interface CidrProviderInfo {
  filename: string
  name: string
  description: string
  category: string
  enabled: boolean
  has_source: boolean
  cidr_count: number
}

interface RouteStatsInfo {
  config_include_total: number
  config_include_per_file: Record<string, number>
  result_route_ips_count: number
  result_route_ips_exists: boolean
}

export interface RoutingOverview {
  providers: CidrProviderInfo[]
  route_stats: RouteStatsInfo
  list_dir: string
  config_dir: string
  timestamp: string
  node_id?: number | null
  node_name?: string | null
}

interface CidrDbProviderMeta {
  cidr_count?: number
  last_refreshed_at?: string | null
  refresh_status?: string
  refresh_error?: string | null
  /** Источник пула; DB-IP-фолбэк помечается как [snapshot:]dbip:YYYY-MM-DD; ... */
  source_used?: string | null
  active_asns?: number[]
  anomaly_level?: string
  name?: string
  category?: string
  tags?: string[]
}

interface CidrDbRefreshHistoryItem {
  id: number
  started_at?: string | null
  finished_at?: string | null
  status?: string
  providers_updated?: number
  providers_failed?: number
  total_cidrs?: number
  triggered_by?: string | null
}

interface CidrLastCompileSummary {
  finished_at?: string | null
  status?: string | null
  files_updated?: number
  artifact_stamp?: string | null
  message?: string | null
}

export interface CidrDegradationAlert {
  scope: 'provider' | 'global' | string
  provider_key?: string | null
  level: 'critical' | 'warning' | 'info' | 'none' | string
  message: string
}

interface CidrCompileArtifact {
  cidr_count: number
  exists: boolean
}

export interface CidrRuntimeBackup {
  stamp: string
  files: string[]
  file_count: number
  mtime: number
}

interface CidrDeployPreviewFile {
  file: string
  status: string
  controller_cidr_count?: number
  node_cidr_count?: number
  diff?: { added: number; removed: number; unchanged: number; changed: boolean }
  /** AP-…-include-ips.txt на узле и его состояние относительно контроллера. */
  include_file?: string
  include_status?: 'in_sync' | 'stale' | 'not_enabled' | 'unknown'
  include_cidr_count?: number
  error?: string
}

interface CidrDeployPreviewNode {
  node_id: number
  node_name?: string | null
  status: string
  files?: CidrDeployPreviewFile[]
  total_controller_routes?: number
  total_node_routes?: number
  total_added?: number
  total_removed?: number
  files_changed?: number
  files_stale?: number
  stale_files?: string[]
  error?: string
}

export interface CidrDeployPreview {
  success: boolean
  message: string
  summary?: string
  dry_run?: boolean
  has_changes?: boolean
  has_stale_includes?: boolean
  stale_files?: string[]
  artifact_files?: string[]
  controller_artifacts?: Record<string, CidrCompileArtifact>
  per_node?: CidrDeployPreviewNode[]
  nodes_previewed?: number
  nodes_skipped?: number
  nodes_errored?: number
}

export interface CidrDbStatus {
  success: boolean
  last_refresh_started?: string | null
  last_refresh_finished?: string | null
  last_refresh_status?: string | null
  last_refresh_triggered_by?: string | null
  total_cidrs?: number
  providers: Record<string, CidrDbProviderMeta>
  alerts?: CidrDegradationAlert[]
  history?: CidrDbRefreshHistoryItem[]
  last_compile_at?: CidrLastCompileSummary | null
  last_deploy?: CidrLastDeploySummary | null
  compile_artifacts?: Record<string, CidrCompileArtifact>
  runtime_backups?: CidrRuntimeBackup[]
  active_task?: CidrPipelineTask | null
}

export interface CidrSnapshotInfo {
  installed?: {version: string; created_at?: string | null; status: string} | null
  check?: {version?: string | null; checked_at: string; error?: string | null} | null
  last_error?: string | null
}

export interface CidrDbSchedule {
  retry_at?: string | null
  source?: 'github' | 'server'
  retry?: boolean
  notify?: boolean
  enabled: boolean
  hour: number
  minute: number
  interval_days: number
  refresh_time: string
  last_run_at?: string | null
  next_run_at?: string | null
  timezone: string
}

export interface CidrDbScheduleUpdate {
  source?: 'github' | 'server'
  retry?: boolean
  notify?: boolean
  enabled?: boolean
  hour?: number
  minute?: number
  interval_days?: number
  refresh_time?: string
}

export interface AntifilterStatus {
  success: boolean
  cidr_count?: number
  last_refreshed_at?: string | null
  refresh_status?: string
  refresh_error?: string | null
}

export interface DpiAnalysisNode {
  node_id: string
  file: string | null
  severity: string
  severity_score: number
  status_text: string
  alive?: string | null
  host?: string | null
  checker_provider?: string | null
  checker_country?: string | null
  dpi_method?: number | null
}

export interface DpiAnalysisTriggerNode {
  node_id: string
  host?: string | null
  alive?: string | null
  severity: string
  severity_score: number
  status_text: string
  dpi_method?: number | null
}

export interface DpiAnalysisRecommendation {
  file: string
  name?: string
  category?: string
  level: 'must' | 'should' | 'consider' | 'skip'
  confidence: 'high' | 'medium' | 'low' | 'weak' | 'inconclusive'
  actionable: boolean
  reason: string
  trigger_nodes: DpiAnalysisTriggerNode[]
  all_nodes: DpiAnalysisTriggerNode[]
}

interface DpiAnalysisCaveat {
  type: string
  severity: 'warning' | 'info'
  title: string
  message: string
}

interface DpiAnalysisProvider {
  file: string
  name?: string
  category?: string
  max_severity_score: number
  detected: number
  possible_detected: number
  unlikely: number
  not_detected: number
  unknown?: number
  nodes: number
}

export interface DpiAnalysisResult {
  success: boolean
  message: string
  summary: {
    total_nodes?: number
    matched_nodes?: number
    unknown_nodes?: number
    all_seen_files?: number
    detected_files?: number
    priority_files?: number
    critical_files?: number
    actionable_files?: number
    weak_signals?: number
  }
  nodes: DpiAnalysisNode[]
  providers: DpiAnalysisProvider[]
  recommendations: DpiAnalysisRecommendation[]
  caveats: DpiAnalysisCaveat[]
  all_seen_files: string[]
  detected_files: string[]
  priority_files: string[]
  critical_files: string[]
  actionable_files: string[]
  unknown_nodes: string[]
}

interface CidrDeployResult {
  pushed: string[]
  failed: Array<{ file: string; error: string }>
}

export interface CidrDeployPerNodeResult {
  node_id: number
  node_name?: string | null
  status: 'success' | 'failed' | 'skipped' | 'warning'
  pushed_files?: string[]
  synced_files?: string[]
  updated_files?: string[]
  noop?: boolean
  failed?: Array<{ file: string; error: string }>
  error?: string | null
}

interface CidrLastDeploySummary {
  finished_at?: string | null
  status?: string | null
  pushed_count?: number
  failed_count?: number
  target_node_id?: number | null
  artifact_stamp?: string | null
  nodes_deployed?: number
  nodes_failed?: number
  nodes_skipped?: number
  per_node?: CidrDeployPerNodeResult[]
  message?: string | null
}

export interface CidrPipelineTask {
  task_id: string
  task_type: string
  status: 'queued' | 'running' | 'completed' | 'failed'
  message: string
  progress_percent: number
  progress_stage: string
  error?: string | null
  output?: string | null
  result?: {
    deploy?: CidrDeployResult
    per_node?: CidrDeployPerNodeResult[]
    warnings?: string[]
    artifact_stamp?: string | null
    nodes_deployed?: number
    nodes_failed?: number
    nodes_skipped?: number
    [key: string]: unknown
  }
  created_at?: string | null
  started_at?: string | null
  finished_at?: string | null
}

export interface ReplicaApplyTaskRef {
  task_id: string
  node_id?: number | null
  node_name?: string | null
}

export interface ReplicaApplyTaskState extends ReplicaApplyTaskRef {
  status: string
  message?: string | null
  error?: string | null
}

export type BackgroundTask = CidrPipelineTask

export interface BackgroundTaskAcceptedResponse extends BackgroundTask {
  success: boolean
  queued: boolean
  status_url: string
}

type ServerConfigSection = 'add' | 'change' | 'recheck' | 'keep' | 'remove' | 'effect'

export interface ServerConfigDetail {
  removed: string[]
  added: string[]
  why: string[]
  info: string[]
}

type ServerConfigStepKey = 'apt' | 'systemd' | 'nginx' | 'firewall' | 'ddns'

export interface ServerConfigStep {
  key: ServerConfigStepKey
  label: string
  available: boolean
  reason?: string
}

type NginxVhostRole = 'panel' | 'portal' | 'other' | 'statusopenvpn'

type NginxIntegrationMode = 'dedicated_vhost' | 'subpath_snippet' | 'unknown'

export interface NginxVhostImpact {
  host: string
  role: NginxVhostRole
  same_domain: boolean
  will_change: boolean
  note?: string
}

interface NginxForeignLocation {
  path: string
  project: string
  target?: string
}

export interface NginxStatusOpenVpn {
  detected: boolean
  in_nginx: boolean
  outside_nginx: boolean
  domain?: string
  path?: string
  detail?: string
}

export interface NginxImpact {
  nginx_seen: boolean
  panel_domain: string
  vhosts: NginxVhostImpact[]
  foreign_locations: NginxForeignLocation[]
  global_changes: string[]
  warnings: string[]
  status_openvpn: NginxStatusOpenVpn | null
  /** Как панель встроена в nginx: отдельный vhost или snippet внутри чужого. */
  integration_mode?: NginxIntegrationMode
  panel_vhost?: string | null
  panel_snippet_includes?: string[]
}

export interface ServerConfigPreview {
  sections: Record<ServerConfigSection, string[]>
  details: Record<string, ServerConfigDetail>
  pending: number
  steps: ServerConfigStep[]
  nginx_impact: NginxImpact
}

export interface ServerConfigRow {
  step: string
  label: string
  status: 'ok' | 'пропущен' | 'ошибка'
  detail: string
}

export interface ConfigCsvImportResponse {
  success: boolean
  async?: boolean
  queued?: boolean
  task_id?: string
  message: string
  result?: {
    total: number
    succeeded: Array<Record<string, unknown>>
    failed: Array<Record<string, unknown>>
  }
}

interface EventWebhookEventToggle {
  key: string
  label: string
  enabled: boolean
}

export interface EventWebhookSettings {
  url: string
  secret_configured: boolean
  enabled: boolean
  events: EventWebhookEventToggle[]
  pending_count?: number
  failed_count?: number
  last_error?: string | null
}

export interface AuditStreamSettings {
  enabled: boolean
  mode: 'http' | 'syslog' | 'both'
  http_url: string
  secret_configured: boolean
  syslog_host: string
  syslog_port: number
  syslog_protocol: 'udp' | 'tcp'
  format: 'json' | 'cef'
}

interface TrafficHaNodeBreakdown {
  node_id: number
  has_period_samples?: boolean | null
  node_name: string
  total_bytes: number
  traffic_period: number
  is_active: boolean
}

export interface TrafficClientRow {
  common_name: string
  has_period_samples?: boolean | null
  protocol_type: string
  total_received: number
  total_sent: number
  total_bytes: number
  total_received_vpn: number
  total_sent_vpn: number
  total_bytes_vpn: number
  total_received_antizapret: number
  total_sent_antizapret: number
  total_bytes_antizapret: number
  traffic_period: number
  period_received: number
  period_sent: number
  total_sessions: number
  first_seen_at?: string | null
  last_seen_at?: string | null
  is_active: boolean
  ha?: VpnConfigHaInfo | null
  ha_aggregated?: boolean
  ha_node_breakdown?: TrafficHaNodeBreakdown[] | null
  owner_id?: number | null
  owner_username?: string | null
}

interface TrafficSummary {
  users_count: number
  active_users_count: number
  total_received: number
  total_sent: number
  total_received_vpn: number
  total_sent_vpn: number
  total_received_antizapret: number
  total_sent_antizapret: number
  period_received: number
  period_sent: number
  latest_sample_at?: string | null
  db_age_seconds?: number | null
  db_is_stale: boolean
}

interface TrafficHaContext extends HaGroupBase {
  group_name: string
  node_count: number
  member_node_ids: number[]
  aggregation_mode: string
}

export interface TrafficOverview {
  rows: TrafficClientRow[]
  summary: TrafficSummary
  timestamp: string
  node_id?: number | null
  node_name?: string | null
  ha_context?: TrafficHaContext | null
  period_mode: string
  period?: string | null
  from_date?: string | null
  to_date?: string | null
  retention_days: number
}

export interface TrafficActiveClients {
  active_clients: string[]
  /** Имена онлайн-клиентов по протоколам (вся HA-область); у старого бэкенда ключа нет. */
  active_clients_by_protocol?: {
    openvpn?: string[]
    wireguard?: string[]
    amneziawg2?: string[]
  }
  timestamp: string
  node_id: number
  node_name: string
}

export interface TrafficResetResponse {
  message?: string
  detail?: { warnings?: string[] } | string | null
}

export interface TrafficNeverConnectedRow {
  common_name: string
  protocol_type: string
  created_at?: string | null
  config_id?: number | null
  owner_id?: number | null
  owner_username?: string | null
}

export interface TrafficNeverConnectedResponse {
  rows: TrafficNeverConnectedRow[]
  summary: { users_count: number; rows_count: number }
  timestamp: string
  node_id?: number | null
  node_name?: string | null
}

export interface ClientAccessPolicy {
  is_blocked: boolean
  block_mode: string
  block_reason?: string | null
  node_id?: number | null
  node_name?: string | null
  access_days_left?: number | null
  blocked_days_left?: number | null
  block_duration_days?: number | null
  access_until?: string | null
  expires_at?: string | null
  expired?: boolean
  access_expired?: boolean
  traffic_limit_bytes?: number | null
  traffic_limit_period_days?: number | null
  traffic_limit_period_label?: string | null
  traffic_limit_human?: string | null
  traffic_consumed_bytes?: number | null
  traffic_consumed_human?: string | null
  traffic_consumed_udp_bytes?: number | null
  traffic_consumed_udp_human?: string | null
  traffic_consumed_tcp_bytes?: number | null
  traffic_consumed_tcp_human?: string | null
  traffic_bytes_left?: number | null
  traffic_bytes_left_human?: string | null
  traffic_limit_exceeded?: boolean
  traffic_limit_unblock_at?: string | null
  traffic_limit_unblock_label?: string | null
  /** Окно отображения на карточках клиентов; null — всё время. */
  traffic_display_period_days?: number | null
  traffic_display_bytes?: number | null
  traffic_display_human?: string | null
  traffic_display_udp_bytes?: number | null
  traffic_display_udp_human?: string | null
  traffic_display_tcp_bytes?: number | null
  traffic_display_tcp_human?: string | null
}

interface UnlockCodeRedemptionRecord {
  id: number
  client_name: string
  node_id: number
  node_name?: string | null
  redeemed_at: string | null
}

export interface UnlockCodeRecord {
  id: number
  code: string
  grant_days: number
  protocols: string[]
  mode: 'single' | 'multi' | string
  max_redemptions: number
  redemption_count?: number
  exhausted?: boolean
  allowed_client_names?: string[]
  target_user_id?: number | null
  target_user_name?: string | null
  redemptions?: UnlockCodeRedemptionRecord[]
  code_expires_at: string | null
  created_by_user_id: number | null
  created_at: string | null
  revoked_at: string | null
}

export interface ClientPoliciesResponseEntry {
  openvpn: ClientAccessPolicy
  wireguard: ClientAccessPolicy
  amneziawg2?: ClientAccessPolicy
}

export interface FeatureToggleItem {
  key: string
  env_key: string
  label: string
  description: string
  default: boolean
  group: string
  icon: string
  disable_hint?: string | null
  resource_impact_level: string
  resource_impact_label: string
  resource_savings: string
  enabled: boolean
  scenario?: 'home' | 'commercial' | 'shared'
  locked?: boolean
  lock_reason?: string | null
  group_meta: { label?: string; description?: string; badge?: string }
}

export interface FeatureTogglesResponse {
  items: FeatureToggleItem[]
  groups: Record<string, { label: string; description: string; badge: string }>
  total: number
  enabled_count: number
  disabled_count: number
  telegram_webhook_deleted?: boolean
}

export interface FeatureModulesResponse {
  features: Record<string, boolean>
  frontend_paths: Record<string, string>
  settings_tabs: Record<string, string>
}

export interface EditFileEntry {
  key: string
  filename: string
  title: string
}

export interface SecuritySettings {
  ip_restriction_enabled: boolean
  allowed_ips: string[]
  allowed_ip_notes?: Record<string, string>
  ip_restriction_ineffective: boolean
  whitelist_firewall: boolean
  whitelist_firewall_applicable: boolean
  whitelist_firewall_active: boolean
  firewall_tools_ready: boolean
  firewall_tools_detail: string
  block_scanners: boolean
  scanner_max_attempts: number
  scanner_ban_seconds: number
  scanner_window_seconds: number
  block_ip_blocked_dwell: boolean
  ip_blocked_dwell_seconds: number
  temp_whitelist: Array<{ ip: string; expires_at: string; hours: number }>
  public_download_enabled: boolean
  portal_domain: string
  portal_title: string
  portal_link_ttl_days: number
}

export interface SecretRotationItem {
  secret_id: string
  label: string
  description: string
  storage: string
  env_key?: string | null
  env_path?: string | null
  configured: boolean
  masked_current: string
  auto_generate: boolean
  requires_restart: boolean
  requires_relogin: boolean
}

interface SecretRotationEnvChangePreview {
  path: string
  key: string
  masked_new_value: string
}

export interface SecretRotationPreview {
  secret_id: string
  label: string
  new_value: string
  masked_new_value: string
  masked_current: string
  preview_token: string
  confirm_phrase: string
  warnings: string[]
  env_change?: SecretRotationEnvChangePreview | null
  storage: string
  requires_relogin: boolean
  requires_restart: boolean
}

export interface SecretRotationApplyResult {
  secret_id: string
  label: string
  message: string
  requires_relogin: boolean
  next_steps: string[]
  reencrypt_stats?: Record<string, number> | null
}

export interface OpenVpnGroupOption {
  key: string
  label: string
}

export interface OpenVpnGroupState {
  group: string
  options: OpenVpnGroupOption[]
}

export interface ServerMetrics {
  cpu_percent: number
  memory_percent: number
  memory_used: number
  memory_total: number
  disk_percent: number
  uptime: string
  load_average: Record<string, number>
  timestamp: string
  hostname?: string
  node_id?: number | null
  node_name?: string | null
}

export interface BandwidthChart {
  iface: string
  range: string
  labels: string[]
  timestamps?: string[]
  rx_mbps: number[]
  tx_mbps: number[]
  time_base?: string
  node_timezone?: string
  totals?: Record<string, { rx_bytes: number; tx_bytes: number; total_bytes: number }>
  error?: string
}

export interface ResourceHistoryPoint {
  timestamp: string
  cpu_percent: number
  memory_percent: number
  memory_used_mb: number
  memory_total_mb: number
  disk_percent: number
  load_1?: number | null
  load_5?: number | null
  load_15?: number | null
}

export interface ResourceHistory {
  node_id: number
  node_name: string
  period: string
  sample_count: number
  points: ResourceHistoryPoint[]
  gaps?: string[]
}

export interface PanelResourceHistoryPoint {
  timestamp: string
  backend_cpu_percent: number
  backend_memory_mb: number
  backend_workers: number
  nginx_memory_mb?: number | null
  watchdog_memory_mb?: number | null
  frontend_dev_memory_mb?: number | null
  total_panel_memory_mb: number
  local_node_memory_mb?: number
  node_agent_memory_mb?: number
  managed_vpn_memory_mb?: number
  local_vpn_core_memory_mb?: number
  legacy_antizapret_memory_mb?: number
  total_stack_memory_mb?: number
  host_cpu_percent: number
  host_memory_percent: number
  host_memory_used_mb: number
  host_memory_total_mb: number
  host_disk_percent: number
  host_load_1?: number | null
}

export interface PanelResourceHistory {
  period: string
  sample_count: number
  points: PanelResourceHistoryPoint[]
  gaps?: string[]
}

export interface PanelResourceCurrent {
  timestamp: string
  backend_cpu_percent: number
  backend_memory_mb: number
  backend_rss_mb: number
  backend_workers: number
  nginx_memory_mb?: number | null
  watchdog_memory_mb?: number | null
  frontend_dev_memory_mb?: number | null
  total_panel_memory_mb: number
  local_node_memory_mb?: number
  node_agent_memory_mb?: number
  managed_vpn_memory_mb?: number
  local_vpn_core_memory_mb?: number
  legacy_antizapret_memory_mb?: number
  total_stack_memory_mb?: number
  local_node_on_host?: boolean
  stack_note?: string
  frontend_note: string
  host_cpu_percent: number
  host_memory_percent: number
  host_memory_used_mb: number
  host_memory_total_mb: number
  host_disk_percent: number
  host_load_1?: number | null
  host_hostname: string
  host_uptime: string
}

export interface ScannerBan {
  ip: string
  ban_until: number
  remaining_seconds: number
  strikes: number
  long_term: boolean
}

export interface ActionLogEntry {
  id: number
  outcome?: 'ok' | 'error' | 'pending' | 'unknown'
  username?: string | null
  action: string
  details?: string | null
  remote_addr?: string | null
  created_at: string
}

export interface OpenVpnSocketStatus {
  profile: string
  socket_path: string
  socket_exists: boolean
  responsive: boolean
}

export interface RouteResultFileEntry {
  key: string
  filename: string
  exists: boolean
  line_count: number
}

export interface RoutingProviderContent {
  filename: string
  content: string
  cidr_count: number
}

export interface TrafficChartData {
  client: string
  node_id?: number
  ha_aggregated?: boolean
  range: string
  bucket: string
  protocol_filter: string
  timezone?: string
  timestamps?: string[]
  labels: string[]
  vpn_bytes: number[]
  antizapret_bytes: number[]
  openvpn_bytes: number[]
  wireguard_bytes: number[]
  amneziawg2_bytes?: number[]
  total_vpn: number
  total_antizapret: number
  total: number
  retention_days: number
}

interface TrafficSessionSourceRow {
  client_ip: string
  display_address?: string | null
  city?: string | null
  country?: string | null
  isp?: string | null
  location_label?: string | null
  geo_label?: string | null
  sessions_count: number
  virtual_addresses: string[]
  total_bytes: number
  first_seen_at?: string | null
  last_seen_at?: string | null
  is_active: boolean
  share_percent: number
}

interface TrafficSessionItem {
  profile: string
  real_address?: string | null
  virtual_address?: string | null
  connected_since_at?: string | null
  last_seen_at?: string | null
  ended_at?: string | null
  duration_seconds?: number | null
  bytes_received: number
  bytes_sent: number
  total_bytes: number
  is_active: boolean
  node_id?: number | null
  node_name?: string | null
}

interface TrafficSessionNodeSummary {
  node_id: number
  node_name: string
  sessions_count: number
  total_bytes: number
  is_active: boolean
}

export interface TrafficClientSessions {
  client: string
  protocol_filter?: string
  total_sessions: number
  unique_sources: number
  sources_total: number
  sources_truncated: number
  unique_virtual_addresses: number
  by_source: TrafficSessionSourceRow[]
  /** Устарело: всегда пусто с 2.27.3, оставлено на один релиз для внешних потребителей. */
  recent_sessions: TrafficSessionItem[]
  node_id?: number | null
  node_name?: string | null
  ha_aggregated?: boolean
  nodes?: TrafficSessionNodeSummary[] | null
}

interface AntizapretSettingOption {
  value: string
  label: string
}

export interface AntizapretSettingField {
  key: string
  html_id: string
  type: 'flag' | 'string' | 'choice' | 'number'
  env: string
  param_label: string
  title: string
  description: string
  options?: AntizapretSettingOption[] | null
  min?: number | null
  max?: number | null
  placeholder?: string | null
}

export interface NodeRemoteHostsResponse {
  hosts: string[]
  warnings?: string[]
  apply_to_wireguard?: boolean
}

export interface NodeOpenVpnMultihomeResponse {
  enabled: boolean
  on_disk?: boolean | null
  warnings?: string[]
}

export type OpenVpnBufferGuardMode =
  | 'notify'
  | 'kill'
  | 'kill_restart'
  | 'kill_restart_temp_ban'

export interface OpenVpnBufferGuardSettings {
  node_id: number
  enabled: boolean
  mode: OpenVpnBufferGuardMode
  threshold_count: number
  window_seconds: number
  escalate_after_seconds: number
  cooldown_minutes: number
  temp_ban_minutes: number
  watch_units: string[]
  recommended_threshold: number
  recommended_by_mode: Record<OpenVpnBufferGuardMode, number>
  updated_at?: string | null
}

type DnsAaaaMode = 'zero' | 'nodata' | 'custom'

export type DnsAaaaTarget = 'antizapret' | 'vpn'

export interface DnsAaaaState {
  antizapret: DnsAaaaMode
  vpn: DnsAaaaMode
  warnings?: string[]
}

interface DnsServersOption {
  value: string
  label: string
}

export type CustomDns = Partial<Record<'antizapret' | 'vpn',string[]>>

export interface DnsServersState {
  custom_supported?: boolean
  custom?: CustomDns
  ipv6_disabled?: boolean
  supported: boolean
  antizapret: string
  vpn: string
  applied_antizapret?: string | null
  applied_vpn_dns?: string | null
  antizapret_options: DnsServersOption[]
  vpn_options: DnsServersOption[]
  warnings: string[]
  restarted: string[]
  ha_task_id?: string | null
}

export type OpenVpnToggleState = 'on' | 'off' | 'mixed' | 'unknown'

interface OpenVpnProtocolState {
  unit: string
  enabled?: boolean | null
}

interface OpenVpnPatchState {
  custom_binary: boolean
  unit_exec?: string | null
  in_use: boolean
}

interface OpenVpnAppliedState {
  unit: string
  enabled?: boolean | null
  ok: boolean
  error?: string | null
}

export interface OpenVpnTuningState {
  duplicate_cn: OpenVpnToggleState
  logs: OpenVpnToggleState
  duplicate_cn_desired?: boolean | null
  logs_desired?: boolean | null
  in_sync?: boolean
  mtu_openvpn?: number | 'mixed' | null
  mtu_wireguard?: number | 'mixed' | null
  dco: OpenVpnToggleState
  patch: OpenVpnPatchState
  protocols: OpenVpnProtocolState[]
  update_timer?: boolean | null
  confs: string[]
  warnings: string[]
  restarted: string[]
  applied?: OpenVpnAppliedState[]
  patch_output?: string | null
  restore_needed?: boolean
  ha_task_id?: string | null
}

export interface OpenVpnBufferGuardEvent {
  id: number
  node_id: number
  created_at: string
  unit: string
  common_name?: string | null
  real_address?: string | null
  error_count: number
  window_seconds: number
  mode: OpenVpnBufferGuardMode
  actions: string[]
  result: string
  detail?: string | null
  manual: boolean
  ban_expires_at?: string | null
}

export interface AntizapretSettingsResponse {
  restart_keys?: string[]
  settings: Record<string, string>
  schema: AntizapretSettingField[]
  node_id?: number | null
  node_name?: string | null
}

export interface AntizapretSettingsUpdateResponse {
  success: boolean
  message: string
  changes: number
  needs_apply: boolean
  warnings?: string[]
  antizapret_restarted?: boolean
}

export interface WarperHealthResponse {
  installed: boolean
  active: boolean
  version?: string | null
  conflict_antizapret_warp: boolean
  antizapret_warp_mode?: WarperAzWarpMode | null
  vpn_warp_mode?: WarperAzWarpMode | null
  update_pending?: boolean
  dns_patch_orphaned?: boolean
  health_error?: string | null
  warper_bin?: boolean | null
  warper_script?: boolean | null
  warper_api?: boolean | null
  missing_components?: string[]
  node_id?: number | null
  node_name?: string | null
  node_host?: string | null
}

export interface Awg2HealthResponse {
  installed: boolean
  install_ports_supported?: boolean
  ports_pinned?: boolean
  awg_client?: boolean
  overlay_dir?: boolean
  amnezia_dir?: boolean
  missing_components?: string[]
  install_command?: string
  update_command?: string
  node_id?: number | null
  node_name?: string | null
  node_host?: string | null
}

export type Awg2InstallStreamEvent =
  | {
      event: 'start'
      mode: 'install' | 'update'
      argv?: string[]
      mtu?: number | null
    }
  | {
      event: 'log'
      line?: string
    }
  | {
      event: 'done'
      return_code?: number | null
      success: boolean
    }
  | {
      event: 'error'
      detail?: string
    }

export interface ServiceFailure {
  result: string
  failed_at?: number
  exit_code?: number
}

export interface Awg2StatusResponse {
  expiry_failure?: (ServiceFailure & { missing_profile?: string; tunnel?: 'antizapret' | 'vpn' }) | null
  installed: boolean
  services_env?: {
    AZ_IFACE?: string | null
    VPN_IFACE?: string | null
    AZ_PORT?: string | null
    VPN_PORT?: string | null
    AZ_SUBNET?: string | null
    VPN_SUBNET?: string | null
  }
  client_counts?: {
    antizapret?: number
    vpn?: number
  }
  node_id?: number | null
  node_name?: string | null
  node_host?: string | null
}

export interface Awg2ObfuscationResponse {
  preset?: string | null
  template?: string | null
  mtu?: number | string | null
  host?: string | null
  fp?: string | null
  generated?: string | null
  params?: Record<string, string>
  reimport_required?: boolean
  ha?: {
    attempted?: boolean
    queued?: boolean
    task_id?: string | null
    errors?: Array<{ node_name?: string | null; error?: string | null }>
  }
  output?: string
  regen_all?: string
  node_id?: number | null
  node_name?: string | null
  node_host?: string | null
}

export interface Awg2RouteClientResult {
  name: string
  tunnel?: string
  path?: string
  changed: boolean
  added: string[]
  removed: string[]
  exported?: boolean
  error?: string | null
}

export interface Awg2RoutesRefreshResponse {
  dry_run: boolean
  routes: string[]
  clients: Awg2RouteClientResult[]
  summary: {
    total: number
    updated: number
    unchanged: number
    failed: number
    routes?: number
  }
  ha?: {
    attempted?: boolean
    queued?: boolean
    task_id?: string | null
    errors?: Array<{ node_name?: string | null; error?: string | null }>
  } | null
  node_id?: number | null
  node_name?: string | null
  node_host?: string | null
}

export interface WarperStatusResponse {
  status: Record<string, unknown> & { resolve_failure?: ServiceFailure | null }
  node_id?: number | null
  node_name?: string | null
}

interface WarperDomainItem {
  domain?: string | null
  name?: string | null
  type?: string | null
  status?: string | null
  [key: string]: unknown
}

interface WarperDomainListsStatus {
  gemini: boolean
  chatgpt: boolean
}

export interface WarperDomainsResponse {
  domains: WarperDomainItem[]
  lists?: WarperDomainListsStatus
  user_text?: string | null
  node_id?: number | null
  node_name?: string | null
}

export type WarperDoctorStatus = 'ok' | 'warn' | 'error' | 'info'

export interface WarperDoctorItem {
  status?: WarperDoctorStatus | string
  text?: string
  check?: string
  name?: string
  message?: string
}

export interface WarperDoctorResponse {
  items: WarperDoctorItem[]
  history_saved?: boolean
  passed?: boolean | null
  summary?: Record<string, number> | null
  node_id?: number | null
  node_name?: string | null
}

export interface WarperDoctorRun {
  id: number
  node_id: number
  created_at: string
  version: string | null
  source: 'manual'
  ok: number
  warn: number
  error: number
  info: number
}

export interface WarperActionResponse {
  message?: string | null
  success?: boolean | null
  node_id?: number | null
  node_name?: string | null
  [key: string]: unknown
}

export interface WarperUpdatesCheckResponse {
  current?: string | null
  remote?: string | null
  update_available: boolean
  update_pending?: boolean
  error?: string | null
  message?: string | null
  node_id?: number | null
  node_name?: string | null
  node_host?: string | null
}

export type WarperUpdateStreamEvent =
  | { event: 'log'; line: string }
  | { event: 'done'; return_code?: number; success?: boolean; update_pending?: boolean }
  | { event: 'error'; detail?: string }

type WarperAzWarpMode = 'off' | 'all' | 'selective'

export interface WarperWarpKeyItem {
  source: string
  path: string
  address: string
  is_current: boolean
}

export interface WarperOvpnConfig {
  path: string
  server: string
  needs_auth: boolean
  saved_user: string
}

export interface WarperAutoResolveResponse {
  enabled: boolean
  node_id?: number | null
  node_name?: string | null
}

export interface WarperIpRoutesResponse {
  routes: string[]
  node_id?: number | null
  node_name?: string | null
}

export interface WarperSubnetsResponse {
  subnets: Record<string, string>
  node_id?: number | null
  node_name?: string | null
}

export interface WarperSingboxStatusResponse {
  active: boolean
  enabled: boolean
  state?: string | null
  version?: string | null
  log_level?: string | null
  mtu?: number | null
  node_id?: number | null
  node_name?: string | null
}

export interface WarperIpRangesResponse {
  ranges: Array<string | Record<string, unknown>>
  content?: string | null
  node_id?: number | null
  node_name?: string | null
}

export interface WarperTrafficResponse {
  data: Record<string, unknown>
  node_id?: number | null
  node_name?: string | null
}

export interface WarperLogsResponse {
  lines: string[]
  node_id?: number | null
  node_name?: string | null
}

export interface WarperModeResponse {
  mode: Record<string, unknown>
  node_id?: number | null
  node_name?: string | null
}

export interface WarperSettingsOptionsResponse {
  warp_keys: string[]
  warp_key_items?: WarperWarpKeyItem[]
  wg_configs: string[]
  ovpn_configs?: WarperOvpnConfig[]
  node_id?: number | null
  node_name?: string | null
}

export type WarperTrafficPeriod = 'today' | 'week' | 'month' | 'all'

export interface WarperCatalogItem {
  name: string
  popular?: boolean
  installed?: boolean
}

export interface WarperCatalogSearchResponse {
  items: WarperCatalogItem[]
  node_id?: number | null
  node_name?: string | null
}

export interface WarperCatalogShowResponse {
  name: string
  count: number
  domains: string[]
  node_id?: number | null
  node_name?: string | null
}

interface WarperCatalogInstalledItem {
  name: string
  domains_count?: number
  added_at?: string
  updated_at?: string
}

export interface WarperCatalogInstalledResponse {
  items: WarperCatalogInstalledItem[]
  node_id?: number | null
  node_name?: string | null
}

export type SiteDiagnosticsStatus = 'ok' | 'warn' | 'fail'

interface SiteDiagnosticsCheckAction {
  id: string
  label: string
}

export interface SiteDiagnosticsCheck {
  id?: string
  status: SiteDiagnosticsStatus
  title: string
  category: string
  detail?: string
  hint_ru?: string
  action?: SiteDiagnosticsCheckAction
}

export interface SiteDiagnosticsStep {
  id: string
  duration_ms?: number | null
  title: string
  description: string
  status: SiteDiagnosticsStatus
  checks: SiteDiagnosticsCheck[]
}

export interface SiteDiagnosticsReport {
  success: boolean
  install_dir: string
  service_name: string
  summary: {
    ok: number
    warn: number
    fail: number
    has_failures: boolean
  }
  steps: SiteDiagnosticsStep[]
  results: SiteDiagnosticsCheck[]
  recommended_commands: string[]
}

export interface SiteDiagnosticsCloseIpAccessResponse {
  success: boolean
  status: string
  changed: boolean
  message: string
  check: SiteDiagnosticsCheck
}

export interface ServerRebootPendingItem {
  reboot_id: string
  node_id: number
  node_name: string
  scheduled_by: string
  created_at: string
  execute_at: string
  delay_seconds: number
  warning?: string | null
}

export interface ServerRebootScheduleResponse extends ServerRebootPendingItem {
  message: string
}

export interface ServerRebootPendingResponse {
  items: ServerRebootPendingItem[]
}

/* =====================================================================
 * Пользователи (предоставление конфигов, Stage 1)
 * Формы запросов/ответов miroir backend-схем (routers/users.py, schemas.py).
 ===================================================================== */

export interface ProvisionPlanItem {
  node_id: number
  node_label: string
  client_name: string
  vpn_type: VpnType
  action: string // create|delete|conflict|skipped|blocked
  reason: string | null
  config_id: number | null
}

interface ProvisionPlanResponse {
  create: ProvisionPlanItem[]
  delete: ProvisionPlanItem[]
  conflict: ProvisionPlanItem[]
  skipped: ProvisionPlanItem[]
  blocked: boolean
  block_reason: string | null
}

export interface ProvisioningConfigNode {
  node_id: number
  node_label: string
  vpn_type: VpnType
  config_id: number | null
  blocked?: boolean
  blocked_until?: string | null
}

interface ProvisioningConfig {
  name: string
  nodes: ProvisioningConfigNode[]
}

interface UserProvisioningDesired {
  client_base_name: string | null
  plan_config_indexes: number[]
  desired_protocols: string[]
  node_ids: number[]
}

interface UserProvisioningSuggested {
  client_base_name: string | null
  plan_config_indexes: number[]
  node_ids: number[]
  protocols: string[]
}

export interface UserProvisioningCard {
  user: UserProvisionSummary
  has_plan: boolean
  desired: UserProvisioningDesired
  suggested: UserProvisioningSuggested | null
  plan: ProvisionPlanResponse
  configs: ProvisioningConfig[]
  last_task: BackgroundTask | null
  /** Удержание после истечения срока (grace), null — не в grace. */
  grace_hold: GraceHold | null
}

export interface UserProvisionedCreate {
  username: string
  client_base_name: string
  node_ids: number[]
  protocols: string[]
  config_count: number
  config_quota?: number | null
  traffic_limit_bytes?: number | null
  access_until?: string | null
  panel_login_enabled: boolean
  password?: string | null
  telegram_id?: string | null
}

export interface UserFromExistingCreate {
  username: string
  config_ids?: number[]
  config_quota?: number | null
  access_until?: string | null
  panel_login_enabled: boolean
  password?: string | null
  telegram_id?: string | null
}

export interface UserProvisionedResponse {
  user: UserProvisionSummary
  task_id: string
}

export interface UserFromExistingResponse {
  user: UserProvisionSummary
  assigned_config_ids: number[]
}

export interface UserProvisioningUpdate {
  node_ids: number[]
  protocols: string[]
  plan_config_indexes: number[]
  client_base_name: string | null
  confirm_deletions: boolean
}

export interface UserProvisionSummary {
  id: number
  username: string
  role: string
  client_base_name: string | null
  /** Фактическое имя конфигов владельца, когда плана нет. */
  owned_config_base_name?: string | null
  plan_config_indexes: number[] | null
  desired_protocols: string[] | null
  panel_login_enabled: boolean
  provision_state: string
  access_until: string | null
  node_ids: number[]
  config_quota: number | null
  /** Права абонента на свои конфиги (панель и Telegram Mini App). */
  can_create_configs?: boolean
  can_manage_configs?: boolean
  tg_reminders_enabled?: boolean
  /** Stage 3: админская приостановка доступа. */
  suspended_at?: string | null
  suspend_reason?: string | null
  suspend_reason_visible?: boolean
  /** Stage 3: общий лимит трафика пользователя. */
  traffic_limit_bytes?: number | null
  traffic_counter_reset_at?: string | null
  traffic_limit_blocked?: boolean
  traffic_consumed_bytes?: number
  online?: boolean
  telegram_id?: string | null
  /** Персональное исключение видимости; null — действует умолчание. */
  visible_vpn_profiles?: VisibleVpnProfilesPolicy | null
  note?: string | null
}

export interface UserStatsResponse {
  user_id: number
  period_days: number
  rows: UserTrafficStatRow[]
  totals: UserTrafficTotals
}

interface UserTrafficTotals {
  received: number
  sent: number
  bytes: number
  received_vpn: number
  sent_vpn: number
  received_antizapret: number
  sent_antizapret: number
  sessions: number
  period_bytes: number
  period_received: number
  period_sent: number
}

interface UserTrafficStatRow {
  node_id: number
  client_name: string
  vpn_type: VpnType
  total_received: number
  total_sent: number
  total_bytes: number
  total_received_vpn: number
  total_sent_vpn: number
  total_received_antizapret: number
  total_sent_antizapret: number
  total_sessions: number
  period_bytes: number
  period_received: number
  period_sent: number
  first_seen_at: string | null
  last_seen_at: string | null
  daily: Array<{ date: string; bytes: number }>
}

export interface PresetBase {
  name: string
  node_ids: number[]
  protocols: string[]
  config_count: number
  config_quota: number | null
  traffic_limit_bytes: number | null
  access_days: number | null
  is_default: boolean
}

export interface PresetResponse extends PresetBase {
  id: number
  created_at: string
}

export interface AccessRequestResponse {
  id: number
  request_type: string
  user_id: number | null
  telegram_id: string
  telegram_username: string | null
  telegram_name: string | null
  requested_count: number
  user_note: string | null
  status: string
  reviewed_by_username?: string | null
  reviewed_by_id: number | null
  reviewed_at: string | null
  reject_reason: string | null
  delivered_at: string | null
  receipt_file_id: string | null
  access_cascade_warning?: string | null
  created_at: string
}

export interface ApproveRequest {
  config_ids?: number[]
  preset_id?: number
  node_ids?: number[]
  protocols?: string[]
  config_count?: number
  access_until?: string | null
  traffic_limit_bytes?: number | null
  username?: string
  client_base_name?: string
  config_quota?: number | null
  panel_login_enabled?: boolean | null
  password?: string | null
  count?: number
  days?: number
}

export interface RejectRequest {
  reason?: string | null
  ban?: boolean
}

/* =====================================================================
 * Массовые операции с серверами (Stage 4)
 * Формы запроса/ответа mirror backend-схем (routers/users.py).
 * ===================================================================== */

export type BulkNodesAction = 'add' | 'remove' | 'replace'

type BulkNodesScopeMode = 'all' | 'user_ids' | 'filter'

export interface BulkNodesScope {
  mode: BulkNodesScopeMode
  user_ids?: number[] | null
  state?: string | null
  q?: string | null
}

export interface BulkNodesRequest {
  action: BulkNodesAction
  node_id: number
  to_node_id?: number | null
  scope: BulkNodesScope
  notify_telegram?: boolean
  note?: string | null
  confirm_node_name?: string | null
}

interface BulkNodesPreviewItem {
  user_id: number
  username: string
  configs_create: number
  configs_delete: number
  expired: boolean
  detail: string | null
}

export interface BulkNodesPreviewResponse {
  action: string
  node_id: number
  to_node_id: number | null
  node_label: string
  to_node_label: string | null
  affected: BulkNodesPreviewItem[]
  skipped: Record<string, BulkNodesPreviewItem[]>
  without_telegram: BulkNodesPreviewItem[]
  notify_text_preview: string | null
  configs_to_create: number
  configs_to_delete: number
}

export type BulkUsersAction = 'extend' | 'suspend' | 'resume' | 'set_traffic_limit' | 'delete'

export interface BulkUsersRequest {
  action: BulkUsersAction
  user_ids: number[]
  days?: number
  reason?: string | null
  show_reason?: boolean
  notify_telegram?: boolean
  traffic_limit_bytes?: number | null
  /** Обязательны для delete: сколько абонентов удаляется и слово-подтверждение. */
  confirm_count?: number
  delete_revision?: string
  confirm_phrase?: string
}

interface BulkUsersFailure {
  user_id: number
  username: string
  error: string
}

export interface BulkUsersResult {
  total: number
  succeeded: number
  pending: number
  transferred: number
  failed: BulkUsersFailure[]
  warnings?: string[]
  /** Сколько абонентов ушло в фоновую рассылку (массовые приостановка/возобновление). */
  notified: number
  /** Задача рассылки: по ней виден прогресс и JSON-отчёт. */
  notify_task_id: string | null
}

export interface UserHistoryEntry {
  id: number
  actor_username?: string | null
  action: string
  details?: string | null
  created_at: string
}


/** Строка ленты чата абонент ↔ администратор. */
export interface UserMessageItem {
  reply_text?: string | null
  attachment_name?: string | null
  attachment_mime?: string | null
  id: number
  direction: 'in' | 'out'
  admin_id: number | null
  text: string
  created_at: string
  read_by_admin_at: string | null
  attachment_url?: string | null
}

/** Диалог в списке «Сообщения». */
export interface MessageThread {
  status?: number
  user_id: number
  username: string
  last_text: string
  last_at: string
  last_direction: 'in' | 'out'
  last_message_id: number
  unread_count: number
}

/** Ответ на POST /messages/{user_id}: сообщение сохранено, доставка best-effort. */
export interface SendMessageResult {
  message: UserMessageItem
  delivered: boolean
  warning: string | null
}


/** Собственная ссылка клиентского портала (Mini App, абонент). */
export interface TgPortalLink {
  exists: boolean
  url: string | null
  created_at: string | null
}
