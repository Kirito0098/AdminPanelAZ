// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import UsersPage from '@/pages/UsersPage'
import type { User, UserProvisioningCard } from '@/types'

const api = vi.hoisted(() => {
  class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  }
  return { ApiError, getUsers: vi.fn(), getBackgroundTask: vi.fn(), updateUser: vi.fn() }
})

const usersApi = vi.hoisted(() => ({
  previewUserDelete: vi.fn(async () => ({revision:'abc',remove:2,transfer:0,nodes:1,planned:0})),
  approveRequest: vi.fn(),
  createProvisionedUser: vi.fn(),
  createUserFromExisting: vi.fn(),
  deleteProvisionedUser: vi.fn(),
  downloadBulkNodesReport: vi.fn(),
  extendUserAccess: vi.fn(),
  getProvisioning: vi.fn(),
  resumeUser: vi.fn(),
  resetUserTrafficCounter: vi.fn(),
  downloadBulkNotifyReport: vi.fn(),
  suspendUser: vi.fn(),
}))

const auth = vi.hoisted(() => ({ role: 'admin' }))
const featureModules = vi.hoisted(() => ({ enabled: true }))
const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))
const uiMocks = vi.hoisted(() => ({ list: false }))
const listMode = vi.hoisted(() => ({ active: false }))
const list = vi.hoisted(() => ({
  users: [] as unknown[],
  loading: false,
  filteredUsers: [] as unknown[],
  totalPages: 1,
  safePage: 0,
  pagedUsers: [] as unknown[],
  selectedIds: [] as number[],
  pagedUserIds: [] as unknown[],
  allPageSelected: false,
  somePageSelected: false,
  listMetrics: {} as Record<string, unknown>,
}))

vi.mock('@/api/client', () => api)
vi.mock('@/api/users', () => usersApi)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: auth.role } }) }))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => featureModules.enabled }),
}))
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ nodes: [] }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ trackBackgroundTask: vi.fn() }),
  useBackgroundTaskState: () => ({ backgroundTask: null, backgroundTaskPolling: false }),
}))
vi.mock('@/hooks/useUsersList', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/hooks/useUsersList')>()
  return {
    useUsersList: function useUsersListMock(...args: Parameters<typeof actual.useUsersList>) {
      const real = actual.useUsersList(...args)
      if (!listMode.active) return real
      return {
        ...list,
        search: '',
        filter: 'all',
        stale: null,
        sortKey: 'username',
        sortDir: 'asc',
        pageSize: 25,
        setUsers: vi.fn(),
        reloadUsers: vi.fn(),
        setFilter: vi.fn(),
        setSearch: vi.fn(),
        setStale: vi.fn(),
        setSortKey: vi.fn(),
        setSortDir: vi.fn(),
        setPage: vi.fn(),
        setPageSize: vi.fn(),
        setSelectedIds: vi.fn(),
      } as unknown as ReturnType<typeof actual.useUsersList>
    },
  }
})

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
vi.mock('@/components/users/UserCard', () => ({
  default: ({ onRefresh }: { onRefresh: () => void }) => (
    <div data-testid="user-card">
      <input aria-label="draft" />
      <button type="button" onClick={onRefresh}>
        refresh
      </button>
    </div>
  ),
}))
vi.mock('@/components/users/SubscriberCard', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/components/users/SubscriberCard')>()
  return {
    default: (props: Parameters<typeof actual.default>[0]) =>
      uiMocks.list ? null : actual.default(props),
  }
})
vi.mock('@/components/users/UsersBulkBar', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/components/users/UsersBulkBar')>()
  return {
    default: (props: Parameters<typeof actual.default>[0]) =>
      uiMocks.list ? null : actual.default(props),
  }
})
vi.mock('@/components/users/UsersFilters', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/components/users/UsersFilters')>()
  return {
    ...actual,
    UsersFilters: (props: Parameters<typeof actual.UsersFilters>[0]) =>
      uiMocks.list ? null : actual.UsersFilters(props),
  }
})
vi.mock('@/components/users/UsersCardViewSettings', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/components/users/UsersCardViewSettings')>()
  return {
    default: (props: Parameters<typeof actual.default>[0]) =>
      uiMocks.list ? null : actual.default(props),
  }
})
vi.mock('@/components/users/SuspendUserDialog', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/components/users/SuspendUserDialog')>()
  return {
    default: (props: Parameters<typeof actual.default>[0]) =>
      uiMocks.list ? null : actual.default(props),
  }
})

vi.stubGlobal(
  'matchMedia',
  (query: string): MediaQueryList =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList,
)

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

function cardFor(state: string, taskStatus: string | null = 'running'): UserProvisioningCard {
  return {
    user: { provision_state: state },
    last_task: taskStatus
      ? {
          task_id: 'task-1',
          task_type: 'user_provision',
          status: taskStatus,
          message: '',
          progress_percent: 0,
          progress_stage: '',
        }
      : null,
  } as unknown as UserProvisioningCard
}

function renderPage(path = '/users') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/users" element={<UsersPage />} />
        <Route path="/users/:userId" element={<UsersPage />} />
        <Route path="/" element={<div>home</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  window.localStorage.clear()
  auth.role = 'admin'
  featureModules.enabled = true
  uiMocks.list = false
  listMode.active = false
  api.getUsers.mockReset().mockResolvedValue([])
  api.getBackgroundTask.mockReset()
  api.updateUser.mockReset()
  usersApi.approveRequest.mockReset()
  usersApi.createProvisionedUser.mockReset()
  usersApi.createUserFromExisting.mockReset()
  usersApi.deleteProvisionedUser.mockReset().mockResolvedValue({})
  usersApi.downloadBulkNodesReport.mockReset()
  usersApi.extendUserAccess.mockReset()
  usersApi.getProvisioning.mockReset()
  usersApi.resumeUser.mockReset()
  usersApi.resetUserTrafficCounter.mockReset().mockResolvedValue({})
  usersApi.downloadBulkNotifyReport.mockReset()
  usersApi.suspendUser.mockReset()
  notif.success.mockReset()
  notif.error.mockReset()
  notif.warning.mockReset()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('UsersPage: роль', () => {
  it('не-администратор уходит с /users и не тянет список абонентов', async () => {
    auth.role = 'user'
    renderPage()

    expect(await screen.findByText('home')).toBeTruthy()
    expect(api.getUsers).not.toHaveBeenCalled()
  })
})

describe('UsersPage: ошибка загрузки списка абонентов', () => {
  it('показывает ошибку с «Повторить», а не пустое состояние «Пока нет абонентов»', async () => {
    featureModules.enabled = false
    api.getUsers.mockRejectedValueOnce(new api.ApiError('Список абонентов недоступен'))

    renderPage()

    expect(await screen.findByText('Список абонентов недоступен')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeTruthy()
    expect(screen.queryByText('Пока нет абонентов')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Создать первого пользователя' })).toBeNull()
  })
})

describe('UsersPage: деструктив из списка подтверждается диалогом панели', () => {
  beforeEach(() => {
    api.getUsers.mockResolvedValue([user])
  })

  it('удаление спрашивает последствие и удаляет только после подтверждения', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: 'Вид карточками' }))
    fireEvent.keyDown(await screen.findByRole('button', { name: 'Действия andrew' }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Удалить' }))

    const dialog = await screen.findByRole('dialog')
    expect(usersApi.deleteProvisionedUser).not.toHaveBeenCalled()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Удалить' }))

    await waitFor(() => expect(usersApi.deleteProvisionedUser).toHaveBeenCalledWith(1, true,'abc'))
  })

  it('сброс трафика называет последствие, «Отмена» ничего не сбрасывает', async () => {
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: 'Вид карточками' }))
    fireEvent.keyDown(await screen.findByRole('button', { name: 'Действия andrew' }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Сбросить трафик' }))
    const dialog = await screen.findByRole('dialog')
    expect(usersApi.resetUserTrafficCounter).not.toHaveBeenCalled()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Отмена' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(usersApi.resetUserTrafficCounter).not.toHaveBeenCalled()
  })
})

describe('Карточка абонента: опрос pending', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    uiMocks.list = true
    listMode.active = true
    featureModules.enabled = false
  })

  it('опрашивает с backoff, не сыпет тостами и прекращает после ok', async () => {
    let state = 'fail'
    let calls = 0
    usersApi.getProvisioning.mockImplementation(async () => {
      calls += 1
      if (calls === 1) return cardFor('pending')
      if (state === 'fail') throw new api.ApiError('узел недоступен')
      return cardFor(state)
    })

    renderPage('/users/7')
    for (let i = 0; i < 5; i += 1) {
      await act(async () => {
        await Promise.resolve()
      })
    }
    expect(screen.getByTestId('user-card')).toBeTruthy()
    expect(usersApi.getProvisioning).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })

    expect(usersApi.getProvisioning.mock.calls.length).toBeLessThanOrEqual(3)
    expect(notif.error).not.toHaveBeenCalled()
    expect(screen.getByText('узел недоступен')).toBeTruthy()

    state = 'ok'
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000)
    })
    const callsAfterOk = usersApi.getProvisioning.mock.calls.length

    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000)
    })
    expect(usersApi.getProvisioning.mock.calls.length).toBe(callsAfterOk)
  })

  it('не опрашивает pending без активной задачи провижининга', async () => {
    usersApi.getProvisioning.mockResolvedValue(cardFor('pending', null))

    renderPage('/users/7')
    for (let i = 0; i < 5; i += 1) {
      await act(async () => {
        await Promise.resolve()
      })
    }
    expect(usersApi.getProvisioning).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(120_000)
    })

    expect(usersApi.getProvisioning).toHaveBeenCalledTimes(1)
  })

  it('действие в карточке перечитывает её, не стирая набранное', async () => {
    usersApi.getProvisioning.mockResolvedValue(cardFor('ok'))
    renderPage('/users/7')
    const settle = async () => {
      for (let i = 0; i < 5; i += 1) await act(async () => Promise.resolve())
    }
    await settle()
    fireEvent.change(screen.getByLabelText('draft'), { target: { value: 'заметка' } })

    fireEvent.click(screen.getByRole('button', { name: 'refresh' }))
    await settle()

    expect(usersApi.getProvisioning).toHaveBeenCalledTimes(2)
    expect((screen.getByLabelText('draft') as HTMLInputElement).value).toBe('заметка')
  })
})
