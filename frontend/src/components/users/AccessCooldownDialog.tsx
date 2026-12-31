import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from '@/api/client'
import {
  getRequestsCooldown,
  releaseRequestsCooldown,
  updateRequestsCooldown,
  type CooldownBlockedItem,
  type CooldownSettings,
} from '@/api/users'
import AppDialog from '@/components/shared/AppDialog'
import LoadError from '@/components/shared/LoadError'
import Spinner from '@/components/ui/Spinner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useNotifications } from '@/context/NotificationContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { formatDateTime } from '@/lib/datetime'

/** Настройка кулдауна после отказа и список тех, с кого его можно снять. */
export default function AccessCooldownDialog({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { success, error: notifyError } = useNotifications()
  const [data, setData] = useState<CooldownSettings | null>(null)
  const [blocked, setBlocked] = useState<CooldownBlockedItem[]>([])
  const [total, setTotal] = useState(0)
  const [hours, setHours] = useState('')
  const savedHoursRef = useRef('')
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [loadError, setLoadError] = useState<string | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  const [saving, setSaving] = useState(false)
  // Список относится к фильтру: пересекающиеся ответы не должны переписывать друг друга.
  const requests = useLatestRequest(query)

  const PAGE = 50

  const load = useCallback(async () => {
    const isCurrent = requests.begin()
    setLoadError(null)
    try {
      const next = await getRequestsCooldown({ limit: PAGE, q: query || undefined })
      if (!isCurrent()) return
      setData(next)
      setBlocked(next.blocked)
      setTotal(next.total)
      // Поиск перечитывает список: набранный, но не сохранённый срок при этом не трогаем.
      const savedBefore = savedHoursRef.current
      savedHoursRef.current = String(next.hours)
      setHours((current) => (current === savedBefore ? String(next.hours) : current))
    } catch (err) {
      if (!isCurrent()) return
      const message = err instanceof ApiError ? err.message : 'Не удалось загрузить настройки паузы'
      setLoadError(message)
      notifyError(message)
    }
  }, [notifyError, query, requests])

  const loadMore = async () => {
    if (loadingMore || blocked.length >= total) return
    const isCurrent = requests.begin()
    setLoadingMore(true)
    try {
      const next = await getRequestsCooldown({ limit: PAGE, offset: blocked.length, q: query || undefined })
      if (!isCurrent()) return
      setBlocked((prev) => [...prev, ...next.blocked])
      setTotal(next.total)
    } catch {
      if (isCurrent()) notifyError('Не удалось догрузить список')
    } finally {
      // Busy-флаг снимаем безусловно: новый запрос мог сделать этот ответ ненужным,
      // но кнопка «Показать ещё» не обязана залипать.
      setLoadingMore(false)
    }
  }

  useEffect(() => {
    if (open) void load()
  }, [open, load])

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(search.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [search])

  const save = async () => {
    const value = Number.parseInt(hours, 10)
    if (!Number.isFinite(value) || value < 0 || value > 720) {
      notifyError('Пауза: целое число от 0 до 720 часов')
      return
    }
    setSaving(true)
    try {
      const next = await updateRequestsCooldown(value)
      // Ответ мутации не учитывает текущие q/offset — список перечитываем, а не подменяем.
      savedHoursRef.current = String(next.hours)
      setHours(savedHoursRef.current)
      success('Пауза сохранена')
      await load()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить паузу')
    } finally {
      setSaving(false)
    }
  }

  const release = async (telegramId: string) => {
    try {
      const result = await releaseRequestsCooldown(telegramId)
      success(result.message)
      await load()
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось снять паузу')
    }
  }

  return (
    <AppDialog
      className="ru-dialog"
      open={open}
      onOpenChange={onOpenChange}
      title="Пауза после отказа"
      description="Сколько часов после отказа нельзя подать заявку повторно и кто сейчас в кулдауне"
      size="lg"
    >
      {!data && !loadError ? (
        <Spinner label="Загрузка…" />
      ) : !data ? (
        <LoadError
          title="Не удалось загрузить паузу"
          message={loadError ?? ''}
          onRetry={() => void load()}
        />
      ) : (
        <div className="space-y-4">
          <div className="flex flex-col gap-3 rounded-lg border bg-muted/20 p-4 sm:flex-row sm:items-end sm:justify-between">
            <div className="min-w-0">
              <p className="text-sm font-medium">Пауза после отказа</p>
              <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                Сколько часов повторная заявка отклоняется. 0 — выключен.
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <Input
                type="number"
                min={0}
                max={720}
                className="h-9 w-20"
                value={hours}
                onChange={(event) => setHours(event.target.value)}
                aria-label="Часы паузы"
              />
              <Button size="sm" onClick={() => void save()} disabled={saving}>
                {saving ? '…' : 'Сохранить'}
              </Button>
            </div>
          </div>

          <div className="space-y-2">
            <Input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Поиск по TG ID или нику"
              className="h-9"
              aria-label="Поиск среди ожидающих"
            />
            <p className="text-sm font-medium">Сейчас ждут</p>
            {loadError ? (
              <LoadError title="Не удалось загрузить список" message={loadError} onRetry={() => void load()} />
            ) : blocked.length > 0 ? (
              <div className="flex flex-col gap-1">
                {blocked.map((item) => (
                  <div
                    key={item.telegram_id}
                    className="flex flex-col gap-2 rounded-lg border border-border/60 px-3 py-2 text-sm sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0">
                      <p className="break-words font-medium">{item.name}</p>
                      <p className="text-xs text-muted-foreground">
                        {item.request_type} · до {formatDateTime(item.until)}
                      </p>
                    </div>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => void release(item.telegram_id)}
                    >
                      Снять
                    </Button>
                  </div>
                ))}
                {blocked.length < total && (
                  <Button
                    variant="outline"
                    size="sm"
                    className="self-center"
                    onClick={() => void loadMore()}
                    disabled={loadingMore}
                  >
                    {loadingMore ? 'Загрузка…' : `Показать ещё (${total - blocked.length})`}
                  </Button>
                )}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">
                Никого нет — повторную заявку никто не ждёт.
              </p>
            )}
            {total > 0 && (
              <p className="text-xs text-muted-foreground">
                Показаны {blocked.length} из {total}
              </p>
            )}
          </div>
        </div>
      )}
    </AppDialog>
  )
}
