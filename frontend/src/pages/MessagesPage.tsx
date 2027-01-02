import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, ArrowUpRight, ChevronLeft, MessageSquare, MessagesSquare, Search, X } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiError } from '@/api/client'
import { getMessageThreads, setMessageStatus } from '@/api/messages'
import { STAGES, CasePresence, useCaseProfile } from '@/components/messages/CaseTools'
import ChatThread from '@/components/messages/ChatThread'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import EmptyState from '@/components/ui/EmptyState'
import { Button } from '@/components/ui/button'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { formatRelative } from '@/lib/datetime'
import { cn } from '@/lib/utils'
import type { MessageThread } from '@/types'

const THREADS_PAGE_SIZE = 50
const MAX_THREADS_LIMIT = 200
const SKELETON_ROWS = ['one', 'two', 'three', 'four', 'five'] as const

function Initials({ name }: { name: string }) {
  const hues = [22, 169, 215, 265, 342, 44]
  const hue = hues[Array.from(name).reduce((sum, char) => sum + char.charCodeAt(0), 0) % hues.length]
  return (
    <i aria-hidden className="mail-face" style={{ '--h': hue } as React.CSSProperties}>
      {Array.from(name).slice(0, 2).join('').toUpperCase()}
    </i>
  )
}

/** Раздел «Обращения»: список диалогов и лента выбранного (на узких экранах — по очереди). */
export default function MessagesPage() {
  const { isEnabled } = useFeatureModules()
  const profileEnabled = isEnabled('user_provisioning')
  const [searchParams, setSearchParams] = useSearchParams()
  const rawId = searchParams.get('user') ?? ''
  const selectedId = /^\d+$/.test(rawId) ? Number(rawId) : 0
  const hasSelected = Number.isSafeInteger(selectedId) && selectedId > 0
  const [threads, setThreads] = useState<MessageThread[]>([])
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [stage, setStage] = useState('')
  const [savingStatus, setSavingStatus] = useState<number | null>(null)
  const [statusError, setStatusError] = useState<{ id: number; text: string } | null>(null)
  const [unreadOnly, setUnreadOnly] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // Скелетон — только на первой загрузке: поиск и фильтр не должны дёргать список.
  const [firstLoad, setFirstLoad] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [hasMore, setHasMore] = useState(false)
  // Снимок открытого диалога: фильтр «Непрочитанные» убирает прочитанный тред из
  // списка, но открытая панель и имя абонента должны остаться.
  const [threadSnapshot, setThreadSnapshot] = useState<MessageThread | null>(null)

  // Поиск дебаунсится: набор текста не должен слать запрос на каждое нажатие.
  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(search.trim()), 250)
    return () => window.clearTimeout(timer)
  }, [search])

  const filterKey = JSON.stringify([query, unreadOnly, stage])
  const requests = useLatestRequest(filterKey)
  const filterKeyRef = useRef('')
  const loadingMoreRef = useRef(false)
  const loadMoreSeqRef = useRef(0)

  const threadsRef = useRef(threads)
  threadsRef.current = threads

  const load = useCallback(async (silent = false) => {
    const isCurrent = requests.begin()
    loadMoreSeqRef.current += 1
    loadingMoreRef.current = false
    setLoadingMore(false)
    const sameFilter = filterKeyRef.current === filterKey
    const limit = sameFilter
      ? Math.min(MAX_THREADS_LIMIT, Math.max(THREADS_PAGE_SIZE, threadsRef.current.length))
      : THREADS_PAGE_SIZE
    if (!silent) setError(null)
    try {
      const data = await getMessageThreads({
        q: query || undefined,
        unread: unreadOnly,
        ...(stage !== '' ? { status: Number(stage) } : {}),
        limit,
        offset: 0,
      })
      if (!isCurrent()) return
      filterKeyRef.current = filterKey
      const shown = threadsRef.current
      if (sameFilter && shown.length > limit) {
        // Сервер отдаёт не больше предела за раз: уже догруженный хвост списка оставляем.
        const fresh = new Set(data.map((row) => row.user_id))
        setThreads([...data, ...shown.filter((row) => !fresh.has(row.user_id))])
      } else {
        setThreads(data)
        setHasMore(data.length === limit)
      }
      setError(null)
    } catch (err) {
      if (isCurrent()) {
        setError(err instanceof ApiError ? err.message : 'Не удалось загрузить диалоги')
      }
    } finally {
      if (isCurrent()) setFirstLoad(false)
    }
  }, [filterKey, query, requests, unreadOnly, stage])

  const loadMore = useCallback(async () => {
    if (loadingMoreRef.current || !hasMore) return
    const current = threadsRef.current
    const last = current[current.length - 1]
    const isCurrent = requests.begin()
    const seq = ++loadMoreSeqRef.current
    loadingMoreRef.current = true
    setLoadingMore(true)
    try {
      const data = await getMessageThreads({
        q: query || undefined,
        unread: unreadOnly,
        ...(stage !== '' ? { status: Number(stage) } : {}),
        limit: THREADS_PAGE_SIZE,
        ...(last && typeof last.last_message_id === 'number'
          ? { beforeLastMessageId: last.last_message_id }
          : { offset: current.length }),
      })
      if (!isCurrent() || seq !== loadMoreSeqRef.current) return
      setThreads((prev) => [
        ...prev,
        ...data.filter((row) => !prev.some((item) => item.user_id === row.user_id)),
      ])
      setHasMore(data.length === THREADS_PAGE_SIZE)
      setError(null)
    } catch (err) {
      if (isCurrent() && seq === loadMoreSeqRef.current) {
        setError(err instanceof ApiError ? err.message : 'Не удалось загрузить ещё диалоги')
      }
    } finally {
      if (seq === loadMoreSeqRef.current) {
        loadingMoreRef.current = false
        setLoadingMore(false)
      }
    }
  }, [hasMore, query, requests, unreadOnly, stage])

  useEffect(() => {
    void load()
  }, [load])

  useIntervalWhenVisible(() => void load(true), 30_000, {
    onBecomeVisible: () => void load(true),
  })

  const selected = useMemo(
    () => {
      const fromList = threads.find((thread) => thread.user_id === selectedId) ?? null
      if (fromList) return fromList
      return threadSnapshot?.user_id === selectedId ? threadSnapshot : null
    },
    [threads, selectedId, threadSnapshot],
  )

  useEffect(() => {
    if (selected) setThreadSnapshot(selected)
  }, [selected])

  // Прямая ссылка может указывать на диалог за пределами первой страницы.
  // Ищем по курсору, не меняя фильтры, порядок и позицию видимого списка.
  const [lookup, setLookup] = useState<{ id: number; error?: string } | null>(null)
  const [attempt, setAttempt] = useState(0)
  const filterActive = stage !== '' || query !== '' || unreadOnly
  const needsLookup = hasSelected && !selected && !firstLoad && !error && (hasMore || filterActive)
  useEffect(() => {
    if (!needsLookup) return
    let cancelled = false
    const find = async () => {
      setLookup(null)
      const shown = threadsRef.current
      let cursor = filterActive ? undefined : shown[shown.length - 1]?.last_message_id
      try {
        while (!cancelled) {
          const rows = await getMessageThreads({ beforeLastMessageId: cursor, limit: MAX_THREADS_LIMIT })
          if (cancelled) return
          const match = rows.find((thread) => thread.user_id === selectedId)
          if (match) {
            setThreadSnapshot(match)
            return
          }
          const next = rows[rows.length - 1]?.last_message_id
          if (rows.length < MAX_THREADS_LIMIT || !next || (cursor && next >= cursor)) break
          cursor = next
        }
        if (!cancelled) setLookup({ id: selectedId })
      } catch (err) {
        if (!cancelled) {
          setLookup({ id: selectedId, error: err instanceof ApiError ? err.message : 'Не удалось загрузить диалог' })
        }
      }
    }
    void find()
    return () => { cancelled = true }
  }, [needsLookup, selectedId, filterActive, attempt])
  const finding = needsLookup && lookup?.id !== selectedId
  const threadError = error || (needsLookup && lookup?.id === selectedId ? lookup.error : null)
  const firstUnread = threads.find((thread) => thread.unread_count > 0)

  const profile = useCaseProfile(profileEnabled ? selected?.user_id : undefined)
  const updateStatus = async (id: number, status: number) => {
    setStatusError(null)
    setSavingStatus(id)
    try {
      await setMessageStatus(id, status)
      setThreadSnapshot((prev) => prev?.user_id === id ? { ...prev, status } : prev)
      setThreads((prev) => prev.map((row) => row.user_id === id ? { ...row, status } : row))
      await load(true)
    } catch (err) {
      setStatusError({ id, text: err instanceof ApiError ? err.message : 'Не удалось изменить статус' })
    } finally {
      setSavingStatus(null)
    }
  }

  const resetFilters = () => {
    setSearch('')
    setQuery('')
    setStage('')
    setUnreadOnly(false)
  }

  const backButton = useRef<HTMLButtonElement>(null)
  const searchInput = useRef<HTMLInputElement>(null)
  const threadOpener = useRef<HTMLButtonElement | null>(null)
  const focusAfterNavigation = useRef(false)
  useLayoutEffect(() => {
    if (!focusAfterNavigation.current) return
    focusAfterNavigation.current = false
    if (hasSelected) {
      if (backButton.current?.offsetParent) backButton.current.focus()
    } else {
      const opener = threadOpener.current
      const target = opener?.isConnected ? opener : searchInput.current
      target?.focus({ preventScroll: true })
      threadOpener.current = null
    }
  }, [selectedId, hasSelected])

  const openThread = (userId: number | null, opener?: HTMLButtonElement) => {
    if (userId !== selectedId) {
      if (userId !== null) threadOpener.current = opener ?? null
      focusAfterNavigation.current = userId !== null || Boolean(backButton.current?.offsetParent)
    }
    const next = new URLSearchParams(searchParams)
    if (userId === null) next.delete('user')
    else next.set('user', String(userId))
    setSearchParams(next, { replace: true })
  }

  const handleSent = useCallback(() => {
    void load()
  }, [load])

  const handleRead = useCallback(() => {
    void load()
  }, [load])

  return (
    <div className="mail">
      <div className="mail-frame">
        <aside className={cn('min-w-0 flex-col', hasSelected ? 'hidden md:flex' : 'flex')}>
          <div className="mail-tools">
            <section className="case-filter">
              <h1>Обращения</h1>
              <select aria-label="Фильтр по статусу" value={stage} onChange={(e) => setStage(e.target.value)}>
                <option value="">Все статусы</option>
                {STAGES.map((name, i) => <option key={name} value={i}>{name}</option>)}
              </select>
            </section>
            <div className="mail-search">
              <Search size={16} aria-hidden />
              <input
                ref={searchInput}
                value={search}
                maxLength={64}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Поиск по логину"
                aria-label="Поиск по логину"
              />
              {search && (
                <button type="button" aria-label="Очистить поиск" onClick={() => setSearch('')}>
                  <X size={15} />
                </button>
              )}
            </div>
            <div className="mail-filters" role="group" aria-label="Фильтр диалогов">
              <button type="button" aria-pressed={!unreadOnly} onClick={() => setUnreadOnly(false)}>Все</button>
              <button type="button" aria-pressed={unreadOnly} onClick={() => setUnreadOnly(true)}>
                Непрочитанные
              </button>
            </div>
          </div>
          <div className="mail-list" aria-label="Диалоги" role="region">
            {firstLoad && (
              <div className="space-y-1 p-1" role="status" aria-label="Загрузка диалогов">
                {SKELETON_ROWS.map((row) => (
                  <div key={row} className="h-12 animate-pulse rounded-lg bg-muted" />
                ))}
              </div>
            )}
            {!firstLoad && !error && threads.length === 0 && (
              filterActive ? (
                <EmptyState
                  icon={MessageSquare}
                  title="Ничего не найдено"
                  description="Измените запрос поиска или сбросьте фильтр."
                  className="py-8"
                  action={
                    <Button type="button" size="sm" variant="outline" onClick={resetFilters}>
                      Сбросить фильтр
                    </Button>
                  }
                />
              ) : (
                <p className="p-2 text-xs text-muted-foreground">
                  Диалогов пока нет.
                  {profileEnabled && (
                    <> Чтобы написать первым, откройте <Link to="/users" className="text-primary underline">карточку абонента</Link>.</>
                  )}
                </p>
              )
            )}
            {!firstLoad &&
              threads.map((thread) => (
                <button
                  key={thread.user_id}
                  type="button"
                  onClick={(event) => openThread(thread.user_id, event.currentTarget)}
                  className="mail-row"
                  aria-current={thread.user_id === selectedId}
                >
                  <Initials name={thread.username} />
                  <strong>{thread.username}</strong>
                  <small className="case-stage" data-stage={thread.status ?? 0}>
                    {STAGES[thread.status ?? 0]}
                  </small>
                  <time dateTime={thread.last_at}>{formatRelative(thread.last_at)}</time>
                  <span>
                    {thread.last_direction === 'out' ? 'Админ: ' : ''}
                    {thread.last_text}
                  </span>
                  {thread.unread_count > 0 && (
                    <b title={`Непрочитанных сообщений — ${thread.unread_count}`}>
                      {thread.unread_count > 9 ? '9+' : thread.unread_count}
                    </b>
                  )}
                </button>
              ))}
            {!firstLoad && hasMore && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="w-full"
                disabled={loadingMore}
                onClick={() => void loadMore()}
              >
                {loadingMore ? 'Загрузка…' : 'Показать ещё'}
              </Button>
            )}
          </div>
          {error && (
            <div className="flex items-center gap-2">
              <p className="flex-1 text-xs text-destructive">{error}</p>
              <Button type="button" size="sm" variant="outline" onClick={() => void load()}>
                Повторить
              </Button>
            </div>
          )}
        </aside>

        <section
          className={cn(
            'min-h-0 flex-1 flex-col gap-2 md:flex',
            hasSelected ? 'flex' : 'hidden md:flex',
          )}
        >
          {hasSelected ? (
            <>
              <div className="mail-head">
                <h1 className="sr-only md:hidden">Обращения</h1>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="md:hidden"
                  ref={backButton}
                  onClick={() => openThread(null)}
                  aria-label="Назад к списку диалогов"
                >
                  <ChevronLeft size={16} />
                </Button>
                {selected && <Initials name={selected.username} />}
                {selected && profileEnabled ? (
                  <Link to={`/users/${selected.user_id}`} state={{ fromMessages: true }} title="Открыть карточку абонента">
                    <span className="truncate">{selected.username}</span>
                    <ArrowUpRight size={14} className="shrink-0" />
                  </Link>
                ) : (
                  <span className="truncate text-sm font-medium">
                    {selected?.username ?? (firstLoad || finding ? 'Загрузка…' : `Абонент #${selectedId}`)}
                  </span>
                )}
                {selected && (
                  <div className="case-head">
                    <CasePresence profile={profile} />
                    <select
                      aria-label="Статус обращения"
                      data-stage={selected.status ?? 0}
                      value={selected.status ?? 0}
                      disabled={savingStatus != null}
                      onChange={(e) => void updateStatus(selectedId, Number(e.target.value))}
                    >
                      {STAGES.map((name, i) => <option key={name} value={i}>{name}</option>)}
                    </select>
                  </div>
                )}
              </div>
              {statusError?.id === selectedId && <p role="alert" className="px-4 py-2 text-sm text-destructive">{statusError.text}</p>}
              {(firstLoad || finding) && !selected ? (
                <p className="p-4 text-xs text-muted-foreground" role="status">Загрузка…</p>
              ) : selected ? (
                <ChatThread
                  key={selected.user_id}
                  userId={selectedId}
                  support={{
                    username: selected.username, profile, profileEnabled,
                    portalEnabled: isEnabled('client_portal'),
                    monitoringEnabled: isEnabled('logs_dashboard') || isEnabled('traffic_sync') || isEnabled('server_monitor'),
                    trafficEnabled: isEnabled('traffic_sync'),
                  }}
                  onSent={handleSent}
                  onRead={handleRead}
                />
              ) : threadError ? (
                <div className="flex flex-1 items-center justify-center rounded-lg border">
                  <EmptyState
                    icon={MessageSquare}
                    title="Не удалось открыть диалог"
                    description={threadError}
                    action={
                      <Button type="button" size="sm" variant="outline" onClick={() => error ? void load() : setAttempt((n) => n + 1)}>
                        Повторить
                      </Button>
                    }
                  />
                </div>
              ) : (
                <div className="flex flex-1 items-center justify-center rounded-lg border">
                  <EmptyState
                    icon={MessageSquare}
                    title="Диалог не найден"
                    description="Абонент удалён или ссылка на диалог устарела."
                    action={
                      <Button type="button" size="sm" variant="outline" onClick={() => openThread(null)}>
                        К списку диалогов
                      </Button>
                    }
                  />
                </div>
              )}
            </>
          ) : (
            <div className="flex flex-1 items-center justify-center rounded-lg border">
              <div className="mail-start">
                <MessagesSquare size={38} strokeWidth={1.5} aria-hidden />
                <h2>Выберите диалог</h2>
                <p>Здесь появится переписка с абонентом.</p>
                {firstUnread && (
                  <button type="button" onClick={() => openThread(firstUnread.user_id)}>
                    Открыть первое непрочитанное <ArrowRight size={15} />
                  </button>
                )}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
