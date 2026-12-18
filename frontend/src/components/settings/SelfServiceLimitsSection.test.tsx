// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SelfServiceLimitsSection from './SelfServiceLimitsSection'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getSelfServiceLimits: vi.fn<() => Promise<unknown>>(),
  updateSelfServiceLimits: vi.fn(),
}))

vi.mock('@/api/client', () => api)
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('SelfServiceLimitsSection: ошибка загрузки', () => {
  it('не оставляет вечный спиннер — показывает ошибку и «Повторить»', async () => {
    api.getSelfServiceLimits.mockRejectedValueOnce(new api.ApiError('Лимиты недоступны', 500))

    render(<SelfServiceLimitsSection />)

    expect(await screen.findByText('Не удалось загрузить лимиты')).toBeTruthy()
    expect(screen.getByText('Лимиты недоступны')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Загрузка лимитов...')).toBeNull()
  })

  it('«Повторить» заполняет форму значениями сервера', async () => {
    api.getSelfServiceLimits
      .mockRejectedValueOnce(new api.ApiError('Лимиты недоступны', 500))
      .mockResolvedValueOnce({
        quota_default: 5,
        create_rate_max: 3,
        create_rate_window_seconds: 600,
        require_password_change: false,
      })

    render(<SelfServiceLimitsSection />)

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    const quota = (await screen.findByLabelText('Квота конфигов по умолчанию')) as HTMLInputElement
    expect(quota.value).toBe('5')
    expect(api.getSelfServiceLimits).toHaveBeenCalledTimes(2)
  })
})
