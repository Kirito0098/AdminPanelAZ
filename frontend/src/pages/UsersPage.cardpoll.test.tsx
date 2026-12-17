// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import UsersPage, { nextPollDelayMs } from '@/pages/UsersPage'
import type { UserProvisioningCard } from '@/types'

const api = vi.hoisted(() => {
  class ApiError extends Error {
    status = 500
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  }
  return { ApiError, updateUser: vi.fn() }
})
const usersApi = vi.hoisted(() => {
  const noop = vi.fn()
  return {
    approveRequest: noop,
    createProvisionedUser: noop,
    createUserFromExisting: noop,
    deleteProvisionedUser: noop,
    downloadBulkNodesReport: noop,
    extendUserAccess: noop,
    getProvisioning: vi.fn(),
    resumeUser: noop,
    resetUserTrafficCounter: noop,
    downloadBulkNotifyReport: noop,
    suspendUser: noop,
  }
})

const notif = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
}))
const list = vi.hoisted(() => ({
  users: [],
  loading: false,
  filteredUsers: [],
  totalPages: 1,
  safePage: 0,
  pagedUsers: [],
  bulkTargetIds: [],
  pagedUserIds: [],
  allPageSelected: false,
  somePageSelected: false,
  listMetrics: {},
}))

vi.mock('@/api/client', () => api)
vi.mock('@/api/users', () => usersApi)
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1, role: 'admin' } }),
}))
vi.mock('@/context/FeatureModulesContext', () => ({
  useFeatureModules: () => ({ isEnabled: () => false }),
}))
vi.mock('@/context/NodeContext', () => ({ useNode: () => ({ nodes: [] }) }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
vi.mock('@/context/ProgressContext', () => ({
  useProgress: () => ({ backgroundTask: null, trackBackgroundTask: vi.fn() }),
}))
vi.mock('@/hooks/useUsersList', () => ({
  useUsersList: () => ({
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
  }),
}))

const nullComponent = vi.hoisted(() => () => null)
vi.mock('@/components/users/AccessCooldownDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/UsersFilters', () => ({ UsersFilters: nullComponent }))
vi.mock('@/components/users/UsersTable', () => ({ default: nullComponent }))
vi.mock('@/components/users/UsersCardViewSettings', () => ({ default: nullComponent }))
vi.mock('@/components/users/CreateUserDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/BulkNodesDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/BulkUsersActionDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/BulkUsersNotifyDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/SuspendUserDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/AccessRequestsDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/PresetsDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/UsersBulkBar', () => ({ default: nullComponent }))
vi.mock('@/components/users/SubscriberCard', () => ({ default: nullComponent }))
vi.mock('@/components/users/SubscriberRulesPanel', () => ({ default: nullComponent }))
vi.mock('@/components/dashboard/UnlockCodeCreateDialog', () => ({ default: nullComponent }))
vi.mock('@/components/users/UserCard', () => ({
  default: () => <div data-testid="user-card" />,
}))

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

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/users/7']}>
      <Routes>
        <Route path="/users/:userId" element={<UsersPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.useFakeTimers()
  usersApi.getProvisioning.mockReset()
  notif.error.mockClear()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('nextPollDelayMs', () => {
  it('растёт по экспоненте и упирается в предел', () => {
    expect(nextPollDelayMs(0)).toBe(1500)
    expect(nextPollDelayMs(1)).toBe(3000)
    expect(nextPollDelayMs(2)).toBe(6000)
    expect(nextPollDelayMs(20)).toBe(60_000)
  })
})

describe('Карточка абонента: опрос pending', () => {
  it('опрашивает с backoff, не сыпет тостами и прекращает после ok', async () => {
    let state = 'fail'
    let calls = 0
    usersApi.getProvisioning.mockImplementation(async () => {
      calls += 1
      if (calls === 1) return cardFor('pending')
      if (state === 'fail') throw new api.ApiError('узел недоступен')
      return cardFor(state)
    })

    renderPage()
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

    renderPage()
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
})
