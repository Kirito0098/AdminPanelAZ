// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MonitorSettingsCard from './MonitorSettingsCard'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getMonitorSettings: vi.fn(),
  updateMonitorSettings: vi.fn(),
}))

const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => notif,
}))

const loadedSettings = {
  cpu_threshold: 80,
  ram_threshold: 85,
  interval_seconds: 120,
  cooldown_minutes: 15,
  sustained_seconds: 60,
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('MonitorSettingsCard load failure', () => {
  it('does not present default thresholds as current values after a failed load', async () => {
    api.getMonitorSettings.mockRejectedValueOnce(new api.ApiError('Сервис недоступен'))
    render(<MonitorSettingsCard />)

    expect(await screen.findByText('Сервис недоступен')).toBeTruthy()
    expect(screen.queryByLabelText('Как часто проверять, сек')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Сохранить' })).toBeNull()

    api.getMonitorSettings.mockResolvedValueOnce(loadedSettings)
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))

    const interval = (await screen.findByLabelText('Как часто проверять, сек')) as HTMLInputElement
    expect(interval.value).toBe('120')
    expect((screen.getByLabelText('Пауза повтора, мин') as HTMLInputElement).value).toBe('15')
  })
})

describe('MonitorSettingsCard sustained hint', () => {
  it('explains that the sustained window is not shorter than the polling interval', async () => {
    api.getMonitorSettings.mockResolvedValueOnce({
      ...loadedSettings,
      interval_seconds: 300,
      sustained_seconds: 60,
    })
    render(<MonitorSettingsCard />)

    expect(await screen.findByText(/удержание считается не менее 5 мин/)).toBeTruthy()
  })

  it('does not promise several samples when sustained is zero', async () => {
    api.getMonitorSettings.mockResolvedValueOnce({ ...loadedSettings, sustained_seconds: 0 })
    render(<MonitorSettingsCard />)

    expect(await screen.findByText(/0 — сразу после превышения/)).toBeTruthy()
    expect(screen.queryByText(/несколько замеров подряд/i)).toBeNull()
  })
})

describe('MonitorSettingsCard selection state', () => {
  it('announces the selected preset in each group', async () => {
    api.getMonitorSettings.mockResolvedValueOnce(loadedSettings)
    render(<MonitorSettingsCard />)

    const cpuGroup = await screen.findByRole('group', { name: 'Пресеты: Процессор (CPU)' })
    expect(within(cpuGroup).getByRole('button', { name: '80%' }).getAttribute('aria-pressed')).toBe('true')
    expect(within(cpuGroup).getByRole('button', { name: '90%' }).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByRole('group', { name: 'Пресеты: Пауза повтора, мин' })).toBeTruthy()
  })
})
