import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Download, FileText, Paperclip, Reply, SendHorizontal, X } from 'lucide-react'
import CaseTools, { type Support } from './CaseTools'
import { triggerFileDownload } from '@/lib/triggerFileDownload'
import { ApiError } from '@/api/client'
import { useAuth } from '@/context/AuthContext'
import { randomId } from '@/lib/randomId'
import { getMessageAttachment, getUserMessages, markMessagesRead, sendUserMessage } from '@/api/messages'
import AppDialog from '@/components/shared/AppDialog'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { formatDate, formatTime } from '@/lib/datetime'
import { cn } from '@/lib/utils'
import type { UserMessageItem } from '@/types'
import './Messages.css'

async function markLoadedRead(userId: number, items: UserMessageItem[]) {
  const { marked } = await markMessagesRead(
    userId,
    items.map((item) => item.id),
  )
  if (marked > 0) window.dispatchEvent(new Event('messages-read'))
}

const MESSAGE_MAX_LEN = 4096
const ADMIN_REPLY_PREFIX = 'Сообщение от администратора:'
const REPLY_MAX_LEN = MESSAGE_MAX_LEN - ADMIN_REPLY_PREFIX.length - 1

function Attachment({ userId, message }: { userId: number; message: UserMessageItem }) {
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  if (!message.attachment_mime || /^image\/(jpeg|png|gif|webp)$/i.test(message.attachment_mime)) {
    return <MessageAttachment userId={userId} messageId={message.id} name={message.attachment_name} />
  }

  const name = message.attachment_name || 'Вложение'
  async function download() {
    setBusy(true)
    setFailed(false)
    try {
      triggerFileDownload(await getMessageAttachment(userId, message.id), name)
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }
  return (
    <button type="button" className="case-file" disabled={busy} onClick={() => void download()}>
      <FileText size={16} className="shrink-0" />
      {failed ? 'Не удалось скачать. Повторить · ' : busy ? 'Загрузка · ' : ''}
      {name}
    </button>
  )
}

function MessageAttachment({ userId, messageId, name }: { userId: number; messageId: number; name?: string | null }) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [url, setUrl] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [failed, setFailed] = useState(false)
  const [previewOpen, setPreviewOpen] = useState(false)
  const requestedRef = useRef(false)
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const load = useCallback(
    (retry = false) => {
      if (requestedRef.current && !retry) return
      requestedRef.current = true
      setFailed(false)
      setLoading(true)
      getMessageAttachment(userId, messageId)
        .then((blob) => {
          if (mounted.current) setUrl(URL.createObjectURL(blob))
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
          {failed ? 'Не удалось загрузить фото — повторить' : loading ? 'Загрузка фото…' : 'Показать фото'}
        </button>
      </div>
    )
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setPreviewOpen(true)}
        className="case-image mt-2 block cursor-zoom-in"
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
        description={name || 'Нажмите на фото или Esc, чтобы закрыть'}
        footer={
          <Button asChild variant="outline">
            <a href={url} download={name || 'Фото'}>
              <Download size={16} aria-hidden />
              Скачать фото
            </a>
          </Button>
        }
        size="xl"
      >
        <button type="button" className="mx-auto block cursor-zoom-out" onClick={() => setPreviewOpen(false)} aria-label="Закрыть фото">
          <img src={url} alt="Фото из переписки" className="max-h-[60dvh] w-auto rounded-lg object-contain" />
        </button>
      </AppDialog>
    </>
  )
}

const PAGE_SIZE = 100

/** Черновики живут, пока открыта панель: другой диалог или закрытая карточка их не стирает. */
interface Draft {
  text: string
  quote?: UserMessageItem
  file?: File
  key?: string
  busy?: boolean
  error?: string
}

const emptyDraft: Draft = { text: '' }
const drafts = new Map<string, Draft>()
const listeners = new Set<() => void>()

function subscribe(notify: () => void) {
  listeners.add(notify)
  return () => { listeners.delete(notify) }
}

function storeDraft(scope: string, value: Draft) {
  if (value.text || value.file || value.quote) drafts.set(scope, value)
  else drafts.delete(scope)
  listeners.forEach((notify) => notify())
}

interface ChatThreadProps {
  userId: number
  support?: Support
  onSent?: () => void
  onRead?: () => void
}

/** Лента диалога с абонентом: история и поле ответа (Enter — отправить). */
export default function ChatThread({ userId, support, onSent, onRead }: ChatThreadProps) {
  const [messages, setMessages] = useState<UserMessageItem[]>([])
  const { user } = useAuth()
  const scope = `${user?.id}:${userId}`
  const current = useSyncExternalStore(subscribe, () => drafts.get(scope) ?? emptyDraft)
  const { text: draft, quote, file, busy = false, error: sendError } = current
  const edit = (change: Partial<Pick<Draft, 'text' | 'quote' | 'file'>>) => {
    const latest = drafts.get(scope) ?? emptyDraft
    if (latest.busy) return
    storeDraft(scope, { ...latest, ...change, key: undefined, error: undefined })
  }
  const [hasOlder, setHasOlder] = useState(false)
  const [loadingOlder, setLoadingOlder] = useState(false)
  const [loading, setLoading] = useState(true)
  const [warning, setWarning] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const logRef = useRef<HTMLDivElement>(null)
  const replyRef = useRef<HTMLTextAreaElement>(null)
  useLayoutEffect(() => {
    if (sendError) replyRef.current?.focus()
  }, [sendError])
  const prepend = useRef<{ first: number; height: number } | null>(null)
  const loadTokenRef = useRef(0)
  const conversationRef = useRef(0)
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
    setLoadingOlder(false)
    setHasOlder(false)
    setWarning(null)
    prepend.current = null
    setError(null)
    setLoading(true)
    loadingRef.current = true
    try {
      const loaded = await getUserMessages(userId, { limit: PAGE_SIZE })
      if (token !== loadTokenRef.current) return
      applyLoaded(loaded)
      setHasOlder(loaded.length === PAGE_SIZE)
      await markLoadedRead(userId, loaded)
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
    return () => {
      loadTokenRef.current += 1
      conversationRef.current += 1
    }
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
      const same = prev.length >= next.length && prev[prev.length - 1]?.id === next[next.length - 1]?.id
      if (same) return
      applyLoaded(next)
      await markLoadedRead(userId, next)
      if (token !== loadTokenRef.current) return
      onReadRef.current?.()
    } catch {
      // Тик best-effort: ошибку покажет следующая ручная загрузка/открытие диалога.
    }
  }, [applyLoaded, userId])

  useEffect(() => {
    const timer = window.setInterval(() => {
      // Обновление отменило бы ещё идущую первую загрузку.
      if (document.hidden || loadingRef.current || loadingOlder) return
      void refresh()
    }, 10_000)
    return () => window.clearInterval(timer)
  }, [refresh, loadingOlder])

  const loadOlder = async () => {
    const first = messagesRef.current[0]
    if (!first || loadingOlder) return
    const token = loadTokenRef.current
    const conversation = conversationRef.current
    setLoadingOlder(true)
    try {
      const older = await getUserMessages(userId, { limit: PAGE_SIZE, beforeId: first.id })
      if (token !== loadTokenRef.current) return
      if (older.length && logRef.current) {
        prepend.current = { first: first.id, height: logRef.current.scrollHeight }
      }
      setMessages((prev) => {
        if (prev[0]?.id !== first.id) return prev
        return [...older, ...prev]
      })
      setHasOlder(older.length === PAGE_SIZE)
      if (older.length) {
        await markLoadedRead(userId, older)
        if (token === loadTokenRef.current) onReadRef.current?.()
      }
    } catch (err) {
      if (token === loadTokenRef.current) {
        setError(err instanceof ApiError ? err.message : 'Не удалось загрузить более ранние сообщения')
      }
    } finally {
      if (conversation === conversationRef.current) setLoadingOlder(false)
    }
  }

  // К последнему сообщению прокручиваем, когда оно сменилось, а не когда догрузили начало.
  const lastMessageId = messages[messages.length - 1]?.id
  const firstMessageId = messages[0]?.id
  useLayoutEffect(() => {
    const log = logRef.current
    if (log) log.scrollTop = log.scrollHeight
  }, [lastMessageId])

  useLayoutEffect(() => {
    const log = logRef.current
    if (log && prepend.current && firstMessageId !== prepend.current.first) {
      log.scrollTop += log.scrollHeight - prepend.current.height
      prepend.current = null
    }
  }, [firstMessageId])

  const insertText = (text: string) => {
    const next = [draft, text].filter(Boolean).join('\n')
    if (next.length > REPLY_MAX_LEN) {
      return false
    }
    edit({ text: next })
    requestAnimationFrame(() => replyRef.current?.focus())
    return true
  }

  const submit = async () => {
    const text = draft.trim()
    if ((!text && !file) || drafts.get(scope)?.busy) return
    const conversation = conversationRef.current
    const key = current.key ?? randomId()
    storeDraft(scope, { ...current, key, busy: true, error: undefined })
    setWarning(null)
    let result
    try {
      result = await sendUserMessage(userId, text, { file, reply_to_id: quote?.id, key })
    } catch (err) {
      const error = err instanceof ApiError && err.status >= 400 && err.status < 500 && err.status !== 408
        ? err.message
        : 'Результат неизвестен. Повторите без изменений, чтобы избежать дубля.'
      storeDraft(scope, { ...current, key, error })
      return
    }
    storeDraft(scope, emptyDraft)
    if (conversation !== conversationRef.current) return
    setMessages((prev) =>
      prev.some((message) => message.id === result.message.id) ? prev : [...prev, result.message],
    )
    if (!result.delivered) setWarning(`Ответ сохранён. ${result.warning ?? 'Доставка не подтверждена'}`)
    onSentRef.current?.()
  }

  return (
    <div className="mail-chat flex min-h-0 flex-1 flex-col">
      <div ref={logRef} className="mail-log" role="log" aria-label="Переписка">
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
                <div className={cn('mail-bubble', message.direction === 'out' && 'sent')}>
                  <button
                    type="button"
                    className="case-reply"
                    disabled={busy}
                    title="Ответить"
                    aria-label="Ответить на сообщение"
                    onClick={() => {
                      edit({ quote: message })
                      replyRef.current?.focus()
                    }}
                  >
                    <Reply size={15} />
                  </button>
                  {message.reply_text && <blockquote>{message.reply_text}</blockquote>}
                  {message.text && !(message.attachment_url && message.text === message.attachment_name) && (
                    <p className="whitespace-pre-wrap break-words">{message.text}</p>
                  )}
                  {message.attachment_url && <Attachment userId={userId} message={message} />}
                  <p className="mt-1 text-[10px] tabular-nums opacity-70">
                    {message.direction === 'out' && <span>Админ · </span>}
                    {formatTime(message.created_at, { hour: '2-digit', minute: '2-digit' })}
                  </p>
                </div>
              </div>
            </Fragment>
          )
        })}
      </div>
      {warning && (
        <p role="status" className="text-xs text-amber-700 dark:text-amber-400">
          {warning}
        </p>
      )}
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
      {sendError && (
        <p role="alert" className="text-xs text-destructive-text">
          {sendError}
        </p>
      )}
      <div className="mail-compose flex flex-col gap-1">
        {quote && (
          <div className="case-pending">
            <Reply size={15} />
            <span>{quote.text || quote.attachment_name || 'Вложение'}</span>
            <button
              type="button"
              aria-label="Отменить ответ"
              disabled={busy}
              onClick={() => edit({ quote: undefined })}
            >
              <X size={15} />
            </button>
          </div>
        )}
        {file && (
          <div className="case-pending">
            <Paperclip size={15} />
            <span>{file.name}</span>
            <button type="button" aria-label="Убрать файл" disabled={busy} onClick={() => edit({ file: undefined })}>
              <X size={15} />
            </button>
          </div>
        )}
        <CaseTools
          key={userId}
          userId={userId}
          support={support}
          busy={busy}
          attach={(file) => edit({ file })}
          insert={insertText}
        />
        <div className="flex items-end gap-2">
          <Textarea
            ref={replyRef}
            disabled={busy}
            value={draft}
            onChange={(event) => edit({ text: event.target.value })}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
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
            aria-label={sendError ? 'Повторить' : 'Отправить'}
            onClick={() => void submit()}
            disabled={busy || (!draft.trim() && !file)}
          >
            <SendHorizontal size={17} aria-hidden />
            <span>{busy ? 'Отправка…' : sendError ? 'Повторить' : 'Отправить'}</span>
          </Button>
        </div>
        <div className="mail-tip">
          <span>Shift + Enter · новая строка</span>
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
