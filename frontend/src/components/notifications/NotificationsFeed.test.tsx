// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { NotificationCounts, NotificationItem } from '@/api/notifications'
import NotificationsFeed from './NotificationsFeed'

const center = vi.hoisted(() => ({
  items: [] as NotificationItem[],
  counts: { unread: 0, attention: 0, snoozed: 0, hidden: 0, by_category: {} } as NotificationCounts,
  query: { category: 'all', level: 'all', unreadOnly: false, q: '', hiddenOnly: false } as {
    category: 'all'
    level: 'all'
    unreadOnly: boolean
    q: string
    hiddenOnly: boolean
  },
  setQuery: vi.fn(),
  loading: false,
  loadingMore: false,
  hasMore: false,
  feedError: false,
  refetch: vi.fn(),
  streamError: false,
  retryStream: vi.fn(),
  loadMore: vi.fn(),
  markAllRead: vi.fn(),
  setState: vi.fn(),
}))

const api = vi.hoisted(() => ({
  fetchNotificationPreferences: vi.fn(),
}))

vi.mock('@/context/NotificationCenterContext', () => ({
  useNotificationCenter: () => center,
}))
vi.mock('@/api/notifications', () => ({
  fetchNotificationPreferences: api.fetchNotificationPreferences,
}))

function makeItem(id = 1): NotificationItem {
  return {
    id,
    category: 'nodes',
    level: 'info',
    event_type: 'node_offline',
    title: `Уведомление ${id}`,
    message: '',
    created_at: '2026-12-16T10:00:00Z',
    action_payload: null,
    details: [],
    state: { read: false, hidden: false, snoozed_until: null },
  }
}

function renderFeed() {
  return render(
    <MemoryRouter>
      <NotificationsFeed />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  center.items = []
  center.counts = { unread: 0, attention: 0, snoozed: 0, hidden: 0, by_category: {} }
  center.query = { category: 'all', level: 'all', unreadOnly: false, q: '', hiddenOnly: false }
  center.setQuery.mockReset()
  center.refetch.mockReset()
  center.retryStream.mockReset()
  center.loading = false
  center.loadingMore = false
  center.hasMore = false
  center.feedError = false
  center.streamError = false
  api.fetchNotificationPreferences.mockReset()
  api.fetchNotificationPreferences.mockResolvedValue({
    categories: { requests: true, security: true, nodes: true, services: true, tasks: true },
  })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('NotificationsFeed: ошибки и фильтры', () => {
  it('при ошибке ленты показывает ошибку с повтором, а не «Ничего не найдено»', async () => {
    center.feedError = true
    renderFeed()

    expect(await screen.findByText('Не удалось загрузить уведомления')).toBeTruthy()
    expect(screen.queryByText('Ничего не найдено')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(center.refetch).toHaveBeenCalledTimes(1)
  })

  it('при ошибке обновления с непустым списком показывает баннер над карточками', async () => {
    center.items = [makeItem(1)]
    center.feedError = true
    renderFeed()

    expect(await screen.findByText('Не удалось обновить ленту')).toBeTruthy()
    expect(screen.getByText('Уведомление 1')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(center.refetch).toHaveBeenCalledTimes(1)
  })

  it('ограничивает поиск 100 символами и называет фильтр ошибок «Ошибки»', async () => {
    renderFeed()

    const input = screen.getByLabelText('Поиск уведомлений') as HTMLInputElement
    expect(input.maxLength).toBe(100)
    expect(screen.queryByRole('button', { name: 'Важные' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Ошибки' }))
    expect(center.setQuery).toHaveBeenCalledWith({ level: 'error', hiddenOnly: false })
  })

  it('показывает баннер недоступности потока с кнопкой переподключения', async () => {
    center.streamError = true
    renderFeed()

    expect(await screen.findByText('Обновление в реальном времени недоступно')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(center.retryStream).toHaveBeenCalledTimes(1)
  })

  it('ошибка загрузки настроек категорий не проглатывается молча', async () => {
    api.fetchNotificationPreferences.mockRejectedValueOnce(new Error('fail'))
    renderFeed()

    expect(await screen.findByText(/Не удалось загрузить настройки категорий/)).toBeTruthy()
    await waitFor(() => expect(api.fetchNotificationPreferences).toHaveBeenCalledTimes(1))
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    await waitFor(() => expect(api.fetchNotificationPreferences).toHaveBeenCalledTimes(2))
  })
})
