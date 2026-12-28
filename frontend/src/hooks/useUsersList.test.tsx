// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useUsersList } from './useUsersList'

const api = vi.hoisted(() => {
  class ApiError extends Error {
    status = 500
    constructor(message: string) {
      super(message)
      this.name = 'ApiError'
    }
  }
  return { ApiError, getUsers: vi.fn() }
})

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))

beforeEach(() => {
  api.getUsers.mockReset()
  notif.error.mockClear()
  window.localStorage.clear()
})

const originalTimeZone = process.env.TZ

afterEach(() => {
  if (originalTimeZone === undefined) delete process.env.TZ
  else process.env.TZ = originalTimeZone
  vi.useRealTimers()
})

describe('useUsersList: ошибка загрузки списка', () => {
  it('отдаёт ошибку и снимает её после успешного повтора', async () => {
    api.getUsers.mockRejectedValueOnce(new api.ApiError('Список абонентов недоступен'))

    const { result } = renderHook(() => useUsersList())
    await waitFor(() => expect(result.current.loading).toBe(false))

    expect(result.current.loadError).toBe('Список абонентов недоступен')
    expect(result.current.users).toHaveLength(0)

    api.getUsers.mockResolvedValueOnce([{ id: 1, username: 'andrew' }])
    await act(async () => {
      await result.current.reloadUsers()
    })

    expect(result.current.loadError).toBeNull()
    expect(result.current.users).toHaveLength(1)
  })

  it('сбой повторной загрузки не стирает уже полученный список', async () => {
    api.getUsers.mockResolvedValueOnce([{ id: 1, username: 'andrew' }])

    const { result } = renderHook(() => useUsersList())
    await waitFor(() => expect(result.current.users).toHaveLength(1))

    api.getUsers.mockRejectedValueOnce(new api.ApiError('Сервер перезапускается'))
    await act(async () => {
      await result.current.reloadUsers()
    })

    expect(result.current.loadError).toBe('Сервер перезапускается')
    expect(result.current.users).toHaveLength(1)
    expect(notif.error).toHaveBeenCalledWith('Сервер перезапускается')
  })
})

describe('useUsersList: срок доступа — naive UTC', () => {
  async function flushMicrotasks() {
    await act(async () => {
      await Promise.resolve()
      await Promise.resolve()
      await Promise.resolve()
    })
  }

  it('фильтр «Истекать» и метрика считают 7 дней в UTC, а не от локальной полуночи', async () => {
    process.env.TZ = 'Asia/Tokyo'
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-17T22:00:00Z'))
    api.getUsers.mockResolvedValueOnce([
      { id: 1, username: 'andrew', access_until: '2026-12-25T00:00:00' },
    ])
    const { result } = renderHook(() => useUsersList())
    await flushMicrotasks()
    expect(result.current.users).toHaveLength(1)

    act(() => result.current.setFilter('expiring'))

    expect(result.current.filteredUsers).toHaveLength(0)
    expect(result.current.listMetrics.expiringOrExpired).toBe(0)
  })

  it('истекающий срок в ближайшие часы не считается уже истёкшим', async () => {
    process.env.TZ = 'Asia/Tokyo'
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-17T22:00:00Z'))
    api.getUsers.mockResolvedValueOnce([
      { id: 1, username: 'andrew', access_until: '2026-12-17T22:30:00' },
    ])
    const { result } = renderHook(() => useUsersList())
    await flushMicrotasks()

    act(() => result.current.setFilter('expiring'))
    expect(result.current.filteredUsers.map((u) => u.id)).toEqual([1])
    act(() => result.current.setFilter('expired'))
    expect(result.current.filteredUsers).toHaveLength(0)
  })
})

describe('useUsersList: выбор для массовых действий', () => {
  it('поиск выбор не сбрасывает, смена фильтра сбрасывает', async () => {
    api.getUsers.mockResolvedValueOnce([
      { id: 1, username: 'andrew' },
      { id: 2, username: 'boris' },
    ])
    const { result } = renderHook(() => useUsersList())
    await waitFor(() => expect(result.current.users).toHaveLength(2))

    act(() => result.current.setSelectedIds([1]))
    act(() => result.current.setSearch('boris'))
    act(() => result.current.setSearch(''))
    expect(result.current.selectedIds).toEqual([1])

    act(() => result.current.setFilter('expired'))
    expect(result.current.selectedIds).toEqual([])
  })
})
