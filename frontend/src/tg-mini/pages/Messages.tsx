import { useCallback, useEffect, useRef, useState } from 'react'
import { ChevronLeft, Loader2, MessagesSquare, Search, Send, X } from 'lucide-react'
import { ApiError } from '@/api/client'
import { Button } from '@/components/ui/button'
import '../styles/conversation.css'
import { Input } from '@/components/ui/input'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import MiniPageHeader from '@/tg-mini/components/MiniPageHeader'
import MiniLoadError from '@/tg-mini/components/MiniLoadError'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import {
  getTgMeMessages,
  getTgMessageLimits,
  getTgMessageThread,
  getTgMessageThreads,
  markTgMeMessagesRead,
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

/** Лента приходит по возрастанию id (новые в конце) — сравниваем хвост, чтобы не дёргать DOM зря. */
function sameFeed(prev: UserMessageItem[], next: UserMessageItem[]): boolean {
  return prev.length === next.length && prev[prev.length - 1]?.id === next[next.length - 1]?.id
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

interface ChatFeedProps {
  messages: UserMessageItem[]
  /** Направление собственных сообщений: у абонента 'in', у админа 'out'. */
  ownDirection: 'in' | 'out'
  loading: boolean
  sending: boolean
  draft: string
  onDraftChange: (value: string) => void
  onSubmit: () => void
  placeholder: string
  emptyTitle: string
  emptyText: string
  error?: string | null
  warning?: string | null
}

function ChatFeed({
  messages,
  ownDirection,
  loading,
  sending,
  draft,
  onDraftChange,
  onSubmit,
  placeholder,
  emptyTitle,
  emptyText,
  error,
  warning,
}: ChatFeedProps) {
  const feed = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const limits = useMessageLimits()

  const limit = feedMaxLength(ownDirection, limits)
  const latest = messages[messages.length - 1]
  useEffect(() => {
    const node = feed.current
    if (node && (follow.current || latest?.direction === ownDirection)) node.scrollTop = node.scrollHeight
  }, [latest?.id, latest?.direction, ownDirection])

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
              <div key={message.id} className={cn('tg-mini-chat-row', own && 'is-own')}>
                <div className={cn('tg-mini-chat-bubble', own && 'is-own')}>
                  <p className="tg-mini-chat-text">{message.text}</p>
                  <p className="tg-mini-chat-time">
                    {formatDateTime(message.created_at, {
                      day: '2-digit',
                      month: '2-digit',
                      hour: '2-digit',
                      minute: '2-digit',
                    })}
                  </p>
                </div>
              </div>
            )
          })
        )}
      </div>

      {warning && <p className="text-xs text-amber-700 dark:text-amber-400">{warning}</p>}
      {error && <p className="text-xs text-destructive">{error}</p>}

      <form
        className="tg-mini-chat-composer"
        onSubmit={(event) => {
          event.preventDefault()
          onSubmit()
        }}
      >
        <textarea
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
  const [draft, setDraft] = useState('')
  const [loading, setLoading] = useState(true)
  const [sending, setSending] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const feedKeyRef = useRef<string | null>(null)

  const markRead = useCallback(() => {
    void markTgMeMessagesRead().catch(() => {
      // Счётчик непрочитанных не критичен — следующая загрузка повторит.
    })
  }, [])

  const load = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true)
      try {
        const next = await getTgMeMessages({ limit: FEED_LIMIT })
        const key = next.length ? `${next.length}:${next[next.length - 1].id}` : '0'
        const changed = key !== feedKeyRef.current
        feedKeyRef.current = key
        setMessages((prev) => (sameFeed(prev, next) ? prev : next))
        setError(null)
        // Тихий опрос раз в 7 с не должен писать «прочитано», если ничего не пришло.
        if (changed) markRead()
      } catch (err) {
        if (!silent) setError(errorText(err, 'Не удалось загрузить переписку'))
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [markRead],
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
        title="Чат"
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
  draft: string
  setDraft: (value: string) => void
}

/** Админ: лента выбранного абонента и ответ ему. */
function AdminThreadFeed({ thread, onActivity, draft, setDraft }: AdminThreadFeedProps) {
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
          markRead: !silent,
        })
        setMessages((prev) => (sameFeed(prev, next) ? prev : next))
        setError(null)
        // Открытие диалога помечает входящие прочитанными на сервере — обновляем список.
        if (!silent) onActivityRef.current()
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
    const text = draft.trim()
    if (!text || sending) return
    setSending(true)
    setError(null)
    setWarning(null)
    try {
      const result = await sendTgMessageThread(thread.user_id, text)
      setDraft('')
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
      loading={loading}
      sending={sending}
      draft={draft}
      onDraftChange={setDraft}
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
function AdminChat() {
  const [threads, setThreads] = useState<MessageThread[]>([])
  const [filter, setFilter] = useState<'all' | 'pending' | 'unread'>('all')
  const [drafts, setDrafts] = useState<Record<number, string>>({})
  const request = useRef(0)
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<MessageThread | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(search.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [search])

  const loadThreads = useCallback(
    async (silent = false) => {
      const id = ++request.current
      if (!silent) setLoading(true)
      try {
        const data = await getTgMessageThreads({ q: query || undefined })
        if (request.current !== id) return
        setThreads(data)
        setError(null)
      } catch (err) {
        if (request.current === id && !silent) setError(errorText(err, 'Не удалось загрузить диалоги'))
      } finally {
        if (request.current === id) setLoading(false)
      }
    },
    [query],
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
          draft={drafts[selected.user_id] ?? ''}
          setDraft={(text) =>
            setDrafts((prev) => {
              if (!text && prev[selected.user_id] !== drafts[selected.user_id]) return prev
              return { ...prev, [selected.user_id]: text }
            })
          }
        />
      </div>
    )
  }

  const groups = {
    all: threads,
    pending: threads.filter((thread) => thread.last_direction === 'in'),
    unread: threads.filter((thread) => thread.unread_count > 0),
  }
  const visible = groups[filter]
  const labels = { all: 'Все', pending: 'Без ответа', unread: 'Новые' }
  return (
    <div className="tg-mini-dashboard space-y-3">
      <MiniPageHeader
        title="Обращения"
        subtitle={threadsSubtitle(threads.length)}
        onRefresh={() => void refresh()}
        refreshing={refreshing}
      />
      <div className="mini-sections" role="group" aria-label="Фильтр обращений">
        {(['all', 'pending', 'unread'] as const).map((key) => (
          <button key={key} type="button" aria-pressed={key === filter} onClick={() => setFilter(key)}>
            {labels[key]} <span>{groups[key].length}</span>
          </button>
        ))}
      </div>
      <div className="tg-mini-search-wrap">
        <Search size={16} className="tg-mini-search-icon" aria-hidden />
        <Input
          value={search}
          onChange={(event) => setSearch(event.target.value)}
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
            {query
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
    </div>
  )
}

export default function Messages() {
  const { isAdmin } = useTgAuth()
  return isAdmin ? <AdminChat /> : <SubscriberChat />
}
