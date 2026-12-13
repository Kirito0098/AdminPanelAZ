// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import UsersPage from '@/pages/UsersPage'
import type { User } from '@/types'

const api = vi.hoisted(() => {
  class ApiError extends Error {
    status = 500
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  }
  return {
    ApiError,
    getUsers: vi.fn(),
    getBackgroundTask: vi.fn(),
    updateUser: vi.fn(),
  }
})

const usersApi = vi.hoisted(() => ({
  approveRequest: vi.fn(),
  createProvisionedUser: vi.fn(),
  createUserFromExisting: vi.fn(),
  deleteProvisionedUser: vi.fn(async () => ({})),
  downloadBulkNodesReport: vi.fn(),
  extendUserAccess: vi.fn(async () => ({})),
  getProvisioning: vi.fn(),
  resumeUser: vi.fn(),
  resetUserTrafficCounter: vi.fn(async () => ({})),
  downloadBulkNotifyReport: vi.fn(),
  suspendUser: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/api/users', () => usersApi)
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1, role: 'admin' } }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ nodes: [] }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ backgroundTask: null, trackBackgroundTask: vi.fn() }),
}))

const nullComponent = vi.hoisted(() => () => null)
vi.mock('@/components/users/AccessCooldownDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/AccessRequestsDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/PresetsDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/BulkNodesDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/BulkUsersActionDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/BulkUsersNotifyDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/CreateUserDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/UsersTable', () => ({ default: nullComponent }))
vi.mock('@/components/users/SubscriberRulesPanel', () => ({ default: nullComponent }))
vi.mock('@/components/dashboard/UnlockCodeCreateDialog', () => ({ default: nullComponent }))

const user = {
  id: 1,
  username: 'andrew',
  role: 'user',
  is_active: true,
  provision_state: 'ok',
  plan_protocols: [],
  plan_config_count: 1,
  client_base_name: 'andrew',
  access_until: null,
  telegram_id: null,
  note: null,
  online: false,
  last_seen_at: null,
  suspended_at: null,
  traffic_limit_bytes: 1000,
  traffic_consumed_bytes: 0,
  traffic_limit_blocked: false,
} as unknown as User

beforeEach(() => {
  window.localStorage.clear()
  api.getUsers.mockReset()
  api.getUsers.mockResolvedValue([user])
  usersApi.deleteProvisionedUser.mockClear()
  usersApi.resetUserTrafficCounter.mockClear()
})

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

describe('UsersPage: деструктив из списка подтверждается диалогом панели', () => {
  it('удаление спрашивает последствие и удаляет только после подтверждения', async () => {
    renderPage()

    expect(await screen.findByText('Всем в фильтре: 1')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Удалить andrew' }))

    expect(screen.getByText('Удалить пользователя «andrew»?')).toBeTruthy()
    expect(screen.getByText(/без возможности восстановления/)).toBeTruthy()
    expect(usersApi.deleteProvisionedUser).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Удалить' }))

    await waitFor(() => expect(usersApi.deleteProvisionedUser).toHaveBeenCalledWith(1, true))
  })

  it('сброс трафика называет последствие, «Отмена» ничего не сбрасывает', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: 'Сбросить счётчик трафика andrew' }))

    expect(screen.getByText('Сбросить счётчик трафика «andrew»?')).toBeTruthy()
    expect(screen.getByText(/блок по лимиту трафика снимется/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Отмена' }))

    expect(usersApi.resetUserTrafficCounter).not.toHaveBeenCalled()
  })
})
