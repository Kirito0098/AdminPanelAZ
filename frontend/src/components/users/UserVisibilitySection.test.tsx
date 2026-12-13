// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UserVisibilitySection from './UserVisibilitySection'
import { FULL_VISIBLE_VPN_POLICY } from '@/components/settings/VpnVisibilityPolicyEditor'
import type { UserProvisionSummary } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getUserVpnVisibilityDefault: vi.fn<() => Promise<unknown>>(),
  updateUser: vi.fn(async () => ({})),
}))

vi.mock('@/api/client', () => api)
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

const user = { id: 7, visible_vpn_profiles: null } as unknown as UserProvisionSummary

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('UserVisibilitySection: сбой загрузки умолчания', () => {
  it('не подставляет FULL в черновик как «свою политику» и даёт повторить', async () => {
    api.getUserVpnVisibilityDefault.mockRejectedValueOnce(new api.ApiError('Панель недоступна', 502))

    render(<UserVisibilitySection user={user} onRefresh={() => {}} />)

    expect(await screen.findByText('Не удалось загрузить умолчание видимости')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Своя политика' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('«Повторить» разрешает свою политику и подставляет реальное умолчание', async () => {
    api.getUserVpnVisibilityDefault
      .mockRejectedValueOnce(new api.ApiError('Панель недоступна', 502))
      .mockResolvedValueOnce({ policy: FULL_VISIBLE_VPN_POLICY })

    render(<UserVisibilitySection user={user} onRefresh={() => {}} />)

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    expect((await screen.findByRole('button', { name: 'Своя политика' }) as HTMLButtonElement).disabled).toBe(false)
    expect(api.getUserVpnVisibilityDefault).toHaveBeenCalledTimes(2)
  })
})
