import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ApiError, deliveryHistory, retryDelivery, type DeliveryItem } from '@/api/client'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { Button } from '@/components/ui/button'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { formatDateTime } from '@/lib/datetime'

const states = { accepted: 'Принято', error: 'Ошибка', unknown: 'Исход неизвестен', suppressed: 'Пропущено' }
const filters = { ...states, test: 'Тесты' }
const reasons: Record<string, string> = {
  disabled: 'Канал выключен или бот не настроен',
  recipients: 'Нет доступных подписчиков',
  queue: 'Не принято в очередь',
  template: 'Нет шаблона сообщения',
  quiet: 'Тихие часы',
  work: 'Технические работы',
  group: 'Объединено по узлу',
  merge: 'Дубликат',
  recovery: 'Восстановления отключены',
  limit: 'Часовой лимит',
  policy: 'Канал отключён политикой',
}

function explanation(row: DeliveryItem) {
  if (row.reason) return reasons[row.reason] || 'Ограничение политики'
  if (row.state === 'unknown') return 'Подтверждения нет. Повтор может привести к дублю.'
  if (row.state !== 'error') return ''
  if (row.channel === 'panel') return 'Не удалось сохранить событие в ленте'
  if (row.code === 403) return 'Получатель не запустил бота или заблокировал его'
  if (row.code === 429) return 'Превышен лимит Telegram'
  if (row.code === 401) return 'Проверьте настройки бота'
  return row.code ? `Код Telegram: ${row.code}` : 'Нет сведений об отказе'
}

export default function DeliveryHistory({ telegram = false }: { telegram?: boolean }) {
  const readonly = useHaReplicaReadonly()
  const { isEnabled } = useFeatureModules()
  const { confirm, dialogProps } = useConfirmDialog()
  const [params, setParams] = useSearchParams()
  const [local, setLocal] = useState('')
  const raw = telegram ? local : params.get('delivery') || ''
  const result = Object.keys(filters).includes(raw) ? raw : ''
  const channel = telegram ? 'telegram' : params.get('channel') || ''
  const selected = channel === 'panel' || channel === 'telegram' ? channel : ''
  const [page, setPage] = useState<Awaited<ReturnType<typeof deliveryHistory>>>()
  const [before, setBefore] = useState<number>()
  const [version, refresh] = useState(0)
  const [busy, setBusy] = useState(true)
  const [error, fail] = useState('')
  const [feedback, report] = useState('')
  const previous = useRef('')
  useEffect(() => {
    let active = true
    const key = `${result}/${selected}/${version}`
    const reset = previous.current !== key
    previous.current = key
    if (reset) {
      setPage(undefined)
      if (before) {
        setBefore(undefined)
        return
      }
    }
    setBusy(true)
    fail('')
    void deliveryHistory(selected, result, before).then((next) => {
      if (active) setPage((old) => before && old ? { ...next, items: [...old.items, ...next.items] } : next)
    }).catch((err) => {
      if (active) fail(err instanceof ApiError ? err.message : 'Не удалось загрузить журнал')
    }).finally(() => {
      if (active) setBusy(false)
    })
    return () => { active = false }
  }, [before, selected, result, version])

  function choose(filter: string, via = selected) {
    report('')
    if (telegram) return setLocal(filter)
    const next = new URLSearchParams(params)
    if (via) next.set('channel', via)
    else next.delete('channel')
    if (filter) next.set('delivery', filter)
    else next.delete('delivery')
    setParams(next)
  }
  function retry(row: DeliveryItem, ticket: string) {
    confirm({
      title: 'Повторить отправку?',
      description: <span className="[overflow-wrap:anywhere]">Telegram · {row.who} · {row.title}. Панель проверит текущие подписки и отправит исходное сообщение только этому получателю.</span>,
      confirmLabel: 'Отправить один раз',
      onConfirm: async () => {
        try {
          const attempt = await retryDelivery(row.id, ticket)
          report(`Повтор №${attempt.id} · ${states[attempt.state]}`)
        } catch (err) {
          report(err instanceof ApiError ? err.message : 'Ответ не получен. Проверьте историю перед повтором.')
        } finally {
          refresh((v) => v + 1)
        }
      },
    })
  }
  return (
    <div className="grid min-w-0 gap-3 text-sm [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-center gap-2">
        <b>Доставка за 24 часа</b>
        {!telegram && (
          <select className="max-w-full rounded-md border bg-background p-2" aria-label="Канал доставки"
            value={selected} onChange={(e) => choose(result, e.target.value)}>
            <option value="">Все каналы</option>
            <option value="panel">Панель</option>
            <option value="telegram">Telegram</option>
          </select>
        )}
        <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => refresh((v) => v + 1)}>
          Обновить журнал
        </Button>
      </div>
      <div className="flex flex-wrap gap-2">
        {Object.entries(filters).map(([id, label]) => (
          <Button type="button" size="sm" key={id} aria-pressed={result === id}
            variant={result === id ? 'default' : 'outline'} onClick={() => choose(result === id ? '' : id)}>
            {label} · {page?.counts[id as keyof typeof filters] ?? '—'}
          </Button>
        ))}
        <Button type="button" size="sm" variant="ghost" onClick={() => choose('', '')}>Сбросить фильтры</Button>
      </div>
      <small>Ниже — весь журнал. Приём Telegram и запись в ленту не означают прочтения.</small>
      {feedback && <div role="status">{feedback}</div>}
      <div className="min-w-0 divide-y rounded-lg border">
        {page?.items.map((row) => (
          <article key={row.id} className="grid min-w-0 gap-1 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <b className="min-w-0">{row.title}</b>
              <span className={row.state === 'error' ? 'text-destructive' : 'text-muted-foreground'}>
                {row.channel === 'panel' && row.state === 'accepted' ? 'В ленте' : states[row.state]}
              </span>
            </div>
            <small className="min-w-0 text-muted-foreground">
              №{row.id} · {formatDateTime(row.at)} · {row.channel === 'panel' ? 'Панель' : 'Telegram'}
              {row.who && ` · ${row.who}`}{row.test && ' · Тест'}
              {row.node_id && ` · Узел №${row.node_id}`}{row.parent && ` · Повтор №${row.parent}`}
            </small>
            {explanation(row) && <small>{explanation(row)}</small>}
            {!readonly && isEnabled('telegram') && row.retry && row.state === 'error' && !row.test && (
              <Button type="button" className="justify-self-start" variant="outline" size="sm"
                disabled={busy} onClick={() => row.retry && retry(row, row.retry)}>Повторить отправку</Button>
            )}
          </article>
        ))}
        {!busy && !error && !page?.items.length && <p className="p-3">Нет записей по этому фильтру</p>}
      </div>
      {error && <div role="alert">{error}</div>}
      {busy && <small role="status">Загрузка…</small>}
      {page?.more && !error && <Button type="button" variant="outline" disabled={busy}
        onClick={() => setBefore(page.items[page.items.length - 1]?.id)}>Показать ещё попытки</Button>}
      <ConfirmDialogHost dialogProps={dialogProps} />
    </div>
  )
}
