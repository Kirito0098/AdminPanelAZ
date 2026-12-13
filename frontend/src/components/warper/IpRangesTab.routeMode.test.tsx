// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import IpRangesTab from './IpRangesTab'
import type { WarperHealthResponse } from '@/types'

const api = vi.hoisted(() => ({
  getWarperIpRanges: vi.fn(async () => ({ content: '10.0.0.0/8\n', ranges: [] })),
  getWarperSubnets: vi.fn(async () => ({ subnets: { route_mode: 'all_vpn' } })),
  getWarperAutoResolve: vi.fn(async () => ({ enabled: false })),
  getWarperIpRoutes: vi.fn(async () => ({ routes: [] })),
  saveWarperIpRangesText: vi.fn(async () => ({ message: 'ok' })),
  setWarperIpExport: vi.fn(async () => ({ message: 'ok' })),
  setWarperIpRouteMode: vi.fn(async () => ({ message: 'ok' })),
  setWarperAutoResolve: vi.fn(async () => ({ message: 'ok' })),
  postWarperResolveSync: vi.fn(async () => ({ message: 'ok' })),
  postWarperResolveClean: vi.fn(async () => ({ message: 'ok' })),
  postWarperClearIpRoutes: vi.fn(async () => ({ message: 'ok' })),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ activeNode: { id: 1, name: 'node' } }) }))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), error: vi.fn() }),
}))

const health = {
  installed: true,
  active: true,
  conflict_antizapret_warp: false,
} as WarperHealthResponse

afterEach(cleanup)

describe('IpRangesTab: режим маршрутизации подсетей', () => {
  it('читает route_mode узла вместо жёсткого «Только AntiZapret»', async () => {
    render(<IpRangesTab health={health} />)

    expect(await screen.findByText('Весь VPN')).toBeTruthy()
    expect(api.getWarperSubnets).toHaveBeenCalled()
  })
})
