// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import UserRightsSection from './UserRightsSection'
import type { UserProvisionSummary } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {},
  updateUser: vi.fn(async () => ({})),
  getUserConfigGrants: vi.fn(async (): Promise<string[]> => []),
  setUserConfigGrants: vi.fn(async () => ({})),
  getUserVpnVisibilityDefault: vi.fn(async () => ({
    policy: { routes: [], protocols: [], openvpn_groups: [], awg2_tunnel_only: true },
  })),
}))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

function userWithQuota(config_quota: number | null): UserProvisionSummary {
  return {
    id: 7,
    username: 'ivan',
    role: 'user',
    must_change_password: false,
    created_at: '2026-01-01T00:00:00',
    plan_config_indexes: [1],
    config_quota,
    can_create_configs: true,
    can_manage_configs: false,
    visible_vpn_profiles: null,
  } as unknown as UserProvisionSummary
}

beforeEach(() => {
  api.updateUser.mockClear()
  notif.success.mockClear()
  notif.error.mockClear()
})

afterEach(cleanup)

describe('UserRightsSection: семантика config_quota 0 и null', () => {
  it('0 показывает безлимит, а не квоту 0 и не предупреждение о блокировке', () => {
    render(<UserRightsSection user={userWithQuota(0)} onRefresh={vi.fn()} />)

    expect(screen.getByText('1 / ∞')).toBeTruthy()
    expect(screen.getByText(/Без лимита — квота имён не ограничена/)).toBeTruthy()
    expect(screen.queryByText(/Достижение квоты блокирует/)).toBeNull()
  })

  it('null показывает общий лимит панели', () => {
    render(<UserRightsSection user={userWithQuota(null)} onRefresh={vi.fn()} />)

    expect(screen.getByText('1 / общий')).toBeTruthy()
    expect(screen.getByText(/действует общий лимит панели/)).toBeTruthy()
  })

  it('сохраняет введённый 0 как безлимит', async () => {
    render(<UserRightsSection user={userWithQuota(null)} onRefresh={vi.fn()} />)

    const input = screen.getByLabelText('Квота конфигов')
    fireEvent.change(input, { target: { value: '0' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))

    await waitFor(() =>
      expect(api.updateUser).toHaveBeenCalledWith(7, { config_quota: 0 }),
    )
  })
})

describe('UserRightsSection: доп. доступ к чужим клиентам', () => {
  it('отзыв убирает одно разрешение и сохраняет выданные тем временем', async () => {
    api.getUserConfigGrants.mockResolvedValueOnce(['petr', 'anna*'])
    api.getUserConfigGrants.mockResolvedValueOnce(['petr', 'anna*', 'oleg'])
    render(<UserRightsSection user={userWithQuota(null)} onRefresh={vi.fn()} />)

    fireEvent.click(await screen.findByRole('button', { name: 'Отозвать доступ anna*' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Отозвать' }))

    await waitFor(() => expect(api.setUserConfigGrants).toHaveBeenCalledWith(7, ['petr', 'oleg']))
  })
})
