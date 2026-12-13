// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UsersPage from '@/pages/UsersPage'

const auth = vi.hoisted(() => ({ role: 'user' }))
const api = vi.hoisted(() => ({ getUsers: vi.fn(async () => []) }))

vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1, role: auth.role } }),
}))
vi.mock('@/api/client', () => ({
  ApiError: class ApiError extends Error {},
  getUsers: api.getUsers,
  getBackgroundTask: vi.fn(),
  updateUser: vi.fn(),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ nodes: [] }) }))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn() }),
}))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ backgroundTask: null, trackBackgroundTask: vi.fn() }),
}))

afterEach(cleanup)

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/users']}>
      <Routes>
        <Route path="/users" element={<UsersPage />} />
        <Route path="/" element={<div>home</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('UsersPage: роль', () => {
  it('не-администратор уходит с /users и не тянет список абонентов', async () => {
    renderPage()

    expect(await screen.findByText('home')).toBeTruthy()
    expect(api.getUsers).not.toHaveBeenCalled()
  })
})
