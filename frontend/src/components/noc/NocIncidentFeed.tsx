import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, ChevronRight, Info } from 'lucide-react'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { formatDateTime } from '@/lib/datetime'
import { cn } from '@/lib/utils'
import type { NocIncidentItem } from '@/types'

const KIND_LABELS: Record<string, string> = {
  alert_rule: 'Правило',
  node_offline: 'Узел',
  node_error: 'Узел',
  node_unhealthy: 'Узел',
  service_down: 'Служба',
  cidr_failure: 'CIDR',
}

const COLLAPSED_COUNT = 2

type NocIncidentFeedProps = {
  items: NocIncidentItem[]
  /** Лента не ответила: молчание выглядело бы как «всё в порядке». */
  failed?: boolean
}

function IncidentRow({ item }: { item: NocIncidentItem }) {
  const Icon = item.severity === 'danger' ? AlertTriangle : Info
  return (
    <li className="py-2 first:pt-0 last:pb-0">
      <div className="flex items-start gap-2">
        <Icon
          size={14}
          className={cn(
            'mt-0.5 shrink-0',
            item.severity === 'danger' && 'text-destructive',
            item.severity === 'warning' && 'text-amber-600',
          )}
        />
        <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={item.severity === 'danger' ? 'destructive' : 'secondary'} className="text-[10px]">
              {KIND_LABELS[item.kind] ?? 'Событие'}
            </Badge>
            {item.resolved && <span className="text-xs text-success">Решён</span>}
            {item.href ? (
              <Link
                to={item.href}
                className="inline-flex min-w-0 items-center gap-1 py-1 text-sm font-medium text-foreground underline-offset-2 hover:underline"
              >
                <span className="min-w-0 break-words">{item.title}</span>
                <ChevronRight size={12} className="shrink-0" />
              </Link>
            ) : (
              <span className="text-sm font-medium text-foreground">{item.title}</span>
            )}
          </div>
          {item.detail && <p className="mt-0.5 break-words text-xs text-muted-foreground">{item.detail}</p>}
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            {item.resolved || item.kind === 'cidr_failure'
              ? formatDateTime(item.at)
              : item.at
                ? `с ${formatDateTime(item.at)}`
                : 'сейчас'}
          </p>
        </div>
      </div>
    </li>
  )
}

function IncidentList({ items }: { items: NocIncidentItem[] }) {
  const [expanded, setExpanded] = useState(false)
  const hidden = items.length - COLLAPSED_COUNT
  return (
    <>
      <ul className="divide-y divide-border/60">
        {(expanded ? items : items.slice(0, COLLAPSED_COUNT)).map((item) => (
          <IncidentRow key={item.id} item={item} />
        ))}
      </ul>
      {hidden > 0 && (
        <Button
          variant="ghost"
          size="sm"
          className="mt-1"
          aria-expanded={expanded}
          onClick={() => setExpanded((value) => !value)}
        >
          {expanded ? 'Свернуть' : `Показать ещё ${hidden}`}
        </Button>
      )}
    </>
  )
}

export default function NocIncidentFeed({ items, failed = false }: NocIncidentFeedProps) {
  const current = items.filter((item) => !item.resolved)
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('all')
  const search = query.trim().toLowerCase()
  const matching = items.filter((item) => {
    if (status === 'open' && item.resolved) return false
    if (status === 'resolved' && !item.resolved) return false
    return [item.title, item.detail, item.id, KIND_LABELS[item.kind]].join(' ').toLowerCase().includes(search)
  })

  return (
    <>
      {failed && (
        <SettingsAlert variant="warning" title="Не удалось проверить инциденты">
          {items.length ? 'Ниже — данные последней удачной проверки.' : 'Есть ли сейчас сбои, неизвестно.'}
        </SettingsAlert>
      )}
      {current.length > 0 && (
        <SettingsAlert
          variant={current.some((i) => i.severity === 'danger') ? 'danger' : 'warning'}
          title={`Инциденты сейчас: ${current.length}`}
        >
          <IncidentList items={current} />
        </SettingsAlert>
      )}
      {items.length > 0 && (
        <details className="watch-nodes">
          <summary>
            Журнал инцидентов
            <span>{items.length}</span>
          </summary>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input
              type="search"
              aria-label="Поиск по инцидентам"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Название, узел или номер"
              className="min-w-0 flex-1 bg-background"
            />
            <select
              className="rounded-lg border bg-background px-3 py-2 text-sm text-foreground"
              aria-label="Статус инцидента"
              value={status}
              onChange={(event) => setStatus(event.target.value)}
            >
              <option value="all">Все статусы</option>
              <option value="open">Открытые</option>
              <option value="resolved">Решённые</option>
            </select>
          </div>
          {matching.length > 0 ? (
            <ul className="mt-2 max-h-96 divide-y overflow-auto">
              {matching.map((item) => (
                <IncidentRow key={item.id} item={item} />
              ))}
            </ul>
          ) : (
            <p className="mt-3" role="status">
              Таких инцидентов нет
            </p>
          )}
        </details>
      )}
    </>
  )
}
