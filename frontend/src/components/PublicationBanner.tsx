import { useEffect, useRef, useState } from 'react'
import { ApiError, decidePublication, getPendingPublication, type PendingPublication } from '@/api/client'
import { Button } from '@/components/ui/button'
import { useNotifications } from '@/context/NotificationContext'
import { useBackgroundTaskState } from '@/context/ProgressContext'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { isDocumentHidden, useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'

type Snapshot = PendingPublication & { deadline: number }

export default function PublicationBanner({ onPendingChange }: { onPendingChange: (value: boolean) => void }) {
  const { error, success } = useNotifications()
  const { backgroundTaskPolling } = useBackgroundTaskState()
  const readonly = useHaReplicaReadonly()
  const [pending, setPending] = useState<Snapshot | null>(null)
  const [offline, setOffline] = useState(false)
  const [saving, setSaving] = useState(false)
  const [now, setNow] = useState(Date.now)
  const request = useRef(0)
  const hasPending = !!pending

  useEffect(() => {
    onPendingChange(hasPending)
  }, [hasPending, onPendingChange])
  useEffect(() => () => {
    request.current++
    onPendingChange(false)
  }, [onPendingChange])

  async function refresh() {
    const id = ++request.current
    try {
      const data = await getPendingPublication()
      if (id !== request.current) return
      const received = Date.now()
      setNow(received)
      setPending(data && { ...data, deadline: received + data.remaining_seconds * 1000 })
      setOffline(false)
    } catch {
      // Перезапуск не сбрасывает серверный таймер. Сохраняем последний ответ до восстановления связи.
      if (id === request.current) setOffline(true)
    }
  }

  useEffect(() => {
    if (!saving && !isDocumentHidden()) void refresh()
  }, [saving, backgroundTaskPolling])
  useIntervalWhenVisible(refresh, pending || offline || backgroundTaskPolling ? 5000 : 30000, {
    enabled: !saving, onBecomeVisible: refresh,
  })
  const tick = () => setNow(Date.now())
  useIntervalWhenVisible(tick, 1000, { enabled: hasPending, onBecomeVisible: tick })

  if (!pending) return null
  const remaining = Math.max(0, Math.ceil((pending.deadline - now) / 1000))
  const disabled = readonly || saving || !remaining

  async function decide(action: 'confirm' | 'cancel') {
    if (!pending || disabled || Date.now() >= pending.deadline || (action === 'confirm' && !pending.can_confirm)) return
    // Поздний GET не должен воскресить уже подтверждённую публикацию.
    const id = ++request.current
    setSaving(true)
    try {
      const result = await decidePublication(action, pending.operation_id)
      if (id !== request.current) return
      setPending(null)
      success(result.message)
    } catch (err) {
      if (id === request.current) error(err instanceof ApiError ? err.message : 'Не удалось узнать результат. Проверяем состояние публикации.')
    } finally {
      if (id === request.current) setSaving(false)
    }
  }

  return (
    <section className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-500/50 bg-amber-500/10 p-4 text-sm">
      <div className="min-w-0 flex-1 basis-72 space-y-1">
        <p className="font-semibold">
          {remaining ? <>До возврата прежних настроек: <span role="timer" className="tabular-nums">{remaining} с</span></>
            : 'Время подтверждения истекло. Проверьте прежний адрес панели.'}
        </p>
        {remaining > 0 && <>
          <p>{readonly ? 'На реплике изменения недоступны. Выберите основной узел.'
            : pending.can_confirm ? 'Если панель работает, подтвердите публикацию.'
              : 'Для подтверждения откройте новый адрес и войдите как администратор.'}</p>
          <a className="block break-all font-mono text-primary underline" href={pending.access_url}
            target="_blank" rel="noopener noreferrer">{pending.access_url}</a>
        </>}
        {offline && <p role="status">Нет связи с панелью. Повторяем проверку. Таймер на сервере продолжает идти.</p>}
      </div>
      {remaining > 0 && !readonly && <div className="flex flex-wrap gap-2">
        {pending.can_confirm && <Button disabled={disabled} onClick={() => void decide('confirm')}>Подтвердить публикацию</Button>}
        <Button variant="outline" disabled={disabled} onClick={() => void decide('cancel')}>Отменить публикацию</Button>
      </div>}
    </section>
  )
}
