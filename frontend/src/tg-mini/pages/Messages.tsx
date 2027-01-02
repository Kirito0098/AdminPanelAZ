import { useMemo, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ChevronLeft, Download, Loader2, Paperclip, MessagesSquare, Reply, Search, Send, X } from 'lucide-react'
import { ApiError } from '@/api/client'
import { getMessageAttachment } from '@/api/messages'
import { triggerFileDownload } from '@/lib/triggerFileDownload'
import { Button } from '@/components/ui/button'
import '../styles/conversation.css'
import { Input } from '@/components/ui/input'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import MiniPageHeader from '@/tg-mini/components/MiniPageHeader'
import MiniLoadError from '@/tg-mini/components/MiniLoadError'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { useChatDrafts, type Quote } from '@/tg-mini/context/useChatDrafts'
import {
  getTgMeMessages,
  getTgMessageLimits,
  getTgMessageThread,
  getTgMessageThreads,
  markTgMeMessagesRead,
  markTgThreadRead,
  sendTgMeMessage,
  sendTgMessageThread,
} from '@/tg-mini/api'
import { formatDateTime, formatRelative } from '@/lib/datetime'
import { useTelegramBack } from '@/tg-mini/lib/telegramBack'
import { feedMaxLength, type MessageLimits } from '@/tg-mini/lib/messageLimits'
import { threadsSubtitle } from '@/tg-mini/lib/subtitles'
import { cn } from '@/lib/utils'
import type { MessageThread, UserMessageItem } from '@/types'

const FEED_LIMIT = 50
const POLL_MS = 7_000

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback
}

function ChatAttachment({ message }: { message: UserMessageItem }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [image, setImage] = useState<Blob>()
  const [preview, setPreview] = useState('')
  const name = message.attachment_name || 'Фото.jpg'
  useEffect(() => {
    if (!image) return
    const url = URL.createObjectURL(image)
    setPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [image])

  async function open() {
    // The subscriber feed has no user_id. Never send a bearer token to a server-provided URL.
    const ids = message.attachment_url?.match(/\/messages\/(\d+)\/(\d+)\/attachment$/)
    setBusy(true)
    setError('')
    try {
      if (!ids || Number(ids[2]) !== message.id) throw new Error()
      const blob = image || await getMessageAttachment(Number(ids[1]), message.id)
      if (!image && /^image\/(png|jpeg|webp|gif)$/.test(blob.type)) setImage(blob)
      else triggerFileDownload(blob, name)
    } catch (err) {
      setError(errorText(err, 'Не удалось открыть вложение. Попробуйте ещё раз.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mini-chat-file">
      {preview && <img src={preview} alt={name} />}
      <button type="button" disabled={busy} onClick={() => void open()}>
        {busy ? <Loader2 className="animate-spin" /> : preview ? <Download /> : <Paperclip />}
        <span>{preview ? 'Скачать ' : ''}{name}</span>
      </button>
      {error && <p role="alert">{error}</p>}
    </div>
  )
}

// A polling page overlaps the loaded tail. Keep messages pushed out of that page.
function mergeFeed(prev: UserMessageItem[], next: UserMessageItem[]): UserMessageItem[] {
  if (!prev.length || !next.length) return next
  const last = prev[prev.length - 1].id
  if (next[next.length - 1].id === last) return prev
  const overlap = next.findIndex((row) => row.id === last)
  return overlap < 0 ? next : [...prev, ...next.slice(overlap + 1)]
}

function useMessageLimits(): MessageLimits | undefined {
  const [limits, setLimits] = useState<MessageLimits>()
  useEffect(() => {
    let active = true
    getTgMessageLimits()
      .then((data) => {
        if (active) setLimits(data)
      })
      .catch(() => {
        // Старый бэкенд без этого эндпоинта — остаёмся на запасных лимитах.
      })
    return () => {
      active = false
    }
  }, [])
  return limits
}

// Keep the read cursor local to this mounted conversation. A long message is
// acknowledged when its final line enters the visible feed, not when fetched.
function useReadReceipts(
  container: React.RefObject<HTMLDivElement>,
  messages: UserMessageItem[],
  userId?: number,
  onRead?: () => void,
) {
  const submitted = useRef(new Set<number>())
  const callback = useRef(onRead)
  callback.current = onRead
  useEffect(() => {
    const node = container.current
    if (!node) return
    const check = () => {
      if (document.hidden) return
      const box = node.getBoundingClientRect()
      const ids: number[] = []
      for (const row of node.querySelectorAll<HTMLElement>('[data-incoming]')) {
        const id = Number(row.dataset.incoming)
        if (submitted.current.has(id)) continue
        const rect = row.getBoundingClientRect()
        if (rect.bottom <= Math.max(0, box.top) || rect.bottom > Math.min(innerHeight, box.bottom) + 1) continue
        ids.push(id)
        submitted.current.add(id)
      }
      if (!ids.length) return
      const receipt = userId ? markTgThreadRead(userId, ids) : markTgMeMessagesRead(ids)
      void receipt.then(() => {
        callback.current?.()
        window.dispatchEvent(new Event('mini:messages-read'))
      }).catch(() => ids.forEach((id) => submitted.current.delete(id)))
    }
    check()
    node.addEventListener('scroll', check, { passive: true })
    window.addEventListener('scroll', check, { passive: true })
    window.addEventListener('resize', check)
    document.addEventListener('visibilitychange', check)
    const timer = window.setInterval(check, POLL_MS)
    return () => {
      node.removeEventListener('scroll', check)
      window.removeEventListener('scroll', check)
      window.removeEventListener('resize', check)
      document.removeEventListener('visibilitychange', check)
      window.clearInterval(timer)
    }
  }, [container, messages, userId])
}

interface ChatFeedProps {
  userId?: number
  onRead?: () => void
  messages: UserMessageItem[]
  /** Направление собственных сообщений: у абонента 'in', у админа 'out'. */
  ownDirection: 'in' | 'out'
  loading: boolean
  sending: boolean
  draft: string
  onDraftChange: (value: string) => void
  quote?: Quote
  onQuote?: (quote?: Quote) => void
  onSubmit: () => void
  placeholder: string
  emptyTitle: string
  emptyText: string
  error?: string | null
  warning?: string | null
}

function ChatFeed({
  messages: recent,
  userId,
  onRead,
  ownDirection,
  loading,
  sending,
  draft,
  onDraftChange,
  quote,
  onQuote,
  onSubmit,
  placeholder,
  emptyTitle,
  emptyText,
  error,
  warning,
}: ChatFeedProps) {
  const feed = useRef<HTMLDivElement>(null)
  const composer = useRef<HTMLTextAreaElement>(null)
  const follow = useRef(true)
  const limits = useMessageLimits()

  const [history, setHistory] = useState<UserMessageItem[]>([])
  const [earlier, setEarlier] = useState(true)
  const [fetching, setFetching] = useState(false)
  const [historyError, setHistoryError] = useState(false)
  const anchor = useRef<{ id: number; top: number } | null>(null)
  const firstRecent = recent[0]?.id ?? 0
  const messages = useMemo(() => [...history.filter((row) => row.id < firstRecent), ...recent],
    [firstRecent, history, recent])
  const hasOlder = earlier && (history.length > 0 || recent.length >= FEED_LIMIT)
  const loadOlder = async () => {
    if (fetching || !messages.length) return
    setFetching(true)
    setHistoryError(false)
    const beforeId = messages[0].id
    const params = { beforeId, limit: FEED_LIMIT }
    try {
      const rows = userId
        ? await getTgMessageThread(userId, { ...params, markRead: false })
        : await getTgMeMessages(params)
      const first = feed.current?.querySelector<HTMLElement>(`[data-message="${beforeId}"]`)
      if (first) anchor.current = { id: beforeId, top: first.getBoundingClientRect().top }
      setHistory((prev) => [...rows, ...prev])
      setEarlier(rows.length === FEED_LIMIT)
    } catch {
      setHistoryError(true)
    } finally {
      setFetching(false)
    }
  }
  useLayoutEffect(() => {
    const saved = anchor.current
    if (!saved || !feed.current) return
    const first = feed.current.querySelector<HTMLElement>(`[data-message="${saved.id}"]`)
    if (first) feed.current.scrollTop += first.getBoundingClientRect().top - saved.top
    anchor.current = null
  }, [history])

  const limit = feedMaxLength(ownDirection, limits)
  const latest = messages[messages.length - 1]
  useLayoutEffect(() => {
    const node = feed.current
    if (node && (follow.current || latest?.direction === ownDirection)) node.scrollTop = node.scrollHeight
  }, [latest?.id, latest?.direction, ownDirection])

  useReadReceipts(feed, messages, userId, onRead)

  return (
    <div className="tg-mini-chat">
      <div
        className="tg-mini-chat-feed"
        aria-live="polite"
        ref={feed}
        onScroll={({ currentTarget: node }) => {
          follow.current = node.scrollHeight - node.clientHeight - node.scrollTop < 50
        }}
      >
        {hasOlder && (
          <Button type="button" className="shrink-0 self-center" variant="ghost" disabled={fetching}
            onClick={() => void loadOlder()}>
            {fetching ? 'Загрузка…' : historyError ? 'Повторить загрузку' : 'Загрузить предыдущие'}
          </Button>
        )}
        {loading && messages.length === 0 ? (
          <p className="tg-mini-chat-note">Загрузка…</p>
        ) : messages.length === 0 && !error ? (
          <div className="tg-mini-chat-empty">
            <MessagesSquare size={22} className="text-muted-foreground" aria-hidden />
            <p className="text-sm font-medium">{emptyTitle}</p>
            <p className="text-xs text-muted-foreground">{emptyText}</p>
          </div>
        ) : (
          messages.map((message) => {
            const own = message.direction === ownDirection
            return (
              <div key={message.id} data-message={message.id}
                data-incoming={!own && !(userId && message.read_by_admin_at) ? message.id : undefined}
                className={cn('tg-mini-chat-row', own && 'is-own')}>
                <div className={cn('tg-mini-chat-bubble', own && 'is-own')}>
                  {message.reply_text && <blockquote className="mini-chat-quote">{message.reply_text}</blockquote>}
                  {message.attachment_url && <ChatAttachment message={message} />}
                  {message.text && message.text !== message.attachment_name && (
                    <p className="tg-mini-chat-text">{message.text}</p>
                  )}
                  <p className="tg-mini-chat-time">
                    {formatDateTime(message.created_at, {
                      day: '2-digit',
                      month: '2-digit',
                      hour: '2-digit',
                      minute: '2-digit',
                    })}
                  </p>
                </div>
                {onQuote && (
                  <button type="button" className="shrink-0 self-end grid place-items-center size-10 text-muted-foreground"
                    aria-label="Ответить с цитатой" disabled={sending} aria-pressed={quote?.id === message.id}
                    onClick={() => {
                      onQuote({ id: message.id, text: message.text?.slice(0, 300) || 'Вложение' })
                      composer.current?.focus()
                    }}>
                    <Reply size={16} aria-hidden />
                  </button>
                )}
              </div>
            )
          })
        )}
      </div>

      {warning && <p className="text-xs text-amber-700 dark:text-amber-400">{warning}</p>}
      {error && <p className="text-xs text-destructive">{error}</p>}
      {quote && onQuote && (
        <div className="flex items-center gap-2">
          <blockquote className="mini-chat-quote min-w-0 flex-1 line-clamp-2">{quote.text}</blockquote>
          <button type="button" className="shrink-0 grid place-items-center size-10"
            aria-label="Убрать цитату" disabled={sending} onClick={() => onQuote()}>
            <X size={16} aria-hidden />
          </button>
        </div>
      )}

      <form
        className="tg-mini-chat-composer"
        onSubmit={(event) => {
          event.preventDefault()
          onSubmit()
        }}
      >
        <textarea
          ref={composer}
          value={draft}
          onChange={(event) => onDraftChange(event.target.value)}
          onKeyDown={(event) => {
            if (
              event.key === 'Enter' &&
              !event.shiftKey &&
              !event.nativeEvent.isComposing &&
              !window.matchMedia?.('(pointer: coarse)').matches
            ) {
              event.preventDefault()
              onSubmit()
            }
          }}
          maxLength={limit}
          readOnly={sending}
          rows={2}
          placeholder={placeholder}
          aria-label={placeholder}
          className="tg-mini-chat-input"
        />
        <Button
          type="submit"
          size="icon"
          aria-label="Отправить"
          className="mini-reply-send"
          disabled={sending || !draft.trim() || draft.length > limit}
        >
          {sending ? (
            <Loader2 size={16} className="animate-spin" aria-hidden />
          ) : (
            <Send size={18} aria-hidden />
          )}
        </Button>
      </form>
      {draft.length >= limit * 0.8 && (
        <small className="self-end text-muted-foreground" role="status">
          {draft.length} / {limit}
        </small>
      )}
    </div>
  )
}

/** Абонент: свой диалог с администратором. */
function SubscriberChat() {
  const [messages, setMessages] = useState<UserMessageItem[]>([])
  const { drafts, update } = useChatDrafts()
  const draft = drafts.support?.text ?? ''
  const setDraft = (value: string) => update('support', value)
  const [loading, setLoading] = useState(true)
  const [sending, setSending] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true)
      try {
        const next = await getTgMeMessages({ limit: FEED_LIMIT })
        setMessages((prev) => mergeFeed(prev, next))
        setError(null)
      } catch (err) {
        if (!silent) setError(errorText(err, 'Не удалось загрузить переписку'))
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [],
  )

  useEffect(() => {
    void load()
  }, [load])

  useIntervalWhenVisible(() => void load(true), POLL_MS, {
    onBecomeVisible: () => void load(true),
  })

  const refresh = async () => {
    setRefreshing(true)
    try {
      await load()
    } finally {
      setRefreshing(false)
    }
  }

  const submit = async () => {
    const text = draft.trim()
    if (!text || sending) return
    setSending(true)
    setError(null)
    try {
      await sendTgMeMessage(text)
      setDraft('')
      await load()
    } catch (err) {
      setError(errorText(err, 'Не удалось отправить сообщение'))
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="tg-mini-dashboard space-y-3">
      <MiniPageHeader
        title="Поддержка"
        subtitle="Переписка с администратором"
        onRefresh={() => void refresh()}
        refreshing={refreshing}
      />
      <ChatFeed
        messages={messages}
        ownDirection="in"
        loading={loading}
        sending={sending}
        draft={draft}
        onDraftChange={setDraft}
        onSubmit={() => void submit()}
        placeholder="Сообщение администратору…"
        emptyTitle="Сообщений пока нет"
        emptyText="Напишите администратору — ответ придёт сюда"
        error={error}
      />
    </div>
  )
}

interface AdminThreadFeedProps {
  thread: MessageThread
  onActivity: () => void
}

/** Админ: лента выбранного абонента и ответ ему. */
function AdminThreadFeed({ thread, onActivity }: AdminThreadFeedProps) {
  const { drafts, update } = useChatDrafts()
  const draft = drafts[thread.user_id]
  const [messages, setMessages] = useState<UserMessageItem[]>([])
  const [loading, setLoading] = useState(true)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [warning, setWarning] = useState<string | null>(null)

  // Колбэк в ref: его identity не должна перезапускать загрузку (иначе цикл «лента → список → лента»).
  const onActivityRef = useRef(onActivity)
  useEffect(() => {
    onActivityRef.current = onActivity
  }, [onActivity])

  const load = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true)
      try {
        const next = await getTgMessageThread(thread.user_id, {
          limit: FEED_LIMIT,
          markRead: false,
        })
        setMessages((prev) => mergeFeed(prev, next))
        setError(null)
      } catch (err) {
        if (!silent) setError(errorText(err, 'Не удалось загрузить переписку'))
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [thread.user_id],
  )

  useEffect(() => {
    void load()
  }, [load])

  useIntervalWhenVisible(() => void load(true), POLL_MS)

  const submit = async () => {
    const text = draft?.text.trim()
    if (!draft || !text || sending) return
    setSending(true)
    setError(null)
    setWarning(null)
    try {
      const result = await sendTgMessageThread(thread.user_id, text, draft.key, draft.quote?.id)
      update(thread.user_id, '')
      if (!result.delivered) {
        setWarning(result.warning ?? 'Сообщение сохранено, но не доставлено в Telegram')
      }
      await load(true)
      onActivityRef.current()
    } catch (err) {
      setError(errorText(err, 'Не удалось отправить сообщение'))
    } finally {
      setSending(false)
    }
  }

  return (
    <ChatFeed
      messages={messages}
      ownDirection="out"
      userId={thread.user_id}
      onRead={onActivity}
      loading={loading}
      sending={sending}
      draft={draft?.text ?? ''}
      onDraftChange={(value) => update(thread.user_id, value, draft?.quote)}
      quote={draft?.quote}
      onQuote={(quote) => update(thread.user_id, draft?.text ?? '', quote)}
      onSubmit={() => void submit()}
      placeholder="Ответ абоненту…"
      emptyTitle="Сообщений пока нет"
      emptyText="Ответ появится в диалоге и уйдёт абоненту в Telegram"
      error={error}
      warning={warning}
    />
  )
}

/** Админ: список диалогов и лента выбранного абонента. */
function AdminChat({ unread }: { unread: boolean }) {
  const [threads, setThreads] = useState<MessageThread[]>([])
  const [pages, setPages] = useState<number[]>([])
  const [hasNext, setHasNext] = useState(false)
  const [filter, changeFilter] = useState<'all' | 'pending' | 'unread'>(unread ? 'unread' : 'all')
  const { drafts } = useChatDrafts()
  const request = useRef(0)
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const setFilter = (value: typeof filter) => {
    setPages([])
    changeFilter(value)
  }
  const [selected, setSelected] = useState<MessageThread | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (search.trim() === query) return
    const timer = window.setTimeout(() => {
      setPages([])
      setQuery(search.trim())
    }, 300)
    return () => window.clearTimeout(timer)
  }, [search, query])

  const loadThreads = useCallback(
    async (silent = false) => {
      const id = ++request.current
      if (!silent) setLoading(true)
      try {
        const data = await getTgMessageThreads({ q: query || undefined, filter, before: pages[pages.length - 1], limit: FEED_LIMIT + 1 })
        if (request.current !== id) return
        setThreads(data.slice(0, FEED_LIMIT))
        setHasNext(data.length > FEED_LIMIT)
        setError(null)
      } catch (err) {
        if (request.current === id && !silent) setError(errorText(err, 'Не удалось загрузить диалоги'))
      } finally {
        if (request.current === id) setLoading(false)
      }
    },
    [query, filter, pages],
  )

  useEffect(() => {
    void loadThreads()
  }, [loadThreads])

  // Пока открыт диалог, список не опрашиваем: лента сама обновляет его после чтения/отправки.
  useIntervalWhenVisible(() => void loadThreads(true), POLL_MS, {
    enabled: selected == null,
    onBecomeVisible: () => {
      if (selected == null) void loadThreads(true)
    },
  })

  const refreshThreads = useCallback(() => {
    void loadThreads(true)
  }, [loadThreads])

  const refresh = async () => {
    setRefreshing(true)
    try {
      await loadThreads()
    } finally {
      setRefreshing(false)
    }
  }

  const closeThread = useCallback(() => {
    setSelected(null)
    refreshThreads()
  }, [refreshThreads])
  useTelegramBack(selected != null, closeThread)

  if (selected) {
    return (
      <div className="tg-mini-dashboard space-y-3">
        <div className="tg-mini-chat-head">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="gap-1 px-2"
            onClick={closeThread}
            aria-label="Назад к списку диалогов"
          >
            <ChevronLeft size={16} aria-hidden />
            Назад
          </Button>
          <span className="truncate text-sm font-medium">{selected.username}</span>
        </div>
        <AdminThreadFeed
          key={selected.user_id}
          thread={selected}
          onActivity={refreshThreads}
        />
      </div>
    )
  }

  const visible = threads
  const labels = { all: 'Все', pending: 'Без ответа', unread: 'Новые' }
  return (
    <div className="tg-mini-dashboard space-y-3">
      <MiniPageHeader
        title="Обращения"
        subtitle={hasNext || pages.length ? `Страница ${pages.length + 1}` : threadsSubtitle(threads.length)}
        onRefresh={() => void refresh()}
        refreshing={refreshing}
      />
      <div className="mini-sections" role="group" aria-label="Фильтр обращений">
        {(['all', 'pending', 'unread'] as const).map((key) => (
          <button key={key} type="button" aria-pressed={key === filter} onClick={() => setFilter(key)}>
            {labels[key]}
          </button>
        ))}
      </div>
      <div className="tg-mini-search-wrap">
        <Search size={16} className="tg-mini-search-icon" aria-hidden />
        <Input
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          maxLength={64}
          placeholder="Поиск по логину"
          className="tg-mini-search-input pr-11"
          aria-label="Поиск диалогов"
        />
        {search && (
          <button
            className="mini-search-reset"
            type="button"
            aria-label="Очистить поиск"
            onClick={() => setSearch('')}
          >
            <X size={16} />
          </button>
        )}
      </div>
      {error && <MiniLoadError error={error} onRetry={() => void loadThreads()} retrying={loading} />}
      {loading && !threads.length ? (
        <div className="tg-mini-skeleton tg-mini-skeleton-section" aria-busy="true" />
      ) : !error && !visible.length ? (
        <div className="tg-mini-filter-empty">
          <MessagesSquare size={24} className="text-primary" aria-hidden />
          <p className="text-sm font-medium">
            {pages.length ? 'На этой странице больше нет обращений' : query
              ? 'Нет совпадений'
              : filter === 'pending'
                ? 'Все обращения получили ответ'
                : filter === 'unread'
                  ? 'Нет новых обращений'
                  : 'Нет обращений'}
          </p>
          {query || filter !== 'all' ? (
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setSearch('')
                setFilter('all')
              }}
            >
              Показать все
            </Button>
          ) : (
            <p className="text-xs text-muted-foreground">Здесь появятся сообщения абонентов</p>
          )}
        </div>
      ) : (
        visible.length > 0 && (
          <div className="mini-inbox">
            {visible.map((thread) => (
              <button
                type="button"
                key={thread.user_id}
                className="tg-mini-chat-thread"
                onClick={() => setSelected(thread)}
              >
                <span className="mini-initials" aria-hidden>
                  {thread.username.slice(0, 2).toUpperCase()}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-2">
                    <strong className="truncate text-sm font-semibold">{thread.username}</strong>
                    <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                      {formatRelative(thread.last_at)}
                    </span>
                  </span>
                  <span className="mt-1 flex items-center gap-2">
                    <span className="min-w-0 flex-1 truncate text-sm text-muted-foreground">
                      {drafts[thread.user_id] ? (
                        <span className="text-primary">Черновик</span>
                      ) : (
                        <>
                          {thread.last_direction === 'out' ? 'Вы · ' : ''}
                          {thread.last_text}
                        </>
                      )}
                    </span>
                    {thread.unread_count > 0 && (
                      <span className="mini-unread" aria-label={'Непрочитанных ' + thread.unread_count}>
                        {thread.unread_count > 9 ? '9+' : thread.unread_count}
                      </span>
                    )}
                  </span>
                </span>
              </button>
            ))}
          </div>
        )
      )}
      {(hasNext || pages.length > 0) && (
        <div className="flex items-center justify-between gap-2">
          <Button type="button" variant="outline" disabled={!pages.length || loading}
            onClick={() => setPages((prev) => prev.slice(0, -1))}>Назад</Button>
          <Button type="button" variant="outline" disabled={!hasNext || loading}
            onClick={() => setPages((prev) => [...prev, threads[threads.length - 1].last_message_id])}>Далее</Button>
        </div>
      )}
    </div>
  )
}

export default function Messages({ unread = false }: { unread?: boolean }) {
  const { isAdmin } = useTgAuth()
  return isAdmin ? <AdminChat unread={unread} /> : <SubscriberChat />
}
