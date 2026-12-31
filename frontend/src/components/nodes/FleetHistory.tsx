import { useEffect, useState } from 'react'
import { getActionLogs } from '@/api/client'
import { actionLogLabel } from '@/lib/actionLogLabels'
import { formatDateTime } from '@/lib/datetime'
import type { ActionLogEntry } from '@/types'
import { Input } from '@/components/ui/input'
import Spinner from '@/components/ui/Spinner'
import LoadError from '@/components/shared/LoadError'

export default function FleetHistory({ refreshing }: { refreshing: boolean }) {
  const [entries, setEntries] = useState<ActionLogEntry[] | null>(null)
  const [query, setQuery] = useState('')
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    if (refreshing) return
    let cancelled = false
    setFailed(false)
    getActionLogs()
      .then((logs) => {
        if (!cancelled) setEntries(logs.filter((l) => /^(node_|nodes_|proxy_|ha_)/.test(l.action)))
      })
      .catch(() => {
        if (!cancelled) setFailed(true)
      })
    return () => {
      cancelled = true
    }
  }, [refreshing, retry])
  if (failed)
    return (
      <LoadError
        title="Журнал недоступен"
        message="Не удалось загрузить историю действий."
        onRetry={() => setRetry((x) => x + 1)}
      />
    )
  if (!entries) return <Spinner label="Загрузка истории…" />
  const items = entries.filter((item) =>
    [item.username, actionLogLabel(item.action), item.details]
      .join(' ')
      .toLowerCase()
      .includes(query.trim().toLowerCase()),
  )
  return (
    <section className="fl-box space-y-3">
      <h2>История действий · {items.length}</h2>
      <p className="text-sm text-muted-foreground">
        События инфраструктуры среди последних 100 записей журнала панели.
      </p>
      <Input
        type="search"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        aria-label="Поиск по истории"
        placeholder="Действие, объект или администратор"
      />
      {items.map((item) => (
        <details key={item.id} className="border-t pt-3">
          <summary className="cursor-pointer">
            <span className="text-xs text-muted-foreground">
              {formatDateTime(item.created_at)} · {item.username || 'Система'}
            </span>{' '}
            · {actionLogLabel(item.action)}
          </summary>
          <p className="mt-2 text-sm text-muted-foreground">{item.details || 'Без дополнительных сведений'}</p>
        </details>
      ))}
      {!items.length && <p>{query ? 'Нет совпадений' : 'В последних записях нет действий с инфраструктурой'}</p>}
    </section>
  )
}
