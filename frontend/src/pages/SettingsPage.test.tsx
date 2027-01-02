// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { createMemoryRouter, MemoryRouter, Route, RouterProvider, Routes } from 'react-router-dom'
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
  getAdminNotifySettings: vi.fn(async () => ({
    bot_token_set: true,
    notify_enabled: true,
    recipient_user_ids: [2],
    events: [{ key: 'high_cpu', enabled: false }],
  })),
  getAlertRules: vi.fn(async () => []),
  getMonitorSettings: vi.fn(async () => ({ cpu_threshold: 80, ram_threshold: 85, cooldown_minutes: 15 })),
  previewDeliveryPolicy: vi.fn(async () => ({ reason: null, recipients: 1 })),
  getSettings: vi.fn(async () => ({})),
  getUsers: vi.fn(async () => [
    { id: 1, username: 'root', role: 'admin', is_active: true, panel_login_enabled: true },
    { id: 2, username: 'second', role: 'user', is_active: true, panel_login_enabled: true },
  ]),
}))

const usersApi = vi.hoisted(() => ({
  previewUserDelete: vi.fn(async () => ({revision:'abc',remove:2,transfer:0,nodes:1,planned:0})),
  deleteProvisionedUser: vi.fn(async () => ({
    message: 'Пользователь и его конфиги на серверах удалены',
  })),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
const trackBackgroundTask = vi.hoisted(() => vi.fn())

vi.mock('@/api/client', () => ({ ...api, ...usersApi }))
vi.mock('@/api/notifications', () => ({
  fetchBellNotifyAdmins: vi.fn(async () => []),
  fetchNotifications: vi.fn(async () => ({ items: [] })),
}))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: 'admin' } }) }))
vi.mock('@/context/FeatureModulesContext', () => {
  const enabled = () => true
  return { useFeatureModules: () => ({ isEnabled: enabled, isSettingsTabEnabled: enabled }) }
})
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({ activeNode: null, loading: false, nodes: [] }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ startGlobal: vi.fn(), doneGlobal: vi.fn(), trackBackgroundTask }),
}))
vi.mock('@/context/ThemeContext', () => ({
  useTheme: () => ({ theme: 'dark', setTheme: vi.fn() }),
}))

vi.mock('@/components/settings/UsersTab', () => ({
  default: ({ onDeleteUser }: { onDeleteUser: (id: number, name: string) => void }) => (
    <>
      <button type="button" onClick={() => onDeleteUser(2, 'second')}>Удалить second</button>
      <button type="button" onClick={() => onDeleteUser(3, 'third')}>Удалить third</button>
    </>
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

function renderPage(section = 'users') {
  return render(
    <MemoryRouter initialEntries={[`/settings/${section}`]}>
      <Routes>
        <Route path="/settings/:section" element={<SettingsPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('SettingsPage: удаление пользователя панели', () => {
  it('ответ предыдущей операции не закрывает новое подтверждение после возврата', async () => {
    let finish!: (value: { message: string }) => void
    usersApi.deleteProvisionedUser.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
    const router = createMemoryRouter(
      [{ path: '/settings/:section', element: <SettingsPage /> }],
      { initialEntries: ['/settings/security', '/settings/users'] },
    )
    render(<RouterProvider router={router} />)
    fireEvent.click(await screen.findByText('Удалить second'))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Удалить' }))
    await act(async () => { await router.navigate(-1) })
    await act(async () => { await router.navigate(1) })
    fireEvent.click(await screen.findByText('Удалить third'))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('third')).toBeTruthy()
    await act(async () => { finish({ message: 'done' }) })
    expect(screen.getByRole('dialog')).toBe(dialog)
    expect(usersApi.deleteProvisionedUser).toHaveBeenCalledTimes(1)
  })

  it('передаёт профили при явном выборе вместо удаления', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Удалить second' }))
    const dialog = within(await screen.findByRole('dialog'))
    fireEvent.click(dialog.getByRole('checkbox'))
    fireEvent.click(dialog.getByRole('button', { name: 'Удалить' }))
    await waitFor(() => expect(usersApi.deleteProvisionedUser).toHaveBeenCalledWith(2, false, 'abc'))
  })

  it('не предлагает передачу по плану и отслеживает фоновую очистку', async () => {
    usersApi.previewUserDelete.mockResolvedValueOnce({ revision: 'plan', remove: 1, transfer: 1, nodes: 1, planned: 1 })
    const queued = { message: 'queued', task_id: 'cleanup-2' }
    usersApi.deleteProvisionedUser.mockResolvedValueOnce(queued)
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Удалить second' }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(dialog.queryByRole('checkbox')).toBeNull()
    fireEvent.click(dialog.getByRole('button', { name: 'Удалить' }))
    await waitFor(() => expect(trackBackgroundTask).toHaveBeenCalledWith('cleanup-2', expect.any(Object)))
    expect(usersApi.deleteProvisionedUser).toHaveBeenCalledWith(2, true, 'plan')
  })

  it('предупреждает о VPN-конфигах и показывает сообщение сервера', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: 'Удалить second' }))
    const dialog = await screen.findByRole('dialog')
    expect(usersApi.deleteProvisionedUser).not.toHaveBeenCalled()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Удалить' }))

    await waitFor(() => expect(usersApi.deleteProvisionedUser).toHaveBeenCalledWith(2,true,'abc'))
    await waitFor(() =>
      expect(notif.success).toHaveBeenCalledWith(
        'Пользователь и его конфиги на серверах удалены',
      ),
    )
  })
})

describe('SettingsPage: проверка доставки', () => {
  it('показывает группового получателя, когда текущий администратор не подписан', async () => {
    renderPage('monitoring')
    fireEvent.click(await screen.findByRole('button', { name: 'Проверить доставку' }))

    const dialog = within(await screen.findByRole('dialog'))
    const channel = (await dialog.findByText('Telegram')).parentElement
    await waitFor(() => expect(channel?.textContent).toMatch(/\b1$/))
  })
})
