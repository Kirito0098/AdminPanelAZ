import { useEffect, useState } from 'react'
import { BarChart3, Database } from 'lucide-react'
import { getUserStats } from '@/api/users'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import LoadError from '@/components/shared/LoadError'
import Spinner from '@/components/ui/Spinner'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatBytes } from '@/lib/trafficFormat'
import { formatDateTime, parseTimestamp } from '@/lib/datetime'
import { nodeLabelMap } from '@/lib/nodeLabels'
import { protocolLabel } from '@/lib/vpnTypes'
import UserSection from './UserSection'

interface UserStatsSectionProps {
  userId: number
}

export default function UserStatsSection({ userId }: UserStatsSectionProps) {
  const { isEnabled } = useFeatureModules()
  const { nodes } = useNode()
  const { error: notifyError } = useNotifications()
  const trafficSync = isEnabled('traffic_sync')
  const [stats, setStats] = useState<Awaited<ReturnType<typeof getUserStats>> | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [period, setPeriod] = useState(30)
  const [picked, pick] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    if (!trafficSync) return
    let cancelled = false
    void (async () => {
      setLoading(true)
      setLoadError(null)
      try {
        const data = await getUserStats(userId, period)
        if (!cancelled) setStats(data)
      } catch (err) {
        if (cancelled) return
        const message = err instanceof Error ? err.message : 'Ошибка загрузки статистики'
        setLoadError(message)
        notifyError(message)
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [userId, period, notifyError, reloadKey, trafficSync])

  if (!trafficSync) {
    return (
      <UserSection icon={BarChart3} title="Статистика" description="Сбор трафика и история подключений.">
        <p className="text-sm text-muted-foreground">
          Сбор трафика выключен в Модулях. Включите «Мониторинг трафика», чтобы увидеть статистику абонента.
        </p>
      </UserSection>
    )
  }
  if (loading) return <Spinner label="Загрузка статистики…" className="py-6" />
  if (loadError || !stats) {
    return (
      <LoadError
        title="Не удалось загрузить статистику"
        message={loadError ?? 'Панель не ответила'}
        onRetry={() => setReloadKey((key) => key + 1)}
      />
    )
  }

  const rows = stats.rows
  const totals = stats.totals
  const labels = nodeLabelMap(nodes)

  const lastSeen = rows.reduce<Date | null>((best, row) => {
    if (!row.last_seen_at) return best
    const d = parseTimestamp(row.last_seen_at)
    if (!d) return best
    if (best == null || d > best) return d
    return best
  }, null)

  // агрегируем дневные байты по всем конфигам
  const dailyMap = new Map<string, number>()
  for (const row of rows) {
    for (const point of row.daily ?? []) {
      dailyMap.set(point.date, (dailyMap.get(point.date) ?? 0) + point.bytes)
    }
  }
  const dailyPoints = Array.from(dailyMap.entries())
    .map(([date, bytes]) => ({ date, bytes }))
    .sort((a, b) => a.date.localeCompare(b.date))

  const series = dailyPoints.slice(-period)
  const total = totals.period_bytes
  const max = Math.max(1, ...series.map((p) => p.bytes))
  const focus = series.find((p) => p.date === picked) ?? series[series.length - 1]
  const day = (d: string) => d.slice(8, 10) + '.' + d.slice(5, 7)
  const down = totals.period_sent
  return (
    <div className="rp-stats">
      <section className="rp-plot">
        <div className="rp-plot-head">
          <h3>Сводка за {period} дней</h3>
          <div role="group" aria-label="Период графика">
            {[7, 14, 30].map((n) => (
              <button
                key={n}
                aria-pressed={period === n}
                onClick={() => {
                  setPeriod(n)
                  pick(null)
                }}
              >
                {n} дн.
              </button>
            ))}
          </div>
        </div>
        <div className="rp-numbers">
          <strong>{formatBytes(total)}</strong>
          <span>
            Скачано <b>{formatBytes(down)}</b>
          </span>
          <span>
            Отдано <b>{formatBytes(totals.period_received)}</b>
          </span>
        </div>
        {focus && total > 0 ? (
          <>
            <div className="rp-marker" aria-live="polite">
              <span>Пик · {formatBytes(max)}</span>
              {day(focus.date)} · {formatBytes(focus.bytes)}
            </div>
            <div className="rp-bars" key={period}>
              {series.map((p) => (
                <button
                  key={p.date}
                  aria-label={day(p.date) + ' · ' + formatBytes(p.bytes)}
                  aria-pressed={focus === p}
                  onPointerEnter={() => pick(p.date)}
                  onFocus={() => pick(p.date)}
                  onClick={() => pick(p.date)}
                >
                  <span style={{ height: Math.max(1, (p.bytes / max) * 100) + '%' }} />
                </button>
              ))}
            </div>
            <div className="rp-axis">
              {[
                ...new Set([0, Math.floor(series.length / 3), Math.floor((2 * series.length) / 3), series.length - 1]),
              ].map((i) => (
                <span key={i}>{day(series[i].date)}</span>
              ))}
            </div>
          </>
        ) : (
          <p className="py-6 text-sm text-muted-foreground">
            {total > 0 ? 'Нет данных по дням' : 'За выбранный период трафика нет'}
          </p>
        )}
        <div className="rp-last">
          {lastSeen ? 'Последнее подключение · ' + formatDateTime(lastSeen) : 'Ещё не подключался'}
          <span>Всего сессий · {totals.sessions}</span>
        </div>
      </section>
      <UserSection
        icon={Database}
        title="По конфигам"
        description="Трафик, сессии и последняя активность по каждому узлу."
        contentClassName="p-0 sm:p-0"
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Узел</TableHead>
              <TableHead>Протокол</TableHead>
              <TableHead className="text-right">За {period} дн.</TableHead>
              <TableHead className="text-right">Всего</TableHead>
              <TableHead className="text-right">Всего сессий</TableHead>
              <TableHead className="text-right">Последний раз</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={`${row.node_id}-${row.vpn_type}-${row.client_name}`}>
                <TableCell className="font-mono text-xs">{labels.get(row.node_id) ?? String(row.node_id)}</TableCell>
                <TableCell className="text-xs">{protocolLabel(row.vpn_type)}</TableCell>
                <TableCell className="text-right font-mono text-xs">{formatBytes(row.period_bytes)}</TableCell>
                <TableCell className="text-right font-mono text-xs">{formatBytes(row.total_bytes)}</TableCell>
                <TableCell className="text-right text-xs">{row.total_sessions}</TableCell>
                <TableCell className="text-xs text-muted-foreground">
                  {row.last_seen_at ? formatDateTime(row.last_seen_at) : '—'}
                </TableCell>
              </TableRow>
            ))}
            {rows.length === 0 && (
              <TableRow>
                <TableCell colSpan={6} className="text-center text-xs text-muted-foreground">
                  Нет данных
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </UserSection>
    </div>
  )
}
