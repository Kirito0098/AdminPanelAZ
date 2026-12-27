// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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
    plan_names: [
      { index: 1, name: 'ivan' },
      { index: 2, name: 'ivan-2' },
    ],
  })),
  getConfigQuota: vi.fn(async () => ({
    used: 1,
    limit: 2,
    unlimited: false,
    can_create: true,
    can_manage: true,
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
  deleteTgMePlanConfig: vi.fn(async () => ({ task_id: 'task-1' })),
  getTgMeTask: vi.fn(async () => ({ task_id: 'task-1', task_type: 'user_provision', status: 'completed' })),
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
  })

  it('removes a plan name only after explicit confirmation and passes confirm_deletions', async () => {
    render(<Configs />)

    fireEvent.click(await screen.findByRole('button', { name: 'Удалить имя ivan-2' }))
    expect(screen.getByRole('button', { name: 'Удалить' })).toBeTruthy()
    expect(api.deleteTgMePlanConfig).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Удалить' }))
    await waitFor(() => expect(api.deleteTgMePlanConfig).toHaveBeenCalledWith(2, true))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Удалить' })).toBeNull())
  })

  it('reports the failure of the background task instead of an early success', async () => {
    api.createTgMePlanConfig.mockResolvedValueOnce({ index: 3, task_id: 'task-2' })
    api.getTgMeTask.mockResolvedValueOnce({
      task_id: 'task-2',
      task_type: 'user_provision',
      status: 'failed',
      message: 'сервер не ответил',
    } as never)
    render(<Configs />)

    fireEvent.click(await screen.findByRole('button', { name: /Добавить конфиг/ }))

    expect(await screen.findByText('сервер не ответил')).toBeTruthy()
    expect(api.getTgMeTask).toHaveBeenCalledWith('task-2')
  })

  it('shows why an unlock key was refused without opening a config', async () => {
    const view = await api.getTgMeConfigs()
    api.getTgMeConfigs.mockResolvedValueOnce({
      ...view,
      closed_access: { state: 'expired' },
    } as never)
    api.redeemTgMeCode.mockRejectedValueOnce(new ApiError('Ключ уже использован', 400))
    render(<Configs />)

    fireEvent.change(await screen.findByLabelText('Unlock-ключ продления'), { target: { value: 'K-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Продлить' }))

    expect(await screen.findByText('Ключ уже использован')).toBeTruthy()
  })
})
