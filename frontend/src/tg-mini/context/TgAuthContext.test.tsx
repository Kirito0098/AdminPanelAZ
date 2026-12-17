// @vitest-environment jsdom
import { cleanup, render, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { getActiveTimeZone, setActiveTimeZone } from '@/lib/datetime'
import { TgAuthProvider } from '@/tg-mini/context/TgAuthContext'

const api = vi.hoisted(() => ({
  clearTgToken: vi.fn(),
  getTgSettings: vi.fn(),
  getTgToken: vi.fn(() => 'token'),
  refreshTgSessionFromInitData: vi.fn(),
}))

vi.mock('@/tg-mini/api', () => api)
vi.mock('@/api/settings', () => ({ getFeatureModules: vi.fn(async () => ({ features: {} })) }))
vi.mock('@/tg-mini/lib/telegramWebAppInit', () => ({ initTelegramWebApp: vi.fn() }))
vi.mock('@/tg-mini/lib/telegramInitData', () => ({
  getTelegramWebApp: () => null,
  waitForTelegramInitData: async () => 'init-data',
  TG_MINI_NO_INIT_DATA: 'no-init-data',
}))

const baseSettings = {
  server_ip: null,
  bot_configured: true,
  user_id: 1,
  username: 'u',
  role: 'user',
  theme: 'light' as const,
}

beforeEach(() => {
  setActiveTimeZone(null)
})

afterEach(() => {
  cleanup()
  setActiveTimeZone(null)
})

describe('TgAuthProvider timezone', () => {
  it('applies the panel timezone from settings', async () => {
    api.getTgSettings.mockResolvedValue({ ...baseSettings, timezone: 'Asia/Tokyo' })
    render(<TgAuthProvider>{null}</TgAuthProvider>)
    await waitFor(() => expect(getActiveTimeZone()).toBe('Asia/Tokyo'))
  })

  it('keeps the browser zone when an older backend sends no timezone', async () => {
    api.getTgSettings.mockResolvedValue(baseSettings)
    render(<TgAuthProvider>{null}</TgAuthProvider>)
    await waitFor(() => expect(api.getTgSettings).toHaveBeenCalled())
    expect(getActiveTimeZone()).not.toBe('Asia/Tokyo')
  })
})
