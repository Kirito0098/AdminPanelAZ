// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { UserProvisioningCard } from '@/types'

const updateUser = vi.fn()
const usersApi = vi.hoisted(() => ({
  extendUserAccess: vi.fn(),
  resumeUser: vi.fn(),
  suspendUser: vi.fn(),
}))
const notif = vi.hoisted(() => ({
  notify: vi.fn(),
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
  info: vi.fn(),
  dismiss: vi.fn(),
}))

vi.mock('@/api/client', () => ({
  ApiError: class ApiError extends Error {},
  updateUser: (...args: unknown[]) => updateUser(...args),
  createUserPortalLink: vi.fn(),
  getUserPortalLink: vi.fn(),
  rotateUserPortalLink: vi.fn(),
}))

vi.mock('@/api/users', () => usersApi)

vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({
    features: {},
    frontendPaths: {},
    settingsTabs: {},
    loading: false,
    isEnabled: (key: string) => key === 'user_provisioning',
    isPathEnabled: () => true,
    isSettingsTabEnabled: () => true,
    refresh: vi.fn(),
  }),
}))

vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))

const { default: UserAccessControlSection } = await import('./UserAccessControlSection')
const { setActiveTimeZone } = await import('@/lib/datetime')

const originalTz = process.env.TZ

const card: UserProvisioningCard = {
  user: {
    id: 7,
    username: 'ivan',
    role: 'user',
    client_base_name: null,
    plan_config_indexes: null,
    desired_protocols: null,
    panel_login_enabled: true,
    provision_state: 'managed',
    // Panel end-of-day in Europe/Moscow: 20.12.2026 23:59:59.999 MSK.
    access_until: '2026-12-20T20:59:59.999',
    node_ids: [],
    config_quota: null,
  },
  has_plan: false,
  desired: { client_base_name: null, plan_config_indexes: [], desired_protocols: [], node_ids: [] },
  suggested: null,
  plan: { create: [], delete: [], conflict: [], skipped: [], blocked: false, block_reason: null },
  configs: [],
  last_task: null,
  grace_hold: null,
}

beforeEach(() => {
  process.env.TZ = 'Asia/Tokyo'
  setActiveTimeZone('Europe/Moscow')
  updateUser.mockReset()
  updateUser.mockResolvedValue({})
  usersApi.extendUserAccess.mockReset()
  usersApi.extendUserAccess.mockResolvedValue({})
  for (const fn of Object.values(notif)) fn.mockReset()
})

afterEach(() => {
  cleanup()
  setActiveTimeZone(null)
  process.env.TZ = originalTz
})

afterAll(() => {
  process.env.TZ = originalTz
})

describe('UserAccessControlSection access date', () => {
  it('shows the stored deadline as the same calendar day in the panel timezone', () => {
    render(<UserAccessControlSection card={card} onRefresh={vi.fn()} />)
    const input = screen.getByLabelText('Дата окончания доступа') as HTMLInputElement
    expect(input.value).toBe('2026-12-20')
  })

  it('saves the end of the chosen day in the panel timezone without drift', async () => {
    render(<UserAccessControlSection card={card} onRefresh={vi.fn()} />)

    fireEvent.click(screen.getByRole('button', { name: 'Установить дату' }))

    await waitFor(() =>
      expect(updateUser).toHaveBeenCalledWith(7, {
        access_until: '2026-12-20T20:59:59.999Z',
      }),
    )
  })

  it('sends the picked day as its panel-timezone end of day', async () => {
    render(<UserAccessControlSection card={card} onRefresh={vi.fn()} />)

    const input = screen.getByLabelText('Дата окончания доступа') as HTMLInputElement
    fireEvent.change(input, { target: { value: '2027-01-15' } })
    fireEvent.click(screen.getByRole('button', { name: 'Установить дату' }))

    await waitFor(() =>
      expect(updateUser).toHaveBeenCalledWith(7, {
        access_until: '2027-01-15T20:59:59.999Z',
      }),
    )
  })

  it('показывает предупреждение каскада вместо успеха при установке даты', async () => {
    updateUser.mockResolvedValueOnce({
      access_cascade_warning: 'частично: клиент не синхронизирован',
    })
    render(<UserAccessControlSection card={card} onRefresh={vi.fn()} />)

    fireEvent.click(screen.getByRole('button', { name: 'Установить дату' }))

    await waitFor(() =>
      expect(notif.warning).toHaveBeenCalledWith('частично: клиент не синхронизирован'),
    )
    expect(notif.success).not.toHaveBeenCalled()
  })

  it('показывает предупреждение каскада при продлении на дни', async () => {
    usersApi.extendUserAccess.mockResolvedValueOnce({
      access_cascade_warning: 'частично: узел офлайн',
    })
    render(<UserAccessControlSection card={card} onRefresh={vi.fn()} />)

    fireEvent.click(screen.getByRole('button', { name: '+30 дней' }))

    await waitFor(() => expect(notif.warning).toHaveBeenCalledWith('частично: узел офлайн'))
    expect(notif.success).not.toHaveBeenCalled()
  })
})
