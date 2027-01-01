import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import {
  fetchNotifications,
  markNotificationsRead,
  openNotificationsStream,
  setNotificationState,
  type NotificationCategory,
  type NotificationCounts,
  type NotificationItem,
  type NotificationLevel,
  type NotificationStatePatch,
} from '@/api/notifications'
import type { StreamHandle } from '@/api/streamTicket'
import { useAuth } from '@/context/AuthContext'
import { useNotifications } from '@/context/NotificationContext'

export type NotificationTabKey = 'all' | NotificationCategory

interface NotificationQuery {
  category: NotificationTabKey
  level: NotificationLevel | 'all'
  unreadOnly: boolean
  q: string
  hiddenOnly: boolean
}

const DEFAULT_NOTIFICATION_QUERY: NotificationQuery = {
  category: 'all',
  level: 'all',
  unreadOnly: false,
  q: '',
  hiddenOnly: false,
}

const EMPTY_NOTIFICATION_COUNTS: NotificationCounts = {
  unread: 0,
  attention: 0,
  snoozed: 0,
  hidden: 0,
  by_category: {},
}

const PAGE_SIZE = 50
/** Сколько карточек видно в панели колокола. */
export const BELL_PREVIEW_LIMIT = 8
/** С большим запасом: по этому же ответу панель напоминает об отложенном, даже если ленту не открывали. */
const BELL_FETCH_LIMIT = 40
/** Возврат в окно не перечитывает уведомления, если они только что загружены: новое принесёт поток. */
const FOCUS_REFRESH_MIN_GAP_MS = 15_000

const SSE_REFRESH_DEBOUNCE_MS = 300
const STREAM_FALLBACK_POLL_MS = 60_000
const MAX_TIMEOUT_DELAY_MS = 2_147_483_647
const MAX_SEARCH_LENGTH = 100
const MAX_TRACKED_SNOOZES = 200

interface NotificationCenterValue {
  items: NotificationItem[]
  /**
   * Превью для колокола: последние уведомления вместе с прочитанными, свои параметры запроса,
   * фильтры ленты на них не влияют.
   */
  bellItems: NotificationItem[]
  counts: NotificationCounts
  unreadCount: number
  query: NotificationQuery
  setQuery: (patch: Partial<NotificationQuery>) => void
  loading: boolean
  loadingMore: boolean
  hasMore: boolean
  /** Ошибка загрузки ленты — показывается в интерфейсе с кнопкой повтора. */
  feedError: boolean
  refetch: () => Promise<void>
  /** Загрузка и ошибка превью колокола — отдельные от ленты. */
  bellLoading: boolean
  bellError: boolean
  refetchBell: () => Promise<void>
  /** Поток обновлений недоступен; интерфейс показывает баннер и переключается на редкий опрос. */
  streamError: boolean
  retryStream: () => void
  loadMore: () => Promise<void>
  markAllRead: (allEnabled?: boolean) => Promise<void>
  setState: (id: number, patch: NotificationStatePatch, onSaved?: (state: NotificationItem['state']) => void) => Promise<void>
  refetchAll: () => Promise<void>
  /** Лента на экране: пока она закрыта, её запросы не идут. Возвращает функцию закрытия. */
  openFeed: () => () => void
}

const NotificationCenterContext = createContext<NotificationCenterValue | null>(null)
/** Число заявок отдельно: меню слева не перерисовывается при каждой загрузке уведомлений. */
const PendingRequestsContext = createContext<number | null>(null)

interface TrackedSnooze {
  id: number
  title: string
  snoozed_until: string
  read: boolean
  hidden: boolean
}

function snoozeToastKey(userId: number) {
  return `nc:snooze-notified:${userId}`
}

function snoozeTrackedKey(userId: number) {
  return `nc:snooze-tracked:${userId}`
}

function readSnoozeSeen(userId: number): Set<number> {
  try {
    const raw = window.localStorage.getItem(snoozeToastKey(userId))
    const parsed = raw ? (JSON.parse(raw) as unknown) : []
    return new Set(
      Array.isArray(parsed) ? parsed.filter((value): value is number => typeof value === 'number') : [],
    )
  } catch {
    return new Set()
  }
}

function writeSnoozeSeen(userId: number, seen: Set<number>) {
  try {
    window.localStorage.setItem(snoozeToastKey(userId), JSON.stringify([...seen].slice(-200)))
  } catch {
    // приватный режим браузера: тост может повториться, данные не теряются
  }
}

function isTrackedSnooze(value: unknown): value is TrackedSnooze {
  if (!value || typeof value !== 'object') return false
  const raw = value as Record<string, unknown>
  return (
    typeof raw.id === 'number' &&
    Number.isFinite(raw.id) &&
    typeof raw.title === 'string' &&
    typeof raw.snoozed_until === 'string' &&
    typeof raw.read === 'boolean' &&
    typeof raw.hidden === 'boolean'
  )
}

function readTrackedSnoozes(userId: number): Map<number, TrackedSnooze> {
  const map = new Map<number, TrackedSnooze>()
  try {
    const raw = window.localStorage.getItem(snoozeTrackedKey(userId))
    const parsed = raw ? (JSON.parse(raw) as unknown) : []
    if (!Array.isArray(parsed)) return map
    for (const value of parsed) {
      if (isTrackedSnooze(value)) map.set(value.id, value)
    }
  } catch {
    // приватный режим/битые данные — работаем без сохранённого трекера
  }
  return map
}

function writeTrackedSnoozes(userId: number, map: Map<number, TrackedSnooze>) {
  try {
    const list = [...map.values()].slice(-MAX_TRACKED_SNOOZES)
    window.localStorage.setItem(snoozeTrackedKey(userId), JSON.stringify(list))
  } catch {
    // приватный режим браузера: трекер живёт только в памяти
  }
}

function collectSnoozes(
  known: Map<number, NotificationItem>,
  tracked: Map<number, TrackedSnooze>,
): TrackedSnooze[] {
  const result = new Map<number, TrackedSnooze>(tracked)
  for (const item of known.values()) {
    const until = item.state.snoozed_until
    if (!until) {
      result.delete(item.id)
      continue
    }
    result.set(item.id, {
      id: item.id,
      title: item.title,
      snoozed_until: until,
      read: item.state.read,
      hidden: item.state.hidden,
    })
  }
  return [...result.values()]
}

function parseStreamSnapshot(data: unknown): {
  key: string
  maxId: number
  pendingCount: number
} | null {
  if (!data || typeof data !== 'object') return null
  const raw = data as Record<string, unknown>
  if (typeof raw.max_notification_id !== 'number') return null
  const pendingIds = Array.isArray(raw.pending_request_ids)
    ? raw.pending_request_ids.filter((id): id is number => typeof id === 'number')
    : []
  const viewer =
    raw.viewer_state && typeof raw.viewer_state === 'object'
      ? (raw.viewer_state as Record<string, unknown>)
      : {}
  const viewerKey = [
    viewer.last_read ?? null,
    viewer.bell_categories ?? null,
    viewer.state_count ?? null,
    viewer.state_updated_at ?? null,
    viewer.snoozed_active ?? null,
  ]
    .map((value) => JSON.stringify(value))
    .join('|')
  return {
    key: `${raw.max_notification_id}|${pendingIds.join(',')}|${viewerKey}`,
    maxId: raw.max_notification_id,
    pendingCount: pendingIds.length,
  }
}

export function NotificationCenterProvider({ children }: { children: React.ReactNode }) {
  const { user } = useAuth()
  const { info, error: notifyError } = useNotifications()
  const isAdmin = user?.role === 'admin'
  const userId = user?.id ?? 0

  const [query, setQueryState] = useState<NotificationQuery>(DEFAULT_NOTIFICATION_QUERY)
  const [items, setItems] = useState<NotificationItem[]>([])
  const [bellItems, setBellItems] = useState<NotificationItem[]>([])
  const [counts, setCounts] = useState<NotificationCounts>(EMPTY_NOTIFICATION_COUNTS)
  const [pendingRequestsCount, setPendingRequestsCount] = useState(0)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [hasMore, setHasMore] = useState(false)
  const [bellLoading, setBellLoading] = useState(false)
  const [bellError, setBellError] = useState(false)
  const [feedError, setFeedError] = useState(false)
  const [streamError, setStreamError] = useState(false)

  const queryRef = useRef<NotificationQuery>(DEFAULT_NOTIFICATION_QUERY)
  const prevPendingRef = useRef<number | null>(null)
  const feedGenerationRef = useRef(0)
  const bellGenerationRef = useRef(0)
  const loadMoreSeqRef = useRef(0)
  const loadingMoreRef = useRef(false)
  const countsSeqRef = useRef(0)
  const countsAppliedRef = useRef(0)
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const skipInitialSnapshotRef = useRef(true)
  const streamFailedRef = useRef(false)
  const lastSnapshotKeyRef = useRef<string | null>(null)
  const streamRef = useRef<StreamHandle | null>(null)
  const knownMaxNotificationIdRef = useRef(0)
  const restPendingCountRef = useRef(0)
  const feedOpenRef = useRef(0)
  const refreshedAtRef = useRef(0)
  const snoozeTrackRef = useRef<Map<number, TrackedSnooze>>(new Map())

  const knownItems = useMemo(() => {
    const map = new Map<number, NotificationItem>()
    for (const item of bellItems) map.set(item.id, item)
    for (const item of items) map.set(item.id, item)
    return map
  }, [bellItems, items])
  const knownItemsRef = useRef(knownItems)
  knownItemsRef.current = knownItems

  useEffect(() => {
    snoozeTrackRef.current = userId ? readTrackedSnoozes(userId) : new Map()
  }, [userId])

  const applyCounts = useCallback((next: NotificationCounts, seq: number) => {
    // Счётчики пишут и лента, и колокол: применяем ответ только если он не старше
    // уже применённого (сравнение по порядку старта запросов).
    if (seq <= countsAppliedRef.current) return
    countsAppliedRef.current = seq
    setCounts(next)
  }, [])

  const buildParams = useCallback((beforeId?: number) => {
    const current = queryRef.current
    const q = current.q.trim().slice(0, MAX_SEARCH_LENGTH)
    return {
      ...(current.category === 'all' ? {} : { category: current.category }),
      ...(current.level === 'all' ? {} : { level: current.level }),
      ...(current.unreadOnly ? { unread_only: true } : {}),
      ...(current.hiddenOnly ? { hidden_only: true } : {}),
      ...(q ? { q } : {}),
      ...(beforeId ? { before_id: beforeId } : {}),
      limit: PAGE_SIZE,
    }
  }, [])

  const notifySnoozedDue = useCallback(
    (entries: TrackedSnooze[]) => {
      if (!userId) return
      const now = Date.now()
      const seen = readSnoozeSeen(userId)
      const due = entries.filter((entry) => {
        if (entry.read || entry.hidden) return false
        const ts = Date.parse(entry.snoozed_until)
        return Number.isFinite(ts) && ts <= now && !seen.has(entry.id)
      })
      if (!due.length) return
      for (const entry of due) seen.add(entry.id)
      writeSnoozeSeen(userId, seen)
      if (due.length === 1) info(`Отложенное: ${due[0].title}`)
      else info(`Просрочено отложенных: ${due.length}`)
    },
    [info, userId],
  )

  const refetch = useCallback(async () => {
    if (!isAdmin) return
    const generation = ++feedGenerationRef.current
    // Новый список отменяет незавершённую догрузку старого фильтра.
    loadMoreSeqRef.current += 1
    loadingMoreRef.current = false
    setLoadingMore(false)
    const countsSeq = ++countsSeqRef.current
    setLoading(true)
    setFeedError(false)
    try {
      const data = await fetchNotifications(buildParams())
      if (generation !== feedGenerationRef.current) return
      for (const item of data.items) {
        if (item.id > knownMaxNotificationIdRef.current) knownMaxNotificationIdRef.current = item.id
      }
      setItems(data.items)
      applyCounts(data.counts, countsSeq)
      setHasMore(data.items.length >= PAGE_SIZE)
    } catch {
      if (generation === feedGenerationRef.current) setFeedError(true)
    } finally {
      if (generation === feedGenerationRef.current) setLoading(false)
    }
  }, [applyCounts, buildParams, isAdmin])

  const refetchBell = useCallback(async () => {
    if (!isAdmin) return
    // Колокол дёргают SSE, фокус и действия пользователя: ответы могут прийти в обратном
    // порядке, и устаревший не должен перезаписать свежий список.
    const generation = ++bellGenerationRef.current
    const countsSeq = ++countsSeqRef.current
    setBellLoading(true)
    setBellError(false)
    try {
      const data = await fetchNotifications({ limit: BELL_FETCH_LIMIT })
      if (generation === bellGenerationRef.current) {
        for (const item of data.items) {
          if (item.id > knownMaxNotificationIdRef.current) {
            knownMaxNotificationIdRef.current = item.id
          }
        }
        restPendingCountRef.current = data.pending_requests_count
        setBellItems(data.items)
        applyCounts(data.counts, countsSeq)
        setPendingRequestsCount(data.pending_requests_count)
        const prev = prevPendingRef.current
        if (prev != null && data.pending_requests_count > prev) {
          info(`Новых заявок на доступ: ${data.pending_requests_count - prev}`)
        }
        prevPendingRef.current = data.pending_requests_count
      }
    } catch {
      // Колокол — вторичный список: при сбое остаются прошлые карточки, тост не поднимаем.
      if (generation === bellGenerationRef.current) setBellError(true)
    } finally {
      // Устаревший ответ не должен гасить скелетон свежего запроса.
      if (generation === bellGenerationRef.current) setBellLoading(false)
    }
  }, [applyCounts, info, isAdmin])

  const refetchAll = useCallback(async () => {
    refreshedAtRef.current = Date.now()
    await Promise.all([feedOpenRef.current > 0 ? refetch() : undefined, refetchBell()])
  }, [refetch, refetchBell])

  const openFeed = useCallback(() => {
    feedOpenRef.current += 1
    void refetch()
    return () => {
      feedOpenRef.current -= 1
    }
  }, [refetch])

  const setQuery = useCallback(
    (patch: Partial<NotificationQuery>) => {
      // Смена фильтра сразу обесценивает ответы старой ленты и её догрузки.
      feedGenerationRef.current += 1
      loadMoreSeqRef.current += 1
      loadingMoreRef.current = false
      setLoadingMore(false)
      const previous = queryRef.current
      const next = { ...previous, ...patch }
      const changed =
        next.category !== previous.category ||
        next.level !== previous.level ||
        next.unreadOnly !== previous.unreadOnly ||
        next.q !== previous.q ||
        next.hiddenOnly !== previous.hiddenOnly
      if (changed) {
        setItems([])
        setHasMore(false)
      }
      queryRef.current = next
      setQueryState(next)
      void refetch()
    },
    [refetch],
  )

  const scheduleRefresh = useCallback(
    (delay = SSE_REFRESH_DEBOUNCE_MS) => {
      if (!isAdmin) return
      if (refreshTimerRef.current !== null) clearTimeout(refreshTimerRef.current)
      refreshTimerRef.current = setTimeout(() => {
        refreshTimerRef.current = null
        void refetchAll()
      }, delay)
    },
    [isAdmin, refetchAll],
  )

  const retryStream = useCallback(() => {
    streamRef.current?.reconnect()
    void refetchAll()
  }, [refetchAll])

  useEffect(() => {
    if (!isAdmin) return
    refreshedAtRef.current = Date.now()
    void refetchBell()
  }, [isAdmin, refetchBell])

  useEffect(() => {
    if (!isAdmin) return
    const stream = openNotificationsStream(
      (data) => {
        const snapshot = parseStreamSnapshot(data)
        const first = skipInitialSnapshotRef.current
        skipInitialSnapshotRef.current = false
        const recovered = streamFailedRef.current
        streamFailedRef.current = false
        setStreamError(false)
        if (first && !recovered && snapshot) {
          const stale =
            snapshot.maxId > knownMaxNotificationIdRef.current ||
            snapshot.pendingCount > restPendingCountRef.current
          if (!stale) {
            lastSnapshotKeyRef.current = snapshot.key
            return
          }
        }
        if (snapshot && snapshot.key === lastSnapshotKeyRef.current) return
        lastSnapshotKeyRef.current = snapshot?.key ?? null
        scheduleRefresh()
      },
      {
        onOpen: () => setStreamError(false),
        onError: () => {
          streamFailedRef.current = true
          setStreamError(true)
        },
      },
    )
    streamRef.current = stream
    const onFocus = () => {
      if (Date.now() - refreshedAtRef.current >= FOCUS_REFRESH_MIN_GAP_MS) void refetchAll()
    }
    window.addEventListener('focus', onFocus)
    return () => {
      window.removeEventListener('focus', onFocus)
      if (streamRef.current === stream) streamRef.current = null
      stream.close()
    }
  }, [isAdmin, refetchAll, scheduleRefresh])

  useEffect(() => {
    if (!isAdmin || !streamError) return
    // Пока поток недоступен, список обновляется редким опросом; после открытия
    // потока onOpen снимает streamError и опрос останавливается.
    void refetchAll()
    const timer = setInterval(() => void refetchAll(), STREAM_FALLBACK_POLL_MS)
    return () => clearInterval(timer)
  }, [isAdmin, streamError, refetchAll])

  useEffect(
    () => () => {
      if (refreshTimerRef.current !== null) clearTimeout(refreshTimerRef.current)
    },
    [],
  )

  useEffect(() => {
    if (!isAdmin || !userId) return
    const tracked = snoozeTrackRef.current
    let changed = false
    for (const item of knownItems.values()) {
      const until = item.state.snoozed_until
      if (!until) {
        if (tracked.delete(item.id)) changed = true
        continue
      }
      const prev = tracked.get(item.id)
      if (
        !prev ||
        prev.title !== item.title ||
        prev.snoozed_until !== until ||
        prev.read !== item.state.read ||
        prev.hidden !== item.state.hidden
      ) {
        tracked.set(item.id, {
          id: item.id,
          title: item.title,
          snoozed_until: until,
          read: item.state.read,
          hidden: item.state.hidden,
        })
        changed = true
      }
    }
    if (changed) writeTrackedSnoozes(userId, tracked)

    const entries = collectSnoozes(knownItems, tracked)
    notifySnoozedDue(entries)

    const now = Date.now()
    let nextDeadline: number | null = null
    for (const entry of entries) {
      const ts = Date.parse(entry.snoozed_until)
      if (!Number.isFinite(ts) || ts <= now) continue
      if (nextDeadline === null || ts < nextDeadline) nextDeadline = ts
    }
    if (nextDeadline === null) return
    const delay = Math.min(Math.max(nextDeadline - now, 0) + 250, MAX_TIMEOUT_DELAY_MS)
    const timer = setTimeout(() => {
      notifySnoozedDue(collectSnoozes(knownItemsRef.current, snoozeTrackRef.current))
      void refetchAll()
    }, delay)
    return () => clearTimeout(timer)
  }, [isAdmin, userId, knownItems, notifySnoozedDue, refetchAll])

  const loadMore = useCallback(async () => {
    if (!isAdmin || loadingMoreRef.current) return
    const lastId = items[items.length - 1]?.id
    if (lastId === undefined) return
    const generation = feedGenerationRef.current
    const token = ++loadMoreSeqRef.current
    const countsSeq = ++countsSeqRef.current
    loadingMoreRef.current = true
    setLoadingMore(true)
    try {
      const data = await fetchNotifications(buildParams(lastId))
      if (generation !== feedGenerationRef.current || token !== loadMoreSeqRef.current) return
      setItems((prev) => {
        const seen = new Set(prev.map((item) => item.id))
        const fresh: NotificationItem[] = []
        for (const item of data.items) {
          if (seen.has(item.id)) continue
          seen.add(item.id)
          fresh.push(item)
        }
        return fresh.length > 0 ? [...prev, ...fresh] : prev
      })
      applyCounts(data.counts, countsSeq)
      setHasMore(data.items.length >= PAGE_SIZE)
    } catch {
      if (generation === feedGenerationRef.current && token === loadMoreSeqRef.current) {
        notifyError('Не удалось загрузить следующую страницу')
      }
    } finally {
      if (token === loadMoreSeqRef.current) {
        loadingMoreRef.current = false
        setLoadingMore(false)
      }
    }
  }, [applyCounts, buildParams, isAdmin, items, notifyError])

  const markAllRead = useCallback(
    async (allEnabled = false) => {
      if (!isAdmin) return
      const current = queryRef.current
      const q = current.q.trim().slice(0, MAX_SEARCH_LENGTH)
      const params = allEnabled
        ? { all_enabled: true }
        : {
            ...(current.category === 'all' ? {} : { category: current.category }),
            ...(current.level === 'all' ? {} : { level: current.level }),
            ...(current.unreadOnly ? { unread_only: true } : {}),
            ...(current.hiddenOnly ? { hidden_only: true } : {}),
            ...(q ? { q } : {}),
          }
      try {
        await markNotificationsRead(params)
      } catch {
        notifyError('Не удалось отметить уведомления прочитанными')
      } finally {
        await refetchAll()
      }
    },
    [isAdmin, notifyError, refetchAll],
  )

  const updateTrackedSnooze = useCallback(
    (id: number, patch: NotificationStatePatch) => {
      if (!userId) return
      const map = snoozeTrackRef.current
      const existing = map.get(id)
      if ('snoozed_until' in patch && (patch.snoozed_until === null || patch.snoozed_until === undefined)) {
        if (map.delete(id)) writeTrackedSnoozes(userId, map)
        return
      }
      const hasSnoozePatch = typeof patch.snoozed_until === 'string'
      if (!existing && !hasSnoozePatch) return
      const known = knownItemsRef.current.get(id)
      const snoozedUntil = hasSnoozePatch
        ? String(patch.snoozed_until)
        : existing?.snoozed_until ?? ''
      if (!snoozedUntil) return
      map.set(id, {
        id,
        title: known?.title ?? existing?.title ?? `#${id}`,
        snoozed_until: snoozedUntil,
        read: patch.read ?? existing?.read ?? known?.state.read ?? false,
        hidden: patch.hidden ?? existing?.hidden ?? known?.state.hidden ?? false,
      })
      writeTrackedSnoozes(userId, map)
    },
    [userId],
  )

  const setState = useCallback(
    async (id: number, patch: NotificationStatePatch, onSaved?: (state: NotificationItem['state']) => void) => {
      if (!isAdmin) return
      try {
        const result = await setNotificationState(id, patch)
        if (onSaved) onSaved(result.state)
        // Повторное откладывание снова разрешает тост, даже если он уже был для этого id.
        if (
          typeof patch.snoozed_until === 'string' &&
          Date.parse(patch.snoozed_until) > Date.now()
        ) {
          const seen = readSnoozeSeen(userId)
          if (seen.delete(id)) writeSnoozeSeen(userId, seen)
        }
        updateTrackedSnooze(id, patch)
      } catch {
        notifyError('Не удалось изменить состояние уведомления')
      } finally {
        await refetchAll()
      }
    },
    [isAdmin, notifyError, refetchAll, updateTrackedSnooze, userId],
  )

  const value = useMemo<NotificationCenterValue>(
    () => ({
      items,
      bellItems,
      counts,
      unreadCount: counts.unread,
      query,
      setQuery,
      loading,
      loadingMore,
      hasMore,
      feedError,
      refetch,
      bellLoading,
      bellError,
      refetchBell,
      streamError,
      retryStream,
      loadMore,
      markAllRead,
      setState,
      refetchAll,
      openFeed,
    }),
    [
      items,
      bellItems,
      counts,
      query,
      setQuery,
      loading,
      loadingMore,
      hasMore,
      feedError,
      refetch,
      bellLoading,
      bellError,
      refetchBell,
      streamError,
      retryStream,
      loadMore,
      markAllRead,
      setState,
      refetchAll,
      openFeed,
    ],
  )

  return (
    <NotificationCenterContext.Provider value={value}>
      <PendingRequestsContext.Provider value={pendingRequestsCount}>{children}</PendingRequestsContext.Provider>
    </NotificationCenterContext.Provider>
  )
}

export function useNotificationCenter(): NotificationCenterValue {
  const ctx = useContext(NotificationCenterContext)
  if (!ctx) {
    throw new Error('useNotificationCenter must be used within NotificationCenterProvider')
  }
  return ctx
}

/** Число заявок на доступ, ждущих решения. */
export function usePendingRequestsCount(): number {
  const ctx = useContext(PendingRequestsContext)
  if (ctx === null) {
    throw new Error('usePendingRequestsCount must be used within NotificationCenterProvider')
  }
  return ctx
}
