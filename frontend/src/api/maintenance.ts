import {
  apiFetch,
  apiFetchResponse,
} from './http'
import type {
  BackupEntry,
  BackupRestoreResponse,
  BackupSettings,
  PreRestoreSnapshot,
  VpnNetworkSettings,
  VpnNetworkDomainSslStatus,
  VpnNetworkPortRole,
  VpnNetworkPortStatus,
  VpnNetworkPublishPayload,
  BackgroundTaskAcceptedResponse,
  ServerConfigPreview,
  DdnsSettings,
  DdnsSettingsUpdatePayload,
  DdnsActionResponse,
  CloudflareProxySettings,
  CloudflareProxySettingsUpdatePayload,
  GeoIpStatus,
  CloudflareProxyRefreshResponse,
  ReminderSettings,
  TelegramSettings,
  TelegramLinkCodeResponse,
  TelegramBotInfo,
  AdminNotifySettings,
  DpiAnalysisResult,
  AntizapretSettingsResponse,
  AntizapretSettingsUpdateResponse,
  OpenVpnGroupState,
  SiteDiagnosticsCloseIpAccessResponse,
  SiteDiagnosticsReport,
  ServerRebootScheduleResponse,
  ServerRebootPendingItem,
  ServerRebootPendingResponse,
  ScannerBan,
} from '../types'

export async function getBackups() {
  return apiFetch<BackupEntry[]>('/backups')
}

export function labelBackup(file: string, comment: string, pinned: boolean) {
  return apiFetch<{ok: boolean}>(`/backups/${encodeURIComponent(file)}/label`, {
    method: 'PATCH', body: JSON.stringify({ comment, pinned }),
  })
}

export async function createBackup(
  includeConfigs = false,
  includeAntizapretBackup = false,
  sendToTelegram = false,
  includeAwg2Backup = false,
  label?: { comment: string; pinned: boolean },
) {
  return apiFetch<BackupEntry>('/backups/create', {
    method: 'POST',
    body: JSON.stringify({
      include_configs: includeConfigs,
      include_antizapret_backup: includeAntizapretBackup,
      include_awg2_backup: includeAwg2Backup,
      send_to_telegram: sendToTelegram,
      ...label,
    }),
  })
}

export function compareRestoreCounts(fileName: string, password?: string) {
  type Counts = Partial<Record<'users' | 'nodes' | 'vpn_configs', number>>
  return apiFetch<{ current: Counts; archive: Counts }>('/backups/restore/compare', {
    method: 'POST',
    body: JSON.stringify({ file_name: fileName, password }),
  })
}

export async function restoreBackup(
  fileName: string,
  options: { password?: string; nodeId?: number; skipNodeLayers?: boolean } = {},
) {
  return apiFetch<BackupRestoreResponse>('/backups/restore', {
    method: 'POST',
    body: JSON.stringify({
      file_name: fileName,
      password: options.password,
      node_id: options.nodeId,
      // Even if archive metadata omitted a VPN layer, never infer a destination in the web client.
      skip_node_layers: options.nodeId == null || options.skipNodeLayers,
    }),
  })
}

export async function uploadBackup(file: File, password?: string) {
  const form = new FormData()
  form.append('file', file)
  if (password) form.append('password', password)
  return apiFetch<BackupEntry>('/backups/upload', {
    method: 'POST',
    body: form,
  })
}

export async function deleteBackup(fileName: string) {
  return apiFetch(`/backups/${encodeURIComponent(fileName)}`, { method: 'DELETE' })
}

export async function getPreRestoreSnapshots() {
  return apiFetch<PreRestoreSnapshot[]>('/backups/pre-restore')
}

export async function rollbackToPreRestoreSnapshot(snapshotId: string) {
  return apiFetch<BackupRestoreResponse>(
    `/backups/pre-restore/${encodeURIComponent(snapshotId)}/restore`,
    { method: 'POST' },
  )
}

export async function deletePreRestoreSnapshot(snapshotId: string) {
  return apiFetch(`/backups/pre-restore/${encodeURIComponent(snapshotId)}`, { method: 'DELETE' })
}

export async function getBackupSettings() {
  return apiFetch<BackupSettings>('/backups/settings')
}

export async function updateBackupSettings(
  data: Partial<BackupSettings> & { backup_password?: string | null },
) {
  return apiFetch<BackupSettings>('/backups/settings', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function getVpnNetworkSettings() {
  return apiFetch<VpnNetworkSettings>('/settings/vpn-network')
}

export async function getVpnNetworkDomainSsl(domain: string) {
  const params = new URLSearchParams({ domain })
  return apiFetch<VpnNetworkDomainSslStatus>(
    `/settings/vpn-network/domain-ssl?${params.toString()}`,
  )
}

export async function getVpnNetworkPortStatus(port: number, role: VpnNetworkPortRole = 'backend') {
  const params = new URLSearchParams({ port: String(port), role })
  return apiFetch<VpnNetworkPortStatus>(
    `/settings/vpn-network/port-status?${params.toString()}`,
  )
}

export async function publishVpnNetwork(data: VpnNetworkPublishPayload) {
  return apiFetch<BackgroundTaskAcceptedResponse>('/settings/vpn-network/publish', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export interface PendingPublication {
  operation_id: string
  remaining_seconds: number
  access_url: string
  can_confirm: boolean
}

const publicationPath = '/settings/vpn-network/publication'

export function getPendingPublication() {
  return apiFetch<PendingPublication | null>(`${publicationPath}/pending`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(4500),
  })
}

export function decidePublication(action: 'confirm' | 'cancel', operationId: string) {
  return apiFetch<{ message: string }>(`${publicationPath}/${action}`, {
    method: 'POST',
    body: JSON.stringify({ operation_id: operationId }),
    signal: AbortSignal.timeout(15000),
  })
}

export async function getDdnsSettings() {
  return apiFetch<DdnsSettings>('/settings/vpn-network/ddns')
}

export async function updateDdnsSettings(data: DdnsSettingsUpdatePayload) {
  return apiFetch<DdnsActionResponse>('/settings/vpn-network/ddns', {
    method: 'PUT',
    body: JSON.stringify(data),
  })
}

export async function runDdnsUpdate() {
  return apiFetch<DdnsActionResponse>('/settings/vpn-network/ddns/update', {
    method: 'POST',
  })
}

export async function getCloudflareProxySettings() {
  return apiFetch<CloudflareProxySettings>('/settings/cloudflare-proxy')
}

export async function updateCloudflareProxySettings(
  data: CloudflareProxySettingsUpdatePayload,
) {
  return apiFetch<CloudflareProxySettings>('/settings/cloudflare-proxy', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function refreshCloudflareProxy(force = false) {
  return apiFetch<CloudflareProxyRefreshResponse>('/settings/cloudflare-proxy/refresh', {
    method: 'POST',
    body: JSON.stringify({ force }),
  })
}

export async function getTelegramSettings() {
  return apiFetch<TelegramSettings>('/settings/telegram')
}

export async function updateTelegramSettings(data: {
  bot_token?: string
  bot_username?: string
  auth_max_age_seconds?: number
  chat_id?: string
  chat_ids?: string[]
  notify_enabled?: boolean
  notify_on_backup?: boolean
  interactive_enabled?: boolean
  auth_method?: 'oidc' | 'legacy' | 'none'
  oidc_enabled?: boolean
  oidc_client_id?: string
  oidc_client_secret?: string
  legacy_login_enabled?: boolean
  bot_command_rate_max?: number
  bot_command_rate_window_seconds?: number
  accept_access_requests?: boolean
  pending_request_cap?: number
}) {
  return apiFetch<TelegramSettings>('/settings/telegram', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function updateTelegramRelay(nodeIds: number[]) {
  return apiFetch<TelegramSettings>('/settings/telegram/relay', {
    method: 'PUT',
    body: JSON.stringify({ node_ids: nodeIds }),
  })
}

export async function registerTelegramWebhook() {
  return apiFetch<TelegramSettings>('/settings/telegram/webhook/register', {
    method: 'POST',
  })
}

export async function deleteTelegramWebhook() {
  return apiFetch<TelegramSettings>('/settings/telegram/webhook', {
    method: 'DELETE',
  })
}

export async function getTelegramLinkCode(currentPassword: string) {
  return apiFetch<TelegramLinkCodeResponse>('/telegram/link-code', {
    method: 'POST',
    body: JSON.stringify({ current_password: currentPassword }),
  })
}

export async function getTelegramBotInfo() {
  return apiFetch<TelegramBotInfo>('/telegram/bot-info')
}

export async function testTelegram() {
  return apiFetch('/settings/telegram/test', { method: 'POST' })
}

export async function getAdminNotifySettings() {
  return apiFetch<AdminNotifySettings>('/settings/admin-notify')
}

export async function updateAdminNotifySettings(data: {
  telegram_id?: string
  recipient_user_ids?: number[]
  recipient_user_ids_all?: boolean
  events?: Record<string, boolean>
  node_offline_grace_seconds?: number
  user_reminders?: ReminderSettings
}) {
  return apiFetch<AdminNotifySettings>('/settings/admin-notify', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function testAdminNotify() {
  return apiFetch<{ message: string }>('/settings/admin-notify/test', { method: 'POST' })
}

export async function testAdminNotifyEvent(event: string) {
  return apiFetch<{ message: string }>('/settings/admin-notify/test-event', {
    method: 'POST',
    body: JSON.stringify({ event }),
  })
}

export async function testNocReportPreview(period: 'daily' | 'weekly' = 'daily') {
  return apiFetch<{ message: string }>('/settings/admin-notify/test-noc-report', {
    method: 'POST',
    body: JSON.stringify({ period }),
  })
}

export async function testNocWeeklyImagePreview() {
  return apiFetch<{ message: string }>('/settings/admin-notify/test-noc-image', {
    method: 'POST',
  })
}

export async function analyzeDpiLog(dpiLogText: string) {
  return apiFetch<DpiAnalysisResult>('/routing/cidr-db/analyze-dpi', {
    method: 'POST',
    body: JSON.stringify({ dpi_log_text: dpiLogText }),
  })
}

export async function getAntizapretSettings() {
  return apiFetch<AntizapretSettingsResponse>('/routing/antizapret-settings')
}

export async function updateAntizapretSettings(updates: Record<string, string | boolean>) {
  return apiFetch<AntizapretSettingsUpdateResponse>('/routing/antizapret-settings', {
    method: 'PUT',
    body: JSON.stringify(updates),
  })
}

export async function getOpenVpnGroup() {
  return apiFetch<OpenVpnGroupState>('/configs/openvpn-group')
}

export async function setOpenVpnGroup(group: string) {
  return apiFetch<OpenVpnGroupState>('/configs/openvpn-group', {
    method: 'PUT',
    body: JSON.stringify({ group }),
  })
}

export async function runSiteDiagnostics(steps?: readonly string[]) {
  const params = new URLSearchParams()
  steps?.forEach(step => params.append('steps', step))
  return apiFetch<SiteDiagnosticsReport>('/site-diagnostics/run' + (params.size ? '?' + params.toString() : ''), {
    method: 'POST',
  })
}

export async function closeIpAccess() {
  return apiFetch<SiteDiagnosticsCloseIpAccessResponse>('/site-diagnostics/close-ip-access', {
    method: 'POST',
  })
}

export async function getServerConfigPreview() {
  return apiFetch<ServerConfigPreview>('/system/update/server-config')
}

export async function applyServerConfig(steps: string[]) {
  return apiFetch<BackgroundTaskAcceptedResponse>('/system/update/server-config', {
    method: 'POST',
    body: JSON.stringify({ steps }),
  })
}

export async function applySystemUpdate(allowLocalBuild = false) {
  return apiFetch<BackgroundTaskAcceptedResponse>('/system/update', {
    method: 'POST',
    body: JSON.stringify({ allow_local_build: allowLocalBuild }),
  })
}

export async function restartPanel() {
  return apiFetch<{ message: string }>('/system/restart', { method: 'POST' })
}

export async function scheduleServerReboot(nodeId: number, confirm: 'REBOOT', executeAt?: string) {
  return apiFetch<ServerRebootScheduleResponse>('/settings/reboot', {
    method: 'POST',
    body: JSON.stringify({ node_id: nodeId, confirm, execute_at: executeAt }),
  })
}

export async function cancelServerReboot(rebootId: string) {
  return apiFetch<ServerRebootPendingItem>(
    `/settings/reboot/${rebootId}/cancel`,
    { method: 'POST' },
  )
}

export async function getPendingServerReboots() {
  return apiFetch<ServerRebootPendingResponse>('/settings/reboot/pending')
}

export async function rebuildPanel(allowLocalBuild = false) {
  return apiFetch<BackgroundTaskAcceptedResponse>('/system/rebuild', {
    method: 'POST',
    body: JSON.stringify({ allow_local_build: allowLocalBuild }),
  })
}

export async function getRebuildPreflight() {
  return apiFetch<{
    local_build_risky: boolean
    mem_total_kb: number | null
    swap_total_kb: number | null
  }>('/system/rebuild/preflight')
}

export async function getScannerBans() {
  return apiFetch<{ active_bans: ScannerBan[] }>('/security/scanner-bans')
}

export async function unbanScannerIp(ip: string) {
  return apiFetch('/security/scanner-bans/unban', {
    method: 'POST',
    body: JSON.stringify({ ip }),
  })
}

export async function clearScannerBans() {
  return apiFetch<{ message: string }>('/security/scanner-bans/clear', { method: 'POST' })
}

export async function checkSystemUpdates(force = false) {
  return apiFetch<{
    updates_available: boolean
    update_incomplete?: boolean
    return_command?: string | null
    commits_behind?: number
    local_hash?: string
    remote_hash?: string
    error?: string
    frontend_artifact_ready?: boolean
    frontend_artifact_status?: string
    frontend_artifact_reason?: string
    local_build_risky?: boolean
  }>(force ? '/system/updates?force=true' : '/system/updates')
}

export function downloadBackup(fileName: string) {
  return apiFetchResponse(`/backups/${encodeURIComponent(fileName)}/download`)
}

/** POST /maintenance/chat-attachments/purge — убрать фото из переписок и очистить кэш превью. */
export async function purgeChatAttachments() {
  return apiFetch<{ message: string }>('/maintenance/chat-attachments/purge', { method: 'POST' })
}

export async function getGeoIpStatus() {
  return apiFetch<GeoIpStatus>('/maintenance/geoip-status')
}

export interface AntiZapretUpdates {
  node_id: number
  enabled: boolean | null
  next_run: string | null
  history: {at: string; status: string; manual?: boolean; detail?: string}[]
}

export function getAntiZapretUpdates() {
  return apiFetch<AntiZapretUpdates>('/routing/antizapret-settings/updates')
}

export function retryAntiZapretReplica(replica: number) {
  return apiFetch<import('@/types').ReplicaApplyTaskRef>(`/routing/antizapret-settings/retry/${replica}`, {
    method: 'POST',
  })
}


export function telegramDiagnostics() {
  return apiFetch<{configured:boolean;available?:boolean;interactive?:boolean;webhook?:boolean|null;checks:{name:string;ok:boolean}[]}>('/settings/telegram/diagnostics',{method:'POST'})
}

export type DeliveryState = 'accepted' | 'error' | 'unknown' | 'suppressed'
export type DeliveryItem = {
  id: number
  title: string
  who: string | null
  at: string
  channel: 'telegram' | 'panel'
  test: boolean
  state: DeliveryState
  code: number | null
  reason: string | null
  parent: number | null
  node_id: number | null
  retry: string | null
}

export function deliveryHistory(channel: string, result: string, before?: number) {
  const params = new URLSearchParams({ channel, result })
  if (before) params.set('before_id', String(before))
  return apiFetch<{
    items: DeliveryItem[]
    counts: Record<DeliveryState | 'test', number>
    more: boolean
  }>(`/notifications/deliveries?${params}`)
}

export function retryDelivery(id: number, ticket: string) {
  return apiFetch<{id: number; state: DeliveryState}>(
    `/notifications/deliveries/${id}/retry`, { method: 'POST', body: JSON.stringify({ ticket }) },
  )
}

export function telegramPreview(event:string) {
  return apiFetch<{text:string;image?:string|null;username:string;linked:boolean;configured:boolean}>('/settings/admin-notify/preview',{method:'POST',body:JSON.stringify({event})})
}

export function telegramTestSelf(event:string) {
  return apiFetch<{ok:boolean}>('/settings/admin-notify/test-self',{method:'POST',body:JSON.stringify({event})})
}


export interface MaintenanceEvent {
  id: string
  node?: string | null
  kind: 'service' | 'reboot' | 'run_doall' | 'recreate_profiles'
  actor?: string | null
  at: string
  finished?: string
  due?: string
  detail?: string
  state: string
}

export function getMaintenanceHistory() {
  return apiFetch<MaintenanceEvent[]>('/settings/maintenance/history')
}

export interface GeoIpUpdateState {
  period: number
  next_check: number | null
  last_check: number | null
  incoming: string
  available: boolean
  failed: boolean
  result: string | null
}

export function getGeoIpUpdates() {
  return apiFetch<GeoIpUpdateState>('/maintenance/geoip-updates')
}

export function scheduleGeoIpUpdates(period: number) {
  return apiFetch<GeoIpUpdateState>('/maintenance/geoip-updates', {
    method: 'PUT',
    body: JSON.stringify({period}),
  })
}

export function checkGeoIpUpdates(operation: 'check' | 'apply') {
  return apiFetch<GeoIpUpdateState>(`/maintenance/geoip-updates/${operation}`, {method: 'POST'})
}
