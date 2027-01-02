import {
  apiFetch,
  apiFetchAtBase,
  ApiError,
  API_BASE as PANEL_API_BASE,
  SERVER_UNREACHABLE_MESSAGE,
  setApiTransport,
} from '@/api/http'
import {
  applyExpectedNodeHeader,
  isActiveNodeChangedPayload,
  notifyActiveNodeChanged,
  setExpectedNodeId,
} from '@/lib/expectedNode'
import {
  getTelegramWebApp,
  resolveTelegramInitData,
  waitForTelegramInitData,
} from '@/tg-mini/lib/telegramInitData'
import type { MessageLimits } from '@/tg-mini/lib/messageLimits'
import type {
  AdminNotifySettings,
  BackgroundTask,
  ClosedAccessView,
  InstallPlatform,
  MessageThread,
  SelfServiceLimits,
  SendMessageResult,
  TelegramSettings,
  TgMePlanName,
  TgMiniAuthResponse,
  TgMiniConfig,
  TgMiniConfigFile,
  TgMeConfig,
  TgMeConfigDetails,
  TgMeStatus,
  TgMiniNodeActionResponse,
  TgMiniNodesResponse,
  TgMiniPublicConfig,
  TgMiniSettings,
  TgPortalLink,
  UserMessageItem,
  VpnConfig,
} from '@/types'
import { apiBase } from '@/lib/panelBase'

const TG_API_BASE = `${apiBase}/tg-mini`
const LEGACY_TOKEN_KEY = 'tg_token'

/** Kept in memory only: Telegram re-sends initData on every launch, so a persisted JWT buys nothing. */
let tgToken: string | null = null
let refreshInFlight: Promise<boolean> | null = null

try {
  localStorage.removeItem(LEGACY_TOKEN_KEY)
} catch {
  // storage may be unavailable in the Telegram WebView
}

export function getTgToken(): string | null {
  return tgToken
}

function setTgToken(token: string): void {
  tgToken = token
}

export function clearTgToken(): void {
  tgToken = null
}

/** The node this Mini App shows: node-scoped writes name it, so a node switched elsewhere gives 409. */
export function setTgExpectedNodeId(id: number | null): void {
  setExpectedNodeId(id)
}

/**
 * The Mini App shares the panel transport and panel API modules, but signs in with a
 * Telegram token: no session cookie, no timezone/session headers, and a 401 is renewed
 * from initData instead of the panel's refresh cookie.
 */
setApiTransport({
  token: () => tgToken,
  prepareHeaders(headers, { base, options }) {
    // Обе базы — API этой панели; записи называют узел, который Mini App показывает (как панель).
    if ((options.method ?? 'GET') !== 'GET' && (base === PANEL_API_BASE || base === TG_API_BASE)) {
      applyExpectedNodeHeader(headers)
    }
  },
  onUnauthorized: ({ sentToken }) => renewAfterUnauthorized(sentToken),
  networkError: () => new ApiError(SERVER_UNREACHABLE_MESSAGE, 0),
  errorPayload(payload) {
    if (!payload || typeof payload !== 'object' || !('detail' in payload)) return undefined
    const detail = payload.detail
    if (!detail || typeof detail !== 'object' || !('code' in detail)) return undefined
    return typeof detail.code === 'string' ? { code: detail.code } : undefined
  },
  onConflict(payload) {
    if (isActiveNodeChangedPayload(payload)) notifyActiveNodeChanged()
  },
})

async function tgFetch<T>(path: string, options: RequestInit = {}, retry = true): Promise<T> {
  return apiFetchAtBase<T>(TG_API_BASE, path, options, retry)
}

function queryString(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') search.set(key, String(value))
  }
  const suffix = search.toString()
  return suffix ? `?${suffix}` : ''
}

export async function refreshTgSessionFromInitData(initData: string): Promise<void> {
  try {
    const auth = await tgAuth(initData)
    setTgToken(auth.access_token)
  } catch (err) {
    clearTgToken()
    throw err
  }
}

async function renewTgSession(): Promise<boolean> {
  const tg = getTelegramWebApp()
  let initData = resolveTelegramInitData(tg)
  if (!initData) {
    initData = await waitForTelegramInitData(tg)
  }
  if (!initData) {
    clearTgToken()
    return false
  }
  await refreshTgSessionFromInitData(initData)
  return true
}

/** Re-issue JWT from Telegram initData; parallel callers share one /auth round-trip. */
function refreshTgSession(): Promise<boolean> {
  refreshInFlight ??= renewTgSession().finally(() => {
    refreshInFlight = null
  })
  return refreshInFlight
}

/** After a 401: reuse a token another request already renewed, otherwise renew once for everyone. */
async function renewAfterUnauthorized(sentToken: string | null): Promise<boolean> {
  const current = getTgToken()
  if (current && current !== sentToken) return true
  return refreshTgSession()
}

async function tgAuth(initData: string): Promise<TgMiniAuthResponse> {
  return tgFetch<TgMiniAuthResponse>(
    '/auth',
    { method: 'POST', body: JSON.stringify({ init_data: initData }) },
    false,
  )
}

export async function getTgConfigs(): Promise<{ configs: TgMiniConfig[] }> {
  return tgFetch<{ configs: TgMiniConfig[] }>('/configs')
}

export interface SubscriberRequest {
  id: number
  state: 'pending' | 'approved' | 'rejected' | 'expired'
  reason: string | null
  receipt_received: boolean
}

export interface SubscriberActions {
  renew: SubscriberRequest | null
  device: SubscriberRequest | null
  can_redeem: boolean
  pay_url: string | null
  device_url: string | null
}

interface SubscriberConfigs {
  configs: TgMeConfig[]
  closed_access: ClosedAccessView | null
  status: TgMeStatus
  plan_names?: TgMePlanName[]
  subscriber_actions?: SubscriberActions | null
}

export async function getTgMeConfigs(): Promise<SubscriberConfigs> {
  return tgFetch<SubscriberConfigs>('/me/configs')
}

/** Продление доступа ключом (owner scope) — Mini App. */
export async function redeemTgMeCode(code: string): Promise<{
  grant_days: number
  protocols_applied: string[]
  access_until_by_protocol: Record<string, string | null>
}> {
  return tgFetch<{
    grant_days: number
    protocols_applied: string[]
    access_until_by_protocol: Record<string, string | null>
  }>('/me/redeem-code', {
    method: 'POST',
    body: JSON.stringify({ code }),
  })
}

/** Самосервис плана конфигов: добавить следующее свободное имя (панельный путь /api/me). */
export async function createTgMePlanConfig(): Promise<{ index: number; task_id: string }> {
  return apiFetch<{ index: number; task_id: string }>('/me/plan-configs', {
    method: 'POST',
  })
}

/** Самосервис плана конфигов: убрать имя по индексу. */
export async function deleteTgMePlanConfig(
  index: number,
  confirmDeletions = false,
): Promise<{ task_id: string }> {
  const qs = confirmDeletions ? '?confirm_deletions=true' : ''
  return apiFetch<{ task_id: string }>(`/me/plan-configs/${index}${qs}`, {
    method: 'DELETE',
  })
}

/** Ход применения собственного плана; чужие задачи сервер не отдаёт. */
export async function getTgMeTask(taskId: string): Promise<BackgroundTask> {
  return tgFetch<BackgroundTask>(`/me/tasks/${encodeURIComponent(taskId)}`)
}

/** Свой конфиг на любом узле: панельный /configs/{id} видит только активный узел. */
export async function getTgMeConfig(configId: number): Promise<TgMeConfigDetails> {
  return tgFetch<TgMeConfigDetails>(`/me/configs/${configId}`)
}

export async function updateTgMeConfig(
  configId: number,
  data: { description?: string; cert_expire_days?: number },
): Promise<TgMeConfigDetails> {
  return tgFetch<TgMeConfigDetails>(`/me/configs/${configId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function deleteTgMeConfig(configId: number): Promise<void> {
  await tgFetch(`/me/configs/${configId}`, { method: 'DELETE' })
}

export async function getTgConfigFiles(configId: number): Promise<{ files: TgMiniConfigFile[] }> {
  // /me/... ищет конфиг на его собственном узле; /configs/{id}/files работает
  // только с активным узлом и даёт 404 для конфига на другом сервере.
  return tgFetch<{ files: TgMiniConfigFile[] }>(`/me/configs/${configId}/files`)
}

export async function sendTgConfig(
  configId: number,
  data: { path?: string; destination: 'self' | 'owner'; platform?: InstallPlatform },
): Promise<{ message: string; sent: boolean }> {
  return tgFetch<{ message: string; sent: boolean }>(`/me/configs/${configId}/send`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

export async function getTgSettings(opts?: { retry?: boolean }): Promise<TgMiniSettings> {
  return tgFetch<TgMiniSettings>('/settings', {}, opts?.retry ?? true)
}

export async function getTgAdminNotify(): Promise<AdminNotifySettings> {
  return tgFetch<AdminNotifySettings>('/admin-notify')
}

export async function updateTgAdminNotify(data: {
  telegram_id?: string
  events?: Record<string, boolean>
  recipient_user_ids?: number[]
  node_offline_grace_seconds?: number
}): Promise<AdminNotifySettings> {
  return tgFetch<AdminNotifySettings>('/admin-notify', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function testTgAdminNotify(): Promise<{ message: string }> {
  return tgFetch<{ message: string }>('/admin-notify/test', { method: 'POST' })
}

export async function getTgTelegramSettings(): Promise<TelegramSettings> {
  return tgFetch<TelegramSettings>('/telegram-settings')
}

export async function updateTgTelegramSettings(data: {
  bot_token?: string
  bot_username?: string
  auth_max_age_seconds?: number
  chat_id?: string
  notify_enabled?: boolean
  notify_on_backup?: boolean
  bot_command_rate_max?: number
  bot_command_rate_window_seconds?: number
}): Promise<TelegramSettings> {
  return tgFetch<TelegramSettings>('/telegram-settings', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function getTgSelfServiceLimits(): Promise<SelfServiceLimits> {
  return tgFetch<SelfServiceLimits>('/self-service')
}

export async function updateTgSelfServiceLimits(data: Partial<SelfServiceLimits>): Promise<SelfServiceLimits> {
  return tgFetch<SelfServiceLimits>('/self-service', {
    method: 'PATCH',
    body: JSON.stringify(data),
  })
}

export async function testTgTelegram(): Promise<{ message: string }> {
  return tgFetch<{ message: string }>('/telegram-settings/test', { method: 'POST' })
}

export async function getTgNodes(): Promise<TgMiniNodesResponse> {
  const data = await tgFetch<TgMiniNodesResponse>('/nodes')
  setTgExpectedNodeId(data.active_node_id)
  return data
}

export async function activateTgNode(nodeId: number): Promise<TgMiniNodeActionResponse> {
  const data = await tgFetch<TgMiniNodeActionResponse>(`/nodes/${nodeId}/activate`, { method: 'POST' })
  setTgExpectedNodeId(data.node.id)
  return data
}

/** Публичный конфиг Mini App: без токена, только имя бота для ссылки на вход. */
export async function getTgMiniPublicConfig(): Promise<TgMiniPublicConfig> {
  return tgFetch<TgMiniPublicConfig>('/config', {}, false)
}

/** Одна панельная конфигурация по id: в `@/api/configs` нет геттера без списка. */
export async function getTgConfig(configId: number): Promise<VpnConfig> {
  return apiFetch<VpnConfig>(`/configs/${configId}?include_files=false`)
}

/* ------------------- Админ: конфиги на активном узле ------------------- */

/** Файлы профиля на активном узле (админский список конфигов). */
export async function getTgAdminConfigFiles(
  configId: number,
): Promise<{ files: TgMiniConfigFile[] }> {
  return tgFetch<{ files: TgMiniConfigFile[] }>(`/configs/${configId}/files`)
}

export async function sendTgAdminConfig(
  configId: number,
  data: { path?: string; destination: 'self' | 'owner'; platform?: InstallPlatform },
): Promise<{ message: string; sent: boolean }> {
  return tgFetch<{ message: string; sent: boolean }>(`/configs/${configId}/send`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
}

/* ------------------- Чат абонент ↔ администратор ------------------- */

/** Свой диалог абонента, новые сообщения в конце. */
export async function getTgMeMessages(
  params: { limit?: number; beforeId?: number } = {},
): Promise<UserMessageItem[]> {
  return tgFetch<UserMessageItem[]>(
    `/me/messages${queryString({ limit: params.limit, before_id: params.beforeId })}`,
  )
}

export async function sendTgMeMessage(text: string): Promise<UserMessageItem> {
  return tgFetch<UserMessageItem>('/me/messages', {
    method: 'POST',
    body: JSON.stringify({ text }),
  })
}

export async function getTgMeMessagesUnread(): Promise<{ count: number }> {
  return tgFetch<{ count: number }>('/me/messages/unread')
}

export async function getTgMessageLimits(): Promise<MessageLimits> {
  return tgFetch<MessageLimits>('/me/messages/limits')
}

export async function markTgMeMessagesRead(ids: number[]): Promise<{ marked: number }> {
  return tgFetch<{ marked: number }>('/me/messages/read', { method: 'POST', body: JSON.stringify({ ids }) })
}

export async function markTgThreadRead(userId: number, ids: number[]): Promise<{ marked: number }> {
  return tgFetch(`/messages/${userId}/read`, { method: 'POST', body: JSON.stringify({ ids }) })
}

/** Админ: список диалогов (поиск по логину). */
export async function getTgMessageThreads(
  params: { q?: string; filter?: string; limit?: number; before?: number } = {},
): Promise<MessageThread[]> {
  return tgFetch<MessageThread[]>(
    `/messages/threads${queryString({
      q: params.q, limit: params.limit, before_last_message_id: params.before,
      unread: params.filter === 'unread' ? 1 : undefined, pending: params.filter === 'pending' ? 1 : undefined,
    })}`,
  )
}

export async function getTgMessageThread(
  userId: number,
  params: { beforeId?: number; limit?: number; markRead?: boolean } = {},
): Promise<UserMessageItem[]> {
  return tgFetch<UserMessageItem[]>(
    `/messages/${userId}${queryString({
      before_id: params.beforeId,
      limit: params.limit,
      mark_read: params.markRead === false ? 0 : undefined,
    })}`,
  )
}

export async function sendTgMessageThread(
  userId: number,
  text: string,
  key: string,
  replyToId?: number,
): Promise<SendMessageResult> {
  return tgFetch<SendMessageResult>(`/messages/${userId}`, {
    method: 'POST',
    headers: { 'Idempotency-Key': key },
    body: JSON.stringify({ text, reply_to_id: replyToId }),
  })
}

export async function getTgMessagesUnreadTotal(): Promise<{ count: number }> {
  return tgFetch<{ count: number }>('/messages/unread-count')
}

/** Собственная ссылка клиентского портала: получить, создать, перевыпустить. */
export async function getTgPortalLink(): Promise<TgPortalLink> {
  return tgFetch<TgPortalLink>('/me/portal-link')
}

export async function createTgPortalLink(): Promise<TgPortalLink> {
  return tgFetch<TgPortalLink>('/me/portal-link', { method: 'POST' })
}

export async function rotateTgPortalLink(): Promise<TgPortalLink> {
  return tgFetch<TgPortalLink>('/me/portal-link/rotate', { method: 'POST' })
}


export interface TgAdminOverview {
  updated_at: string
  subscribers: { total: number; online: number | null; expiring: number; expired: number; blocked: number } | null
  pending: number | null
  unread: number | null
  nodes: {
    total: number
    online: number
    problems: { name: string; status: 'offline' | 'unknown'; last_seen_at: string | null }[]
  } | null
}

export function getTgAdminOverview() {
  return tgFetch<TgAdminOverview>('/overview')
}
