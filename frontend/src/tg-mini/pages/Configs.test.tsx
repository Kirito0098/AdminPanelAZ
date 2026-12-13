// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import Configs from '@/tg-mini/pages/Configs'
import { ApiError } from '@/api/client'

const api = vi.hoisted(() => ({
  getTgMeConfigs: vi.fn(async () => ({
    configs: [
      {
        name: 'ivan',
        nodes: [{ node_id: 1, node_label: 'Германия', vpn_type: 'wireguard', config_id: 5 }],
      },
    ],
    closed_access: null,
    status: null,
  })),
  getConfigQuota: vi.fn(async () => ({
    used: 1,
    limit: 2,
    unlimited: false,
    can_create: true,
    subscription_expired: false,
  })),
  getTgPortalLink: vi.fn(async () => ({
    exists: false,
    url: null,
    created_at: null,
    expires_at: null,
    ttl_days: 30,
    expired: false,
  })),
  createTgPortalLink: vi.fn(),
  rotateTgPortalLink: vi.fn(),
  getTgConfigFiles: vi.fn(async () => ({ files: [] })),
  sendTgConfig: vi.fn(async () => ({ message: 'ok', sent: true })),
  redeemTgMeCode: vi.fn(),
  createTgMePlanConfig: vi.fn(),
}))

vi.mock('@/tg-mini/api', () => api)
vi.mock('@/api/configs', () => ({
  getConfigQuota: api.getConfigQuota,
  updateConfig: vi.fn(),
  deleteConfig: vi.fn(),
  createConfig: vi.fn(),
}))
vi.mock('@/api/unlockCodes', () => ({ setClientAccessUntil: vi.fn() }))
vi.mock('@/api/vpnAccess', () => ({
  getClientPolicies: vi.fn(async () => ({})),
  openvpnTempBlock: vi.fn(),
  openvpnPermanentBlock: vi.fn(),
  openvpnUnblock: vi.fn(),
  wgTempBlock: vi.fn(),
  wgPermanentBlock: vi.fn(),
  wgUnblock: vi.fn(),
  openvpnSetTrafficLimit: vi.fn(),
  wgSetTrafficLimit: vi.fn(),
  awg2SetTrafficLimit: vi.fn(),
}))
vi.mock('@/tg-mini/context/TgAuthContext', () => ({
  useTgAuth: () => ({
    isAdmin: false,
    settings: { can_manage_configs: false, user_id: 1, visible_vpn_profiles: null },
    features: { openvpn: true, wireguard: true },
  }),
}))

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

afterEach(() => {
  cleanup()
})

describe('UserConfigs error state', () => {
  it('shows a retry and no empty state when the load fails', async () => {
    api.getTgMeConfigs.mockRejectedValueOnce(new ApiError('Сеть недоступна', 500))
    render(<Configs />)

    expect(await screen.findByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Нет конфигов')).toBeNull()
  })
})

describe('UserConfigs', () => {
  it('offers exactly the subscriber create button and no unreachable admin parts', async () => {
    render(<Configs />)

    expect(await screen.findByRole('button', { name: /Добавить конфиг/ })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Создать конфиг/ })).toBeNull()
    expect(screen.queryByText('не создан')).toBeNull()
    expect(screen.getByText(/1 конфиг на 1 имени/)).toBeTruthy()
  })
})
