import { useEffect, useState } from 'react'
import { getActionLogs } from '@/api/client'
import { actionLogLabel } from '@/lib/actionLogLabels'
import { formatDateTime, parseTimestamp } from '@/lib/datetime'
import type { ActionLogEntry, Node } from '@/types'
import { Input } from '@/components/ui/input'
import Spinner from '@/components/ui/Spinner'
import LoadError from '@/components/shared/LoadError'

import AppDialog from '@/components/shared/AppDialog'
import { ReportLines, type RouteReport } from './Fleet'
import { reportLimit } from './routeReports'
import { Button } from '@/components/ui/button'

const outcomes = { ok: 'Успешно', error: 'Проблема', pending: 'В работе', unknown: 'Нет данных' }
type Outcome = keyof typeof outcomes

function logObject(details: string, nodes: Node[]) {
  const name = details.match(/(?:^|, )(?:name|node|group)=([^,]+)/)?.[1]
  const id = details.match(/(?:^|, )node_id=(\d+)/)?.[1]
  return name || (id && (nodes.find((node) => node.id === Number(id))?.name || 'Узел №' + id)) || 'Инфраструктура'
}

export default function FleetHistory({
  refreshing,
  reports,
  nodes,
}: {
  refreshing: boolean
  reports: RouteReport[]
  nodes: Node[]
}) {
  const [object, setObject] = useState('')
  const [action, setAction] = useState('')
  const [outcome, setOutcome] = useState('')
  const [selected, select] = useState<RouteReport | null>(null)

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

  const checks = reports.map((report, i) => {
    const issues = report.checks.filter((line) => line.result !== 'ok')
    const result: Outcome = issues.some((line) => line.result === 'error') ? 'error' : issues.length ? 'unknown' : 'ok'
    return {
      id: 'check-' + report.at + i,
      at: report.at,
      name: report.node,
      action: 'Проверка маршрута',
      result,
      title: 'Проверка маршрута · ' + report.path,
      detail: issues.map((line) => line.name + ' · ' + line.detail).join('; '),
      report,
    }
  })
  const log = (entries || []).map((item) => ({
    id: 'log-' + item.id,
    at: item.created_at,
    name: logObject(item.details || '', nodes),
    action: actionLogLabel(item.action),
    title: actionLogLabel(item.action) + ' · ' + (item.username || 'Система'),
    detail: item.details || '',
    result: item.outcome ?? 'unknown',
    report: null,
  }))
  const all = [...checks, ...log].sort((a, b) =>
    (parseTimestamp(b.at)?.getTime() ?? 0) - (parseTimestamp(a.at)?.getTime() ?? 0),
  )
  const items = all.filter(
    (row) =>
      (!object || object === row.name) &&
      (!action || action === row.action) &&
      (!outcome || outcome === row.result) &&
      [row.name, row.title, row.detail].join(' ').toLowerCase().includes(query.trim().toLowerCase()),
  )
  return (
    <section className="fl-box space-y-3 fi-history">
      <h2>История действий · {items.length}</h2>
      <p className="text-sm text-muted-foreground">
        В этом браузере хранится до {reportLimit} проверок для каждой точки входа. События панели — из последних
        100 записей журнала. «Нет данных» означает, что итог не подтверждён.
      </p>
      <div className="fi-history-controls">
        <select aria-label="Объект" value={object} onChange={(e) => setObject(e.target.value)}>
          <option value="">Все объекты</option>
          {Array.from(new Set(all.map((row) => row.name))).map((name) => (
            <option key={name}>{name}</option>
          ))}
        </select>
        <select aria-label="Действие" value={action} onChange={(e) => setAction(e.target.value)}>
          <option value="">Все действия</option>
          {Array.from(new Set(all.map((row) => row.action))).map((name) => (
            <option key={name}>{name}</option>
          ))}
        </select>
        <select aria-label="Результат" value={outcome} onChange={(e) => setOutcome(e.target.value)}>
          <option value="">Все результаты</option>
          {Object.entries(outcomes).map(([id, label]) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </select>
        <Input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label="Поиск по истории"
          placeholder="Действие, объект или администратор"
        />
        {(object || action || outcome || query) && (
          <Button
            variant="ghost"
            onClick={() => {
              setObject('')
              setAction('')
              setOutcome('')
              setQuery('')
            }}
          >
            Сбросить
          </Button>
        )}
      </div>
      {failed ? (
        <LoadError
          title="Журнал недоступен"
          message="Не удалось загрузить журнал панели."
          onRetry={() => setRetry((x) => x + 1)}
        />
      ) : !entries ? (
        <Spinner label="Загрузка истории…" />
      ) : null}
      {items.map((row) => (
        <div key={row.id} className="fi-history-row">
          <time>{formatDateTime(row.at)}</time>
          <b>{row.name}</b>
          <div>
            {row.title}
            {row.detail && <small>{row.detail}</small>}
          </div>
          {row.report ? (
            <button type="button" data-result={row.result} onClick={() => select(row.report)}>
              {outcomes[row.result]}
              <small>Подробнее</small>
            </button>
          ) : (
            <small data-result={row.result}>{outcomes[row.result]}</small>
          )}
        </div>
      ))}
      {!items.length && entries && <p>{all.length ? 'Нет совпадений' : 'Нет событий. Проверьте маршрут в обзоре.'}</p>}
      {selected && (
        <AppDialog
          open
          size="md"
          title="Проверка маршрута"
          description={'На момент проверки · ' + formatDateTime(selected.at)}
          onOpenChange={(open) => {
            if (!open) select(null)
          }}
        >
          <p className="mb-3 text-sm [overflow-wrap:anywhere]">{selected.path}</p>
          <ReportLines checks={selected.checks} />
        </AppDialog>
      )}
    </section>
  )
}
