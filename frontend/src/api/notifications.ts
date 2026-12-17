import { apiFetch } from './http'
import { openTicketEventSource, type StreamHandle } from './streamTicket'

export type NotificationCategory = 'requests' | 'security' | 'nodes' | 'services' | 'tasks'
export type NotificationLevel = 'info' | 'warning' | 'error'

interface NotificationState {
  read: boolean
  hidden: boolean
  snoozed_until: string | null
}

interface NotificationDetailsEntry {
  label: string
  value: string
}

export interface NotificationItem {
  id: number
  category: NotificationCategory
  level: NotificationLevel | string
  event_type: string
  title: string
  message: string
  created_at: string
  action_payload?: Record<string, unknown> | null
  details: NotificationDetailsEntry[]
  state: NotificationState
}

interface NotificationCategoryCount {
  total: number
  unread: number
}

export interface NotificationCounts {
  unread: number
  attention: number
  snoozed: number
  hidden: number
  by_category: Record<string, NotificationCategoryCount>
}

interface NotificationsResponse {
  items: NotificationItem[]
  unread_count: number
  pending_requests_count: number
  counts: NotificationCounts
}

interface NotificationPreferences {
  categories: Record<NotificationCategory, boolean>
}

export interface BellNotifyAdmin {
  user_id: number
  username: string
  categories: Record<NotificationCategory, boolean>
}

export async function fetchBellNotifyAdmins(): Promise<BellNotifyAdmin[]> {
  const data = await apiFetch<{ admins: BellNotifyAdmin[] }>('/notifications/admins')
  return data.admins
}

export async function saveBellNotifyAdmin(
  userId: number,
  categories: Record<NotificationCategory, boolean>,
): Promise<BellNotifyAdmin> {
  return apiFetch<BellNotifyAdmin>(`/notifications/admins/${userId}`, {
    method: 'PUT',
    body: JSON.stringify({ categories }),
  })
}

export async function fetchNotificationPreferences(): Promise<NotificationPreferences> {
  return apiFetch<NotificationPreferences>('/notifications/preferences')
}

interface NotificationFilters {
  category?: NotificationCategory
  level?: NotificationLevel
  unread_only?: boolean
  q?: string
  hidden_only?: boolean
  limit?: number
  before_id?: number
}

export async function fetchNotifications(params?: NotificationFilters): Promise<NotificationsResponse> {
  const search = new URLSearchParams()
  if (params?.category) search.set('category', params.category)
  if (params?.level) search.set('level', params.level)
  if (params?.unread_only) search.set('unread_only', 'true')
  if (params?.q) search.set('q', params.q)
  if (params?.hidden_only) search.set('hidden_only', 'true')
  if (params?.limit) search.set('limit', String(params.limit))
  if (params?.before_id) search.set('before_id', String(params.before_id))
  const qs = search.toString()
  return apiFetch<NotificationsResponse>(qs ? `/notifications?${qs}` : '/notifications')
}

export interface NotificationStatePatch {
  read?: boolean
  hidden?: boolean
  snoozed_until?: string | null
}

export async function setNotificationState(
  id: number,
  patch: NotificationStatePatch,
): Promise<{ state: NotificationState }> {
  return apiFetch<{ state: NotificationState }>(`/notifications/${id}/state`, {
    method: 'POST',
    body: JSON.stringify(patch),
  })
}

export interface NotificationReadParams {
  up_to_id?: number
  category?: NotificationCategory
  level?: NotificationLevel
  unread_only?: boolean
  q?: string
  hidden_only?: boolean
  all_enabled?: boolean
}

export async function markNotificationsRead(params: NotificationReadParams) {
  return apiFetch('/notifications/read', {
    method: 'POST',
    body: JSON.stringify(params),
  })
}

export interface NotificationsStreamOptions {
  onError?: (message: string) => void
  onOpen?: () => void
}

export function openNotificationsStream(
  onUpdate: (data: unknown) => void,
  options: NotificationsStreamOptions = {},
): StreamHandle {
  let parseFailures = 0
  let serverErrors = 0
  return openTicketEventSource({
    stream: 'notifications',
    path: '/notifications/stream',
    reconnectDelayMs: 3000,
    onError: options.onError,
    onOpen: options.onOpen,
    attach: (source) => {
      source.addEventListener('update', (ev) => {
        if (!(ev instanceof MessageEvent)) return
        try {
          onUpdate(JSON.parse(String(ev.data)))
        } catch {
          parseFailures += 1
          if (parseFailures === 1) {
            console.error('Поток уведомлений: битый кадр пропущен')
          }
        }
      })
      source.addEventListener('error', (ev) => {
        // Серверный `event: error` приходит как MessageEvent (сбой тика БД);
        // обрыв соединения — обычный Event, его ведёт openTicketEventSource.
        if (!(ev instanceof MessageEvent)) return
        serverErrors += 1
        if (serverErrors === 1) {
          console.error('Поток уведомлений: ошибка сервера')
        }
        options.onError?.('Ошибка обновления уведомлений')
      })
    },
  })
}

