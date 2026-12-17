// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import SettingsPage from './SettingsPage'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status = 500
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  changePassword: vi.fn(),
  createUser: vi.fn(),
  getSettings: vi.fn(async () => ({})),
  getUsers: vi.fn(async () => [
    { id: 1, username: 'root', role: 'admin', is_active: true, panel_login_enabled: true },
    { id: 2, username: 'second', role: 'user', is_active: true, panel_login_enabled: true },
  ]),
}))

const usersApi = vi.hoisted(() => ({
  deleteProvisionedUser: vi.fn(async () => ({
    message: 'Пользователь и его конфиги на серверах удалены',
  })),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/api/users', () => usersApi)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: 'admin' } }) }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({
    isEnabled: () => true,
    isSettingsTabEnabled: () => true,
    isPathEnabled: () => true,
  }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: null, loading: false, nodes: [] }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ startGlobal: vi.fn(), doneGlobal: vi.fn() }),
}))
vi.mock('@/context/ThemeContext', () => ({
  useTheme: () => ({ theme: 'dark', setTheme: vi.fn() }),
}))

vi.mock('@/components/settings/UsersTab', () => ({
  default: ({ onDeleteUser }: { onDeleteUser: (id: number, name: string) => void }) => (
    <button type="button" onClick={() => onDeleteUser(2, 'second')}>
      Удалить second
    </button>
  ),
}))

vi.mock('@/components/settings/BackupTab', () => ({ default: () => null }))
vi.mock('@/components/settings/BellNotifyMatrix', () => ({ default: () => null }))
vi.mock('@/components/settings/ConfigDeliveryTab', () => ({ default: () => null }))
vi.mock('@/components/settings/FeatureTogglesTab', () => ({ default: () => null }))
vi.mock('@/components/settings/MaintenanceTab', () => ({ default: () => null }))
vi.mock('@/components/settings/MonitoringTab', () => ({ default: () => null }))
vi.mock('@/components/settings/PersonalTab', () => ({ default: () => null }))
vi.mock('@/components/settings/SecurityTab', () => ({ default: () => null }))
vi.mock('@/components/settings/PanelOpsTab', () => ({ default: () => null }))
vi.mock('@/components/settings/DiagnosticsTabs', () => ({ default: () => null }))
vi.mock('@/components/settings/SupportTab', () => ({ default: () => null }))
vi.mock('@/components/settings/UpdatesTab', () => ({ default: () => null }))
vi.mock('@/components/settings/VpnNetworkTab', () => ({ default: () => null }))

beforeEach(() => {
  usersApi.deleteProvisionedUser.mockClear()
  notif.success.mockClear()
  notif.error.mockClear()
})

afterEach(cleanup)

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/settings/users']}>
      <Routes>
        <Route path="/settings/:section" element={<SettingsPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('SettingsPage: удаление пользователя панели', () => {
  it('предупреждает о VPN-конфигах и показывает сообщение сервера', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: 'Удалить second' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/VPN-конфиги/)).toBeTruthy()
    expect(within(dialog).getByText(/на серверах/)).toBeTruthy()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Удалить' }))

    await waitFor(() => expect(usersApi.deleteProvisionedUser).toHaveBeenCalledWith(2))
    await waitFor(() =>
      expect(notif.success).toHaveBeenCalledWith(
        'Пользователь и его конфиги на серверах удалены',
      ),
    )
  })
})
