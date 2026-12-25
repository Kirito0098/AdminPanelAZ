// @vitest-environment jsdom
import { useEffect, type ReactNode } from 'react'
import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { NotificationCounts, NotificationItem } from '@/api/notifications'
import { NotificationCenterProvider, useNotificationCenter, usePendingRequestsCount } from './NotificationCenterContext'

const mocks = vi.hoisted(() => ({
  fetchNotifications: vi.fn(),
  markNotificationsRead: vi.fn(),
  openNotificationsStream: vi.fn(),
  setNotificationState: vi.fn(),
  info: vi.fn(),
  error: vi.fn(),
  user: { id: 1, role: 'admin' } as { id: number; role: string } | null,
}))

vi.mock('@/api/notifications', () => ({
  fetchNotifications: mocks.fetchNotifications,
  markNotificationsRead: mocks.markNotificationsRead,
  openNotificationsStream: mocks.openNotificationsStream,
  setNotificationState: mocks.setNotificationState,
}))
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: mocks.user }) }))
vi.mock('@/context/NotificationContext', () => ({
  useNotifications: () => ({ info: mocks.info, error: mocks.error }),
}))

interface StreamCall {
  onUpdate: (data: unknown) => void
  options: { onOpen?: () => void; onError?: () => void }
  close: ReturnType<typeof vi.fn>
  reconnect: ReturnType<typeof vi.fn>
}

let streams: StreamCall[] = []

function emptyCounts(unread = 0): NotificationCounts {
  return { unread, attention: 0, snoozed: 0, hidden: 0, by_category: {} }
}

function makeItem(id: number, patch: Partial<NotificationItem> = {}): NotificationItem {
  return {
    id,
    category: 'nodes',
    level: 'info',
    event_type: 'node_offline',
    title: `Item ${id}`,
    message: '',
    created_at: '2026-12-16T10:00:00Z',
    action_payload: null,
    details: [],
    state: { read: false, hidden: false, snoozed_until: null },
    ...patch,
  }
}

interface ListResponse {
  items: NotificationItem[]
  unread_count: number
  pending_requests_count: number
  counts: NotificationCounts
}

function response(items: NotificationItem[] = [], patch: Partial<ListResponse> = {}): ListResponse {
  return {
    items,
    unread_count: 0,
    pending_requests_count: 0,
    counts: emptyCounts(),
    ...patch,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const wrapper = ({ children }: { children: ReactNode }) => (
  <NotificationCenterProvider>{children}</NotificationCenterProvider>
)

async function flush() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

async function flushFake() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0)
    await Promise.resolve()
  })
}

/** Лента на экране, как на вкладке «Уведомления». */
function useCenterWithFeed() {
  const center = useNotificationCenter()
  const { openFeed } = center
  useEffect(() => openFeed(), [openFeed])
  return center
}

function useCenter() {
  return renderHook(useCenterWithFeed, { wrapper })
}

beforeEach(() => {
  localStorage.clear()
  mocks.user = { id: 1, role: 'admin' }
  mocks.info.mockReset()
  mocks.error.mockReset()
  mocks.markNotificationsRead.mockReset()
  mocks.markNotificationsRead.mockResolvedValue({ ok: true })
  mocks.setNotificationState.mockReset()
  mocks.setNotificationState.mockResolvedValue({
    state: { read: false, hidden: false, snoozed_until: null },
  })
  mocks.fetchNotifications.mockReset()
  mocks.fetchNotifications.mockImplementation(async () => response())
  streams = []
  mocks.openNotificationsStream.mockReset()
  mocks.openNotificationsStream.mockImplementation(
    (onUpdate: (data: unknown) => void, options?: StreamCall['options']) => {
      const close = vi.fn()
      const reconnect = vi.fn()
      streams.push({ onUpdate, options: options ?? {}, close, reconnect })
      return { close, reconnect }
    },
  )
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('NotificationCenterContext: лента закрыта', () => {
  it('грузит только колокол и по нему сообщает о новой заявке', async () => {
    mocks.fetchNotifications.mockResolvedValueOnce(response([], { pending_requests_count: 1 }))
    mocks.fetchNotifications.mockResolvedValue(response([], { pending_requests_count: 2 }))
    const { result } = renderHook(
      () => ({ center: useNotificationCenter(), pending: usePendingRequestsCount() }),
      { wrapper },
    )
    await waitFor(() => expect(result.current.pending).toBe(1))
    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(1)
    expect(mocks.info).not.toHaveBeenCalled()

    await act(() => result.current.center.refetchAll())

    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(2)
    expect(result.current.pending).toBe(2)
    expect(mocks.info).toHaveBeenCalledTimes(1)
  })
})

describe('NotificationCenterContext: свежесть ответов', () => {
  it('отбрасывает устаревший ответ ленты после смены фильтра', async () => {
    const deferredA = deferred<ListResponse>()
    const deferredB = deferred<ListResponse>()
    mocks.fetchNotifications.mockImplementation(async (params?: { limit?: number; q?: string }) => {
      if (params?.limit === 40) return response()
      if (params?.q === 'a') return deferredA.promise
      if (params?.q === 'b') return deferredB.promise
      return response([makeItem(1)], { counts: emptyCounts(1) })
    })

    const { result } = useCenter()
    await flush()
    expect(result.current.items.map((item) => item.id)).toEqual([1])

    act(() => result.current.setQuery({ q: 'a' }))
    act(() => result.current.setQuery({ q: 'b' }))

    await act(async () => {
      deferredB.resolve(response([makeItem(2)], { counts: emptyCounts(2) }))
      await deferredB.promise
    })
    await flush()
    expect(result.current.items.map((item) => item.id)).toEqual([2])
    expect(result.current.counts.unread).toBe(2)

    await act(async () => {
      deferredA.resolve(response([makeItem(3)], { counts: emptyCounts(99) }))
      await deferredA.promise
    })
    await flush()
    expect(result.current.items.map((item) => item.id)).toEqual([2])
    expect(result.current.counts.unread).toBe(2)
    expect(result.current.loading).toBe(false)
  })

  it('«Показать ещё» не дублирует запрос и страницу, игнорирует старую страницу', async () => {
    const initial = Array.from({ length: 50 }, (_, index) => makeItem(100 - index))
    const firstPage = deferred<ListResponse>()
    mocks.fetchNotifications.mockImplementation(async (params?: { limit?: number; q?: string; before_id?: number }) => {
      if (params?.limit === 40) return response()
      if (params?.q === 'x') return response([makeItem(999)], { counts: emptyCounts(1) })
      if (params?.before_id !== undefined) return firstPage.promise
      return response(initial, { counts: emptyCounts(50) })
    })

    const { result } = useCenter()
    await flush()
    expect(result.current.hasMore).toBe(true)

    await act(async () => {
      void result.current.loadMore()
      void result.current.loadMore()
      await Promise.resolve()
    })
    const firstLoadMoreCalls = mocks.fetchNotifications.mock.calls.filter(
      ([params]) => (params as { before_id?: number }).before_id !== undefined,
    )
    expect(firstLoadMoreCalls).toHaveLength(1)
    expect((firstLoadMoreCalls[0][0] as { before_id?: number }).before_id).toBe(51)
    expect(result.current.loadingMore).toBe(true)

    await act(async () => {
      firstPage.resolve(response([makeItem(50), makeItem(50)], { counts: emptyCounts(50) }))
      await firstPage.promise
    })
    await flush()
    expect(result.current.loadingMore).toBe(false)
    expect(result.current.items).toHaveLength(51)
    expect(result.current.items.filter((item) => item.id === 50)).toHaveLength(1)

    const secondPage = deferred<ListResponse>()
    mocks.fetchNotifications.mockImplementation(async (params?: { limit?: number; q?: string; before_id?: number }) => {
      if (params?.limit === 40) return response()
      if (params?.q === 'x') return response([makeItem(999)], { counts: emptyCounts(1) })
      if (params?.before_id !== undefined) return secondPage.promise
      return response(initial)
    })
    await act(async () => {
      void result.current.loadMore()
      await Promise.resolve()
    })
    expect(result.current.loadingMore).toBe(true)

    act(() => result.current.setQuery({ q: 'x' }))
    await flush()
    expect(result.current.items.map((item) => item.id)).toEqual([999])

    await act(async () => {
      secondPage.resolve(response([makeItem(49)], { counts: emptyCounts(49) }))
      await secondPage.promise
    })
    await flush()
    expect(result.current.items.map((item) => item.id)).toEqual([999])
    expect(result.current.loadingMore).toBe(false)
  })
})

describe('NotificationCenterContext: SSE и ошибки загрузки', () => {
  it('пропускает стартовый снимок и коалесцирует пачку событий в один refresh', async () => {
    mocks.fetchNotifications.mockImplementation(async () =>
      response([makeItem(5)], { pending_requests_count: 1, counts: emptyCounts(1) }),
    )
    const { result } = useCenter()
    await flush()
    expect(result.current.loading).toBe(false)
    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(2)
    const stream = streams[0]

    await act(async () => {
      stream.onUpdate({ max_notification_id: 5, pending_request_ids: [1] })
    })
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 350))
    })
    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(2)

    await act(async () => {
      stream.onUpdate({ max_notification_id: 6, pending_request_ids: [] })
      stream.onUpdate({ max_notification_id: 7, pending_request_ids: [] })
      stream.onUpdate({ max_notification_id: 8, pending_request_ids: [] })
    })
    await waitFor(() => expect(mocks.fetchNotifications).toHaveBeenCalledTimes(4), { timeout: 1500 })
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 350))
    })
    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(4)

    await act(async () => {
      stream.onUpdate({ max_notification_id: 8, pending_request_ids: [] })
    })
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 350))
    })
    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(4)
  })

  it('первый снимок SSE новее REST запускает обновление ленты', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-16T10:00:00Z'))
    let calls = 0
    mocks.fetchNotifications.mockImplementation(async () => {
      calls += 1
      return calls <= 2 ? response() : response([makeItem(7)], { counts: emptyCounts(1) })
    })
    const { result } = useCenter()
    await flushFake()
    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(2)
    const stream = streams[0]

    await act(async () => {
      stream.onUpdate({ max_notification_id: 7, pending_request_ids: [] })
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300)
    })
    await flushFake()

    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(4)
    expect(result.current.items.map((item) => item.id)).toEqual([7])
  })

  it('успешный update после ошибки потока снимает streamError и останавливает fallback-опрос', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-16T10:00:00Z'))
    const { result } = useCenter()
    await flushFake()
    const stream = streams[0]

    await act(async () => {
      stream.options.onError?.()
    })
    await flushFake()
    expect(result.current.streamError).toBe(true)

    await act(async () => {
      stream.onUpdate({ max_notification_id: 1, pending_request_ids: [] })
    })
    await flushFake()
    expect(result.current.streamError).toBe(false)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(300)
    })
    await flushFake()
    const stableCalls = mocks.fetchNotifications.mock.calls.length

    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000)
    })
    await flushFake()
    expect(mocks.fetchNotifications.mock.calls.length).toBe(stableCalls)
  })

  it('обновляет ленту при изменении viewer_state в SSE-снимке', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-16T10:00:00Z'))
    mocks.fetchNotifications.mockImplementation(async () =>
      response([makeItem(5)], { pending_requests_count: 1, counts: emptyCounts(1) }),
    )
    useCenter()
    await flushFake()
    const stream = streams[0]
    const base = {
      max_notification_id: 5,
      pending_request_ids: [1],
      viewer_state: {
        last_read: 0,
        bell_categories: '{"security": true}',
        state_count: 0,
        state_updated_at: null,
        snoozed_active: 0,
      },
    }

    await act(async () => {
      stream.onUpdate(base)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300)
    })
    await flushFake()
    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(2)

    await act(async () => {
      stream.onUpdate({
        ...base,
        viewer_state: { ...base.viewer_state, last_read: 5 },
      })
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300)
    })
    await flushFake()
    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(4)
  })

  it('при смене фильтра сбрасывает старые карточки и показывает ошибку нового запроса', async () => {
    const pending = deferred<ListResponse>()
    const initialItems = Array.from({ length: 50 }, (_, index) => makeItem(50 - index))
    mocks.fetchNotifications.mockImplementation(async (params?: { limit?: number; q?: string }) => {
      if (params?.limit === 40) return response()
      if (params?.q === 'tasks') return pending.promise
      return response(initialItems, { counts: emptyCounts(50) })
    })
    const { result } = useCenter()
    await flush()
    expect(result.current.items).toHaveLength(50)
    expect(result.current.hasMore).toBe(true)

    act(() => result.current.setQuery({ q: 'tasks' }))
    expect(result.current.items).toEqual([])
    expect(result.current.hasMore).toBe(false)

    await act(async () => {
      pending.reject(new Error('boom'))
      await Promise.resolve()
    })
    await flush()
    expect(result.current.items).toEqual([])
    expect(result.current.feedError).toBe(true)
  })

  it('«Отметить всё» отправляет текущий фильтр, а не глобальный watermark', async () => {
    mocks.fetchNotifications.mockImplementation(async (params?: { limit?: number }) => {
      if (params?.limit === 40) return response()
      return response([makeItem(1)], { counts: emptyCounts(1) })
    })
    const { result } = useCenter()
    await flush()

    act(() =>
      result.current.setQuery({ category: 'security', level: 'error', unreadOnly: true, q: 'fail' }),
    )
    await flush()
    mocks.markNotificationsRead.mockClear()

    await act(async () => {
      await result.current.markAllRead()
    })
    expect(mocks.markNotificationsRead).toHaveBeenCalledWith({
      category: 'security',
      level: 'error',
      unread_only: true,
      q: 'fail',
    })

    mocks.markNotificationsRead.mockClear()
    await act(async () => {
      await result.current.markAllRead(true)
    })
    expect(mocks.markNotificationsRead).toHaveBeenCalledWith({ all_enabled: true })
  })

  it('показывает ошибку ленты, сбрасывает её после повтора и обрезает q до 100', async () => {
    let failFeed = true
    mocks.fetchNotifications.mockImplementation(async (params?: { limit?: number; q?: string }) => {
      if (params?.limit === 40) return response()
      if (failFeed) throw new Error('boom')
      return response([makeItem(1)], { counts: emptyCounts(1) })
    })

    const { result } = useCenter()
    await flush()
    expect(result.current.feedError).toBe(true)
    expect(result.current.loading).toBe(false)

    failFeed = false
    await act(async () => {
      await result.current.refetch()
    })
    expect(result.current.feedError).toBe(false)
    expect(result.current.items.map((item) => item.id)).toEqual([1])

    act(() => result.current.setQuery({ q: 'x'.repeat(150) }))
    await flush()
    const feedCalls = mocks.fetchNotifications.mock.calls.filter(
      ([params]) => (params as { limit?: number }).limit === 50,
    )
    const feedCall = feedCalls[feedCalls.length - 1]
    if (!feedCall) throw new Error('нет запроса ленты')
    expect((feedCall[0] as { q?: string }).q).toHaveLength(100)
  })

  it('ошибка потока включает fallback-опрос, onOpen снимает её, retry переподключает', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-16T10:00:00Z'))
    const { result } = useCenter()
    await flushFake()
    expect(mocks.fetchNotifications).toHaveBeenCalledTimes(2)
    expect(result.current.streamError).toBe(false)
    const stream = streams[0]

    await act(async () => {
      stream.options.onError?.()
    })
    await flushFake()
    expect(result.current.streamError).toBe(true)
    expect(mocks.fetchNotifications.mock.calls.length).toBe(4)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000)
      await Promise.resolve()
    })
    expect(mocks.fetchNotifications.mock.calls.length).toBe(6)

    await act(async () => {
      stream.options.onOpen?.()
    })
    await flushFake()
    expect(result.current.streamError).toBe(false)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000)
      await Promise.resolve()
    })
    expect(mocks.fetchNotifications.mock.calls.length).toBe(6)

    act(() => result.current.retryStream())
    await flushFake()
    expect(stream.reconnect).toHaveBeenCalledTimes(1)
    expect(mocks.fetchNotifications.mock.calls.length).toBe(8)
  })
})

describe('NotificationCenterContext: отложенные уведомления', () => {
  it('берёт просроченные из нефильтрованного колокола, игнорирует read/hidden и шлёт один тост', async () => {
    const duePast = new Date(Date.now() - 1000).toISOString()
    const dueItems = [
      makeItem(1, {
        title: 'A',
        state: { read: false, hidden: false, snoozed_until: duePast },
      }),
      makeItem(2, {
        title: 'B',
        state: { read: true, hidden: false, snoozed_until: duePast },
      }),
      makeItem(3, {
        title: 'C',
        state: { read: false, hidden: true, snoozed_until: duePast },
      }),
      makeItem(4, {
        title: 'D',
        state: { read: false, hidden: false, snoozed_until: duePast },
      }),
    ]
    mocks.fetchNotifications.mockImplementation(async (params?: { limit?: number }) => {
      if (params?.limit === 40) return response(dueItems)
      return response([])
    })

    useCenter()
    await waitFor(() => expect(mocks.info).toHaveBeenCalled())
    expect(mocks.info).toHaveBeenCalledTimes(1)
    expect(String(mocks.info.mock.calls[0][0])).toContain('2')
  })

  it('по таймеру возвращает отложенное и запускает обновление', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-16T10:00:00Z'))
    const until = new Date(Date.now() + 1000).toISOString()
    const item = makeItem(10, {
      title: 'Later',
      state: { read: false, hidden: false, snoozed_until: until },
    })
    mocks.fetchNotifications.mockImplementation(async (params?: { limit?: number }) => {
      if (params?.limit === 40) return response([])
      return response([item])
    })

    useCenter()
    await flushFake()
    expect(mocks.info).not.toHaveBeenCalled()
    const beforeCalls = mocks.fetchNotifications.mock.calls.length

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1300)
      await Promise.resolve()
    })
    expect(mocks.info).toHaveBeenCalledTimes(1)
    expect(String(mocks.info.mock.calls[0][0])).toContain('Later')
    expect(mocks.fetchNotifications.mock.calls.length).toBeGreaterThan(beforeCalls)
  })

  it('повторное откладывание снова разрешает тост', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-16T10:00:00Z'))
    const t0 = Date.now()
    localStorage.setItem('nc:snooze-notified:1', JSON.stringify([7]))
    let currentUntil = new Date(t0 - 1000).toISOString()
    mocks.fetchNotifications.mockImplementation(async (params?: { limit?: number }) => {
      if (params?.limit === 40) return response([])
      return response([
        makeItem(7, {
          title: 'Repeat',
          state: { read: false, hidden: false, snoozed_until: currentUntil },
        }),
      ])
    })
    mocks.setNotificationState.mockImplementation(
      async (_id: number, patch: { snoozed_until?: string | null }) => {
        if (typeof patch.snoozed_until === 'string') currentUntil = patch.snoozed_until
        return { state: { read: false, hidden: false, snoozed_until: currentUntil } }
      },
    )

    const { result } = useCenter()
    await flushFake()
    expect(mocks.info).not.toHaveBeenCalled()

    const newUntil = new Date(t0 + 1000).toISOString()
    await act(async () => {
      await result.current.setState(7, { snoozed_until: newUntil })
      await Promise.resolve()
    })
    await flushFake()
    expect(mocks.info).not.toHaveBeenCalled()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1300)
      await Promise.resolve()
    })
    expect(mocks.info).toHaveBeenCalledTimes(1)
    expect(String(mocks.info.mock.calls[0][0])).toContain('Repeat')
  })
})
