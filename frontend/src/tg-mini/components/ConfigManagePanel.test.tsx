// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ConfigManagePanel from '@/tg-mini/components/ConfigManagePanel'

const api = vi.hoisted(() => ({
  getUsers: vi.fn(async () => []),
  getTgConfig: vi.fn(async () => ({
    id: 5,
    client_name: 'ivan',
    vpn_type: 'wireguard',
    description: null,
    cert_expire_days: 3650,
    owner_id: null,
    owner_username: null,
  })),
  getClientPolicies: vi.fn(async () => ({})),
  updateConfig: vi.fn(),
  deleteConfig: vi.fn(),
  openvpnTempBlock: vi.fn(),
  openvpnPermanentBlock: vi.fn(),
  openvpnUnblock: vi.fn(),
  wgTempBlock: vi.fn(),
  wgPermanentBlock: vi.fn(),
  wgUnblock: vi.fn(),
}))

vi.mock('@/api/settings', () => ({ getUsers: api.getUsers }))
vi.mock('@/api/configs', () => ({ updateConfig: api.updateConfig, deleteConfig: api.deleteConfig }))
vi.mock('@/api/vpnAccess', () => ({
  getClientPolicies: api.getClientPolicies,
  openvpnTempBlock: api.openvpnTempBlock,
  openvpnPermanentBlock: api.openvpnPermanentBlock,
  openvpnUnblock: api.openvpnUnblock,
  wgTempBlock: api.wgTempBlock,
  wgPermanentBlock: api.wgPermanentBlock,
  wgUnblock: api.wgUnblock,
}))
vi.mock('@/tg-mini/api', () => ({ getTgConfig: api.getTgConfig }))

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
  api.getUsers.mockClear()
  api.getTgConfig.mockClear()
})

afterEach(() => {
  cleanup()
})

describe('ConfigManagePanel owner list', () => {
  it('uses the owner list handed in by the page instead of loading users again', async () => {
    render(
      <ConfigManagePanel
        config={{ id: 5, client_name: 'ivan', vpn_type: 'wireguard' }}
        isAdmin
        users={[{ id: 7, username: 'owner' } as never]}
        onDeleted={() => {}}
        onUpdated={() => {}}
      />,
    )

    await waitFor(() => expect(api.getTgConfig).toHaveBeenCalledTimes(1))
    expect(await screen.findByText('Владелец')).toBeTruthy()
    expect(api.getUsers).not.toHaveBeenCalled()
  })
})
