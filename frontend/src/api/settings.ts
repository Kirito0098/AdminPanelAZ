import { apiFetch } from './http'
import { WORK_NODE_HEADER } from '@/lib/expectedNode'
import type {
  AppSettings,
  TelegramLinkedUser,
  EventWebhookSettings,
  AuditStreamSettings,
  BackgroundTaskAcceptedResponse,
  MonitorSettings,
  AlertMetricInfo,
  AlertRule,
  AlertRuleCreatePayload,
  LatestChangelog,
  FeatureModulesResponse,
  FeatureTogglesResponse,
  ScenarioPresetsResponse,
  ScenarioPresetImpact,
  ScenarioPresetPreview,
  SelfServiceLimits,
  UserGraceSettings,
  VisibleVpnProfilesDefaultResponse,
  VisibleVpnProfilesPolicy,
  RetentionSettings,
  SecuritySettings,
  SecretRotationItem,
  SecretRotationPreview,
  SecretRotationApplyResult,
  PortalPublishStatus,
} from '../types'

export async function getSettings() {
  return apiFetch<AppSettings>('/settings')
}

export async function updateSettings(data: Partial<AppSettings>) {
  return apiFetch<AppSettings>('/settings', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

/** GET /users/telegram-linked — только привязанные к Telegram (id/username/role/telegram_id). */
export async function getTelegramLinkedUsers() {
  return apiFetch<TelegramLinkedUser[]>('/users/telegram-linked')
}

export async function getEventWebhookSettings() {
  return apiFetch<EventWebhookSettings>('/security/event-webhooks')
}

export async function updateEventWebhookSettings(data: {
  url?: string
  secret?: string
  enabled?: boolean
  events?: Array<{ key: string; enabled: boolean }>
}) {
  return apiFetch<EventWebhookSettings>('/security/event-webhooks', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function getAuditStreamSettings() {
  return apiFetch<AuditStreamSettings>('/security/audit-stream')
}

export async function updateAuditStreamSettings(data: {
  enabled?: boolean
  mode?: 'http' | 'syslog' | 'both'
  http_url?: string
  secret?: string
  syslog_host?: string
  syslog_port?: number
  syslog_protocol?: 'udp' | 'tcp'
  format?: 'json' | 'cef'
}) {
  return apiFetch<AuditStreamSettings>('/security/audit-stream', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function testAuditStream() {
  return apiFetch<{ results: Record<string, string> }>('/security/audit-stream/test', {
    method: 'POST',
  })
}

export async function recreateProfiles(workNodeId: number) {
  return apiFetch<BackgroundTaskAcceptedResponse>('/settings/recreate-profiles', {
    method: 'POST',
    headers: { [WORK_NODE_HEADER]: String(workNodeId) },
  })
}

export async function runDoall(options: { node_id: number; backup_before_update: boolean }) {
  return apiFetch<BackgroundTaskAcceptedResponse>('/settings/run-doall', {
    method: 'POST',
    headers: { [WORK_NODE_HEADER]: String(options.node_id) },
    body: JSON.stringify(options),
  })
}

export async function restartService(serviceName: string, workNodeId: number) {
  return apiFetch<{ message: string; detail?: string }>('/settings/restart-service', {
    method: 'POST',
    headers: { [WORK_NODE_HEADER]: String(workNodeId) },
    body: JSON.stringify({ service_name: serviceName }),
  }, false)
}

export async function getMonitorSettings() {
  return apiFetch<MonitorSettings>('/settings/monitor')
}

export async function updateMonitorSettings(data: Partial<MonitorSettings>) {
  return apiFetch<MonitorSettings>('/settings/monitor', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function getAlertMetrics() {
  return apiFetch<AlertMetricInfo[]>('/alert-rules/metrics')
}

export async function getAlertRules() {
  return apiFetch<AlertRule[]>('/alert-rules')
}

export async function createAlertRule(data: AlertRuleCreatePayload) {
  return apiFetch<AlertRule>('/alert-rules', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function updateAlertRule(ruleId: number, data: Partial<AlertRuleCreatePayload>) {
  return apiFetch<AlertRule>(`/alert-rules/${ruleId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function deleteAlertRule(ruleId: number) {
  return apiFetch<{ message: string }>(`/alert-rules/${ruleId}`, {
    method: 'DELETE',
  })
}

export async function getLatestChangelog() {
  return apiFetch<LatestChangelog>('/system/latest-changelog')
}

export async function getFeatureModules() {
  return apiFetch<FeatureModulesResponse>('/feature-modules')
}

export async function getFeatureToggles() {
  return apiFetch<FeatureTogglesResponse>('/feature-toggles')
}

export async function getLightHealth() {
  return apiFetch<{
    status: string
    started_at?: string
  }>('/health')
}

export async function updateFeatureToggles(toggles: Record<string, boolean>) {
  return apiFetch<FeatureTogglesResponse>('/feature-toggles', {
    method: 'PUT',
    body: JSON.stringify({ toggles }),
  })
}

export async function getScenarioPresets() {
  return apiFetch<ScenarioPresetsResponse>('/feature-toggles/presets')
}

export async function previewScenarioPreset(preset: string) {
  return apiFetch<ScenarioPresetPreview>(
    `/feature-toggles/preview-preset?preset=${encodeURIComponent(preset)}`,
    { method: 'POST' },
  )
}

export async function applyScenarioPreset(preset: string) {
  return apiFetch<{
    preset: string
    requires_restart: boolean
    impact?: ScenarioPresetImpact
    workers_disabled?: string[]
    toggles?: FeatureTogglesResponse
    presets: ScenarioPresetsResponse
  }>(`/feature-toggles/apply-preset?preset=${encodeURIComponent(preset)}`, {
    method: 'POST',
  })
}

export async function clearScenarioLocks() {
  return apiFetch<ScenarioPresetsResponse>('/feature-toggles/clear-locks', {
    method: 'POST',
  })
}

export async function getRetentionSettings() {
  return apiFetch<RetentionSettings>('/settings/retention')
}

export async function updateRetentionSettings(data: Partial<RetentionSettings>) {
  return apiFetch<RetentionSettings>('/settings/retention', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function getSecuritySettings() {
  return apiFetch<SecuritySettings>('/security')
}

export async function getSecretsRotationCatalog() {
  return apiFetch<SecretRotationItem[]>('/security/secrets-rotation')
}

export async function previewSecretsRotation(secretId: string, value?: string) {
  return apiFetch<SecretRotationPreview>('/security/secrets-rotation/preview', {
    method: 'POST',
    body: JSON.stringify({ secret_id: secretId, value: value || undefined }),
  })
}

export async function applySecretsRotation(payload: {
  secret_id: string
  new_value: string
  preview_token: string
  confirm: string
}) {
  return apiFetch<SecretRotationApplyResult>('/security/secrets-rotation/apply', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function updateSecuritySettings(data: Partial<SecuritySettings> & { confirm_own_lockout?: boolean }) {
  return apiFetch<SecuritySettings>('/security', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function getPortalPublishStatus() {
  return apiFetch<PortalPublishStatus>('/security/portal-publish-status')
}

export async function addTempWhitelist(ip: string, hours: number) {
  return apiFetch<SecuritySettings>('/security/temp-whitelist', {
    method: 'POST',
    body: JSON.stringify({ ip, hours }),
  })
}

export async function removeTempWhitelist(ip: string) {
  return apiFetch<SecuritySettings>(
    `/security/temp-whitelist/${encodeURIComponent(ip)}`,
    { method: 'DELETE' },
  )
}

export async function getClientIp() {
  return apiFetch<{ client_ip: string; allowed: boolean }>('/security/check-ip')
}

export async function getUserVpnVisibilityDefault() {
  return apiFetch<VisibleVpnProfilesDefaultResponse>(
    '/settings/user-vpn-visibility-default',
  )
}

export async function setUserVpnVisibilityDefault(policy: VisibleVpnProfilesPolicy) {
  return apiFetch<VisibleVpnProfilesDefaultResponse>(
    '/settings/user-vpn-visibility-default',
    {
      method: 'PUT',
      body: JSON.stringify({ policy }),
    },
  )
}

export async function getSelfServiceLimits() {
  return apiFetch<SelfServiceLimits>('/settings/self-service')
}

export async function updateSelfServiceLimits(data: Partial<SelfServiceLimits>) {
  return apiFetch<SelfServiceLimits>('/settings/self-service', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

/** Срок удержания конфигов после истечения доступа (месяцы; 0 — выключено). */
export async function getUserGraceSettings() {
  return apiFetch<UserGraceSettings>('/settings/user-grace')
}

export async function updateUserGraceSettings(graceMonths: number) {
  return apiFetch<UserGraceSettings>('/settings/user-grace', {
    method: 'PATCH',
    body: JSON.stringify({ grace_months: graceMonths }),
  })
}


export interface StorageReport {
  at: string
  disk_total: number | null
  disk_free: number | null
  database: number | null
  daily: { at: string; disk_total: number; disk_free: number; database: number | null; categories: Record<string, number> }[]
  growth_days: number | null
  growth_bytes_per_day: number | null
  forecast_days: number | null
  next_run: string | null
  days_override: number | null
  groups: {key: string; days: number; total: number; eligible: number; series: Record<string, number>; extra: number; suggested_days: number}[]
  history: {id: number; at: string; actor: string | null; action: string; details: string}[]
}

export const getStorageReport = (days?: number) =>
  apiFetch<StorageReport>('/settings/storage' + (days == null ? '' : `?days_override=${days}`))
export const cleanupStorage = (at: string, selection: Record<string, number>, days_override?: number | null) =>
  apiFetch<{removed: number; database_delta: number | null}>('/settings/storage/cleanup', {
    method: 'POST', body: JSON.stringify({ at, selection, days_override }),
  })
