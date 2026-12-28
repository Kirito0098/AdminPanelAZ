import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from '@/api/client'
import {
  getMessageAttachment,
  getUserMessages,
  markMessagesRead,
  sendUserMessage,
} from '@/api/messages'
import AppDialog from '@/components/shared/AppDialog'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { formatDate, formatTime } from '@/lib/datetime'
import { cn } from '@/lib/utils'
import type { UserMessageItem } from '@/types'

const MESSAGE_MAX_LEN = 4096
const ADMIN_REPLY_PREFIX = 'Сообщение от администратора:'
const REPLY_MAX_LEN = MESSAGE_MAX_LEN - ADMIN_REPLY_PREFIX.length - 1


function MessageAttachment({ userId, messageId }: { userId: number; messageId: number }) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [url, setUrl] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [failed, setFailed] = useState(false)
  const [previewOpen, setPreviewOpen] = useState(false)
  const requestedRef = useRef(false)

  const load = useCallback(
    (retry = false) => {
      if (requestedRef.current && !retry) return
      requestedRef.current = true
      setFailed(false)
      setLoading(true)
      getMessageAttachment(userId, messageId)
        .then((blob) => {
          setUrl(URL.createObjectURL(blob))
        })
        .catch(() => {
          setFailed(true)
        })
        .finally(() => {
          setLoading(false)
        })
    },
    [userId, messageId],
  )

  useEffect(() => {
    return () => {
      if (url) URL.revokeObjectURL(url)
    }
  }, [url])

  useEffect(() => {
    const element = containerRef.current
    if (!element || requestedRef.current) return
    if (typeof IntersectionObserver === 'undefined') {
      load()
      return
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          load()
          observer.disconnect()
        }
      },
      { rootMargin: '200px' },
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [load])

  if (!url) {
    return (
      <div ref={containerRef} className="mt-1">
        <button
          type="button"
          onClick={() => load(failed)}
          disabled={loading}
          className="text-[10px] text-primary underline underline-offset-2 disabled:opacity-60"
        >
          {failed
            ? 'Не удалось загрузить фото — повторить'
            : loading
              ? 'Загрузка фото…'
              : 'Показать фото'}
        </button>
      </div>
    )
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setPreviewOpen(true)}
        className="mt-2 block cursor-zoom-in"
        aria-label="Открыть фото"
      >
        <img
          src={url}
          alt="Фото из переписки"
          className="max-h-64 w-auto rounded-md border border-border/60"
        />
      </button>
      <AppDialog
        open={previewOpen}
        onOpenChange={setPreviewOpen}
        title="Фото из переписки"
        description="Нажмите вне фото или Esc, чтобы закрыть"
        size="xl"
      >
        <img
          src={url}
          alt="Фото из переписки"
          className="mx-auto max-h-[70dvh] w-auto cursor-zoom-out rounded-lg object-contain"
          onClick={() => setPreviewOpen(false)}
        />
      </AppDialog>
    </>
  )
}

const PAGE_SIZE = 100

/** Черновики живут, пока открыта панель: другой диалог или закрытая карточка их не стирает. */
const drafts = new Map<number, string>()

interface ChatThreadProps {
  userId: number
  onSent?: () => void
  onRead?: () => void
}

/** Лента диалога с абонентом: история и поле ответа (Enter — отправить). */
export default function ChatThread({ userId, onSent, onRead }: ChatThreadProps) {
  const [messages, setMessages] = useState<UserMessageItem[]>([])
  const [draft, setDraftState] = useState(() => drafts.get(userId) ?? '')
  const setDraft = useCallback(
    (value: string) => {
      if (value) drafts.set(userId, value)
      else drafts.delete(userId)
      setDraftState(value)
    },
    [userId],
  )
  const [hasOlder, setHasOlder] = useState(false)
  const [loadingOlder, setLoadingOlder] = useState(false)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [warning, setWarning] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const loadTokenRef = useRef(0)
  const loadingRef = useRef(true)
  // Колбэки держим в ref: иначе inline-пропсы меняют identity `load` и запускают
  // бесконечный цикл «загрузка → markRead → onRead → ре-рендер → загрузка».
  const onReadRef = useRef(onRead)
  const onSentRef = useRef(onSent)
  useEffect(() => {
    onReadRef.current = onRead
    onSentRef.current = onSent
  }, [onRead, onSent])

  const applyLoaded = useCallback((next: UserMessageItem[]) => {
    setMessages((prev) => {
      const nextMax = next.reduce((max, message) => (message.id > max ? message.id : max), 0)
      const known = new Set(next.map((message) => message.id))
      const nextMin = next.reduce((min, message) => Math.min(min, message.id), Infinity)
      // Догруженное начало переписки и только что отправленное в ответ сервера не входят.
      const kept = prev.filter(
        (message) => !known.has(message.id) && (message.id > nextMax || message.id < nextMin),
      )
      if (kept.length === 0) return next
      return [...next, ...kept].sort((a, b) => a.id - b.id)
    })
  }, [])

  const load = useCallback(async () => {
    const token = ++loadTokenRef.current
    // Смена диалога не должна показывать сообщения предыдущего абонента.
    setMessages([])
    setDraftState(drafts.get(userId) ?? '')
    setError(null)
    setLoading(true)
    loadingRef.current = true
    try {
      const loaded = await getUserMessages(userId, { limit: PAGE_SIZE })
      if (token !== loadTokenRef.current) return
      applyLoaded(loaded)
      setHasOlder(loaded.length === PAGE_SIZE)
      await markMessagesRead(
        userId,
        loaded.map((message) => message.id),
      )
      if (token !== loadTokenRef.current) return
      onReadRef.current?.()
    } catch (err) {
      if (token === loadTokenRef.current) {
        setError(err instanceof ApiError ? err.message : 'Не удалось загрузить переписку')
      }
    } finally {
      if (token === loadTokenRef.current) {
        setLoading(false)
        loadingRef.current = false
      }
    }
  }, [applyLoaded, userId])

  useEffect(() => {
    void load()
  }, [load])

  const messagesRef = useRef<UserMessageItem[]>([])
  useEffect(() => {
    messagesRef.current = messages
  }, [messages])

  // Автообновление ленты: раз в 10 с, только на видимой вкладке, без мигания.
  const refresh = useCallback(async () => {
    const token = ++loadTokenRef.current
    try {
      const next = await getUserMessages(userId, { limit: PAGE_SIZE })
      if (token !== loadTokenRef.current) return
      setError(null)
      const prev = messagesRef.current
      const same =
        prev.length >= next.length && prev[prev.length - 1]?.id === next[next.length - 1]?.id
      if (same) return
      applyLoaded(next)
      await markMessagesRead(
        userId,
        next.map((message) => message.id),
      )
      if (token !== loadTokenRef.current) return
      onReadRef.current?.()
    } catch {
      // Тик best-effort: ошибку покажет следующая ручная загрузка/открытие диалога.
    }
  }, [applyLoaded, userId])

  useEffect(() => {
    const timer = window.setInterval(() => {
      // Обновление отменило бы ещё идущую первую загрузку.
      if (document.hidden || loadingRef.current) return
      void refresh()
    }, 10_000)
    return () => window.clearInterval(timer)
  }, [refresh])

  const loadOlder = async () => {
    const first = messagesRef.current[0]
    if (!first || loadingOlder) return
    const token = loadTokenRef.current
    setLoadingOlder(true)
    try {
      const older = await getUserMessages(userId, { limit: PAGE_SIZE, beforeId: first.id })
      setMessages((prev) => {
        if (prev[0]?.id !== first.id) return prev
        return [...older, ...prev]
      })
      setHasOlder(older.length === PAGE_SIZE)
    } catch (err) {
      if (token === loadTokenRef.current) {
        setError(err instanceof ApiError ? err.message : 'Не удалось загрузить более ранние сообщения')
      }
    } finally {
      setLoadingOlder(false)
    }
  }

  // К последнему сообщению прокручиваем, когда оно сменилось, а не когда догрузили начало.
  const lastMessageId = messages[messages.length - 1]?.id
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' })
  }, [lastMessageId])

  const submit = async () => {
    const text = draft.trim()
    if (!text || busy) return
    setBusy(true)
    setError(null)
    setWarning(null)
    try {
      const result = await sendUserMessage(userId, text)
      setMessages((prev) =>
        prev.some((message) => message.id === result.message.id) ? prev : [...prev, result.message],
      )
      setDraft('')
      if (!result.delivered) setWarning(result.warning ?? 'Сообщение не доставлено')
      onSentRef.current?.()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Не удалось отправить сообщение')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      <div className="min-h-[12rem] flex-1 space-y-2 overflow-y-auto rounded-lg border bg-muted/20 p-3">
        {loading && <p className="text-xs text-muted-foreground">Загрузка…</p>}
        {!loading && !error && messages.length === 0 && (
          <p className="text-xs text-muted-foreground">Сообщений пока нет.</p>
        )}
        {hasOlder && messages.length > 0 && (
          <div className="flex justify-center">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={loadingOlder}
              onClick={() => void loadOlder()}
            >
              {loadingOlder ? 'Загрузка…' : 'Показать более ранние'}
            </Button>
          </div>
        )}
        {messages.map((message, index) => {
          const day = formatDate(message.created_at)
          const previousDay = index > 0 ? formatDate(messages[index - 1].created_at) : null
          return (
            <Fragment key={message.id}>
              {day !== previousDay && (
                <div className="flex justify-center">
                  <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] text-muted-foreground tabular-nums">
                    {formatDate(message.created_at, {
                      weekday: 'short',
                      day: 'numeric',
                      month: 'long',
                    })}
                  </span>
                </div>
              )}
              <div className={cn('flex', message.direction === 'out' ? 'justify-end' : 'justify-start')}>
                <div
                  className={cn(
                    'max-w-[80%] rounded-lg border px-3 py-2 text-sm',
                    message.direction === 'out'
                      ? 'border-primary/30 bg-primary text-primary-foreground'
                      : 'bg-background',
                  )}
                >
                  <p className="whitespace-pre-wrap break-words">{message.text}</p>
                  {message.attachment_url && (
                    <MessageAttachment userId={userId} messageId={message.id} />
                  )}
                  <p className="mt-1 text-[10px] tabular-nums opacity-70">
                    {message.direction === 'out' && <span>Админ · </span>}
                    {formatTime(message.created_at, { hour: '2-digit', minute: '2-digit' })}
                  </p>
                </div>
              </div>
            </Fragment>
          )
        })}
        <div ref={bottomRef} />
      </div>
      {warning && <p role="status" className="text-xs text-amber-700 dark:text-amber-400">{warning}</p>}
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
      <div className="flex flex-col gap-1">
        <div className="flex items-end gap-2">
          <Textarea
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault()
                void submit()
              }
            }}
            placeholder="Ответ абоненту…"
            maxLength={REPLY_MAX_LEN}
            rows={2}
            aria-label="Ответ абоненту"
            className="max-h-40 min-h-0 resize-none overflow-y-auto max-md:min-h-[44px] md:min-h-10 [field-sizing:content]"
          />
          <Button
            type="button"
            className="shrink-0"
            onClick={() => void submit()}
            disabled={busy || !draft.trim()}
          >
            {busy ? 'Отправка…' : 'Отправить'}
          </Button>
        </div>
        {draft.length > 3800 && (
          <p className="text-right text-[10px] tabular-nums text-muted-foreground">
            {draft.length} / {REPLY_MAX_LEN}
          </p>
        )}
      </div>
    </div>
  )
}
