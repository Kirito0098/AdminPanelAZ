// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NocScheduleCard from './NocScheduleCard'
import type { User } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {},
  updateSettings: vi.fn(),
}))
const auth = vi.hoisted(() => ({
  refreshUser: vi.fn(async () => {}),
  user: {
    id: 1,
    role: 'admin',
    noc_daily_time: '11:00',
    noc_weekly_dow: '1',
    noc_weekly_time: '12:00',
  } as unknown as User,
}))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: auth.user, refreshUser: auth.refreshUser }),
}))
vi.mock('@/context/TimezoneContext', () => ({
  useTimezone: () => ({ timeZone: 'Europe/Moscow', effectiveTimeZone: 'Europe/Moscow' }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

beforeEach(() => {
  api.updateSettings.mockResolvedValue({})
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('NocScheduleCard', () => {
  it('saves the daily time on blur, not on every keystroke', async () => {
    render(<NocScheduleCard />)
    const input = screen.getByLabelText('Ежедневно') as HTMLInputElement

    fireEvent.change(input, { target: { value: '09:30' } })
    expect(api.updateSettings).not.toHaveBeenCalled()

    fireEvent.blur(input)
    await waitFor(() => expect(api.updateSettings).toHaveBeenCalledWith({ noc_daily_time: '09:30' }))
    expect(api.updateSettings).toHaveBeenCalledTimes(1)
  })

  it('rolls the field back when the server rejects the save', async () => {
    api.updateSettings.mockRejectedValue(new api.ApiError('403 Forbidden'))
    render(<NocScheduleCard />)
    const input = screen.getByLabelText('Ежедневно') as HTMLInputElement

    fireEvent.change(input, { target: { value: '09:30' } })
    fireEvent.blur(input)

    await waitFor(() => expect(notif.error).toHaveBeenCalled())
    await waitFor(() => expect(input.value).toBe('11:00'))
  })

  it('does not send an unchanged value', async () => {
    render(<NocScheduleCard />)
    const input = screen.getByLabelText('Ежедневно')
    fireEvent.blur(input)
    expect(api.updateSettings).not.toHaveBeenCalled()
  })
})

describe('NocScheduleCard profile refresh', () => {
  it('keeps the saved value and reports success when the profile refresh fails', async () => {
    auth.refreshUser.mockRejectedValueOnce(new Error('500'))
    render(<NocScheduleCard />)
    const input = screen.getByLabelText('Ежедневно') as HTMLInputElement

    fireEvent.change(input, { target: { value: '09:30' } })
    fireEvent.blur(input)

    await waitFor(() => expect(notif.success).toHaveBeenCalledWith('Расписание NOC сохранено'))
    expect(notif.error).not.toHaveBeenCalled()
    expect(notif.warning).toHaveBeenCalled()
    expect(input.value).toBe('09:30')
  })
})
