// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NodeOfflineNotifyCard from './NodeOfflineNotifyCard'
import type { AdminNotifySettings } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getAdminNotifySettings: vi.fn(),
}))

const notif = vi.hoisted(() => ({ error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

function settings(overrides: Partial<AdminNotifySettings> = {}): AdminNotifySettings {
  return {
    telegram_id: '',
    recipient_user_ids: [],
    recipient_user_ids_all: true,
    notify_enabled: true,
    bot_token_set: true,
    events: [{ key: 'node_offline', label: 'Узел недоступен', enabled: true }],
    node_offline_grace_seconds: 180,
    ...overrides,
  }
}

function renderCard() {
  render(
    <MemoryRouter>
      <NodeOfflineNotifyCard />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  api.getAdminNotifySettings.mockResolvedValue(settings())
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('NodeOfflineNotifyCard: ошибка загрузки и ссылка', () => {
  it('при ошибке показывает повтор и не пишет «Задайте токен бота»', async () => {
    api.getAdminNotifySettings.mockRejectedValueOnce(new api.ApiError('Сбой загрузки'))
    renderCard()

    expect(await screen.findByText('Не удалось загрузить настройки уведомлений')).toBeTruthy()
    expect(screen.getByText('Сбой загрузки')).toBeTruthy()
    expect(screen.queryByText('Задайте токен бота в разделе Telegram.')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    const link = await screen.findByRole('link', { name: /Настроить/ })
    expect(link.getAttribute('href')).toBe('/telegram?tab=notify')
    expect(screen.getByText(/порога 3 мин/)).toBeTruthy()
  })

  it('ведёт в уведомления Telegram, а не в матрицу колокольчика', async () => {
    renderCard()
    const link = await screen.findByRole('link', { name: /Настроить/ })
    expect(link.getAttribute('href')).toBe('/telegram?tab=notify')
  })
})
