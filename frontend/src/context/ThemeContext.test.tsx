// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ThemeProvider, useTheme } from './ThemeContext'

const auth = vi.hoisted(() => ({
  user: null as null | { id: number; theme: string },
  refreshUser: vi.fn(),
}))

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  updateSettings: vi.fn(),
}))

const notif = vi.hoisted(() => ({ error: vi.fn() }))

vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: auth.user, refreshUser: auth.refreshUser }),
}))
vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

function Consumer() {
  const { theme, setTheme } = useTheme()
  return (
    <div>
      <span data-testid="theme">{theme}</span>
      <button type="button" onClick={() => void setTheme('light')}>
        light
      </button>
    </div>
  )
}

function renderProvider() {
  return render(
    <ThemeProvider>
      <Consumer />
    </ThemeProvider>,
  )
}

beforeEach(() => {
  localStorage.setItem('theme', 'dark')
  document.documentElement.classList.add('dark')
  auth.user = { id: 1, theme: 'dark' }
  auth.refreshUser.mockReset()
  auth.refreshUser.mockImplementation(async () => {})
  api.updateSettings.mockReset()
  api.updateSettings.mockResolvedValue({})
  notif.error.mockReset()
})

afterEach(cleanup)

describe('ThemeContext: единственный источник истины', () => {
  it('принимает тему из профиля после загрузки пользователя', async () => {
    auth.user = { id: 1, theme: 'light' }

    renderProvider()

    await waitFor(() => expect(screen.getByTestId('theme').textContent).toBe('light'))
    expect(document.documentElement.classList.contains('dark')).toBe(false)
  })

  it('сохранение в профиле пишет на сервер и применяет тему', async () => {
    renderProvider()

    fireEvent.click(screen.getByRole('button', { name: 'light' }))

    await waitFor(() => expect(api.updateSettings).toHaveBeenCalledWith({ theme: 'light' }))
    expect(auth.refreshUser).toHaveBeenCalled()
    expect(screen.getByTestId('theme').textContent).toBe('light')
    expect(document.documentElement.classList.contains('dark')).toBe(false)
  })

  it('ошибка сохранения откатывает тему и сообщает об этом', async () => {
    api.updateSettings.mockRejectedValue(new api.ApiError('Сервер недоступен'))

    renderProvider()
    fireEvent.click(screen.getByRole('button', { name: 'light' }))

    await waitFor(() => expect(notif.error).toHaveBeenCalledWith('Сервер недоступен'))
    expect(screen.getByTestId('theme').textContent).toBe('dark')
    expect(document.documentElement.classList.contains('dark')).toBe(true)
  })
})
