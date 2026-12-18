// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UserGraceSection from './UserGraceSection'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getUserGraceSettings: vi.fn<() => Promise<unknown>>(),
  updateUserGraceSettings: vi.fn(),
}))

vi.mock('@/api/client', () => api)
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('UserGraceSection: ошибка загрузки', () => {
  it('не оставляет вечный спиннер — показывает ошибку и «Повторить»', async () => {
    api.getUserGraceSettings.mockRejectedValueOnce(new api.ApiError('Срок недоступен', 500))

    render(<UserGraceSection />)

    expect(await screen.findByText('Не удалось загрузить срок удержания')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Загрузка срока удержания...')).toBeNull()
  })

  it('«Повторить» показывает сохранённое значение', async () => {
    api.getUserGraceSettings
      .mockRejectedValueOnce(new api.ApiError('Срок недоступен', 500))
      .mockResolvedValueOnce({ grace_months: 3, allowed_months: [0, 1, 2, 3, 6, 12] })

    render(<UserGraceSection />)

    fireEvent.click(await screen.findByRole('button', { name: 'Повторить' }))

    const select = (await screen.findByLabelText(
      'Удержание конфигов после истечения доступа',
    )) as HTMLSelectElement
    expect(select.value).toBe('3')
    expect(api.getUserGraceSettings).toHaveBeenCalledTimes(2)
  })
})
