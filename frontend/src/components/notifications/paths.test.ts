import { describe, expect, it } from 'vitest'

import type { NotificationItem } from '@/api/notifications'
import { pathForNotification } from './paths'

function item(patch: Partial<NotificationItem>): NotificationItem {
  return {
    id: 1,
    category: 'services',
    level: 'info',
    event_type: 'service_event',
    title: 'Заголовок',
    message: 'Текст',
    created_at: '2026-12-12T00:00:00',
    details: [],
    state: { read: false, hidden: false, snoozed_until: null },
    ...patch,
  }
}

describe('pathForNotification', () => {
  it('сообщение абонента ведёт в диалог', () => {
    expect(pathForNotification(item({ event_type: 'user_message', action_payload: { user_id: 5 } }))).toBe(
      '/messages?user=5',
    )
    expect(pathForNotification(item({ event_type: 'user_message' }))).toBe('/messages')
  })

  it('заявка ведёт на конкретную заявку или на список', () => {
    expect(
      pathForNotification(item({ event_type: 'access_request_new', category: 'requests', action_payload: { request_id: 7 } })),
    ).toBe('/users?request=7')
    expect(pathForNotification(item({ event_type: 'access_request_new', category: 'requests' }))).toBe(
      '/users?requests=1',
    )
  })

  it('безопасность ведёт в журнал, узлы и сервисы — на свои разделы', () => {
    expect(pathForNotification(item({ category: 'security' }))).toBe('/monitoring?tab=logs')
    expect(pathForNotification(item({ category: 'nodes' }))).toBe('/nodes')
    expect(pathForNotification(item({ category: 'services' }))).toBe('/monitoring')
  })

  it('обновление панели ведёт в «Настройки → Обновления», активация ключа — в подписки', () => {
    expect(pathForNotification(item({ event_type: 'panel_update_available', category: 'services' }))).toBe(
      '/settings/updates',
    )
    expect(pathForNotification(item({ event_type: 'unlock_redeem', category: 'requests' }))).toBe('/subscription')
  })

  it('известный user_id ведёт в абоненты, неизвестный — без перехода', () => {
    expect(pathForNotification(item({ category: 'tasks', action_payload: { user_id: 3 } }))).toBe('/users')
    expect(pathForNotification(item({ category: 'tasks' }))).toBeNull()
  })
})
