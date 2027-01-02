import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Circle,
  Info,
  RefreshCw,
  Stethoscope,
  XCircle,
} from 'lucide-react'
import { getWarperDoctor, getWarperDoctorHistory } from '@/api/client'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { useNotifications } from '@/context/NotificationContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { runLatest } from '@/lib/latestRequest'
import { formatDateTime } from '@/lib/datetime'
import type { Node, WarperDoctorItem, WarperDoctorRun, WarperDoctorStatus, WarperHealthResponse } from '@/types'

interface DoctorSectionProps {
  health: WarperHealthResponse | null
  activeNode: Node | null
}

type DoctorStatus = WarperDoctorStatus

const STATUS_META: Record<
  DoctorStatus,
  { label: string; icon: typeof CheckCircle2; rowClass: string; badgeVariant: 'default' | 'secondary' | 'destructive' | 'outline' }
> = {
  ok: {
    label: 'OK',
    icon: CheckCircle2,
    rowClass: 'border-emerald-500/30 bg-emerald-500/5',
    badgeVariant: 'default',
  },
  error: {
    label: 'Ошибка',
    icon: XCircle,
    rowClass: 'border-destructive/40 bg-destructive/5',
    badgeVariant: 'destructive',
  },
  warn: {
    label: 'Внимание',
    icon: AlertTriangle,
    rowClass: 'border-amber-500/40 bg-amber-500/5',
    badgeVariant: 'outline',
  },
  info: {
    label: 'Инфо',
    icon: Info,
    rowClass: 'border-border bg-muted/20',
    badgeVariant: 'secondary',
  },
}

function normalizeStatus(value: unknown): DoctorStatus {
  const raw = String(value ?? 'info').toLowerCase()
  if (raw === 'ok' || raw === 'pass' || raw === 'success' || raw === 'true' || raw === '1') return 'ok'
  if (raw === 'error' || raw === 'fail' || raw === 'failed' || raw === 'false' || raw === '0') return 'error'
  if (raw === 'warn' || raw === 'warning') return 'warn'
  return 'info'
}

function itemText(item: WarperDoctorItem): string {
  return String(item.text ?? item.check ?? item.name ?? item.message ?? '—')
}

const outcomes = ['error', 'warn', 'ok', 'info'] as const

function DoctorHistory({ nodeId, revision }: { nodeId: number; revision: number }) {
  const [runs, setRuns] = useState<WarperDoctorRun[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const request = new AbortController()
    setFailed(false)
    setRuns(null)
    getWarperDoctorHistory(request.signal).then((rows) => {
      if (request.signal.aborted) return
      if (rows.some((row) => row.node_id !== nodeId)) setFailed(true)
      else setRuns(rows)
    }).catch(() => {
      if (!request.signal.aborted) setFailed(true)
    })
    return () => request.abort()
  }, [nodeId, revision, retry])

  return (
    <section className="mt-5 min-w-0 border-t pt-4 text-sm">
      <h4 className="font-semibold">История диагностики</h4>
      <p className="mt-1 text-xs text-muted-foreground">До 30 проверок этого узла за 30 дней. Сохраняются только итоги.</p>
      {failed ? (
        <div className="mt-3 flex flex-wrap items-center gap-2" role="status">
          Не удалось получить историю
          <Button type="button" size="sm" variant="outline" onClick={() => setRetry((v) => v + 1)}>Повторить</Button>
        </div>
      ) : !runs ? (
        <Spinner label="Загружаем историю..." />
      ) : !runs.length ? (
        <p className="mt-3 text-muted-foreground">Проверок пока нет.</p>
      ) : (
        <ol className="mt-3 max-h-96 divide-y overflow-y-auto">
          {runs.map((run, index) => {
            const previous = runs[index + 1]
            const empty = outcomes.every((key) => !run[key])
            const compare = !empty && previous && outcomes.some((key) => previous[key] > 0)
            return (
              <li key={run.id} className="space-y-2 py-3 pr-2">
                <div className="flex flex-wrap items-baseline justify-between gap-1">
                  <span className="font-medium tabular-nums">{formatDateTime(run.created_at)}</span>
                  <span className="break-all text-xs text-muted-foreground">Вручную · AZ-WARP {run.version ?? '—'}</span>
                </div>
                {empty ? <p className="text-muted-foreground">Нет данных проверки</p> : (
                  <div className="flex flex-wrap gap-2">
                    {outcomes.map((key) => {
                      const delta = compare ? run[key] - previous[key] : 0
                      const meta = STATUS_META[key]
                      return (
                        <Badge key={key} variant={run[key] ? meta.badgeVariant : 'secondary'} className="tabular-nums">
                          {meta.label} · {run[key]}{delta !== 0 && ` (${delta > 0 ? '+' : ''}${delta})`}
                        </Badge>
                      )
                    })}
                  </div>
                )}
                {compare && <p className="text-xs text-muted-foreground">
                  {outcomes.every((key) => run[key] === previous[key])
                    ? 'Число результатов не изменилось'
                    : 'В скобках — разница с предыдущей проверкой'}
                </p>}
              </li>
            )
          })}
        </ol>
      )}
    </section>
  )
}

export default function DoctorSection({ health, activeNode }: DoctorSectionProps) {
  const { error: notifyError } = useNotifications()
  const [items, setItems] = useState<WarperDoctorItem[]>([])
  const [passed, setPassed] = useState<boolean | null>(null)
  const [summary, setSummary] = useState<Record<string, number> | null>(null)
  const [running, setRunning] = useState(false)
  const [hasRun, setHasRun] = useState(false)
  const [revision, setRevision] = useState(0)
  const [notSaved, setNotSaved] = useState(false)
  const requests = useLatestRequest(activeNode?.id ?? null)

  const runDoctor = useCallback(async () => {
    setRunning(true)
    setHasRun(false)
    setNotSaved(false)
    await runLatest(requests, getWarperDoctor, {
      apply: (data) => {
        if (data.node_id != null && data.node_id !== activeNode?.id) {
          notifyError('Узел изменился. Запустите проверку заново.')
          return
        }
        setNotSaved(data.history_saved === false)
        if (data.history_saved) setRevision((value) => value + 1)
        setItems(data.items ?? [])
        setPassed(data.passed ?? null)
        setSummary(data.summary ?? null)
        setHasRun(true)
      },
      fail: (err) => notifyError(err instanceof Error ? err.message : 'Не удалось выполнить диагностику'),
      settle: () => setRunning(false),
    })
  }, [notifyError, requests, activeNode?.id])

  useEffect(() => {
    setItems([])
    setPassed(null)
    setSummary(null)
    setHasRun(false)
    setRunning(false)
  }, [activeNode?.id])

  const counts = useMemo(() => {
    if (summary) {
      return {
        ok: summary.ok ?? 0,
        warn: summary.warn ?? 0,
        error: summary.error ?? 0,
        info: summary.info ?? 0,
      }
    }
    const acc = { ok: 0, warn: 0, error: 0, info: 0 }
    for (const item of items) {
      const key = normalizeStatus(item.status)
      acc[key] += 1
    }
    return acc
  }, [items, summary])

  const disabled = !health?.installed
  const outcome = counts.error || passed === false ? 'error' : counts.warn ? 'warn' : counts.ok ? 'ok' : 'info'
  const OutcomeIcon = STATUS_META[outcome].icon

  return (
    <>
      <Button type="button" size="sm" onClick={() => void runDoctor()} disabled={disabled || running}>
        {running ? (
          <>
            <RefreshCw className="mr-1.5 h-4 w-4 animate-spin" />
            Выполняется...
          </>
        ) : (
          <>
            <Stethoscope className="mr-1.5 h-4 w-4" />
            Запустить диагностику
          </>
        )}
      </Button>

      {running && (
        <div className="mt-4 flex justify-center py-6">
          <Spinner label="Проверяем компоненты AZ-WARP..." />
        </div>
      )}

      {hasRun && !running && (
        <div className="mt-4 space-y-4">
          {items.length === 0 ? (
            <EmptyState icon={Stethoscope} title="Нет данных диагностики" className="py-8" />
          ) : (
            <>
              <div className={`rounded-lg border p-4 ${STATUS_META[outcome].rowClass}`}>
                <div className="flex flex-wrap items-center gap-2">
                  <OutcomeIcon className="h-5 w-5 shrink-0" />
                  <span className="font-medium">
                    {{ ok: 'Все проверки пройдены', warn: 'Есть предупреждения',
                      error: 'Обнаружены проблемы', info: 'Информация о проверке' }[outcome]}
                  </span>
                </div>
                <div className="mt-3 flex flex-wrap gap-2">
                  {counts.ok > 0 && <Badge variant="default">{counts.ok} OK</Badge>}
                  {counts.warn > 0 && <Badge variant="outline">{counts.warn} внимание</Badge>}
                  {counts.error > 0 && <Badge variant="destructive">{counts.error} ошибок</Badge>}
                  {counts.info > 0 && <Badge variant="secondary">{counts.info} инфо</Badge>}
                </div>
              </div>

              <div className="space-y-2">
                {items.map((item, index) => {
                  const status = normalizeStatus(item.status)
                  const meta = STATUS_META[status]
                  const Icon = meta.icon
                  const text = itemText(item)
                  return (
                    <div
                      key={`${text}-${index}`}
                      className={`flex items-start gap-3 rounded-lg border p-3 text-sm ${meta.rowClass}`}
                    >
                      <Icon
                        className={`mt-0.5 h-4 w-4 shrink-0 ${
                          status === 'ok'
                            ? 'text-emerald-600 dark:text-emerald-400'
                            : status === 'error'
                              ? 'text-destructive'
                              : status === 'warn'
                                ? 'text-amber-600 dark:text-amber-400'
                                : 'text-muted-foreground'
                        }`}
                      />
                      <div className="min-w-0 flex-1">
                        <p className="leading-snug [overflow-wrap:anywhere]">{text}</p>
                      </div>
                      <Badge variant={meta.badgeVariant} className="shrink-0">
                        {meta.label}
                      </Badge>
                    </div>
                  )
                })}
              </div>
            </>
          )}
        </div>
      )}

      {!hasRun && !running && !disabled && (
        <div className="mt-3 flex items-center gap-2 text-sm text-muted-foreground">
          <Circle className="h-4 w-4" />
          Нажмите «Запустить диагностику», чтобы увидеть результат проверок.
        </div>
      )}
      {notSaved && <p role="status" className="mt-3 text-sm text-muted-foreground">Результат не сохранился в истории.</p>}
      {activeNode && <DoctorHistory nodeId={activeNode.id} revision={revision} />}
    </>
  )
}
