// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UsersTab from './UsersTab'
import type { User } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  },
  getActiveWebSessions: vi.fn(async () => []),
  updateUser: vi.fn(),
  getSelfServiceLimits: vi.fn(async () => ({ require_password_change: false })),
  updateSelfServiceLimits: vi.fn(),
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => true }),
}))

function panelUser(id: number, username: string): User {
  return {
    id,
    username,
    role: 'admin',
    is_active: true,
    panel_login_enabled: true,
    telegram_id: null,
  } as unknown as User
}

const self = panelUser(1, 'root')
const other = panelUser(2, 'second')

function renderTab() {
  return render(
    <MemoryRouter>
      <UsersTab
        users={[self, other]}
        currentUserId={1}
        newUsername=""
        newPassword=""
        newRole="user"
        onNewUsernameChange={vi.fn()}
        onNewPasswordChange={vi.fn()}
        onNewRoleChange={vi.fn()}
        onCreateUser={vi.fn()}
        onDeleteUser={vi.fn()}
      />
    </MemoryRouter>,
  )
}

afterEach(cleanup)

vi.stubGlobal('matchMedia', (query: string) => ({
  matches: true,
  media: query,
  addEventListener: () => {},
  removeEventListener: () => {},
}))

describe('UsersTab: активность своей учётной записи', () => {
  it('тумблер «Активность» заблокирован для своей записи', async () => {
    renderTab()

    fireEvent.click(screen.getByRole('button', { name: 'Изменить root' }))

    const dialog = await screen.findByRole('dialog')
    const toggle = await within(dialog).findByLabelText('Активность')
    expect((toggle as HTMLButtonElement).disabled).toBe(true)
    expect((dialog.querySelector('#editPanelLogin') as HTMLButtonElement).disabled).toBe(true)
  })

  it('у чужой записи тумблер «Активность» доступен', async () => {
    renderTab()

    fireEvent.click(screen.getByRole('button', { name: 'Изменить second' }))

    const dialog = await screen.findByRole('dialog')
    const toggle = await within(dialog).findByLabelText('Активность')
    expect((toggle as HTMLButtonElement).disabled).toBe(false)
    expect((dialog.querySelector('#editPanelLogin') as HTMLButtonElement).disabled).toBe(false)
  })
})
