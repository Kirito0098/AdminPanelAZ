import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, MessageSquare } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiError } from '@/api/client'
import { getMessageThreads } from '@/api/messages'
import ChatThread from '@/components/messages/ChatThread'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import EmptyState from '@/components/ui/EmptyState'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { formatRelative } from '@/lib/datetime'
import { cn } from '@/lib/utils'
import type { MessageThread } from '@/types'

const THREADS_PAGE_SIZE = 50
const MAX_THREADS_LIMIT = 200
const SKELETON_ROWS = ['one', 'two', 'three', 'four', 'five'] as const

/** Раздел «Сообщения»: список диалогов и лента выбранного (на узких экранах — по очереди). */
export default function MessagesPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const selectedId = Number.parseInt(searchParams.get('user') ?? '', 10)
  const hasSelected = Number.isFinite(selectedId) && selectedId > 0
  const [threads, setThreads] = useState<MessageThread[]>([])
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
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

  const filterKey = JSON.stringify([query, unreadOnly])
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
  }, [filterKey, query, requests, unreadOnly])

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
  }, [hasMore, query, requests, unreadOnly])

  useEffect(() => {
    void load()
  }, [load])

  // Список диалогов освежаем раз в 30 с (тихо, только на видимой вкладке).
  // Интервал не перезапускается от ввода в поиск: колбэк читается из ref.
  const loadRef = useRef(load)
  useEffect(() => {
    loadRef.current = load
  }, [load])
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden) void loadRef.current(true)
    }, 30_000)
    return () => window.clearInterval(timer)
  }, [])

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

  const filterActive = query !== '' || unreadOnly

  const resetFilters = () => {
    setSearch('')
    setQuery('')
    setUnreadOnly(false)
  }

  const openThread = (userId: number | null) => {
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
    <div className="flex h-[calc(100dvh-9rem)] min-h-[24rem] flex-col gap-3">
      <PageSectionHeader
        card
        icon={MessageSquare}
        title="Сообщения"
        description="Личные сообщения администраторов и абонентов."
      />

      <div className="flex min-h-0 flex-1 gap-3">
        <aside
          className={cn(
            'w-full min-w-0 flex-col gap-2 md:flex md:max-w-xs',
            hasSelected ? 'hidden md:flex' : 'flex',
          )}
        >
          <div className="flex items-center gap-2">
            <Input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Поиск по логину"
              aria-label="Поиск по логину"
            />
            <Button
              type="button"
              size="sm"
              variant={unreadOnly ? 'default' : 'outline'}
              aria-pressed={unreadOnly}
              onClick={() => setUnreadOnly((prev) => !prev)}
            >
              Непрочитанные
            </Button>
          </div>
          <div className="min-h-0 flex-1 space-y-1 overflow-y-auto rounded-lg border p-1">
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
                  Диалогов пока нет. Чтобы написать первым, откройте карточку абонента → «Сообщения».
                </p>
              )
            )}
            {!firstLoad &&
              threads.map((thread) => (
                <button
                  key={thread.user_id}
                  type="button"
                  onClick={() => openThread(thread.user_id)}
                  className={cn(
                    'flex w-full flex-col gap-0.5 rounded-lg px-2 py-2 text-left hover:bg-muted/60',
                    thread.user_id === selectedId && 'bg-muted',
                  )}
                >
                  <span className="flex items-center gap-2">
                    <span className="truncate text-sm font-medium">{thread.username}</span>
                    {thread.unread_count > 0 && (
                      <Badge variant="destructive" className="text-[10px]">
                        {thread.unread_count > 9 ? '9+' : thread.unread_count}
                      </Badge>
                    )}
                    <span className="ml-auto shrink-0 text-[10px] tabular-nums text-muted-foreground">
                      {formatRelative(thread.last_at)}
                    </span>
                  </span>
                  <span className="block w-full truncate text-xs text-muted-foreground">
                    {thread.last_direction === 'out' ? 'Админ: ' : ''}
                    {thread.last_text}
                  </span>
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
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="md:hidden"
                  onClick={() => openThread(null)}
                  aria-label="Назад к списку диалогов"
                >
                  <ChevronLeft size={16} />
                </Button>
                <MessageSquare size={16} aria-hidden />
                {selected ? (
                  <Link
                    to={`/users/${selected.user_id}`}
                    title="Открыть карточку абонента"
                    className="truncate text-sm font-medium text-primary underline-offset-4 hover:underline"
                  >
                    {selected.username}
                  </Link>
                ) : (
                  <span className="truncate text-sm font-medium">
                    {firstLoad ? 'Загрузка…' : `Абонент #${selectedId}`}
                  </span>
                )}
              </div>
              {firstLoad && !selected ? (
                <p className="text-xs text-muted-foreground">Загрузка…</p>
              ) : selected ? (
                <ChatThread
                  key={selected.user_id}
                  userId={selectedId}
                  onSent={handleSent}
                  onRead={handleRead}
                />
              ) : error ? (
                <div className="flex flex-1 items-center justify-center rounded-lg border">
                  <EmptyState
                    icon={MessageSquare}
                    title="Не удалось открыть диалог"
                    description={error}
                    action={
                      <Button type="button" size="sm" variant="outline" onClick={() => void load()}>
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
              <EmptyState
                icon={MessageSquare}
                title="Выберите диалог"
                description="Откройте диалог из списка слева, чтобы прочитать сообщения."
              />
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
