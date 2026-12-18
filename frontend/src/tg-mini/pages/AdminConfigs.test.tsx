// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import AdminConfigs from '@/tg-mini/pages/AdminConfigs'

const api = vi.hoisted(() => ({
  getTgConfigs: vi.fn<() => Promise<unknown>>(),
  getTgAdminConfigFiles: vi.fn(async () => ({ files: [] })),
  sendTgAdminConfig: vi.fn(),
  getTgNodes: vi.fn(async () => ({ active_node_id: 1, nodes: [] })),
  activateTgNode: vi.fn(),
}))

const ctx = vi.hoisted(() => ({
  settings: { user_id: 1 },
  features: { openvpn: true, wireguard: true },
}))

vi.mock('@/tg-mini/api', () => api)
vi.mock('@/api/users', () => ({ getUsers: vi.fn(async () => []) }))
vi.mock('@/tg-mini/context/TgAuthContext', () => ({
  useTgAuth: () => ({ settings: ctx.settings, features: ctx.features }),
}))
vi.mock('@/tg-mini/components/ConfigActionDialog', () => ({ default: () => null }))
vi.mock('@/tg-mini/components/CreateConfigDialog', () => ({ default: () => null }))

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

beforeEach(() => {
  api.getTgConfigs.mockResolvedValue({ configs: [] })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('AdminConfigs error state', () => {
  it('shows a retry and no empty state when the load fails', async () => {
    api.getTgConfigs.mockRejectedValueOnce(new ApiError('Сеть недоступна', 500))
    render(<AdminConfigs />)

    expect(await screen.findByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Нет конфигов')).toBeNull()
  })
})
