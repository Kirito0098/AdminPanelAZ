// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { MemoryRouter } from 'react-router-dom'
import { ApiError } from '@/api/client'
import Clients from '@/tg-mini/pages/Clients'
import type { User } from '@/types'

const user = (overrides: Partial<User> = {}): User => ({
  id: 7,
  username: 'ivan',
  role: 'user',
  theme: 'light',
  is_active: true,
  must_change_password: false,
  created_at: '2026-12-12T10:00:00',
  client_base_name: 'ivan',
  telegram_id: '777',
  access_until: null,
  traffic_consumed_bytes: 0,
  traffic_limit_bytes: null,
  online: false,
  suspended_at: null,
  can_create_configs: true,
  can_manage_configs: true,
  panel_login_enabled: false,
  config_quota: null,
  visible_vpn_profiles: null,
  ...overrides,
})

const api = vi.hoisted(() => ({
  getUsers: vi.fn<() => Promise<User[]>>(),
  createProvisionedUser: vi.fn(),
  deleteProvisionedUser: vi.fn(async () => ({})),
  extendUserAccess: vi.fn(),
  getUserHistory: vi.fn(async () => []),
  getUserStats: vi.fn(
    async () => ({ totals: { bytes: 0, sessions: 0, received: 0, sent: 0 }, period_days: 30, rows: [] }),
  ),
  listPresets: vi.fn(async () => []),
  resetUserTrafficCounter: vi.fn(),
  resumeUser: vi.fn(),
  setUserTrafficLimit: vi.fn(),
  suspendUser: vi.fn(),
  updateUser: vi.fn(),
}))

const ctx = vi.hoisted(() => ({ features: { user_provisioning: true, openvpn: true, wireguard: true } }))

vi.mock('@/api/users', () => api)
vi.mock('@/tg-mini/api', () => ({
  getTgNodes: vi.fn(async () => ({ active_node_id: 1, nodes: [] })),
}))
vi.mock('@/tg-mini/context/TgAuthContext', () => ({
  useTgAuth: () => ({ features: ctx.features }),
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

beforeEach(() => {
  api.getUsers.mockResolvedValue([user()])
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('Clients error state', () => {
  it('shows a retry and no empty state when the load fails', async () => {
    api.getUsers.mockRejectedValueOnce(new ApiError('Сеть недоступна', 500))
    render(<MemoryRouter><Clients /></MemoryRouter>)

    expect(await screen.findByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Нет клиентов')).toBeNull()
  })

  it('loads the list after pressing «Повторить»', async () => {
    api.getUsers.mockRejectedValueOnce(new ApiError('Сеть недоступна', 500))
    render(<MemoryRouter><Clients /></MemoryRouter>)

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    expect(await screen.findByText('ivan')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Повторить' })).toBeNull()
  })
})

describe('Clients destructive actions', () => {
  it('blocks all configs only after an in-app confirmation', async () => {
    api.getUsers.mockResolvedValue([user()])
    render(<MemoryRouter><Clients /></MemoryRouter>)

    fireEvent.click(await screen.findByText('ivan'))
    fireEvent.click(await screen.findByRole('button', { name: 'Заблокировать все конфиги' }))
    expect(api.suspendUser).not.toHaveBeenCalled()

    expect(await screen.findByRole('button', { name: 'Заблокировать' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Заблокировать' }))

    await waitFor(() =>
      expect(api.suspendUser).toHaveBeenCalledWith(7, { reason: 'Заблокирован администратором' }),
    )
  })

  it('cancels the block-all confirmation without calling the API', async () => {
    api.getUsers.mockResolvedValue([user()])
    render(<MemoryRouter><Clients /></MemoryRouter>)

    fireEvent.click(await screen.findByText('ivan'))
    fireEvent.click(await screen.findByRole('button', { name: 'Заблокировать все конфиги' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Отмена' }))

    expect(api.suspendUser).not.toHaveBeenCalled()
    expect(screen.queryByText(/^Заблокировать все конфиги .*?\?$/)).toBeNull()
  })

  it('deletes the client only after an in-app confirmation', async () => {
    api.getUsers.mockResolvedValue([user()])
    render(<MemoryRouter><Clients /></MemoryRouter>)

    fireEvent.click(await screen.findByText('ivan'))
    fireEvent.click(await screen.findByRole('button', { name: 'Удалить клиента' }))
    expect(api.deleteProvisionedUser).not.toHaveBeenCalled()

    expect(await screen.findByRole('button', { name: 'Удалить' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Удалить' }))

    await waitFor(() => expect(api.deleteProvisionedUser).toHaveBeenCalledWith(7))
  })

  it('keeps the client when the delete confirmation is cancelled', async () => {
    api.getUsers.mockResolvedValue([user()])
    render(<MemoryRouter><Clients /></MemoryRouter>)

    fireEvent.click(await screen.findByText('ivan'))
    fireEvent.click(await screen.findByRole('button', { name: 'Удалить клиента' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Отмена' }))

    expect(api.deleteProvisionedUser).not.toHaveBeenCalled()
    expect(within(document.body).queryByText('Удалить клиента?')).toBeNull()
  })

  it('keeps the block-all confirmation open and busy until the request settles', async () => {
    let release!: () => void
    api.suspendUser.mockImplementation(
      () =>
        new Promise((resolve) => {
          release = () => resolve({})
        }),
    )
    render(<MemoryRouter><Clients /></MemoryRouter>)

    fireEvent.click(await screen.findByText('ivan'))
    fireEvent.click(await screen.findByRole('button', { name: 'Заблокировать все конфиги' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Заблокировать' }))

    expect(screen.getByText(/^Заблокировать все конфиги .*?\?$/)).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Заблокировать' }) as HTMLButtonElement).disabled).toBe(
      true,
    )

    await act(async () => release())

    await waitFor(() => expect(screen.queryByText(/^Заблокировать все конфиги .*?\?$/)).toBeNull())
  })

  it('keeps the block-all confirmation open when the request fails', async () => {
    api.suspendUser.mockRejectedValue(new ApiError('Сеть недоступна', 500))
    render(<MemoryRouter><Clients /></MemoryRouter>)

    fireEvent.click(await screen.findByText('ivan'))
    fireEvent.click(await screen.findByRole('button', { name: 'Заблокировать все конфиги' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Заблокировать' }))

    await waitFor(() => expect(api.suspendUser).toHaveBeenCalled())
    expect(screen.getByText(/^Заблокировать все конфиги .*?\?$/)).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Заблокировать' }) as HTMLButtonElement).disabled).toBe(
      false,
    )
  })
})

it('requires confirmation before extending a dated subscription and resetting traffic', async () => {
  api.getUsers.mockResolvedValue([user({ access_until: '2037-01-30T00:00:00' }), user({ id: 8, username: 'test2', client_base_name: 'test2', online: true, access_until: '2037-01-30T00:00:00' })])
  render(<MemoryRouter initialEntries={['/clients?filter=online']}><Clients /></MemoryRouter>)
  const row = await screen.findByText('test2')
  expect(screen.queryByText('ivan')).toBeNull()
  fireEvent.click(row)
  fireEvent.click(await screen.findByRole('button', { name: /30/ }))
  expect(api.extendUserAccess).not.toHaveBeenCalled()
  const dialogs = screen.getAllByRole('dialog')
  fireEvent.click(within(dialogs[dialogs.length - 1]).getAllByRole('button')[0])
  await waitFor(() => expect(api.extendUserAccess).toHaveBeenCalledWith(8, 30))
})
