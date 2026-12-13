// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UsersPage from '@/pages/UsersPage'

const api = vi.hoisted(() => {
  class ApiError extends Error {
    status = 502
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  }
  return {
    ApiError,
    getUsers: vi.fn(async () => []),
    getBackgroundTask: vi.fn(),
    updateUser: vi.fn(),
  }
})
const notif = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn() }))

vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1, role: 'admin' } }),
}))
vi.mock('@/api/client', () => api)
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => false }),
}))
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ nodes: [] }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ backgroundTask: null, trackBackgroundTask: vi.fn() }),
}))

afterEach(cleanup)

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/users']}>
      <Routes>
        <Route path="/users" element={<UsersPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('UsersPage: ошибка загрузки списка абонентов', () => {
  it('показывает ошибку с «Повторить», а не пустое состояние «Пока нет абонентов»', async () => {
    api.getUsers.mockRejectedValueOnce(new api.ApiError('Список абонентов недоступен'))

    renderPage()

    expect(await screen.findByText('Не удалось загрузить абонентов')).toBeTruthy()
    expect(screen.getByText('Список абонентов недоступен')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Пока нет абонентов')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Создать первого пользователя' })).toBeNull()
  })
})
