// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import { getUsers } from '@/api/users'
import AdminConfigs from '@/tg-mini/pages/AdminConfigs'

const api = vi.hoisted(() => ({
  getTgConfigs: vi.fn<() => Promise<unknown>>(),
  getTgAdminConfigFiles: vi.fn(async () => ({ files: [] })),
  sendTgAdminConfig: vi.fn(),
  getTgNodes: vi.fn<() => Promise<unknown>>(async () => ({ active_node_id: 1, nodes: [] })),
  activateTgNode: vi.fn(),
}))

const ctx = vi.hoisted(() => ({
  settings: { user_id: 1 },
  features: { openvpn: true, wireguard: true, nodes: true, user_management: true, qr_downloads: true },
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

it('requires confirmation before changing the default node for all users', async () => {
  const nodes = [{ id: 1, name: 'West' }, { id: 2, name: 'East' }]
  api.getTgNodes.mockResolvedValueOnce({ active_node_id: 1, nodes })
  api.activateTgNode.mockResolvedValueOnce({ node: nodes[1] })
  render(<AdminConfigs />)
  const selector = (await screen.findByRole('option', { name: 'East' })).parentElement!
  const selectEast = () => fireEvent.change(selector, { target: { value: '2' } })
  selectEast()
  const dialog = await screen.findByRole('dialog')
  expect(api.activateTgNode).not.toHaveBeenCalled()
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(api.activateTgNode).not.toHaveBeenCalled()
  expect((selector as HTMLSelectElement).value).toBe('1')
  selectEast()
  const reopened = await screen.findByRole('dialog')
  fireEvent.click(within(reopened).getByRole('button', { name: /Сделать основным/ }))
  expect(api.activateTgNode).toHaveBeenCalledWith(2)
})

it('keeps the catalog without fetching disabled modules or profile files', async () => {
  const enabled = ctx.features
  ctx.features = { ...enabled, nodes: false, user_management: false, qr_downloads: false }
  try {
    api.getTgConfigs.mockResolvedValueOnce({
      configs: [{ id: 5, client_name: 'demo-client', vpn_type: 'openvpn', is_mine: true }],
    })
    render(<AdminConfigs />)
    fireEvent.click(await screen.findByText('demo-client'))
    expect(api.getTgNodes).not.toHaveBeenCalled()
    expect(getUsers).not.toHaveBeenCalled()
    expect(api.getTgAdminConfigFiles).not.toHaveBeenCalled()
  } finally {
    ctx.features = enabled
  }
})
