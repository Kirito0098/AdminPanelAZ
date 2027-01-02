// @vitest-environment jsdom
import { cleanup, fireEvent, render, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { getActiveTimeZone, getBrowserTimeZone, setActiveTimeZone } from '@/lib/datetime'
import GuestEntry from '@/tg-mini/components/GuestEntry'
import { ApiError } from '@/api/client'
import { TgAuthProvider, useTgAuth } from '@/tg-mini/context/TgAuthContext'

const api = vi.hoisted(() => ({
  getTgMiniPublicConfig: vi.fn(),
  clearTgToken: vi.fn(),
  getTgSettings: vi.fn(),
  getTgToken: vi.fn(() => 'token'),
  refreshTgSessionFromInitData: vi.fn(),
}))
const settingsApi = vi.hoisted(() => ({
  getFeatureModules: vi.fn(async () => ({ features: {} })),
}))

vi.mock('@/tg-mini/api', () => api)
vi.mock('@/api/settings', () => settingsApi)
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
  settingsApi.getFeatureModules.mockClear()
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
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
    await waitFor(() => expect(settingsApi.getFeatureModules).toHaveBeenCalled())
    expect(getActiveTimeZone()).toBe(getBrowserTimeZone())
  })
})

describe('Mini App entry', () => {
  it.each([
    [401, 'tg_unlinked', 'unlinked'],
    [401, 'tg_disabled', 'disabled'],
    [401, 'tg_expired', 'expired'],
    [401, undefined, 'invalid'],
    [403, undefined, 'temporary'],
    [0, undefined, 'offline'],
    [429, undefined, 'limited'],
  ] as const)('handles HTTP %s, code %s as %s', async (status, code, issue) => {
    api.getTgToken.mockReturnValueOnce('')
    api.refreshTgSessionFromInitData.mockRejectedValueOnce(new ApiError('error', status, { code }))
    const { result } = renderHook(() => useTgAuth(), { wrapper: TgAuthProvider })
    await waitFor(() => expect(result.current.status).toBe('error'))
    expect(result.current.issue).toBe(issue)
    expect(result.current.isAdmin).toBe(false)
    expect(settingsApi.getFeatureModules).not.toHaveBeenCalled()
  })
})

it.each([true, false, undefined])('limits guest navigation when intake is %s', async (accepting) => {
  const opened = vi.spyOn(window, 'open').mockClear().mockReturnValue(null)
  api.getTgMiniPublicConfig.mockResolvedValueOnce({ bot_configured: true, bot_username: 'my_demo_bot', accept_access_requests: accepting })
  const retry = vi.fn()
  const page = render(<GuestEntry issue="unlinked" retry={retry} />)
  await waitFor(() => expect(page.container.querySelectorAll('section button')).toHaveLength(accepting ? 3 : 2))
  page.container.querySelectorAll('section button').forEach(button => fireEvent.click(button))
  expect(opened.mock.calls.map(([url]) => url).sort()).toEqual([
    ...(accepting ? ['https://t.me/my_demo_bot?start=guest_access'] : []),
    'https://t.me/my_demo_bot?start=guest_link',
    'https://t.me/my_demo_bot?start=guest_status',
  ])
})
