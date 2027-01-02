import { useEffect, useMemo, useState } from 'react'
import { Activity, Cpu, HardDrive, MemoryStick, Server } from 'lucide-react'
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  Tooltip,
  YAxis,
} from 'recharts'
import { ChartResponsive } from '@/components/monitoring/ChartResponsive'
import { MONITORING_LEGEND_LABEL_STYLE } from '@/components/monitoring/monitoringChartTheme'
import { ApiError, getPanelResourceCurrent, getPanelResourceHistory } from '@/api/client'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { useNotifications } from '@/context/NotificationContext'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'
import { formatBytes } from '@/lib/trafficFormat'
import {
  CHART_COLORS,
  CHART_GRID,
  CHART_MARGIN,
  PercentAreaChart,
  RANGE_LABELS,
  TimeXAxis,
  formatChartLabel,
  insertGaps,
  type PercentAreaSeries,
  type ResourceChartPeriod,
} from '@/components/monitoring/resourceChartShared'
import type { PanelResourceCurrent, PanelResourceHistory, PanelResourceHistoryPoint } from '@/types'

const PANEL_RESOURCE_COLORS = {
  cpu: '#2563EB',
  ram: '#16A34A',
  disk: '#9333EA',
} as const

const HOST_PERCENT_SERIES: PercentAreaSeries[] = [
  { key: 'hostCpu', color: PANEL_RESOURCE_COLORS.cpu, name: 'CPU', gradientId: 'panelHostCpu' },
  { key: 'hostMemory', color: PANEL_RESOURCE_COLORS.ram, name: 'RAM', gradientId: 'panelHostRam' },
  { key: 'hostDisk', color: PANEL_RESOURCE_COLORS.disk, name: 'Диск', gradientId: 'panelHostDisk' },
]

const BACKEND_CPU_SERIES: PercentAreaSeries[] = [
  { key: 'cpu', color: CHART_COLORS.cpu, name: 'CPU', gradientId: 'panelCpu' },
]

type PanelResourceHistoryChartsProps = {
  period: ResourceChartPeriod
  onPeriodChange: (period: ResourceChartPeriod) => void
}

const MEMORY_SERIES_LABELS: Record<string, string> = {
  memory: 'Backend',
  nginx: 'Nginx',
  watchdog: 'Watchdog',
  vite: 'Vite dev',
  total: 'Итого',
}

function buildChartRows(points: PanelResourceHistoryPoint[], gaps: string[] | undefined, period: ResourceChartPeriod) {
  return insertGaps(points, gaps).map((p) => ({
    label: formatChartLabel(p.timestamp, period),
    ...('backend_cpu_percent' in p ? chartValues(p) : {}),
  }))
}

function chartValues(p: PanelResourceHistoryPoint) {
  return {
    cpu: p.backend_cpu_percent,
    memory: p.backend_memory_mb,
    nginx: p.nginx_memory_mb ?? 0,
    watchdog: p.watchdog_memory_mb ?? 0,
    vite: p.frontend_dev_memory_mb ?? 0,
    total: p.total_panel_memory_mb,
    workers: p.backend_workers,
    hostCpu: p.host_cpu_percent,
    hostMemory: p.host_memory_percent,
    hostDisk: p.host_disk_percent,
  }
}

function periodStats(points: PanelResourceHistoryPoint[]) {
  if (!points.length) return null
  const cpus = points.map((p) => p.backend_cpu_percent)
  const totals = points.map((p) => p.total_panel_memory_mb)
  const hostCpus = points.map((p) => p.host_cpu_percent)
  return {
    backendCpuAvg: cpus.reduce((a, b) => a + b, 0) / cpus.length,
    backendCpuMax: Math.max(...cpus),
    totalMemAvg: totals.reduce((a, b) => a + b, 0) / totals.length,
    totalMemMax: Math.max(...totals),
    hostCpuAvg: hostCpus.reduce((a, b) => a + b, 0) / hostCpus.length,
    hostCpuMax: Math.max(...hostCpus),
  }
}

function hasHostHistory(points: PanelResourceHistoryPoint[]) {
  return points.some((p) => p.host_cpu_percent > 0 || p.host_memory_percent > 0)
}

function hasNginxHistory(points: PanelResourceHistoryPoint[]) {
  return points.some((p) => p.nginx_memory_mb != null && p.nginx_memory_mb > 0)
}

function hasWatchdogHistory(points: PanelResourceHistoryPoint[]) {
  return points.some((p) => p.watchdog_memory_mb != null && p.watchdog_memory_mb > 0)
}

function hasViteHistory(points: PanelResourceHistoryPoint[]) {
  return points.some((p) => p.frontend_dev_memory_mb != null && p.frontend_dev_memory_mb > 0)
}

function sumLiveComponents(live: PanelResourceCurrent) {
  return (
    live.backend_memory_mb +
    (live.nginx_memory_mb ?? 0) +
    (live.watchdog_memory_mb ?? 0) +
    (live.frontend_dev_memory_mb ?? 0)
  )
}

export default function PanelResourceHistoryCharts({
  period,
  onPeriodChange,
}: PanelResourceHistoryChartsProps) {
  const { error: notifyError } = useNotifications()
  const [history, setHistory] = useState<PanelResourceHistory | null>(null)
  const [current, setCurrent] = useState<PanelResourceCurrent | null>(null)
  const [loading, setLoading] = useState(true)
  // История относится к выбранному периоду: поздний ответ прежнего периода отбрасывается.
  const requests = useLatestRequest(period)

  const loadHistory = async () => {
    const isCurrent = requests.begin()
    setLoading(true)
    try {
      const hist = await getPanelResourceHistory(period)
      if (isCurrent()) setHistory(hist)
    } catch (err) {
      if (!isCurrent()) return
      const message = err instanceof ApiError ? err.message : 'Ошибка загрузки истории ресурсов панели'
      notifyError(message)
    } finally {
      if (isCurrent()) setLoading(false)
    }
  }

  const loadCurrent = async () => {
    try {
      const live = await getPanelResourceCurrent()
      setCurrent(live)
    } catch {
      // live refresh is best-effort
    }
  }

  useEffect(() => {
    loadHistory()
  }, [period, requests])

  useIntervalWhenVisible(
    () => {
      void loadCurrent()
    },
    60_000,
    {
      runOnMount: true,
      onBecomeVisible: () => {
        void loadCurrent()
      },
    },
  )

  const chartData = useMemo(() => buildChartRows(history?.points ?? [], history?.gaps, period), [history, period])
  const latest = history?.points?.length ? history.points[history.points.length - 1] : null
  const stats = useMemo(() => periodStats(history?.points ?? []), [history?.points])
  const showHostCharts = hasHostHistory(history?.points ?? [])
  const showNginxChart = hasNginxHistory(history?.points ?? [])
  const showWatchdogChart = hasWatchdogHistory(history?.points ?? [])
  const showViteChart = hasViteHistory(history?.points ?? [])

  const live = current
  const snap = latest

  return (
    <div className="space-y-4">
      <details className="watch-source"><summary>Что входит в ресурсы панели</summary><SettingsAlert variant="info" title="Что измеряется">
        На машине контроллера (где запущена панель):{' '}
        <strong>процессы AdminPanelAZ</strong> — Backend (uvicorn), Nginx, при разработке также Vite (
        <code>npm run dev</code>). <strong>Итого</strong> — сумма этих процессов, не RAM всего сервера.{' '}
        <strong>Ресурсы хоста</strong> — CPU/RAM/диск всей машины. Снимки ~60 с, хранение 30 дней.
      </SettingsAlert></details>

      <Card>
        <CardHeader className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <CardTitle className="flex items-center gap-2 text-base">
              <Server size={18} />
              Ресурсы панели AdminPanelAZ
            </CardTitle>
            <CardDescription>
              {live?.host_hostname ? `${live.host_hostname} · ` : ''}
              uptime {live?.host_uptime || '—'} · {RANGE_LABELS[period]}
              {history && history.sample_count > 0 && <> · {history.sample_count} снимков</>}
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {(['1d', '7d', '30d'] as const).map((r) => (
              <Button
                key={r}
                size="sm"
                variant={period === r ? 'default' : 'outline'}
                onClick={() => onPeriodChange(r)}
              >
                {RANGE_LABELS[r]}
              </Button>
            ))}
          </div>
        </CardHeader>
        <CardContent className="[&_.recharts-legend-item-text]:text-[13px]">
          {loading ? (
            <Spinner label="Загрузка ресурсов панели..." className="py-12" />
          ) : (
            <div className="space-y-6">
              {(live || snap) && (
                <>
                  <div>
                    <p className="mb-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">
                      Процессы панели
                    </p>
                    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                      <div className="rounded-lg border p-3">
                        <div className="flex items-center gap-2 text-xs text-muted-foreground">
                          <Cpu size={14} />
                          Backend CPU
                        </div>
                        <p className="mono mt-1 text-xl font-bold tabular-nums">
                          {Math.round(live?.backend_cpu_percent ?? snap?.backend_cpu_percent ?? 0)}%
                        </p>
                        <p className="mt-1 text-xs text-muted-foreground">FastAPI / uvicorn</p>
                      </div>
                      <div className="rounded-lg border p-3">
                        <div className="flex items-center gap-2 text-xs text-muted-foreground">
                          <MemoryStick size={14} />
                          Backend RAM
                        </div>
                        <p className="mono mt-1 text-xl font-bold tabular-nums">
                          {formatBytes(
                            (live?.backend_memory_mb ?? snap?.backend_memory_mb ?? 0) * 1024 * 1024,
                          )}
                        </p>
                        <p className="mt-1 text-xs text-muted-foreground">
                          RSS{' '}
                          {formatBytes(
                            (live?.backend_rss_mb ?? live?.backend_memory_mb ?? 0) * 1024 * 1024,
                          )}
                        </p>
                      </div>
                      <div className="rounded-lg border p-3">
                        <div className="flex items-center gap-2 text-xs text-muted-foreground">
                          <Activity size={14} />
                          Workers
                        </div>
                        <p className="mono mt-1 text-xl font-bold tabular-nums">
                          {live?.backend_workers ?? snap?.backend_workers ?? 0}
                        </p>
                        <p className="mt-1 text-xs text-muted-foreground">процессов uvicorn</p>
                      </div>
                      <div className="rounded-lg border p-3">
                        <div className="flex items-center gap-2 text-xs text-muted-foreground">
                          <Server size={14} />
                          Итого панель
                        </div>
                        <p className="mono mt-1 text-xl font-bold tabular-nums">
                          {formatBytes(
                            (live?.total_panel_memory_mb ?? snap?.total_panel_memory_mb ?? 0) * 1024 * 1024,
                          )}
                        </p>
                        <p className="mt-1 text-xs text-muted-foreground">
                          {live?.frontend_note ?? 'Frontend — статика через backend'}
                          {live && (
                            <> · сумма компонентов {formatBytes(sumLiveComponents(live) * 1024 * 1024)}</>
                          )}
                        </p>
                      </div>
                    </div>
                  </div>

                  <div>
                    <p className="mb-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">
                      Машина контроллера
                    </p>
                    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                      <div className="rounded-lg border p-3">
                        <div className="flex items-center gap-2 text-xs text-muted-foreground">
                          <Cpu size={14} />
                          CPU хоста
                        </div>
                        <p className="mono mt-1 text-xl font-bold tabular-nums">
                          {Math.round(live?.host_cpu_percent ?? snap?.host_cpu_percent ?? 0)}%
                        </p>
                        {live?.host_load_1 != null && (
                          <p className="mt-1 text-xs text-muted-foreground">load {live.host_load_1.toFixed(2)}</p>
                        )}
                      </div>
                      <div className="rounded-lg border p-3">
                        <div className="flex items-center gap-2 text-xs text-muted-foreground">
                          <MemoryStick size={14} />
                          RAM хоста
                        </div>
                        <p className="mono mt-1 text-xl font-bold tabular-nums">
                          {Math.round(live?.host_memory_percent ?? snap?.host_memory_percent ?? 0)}%
                          <span className="ml-1 text-sm font-normal text-muted-foreground">
                            ({formatBytes(
                              (live?.host_memory_used_mb ?? snap?.host_memory_used_mb ?? 0) * 1024 * 1024,
                            )}{' '}
                            /{' '}
                            {formatBytes(
                              (live?.host_memory_total_mb ?? snap?.host_memory_total_mb ?? 0) * 1024 * 1024,
                            )})
                          </span>
                        </p>
                      </div>
                      <div className="rounded-lg border p-3">
                        <div className="flex items-center gap-2 text-xs text-muted-foreground">
                          <HardDrive size={14} />
                          Диск хоста
                        </div>
                        <p className="mono mt-1 text-xl font-bold tabular-nums">
                          {Math.round(live?.host_disk_percent ?? snap?.host_disk_percent ?? 0)}%
                        </p>
                      </div>
                      {(live?.nginx_memory_mb != null ||
                        live?.watchdog_memory_mb != null ||
                        snap?.nginx_memory_mb != null ||
                        snap?.watchdog_memory_mb != null) && (
                        <div className="rounded-lg border p-3">
                          <div className="flex items-center gap-2 text-xs text-muted-foreground">
                            <Server size={14} />
                            Доп. процессы
                          </div>
                          <p className="mono mt-1 text-sm font-semibold tabular-nums">
                            {live?.nginx_memory_mb != null && (
                              <>Nginx {formatBytes(live.nginx_memory_mb * 1024 * 1024)}</>
                            )}
                            {live?.nginx_memory_mb != null && live?.watchdog_memory_mb != null && ' · '}
                            {live?.watchdog_memory_mb != null && (
                              <>Watchdog {formatBytes(live.watchdog_memory_mb * 1024 * 1024)}</>
                            )}
                            {live?.frontend_dev_memory_mb != null && (
                              <>
                                {(live?.nginx_memory_mb != null || live?.watchdog_memory_mb != null) && ' · '}
                                Vite {formatBytes(live.frontend_dev_memory_mb * 1024 * 1024)}
                              </>
                            )}
                            {live?.nginx_memory_mb == null &&
                              live?.watchdog_memory_mb == null &&
                              snap?.nginx_memory_mb != null &&
                              <>Nginx {formatBytes(snap.nginx_memory_mb * 1024 * 1024)}</>}
                          </p>
                        </div>
                      )}
                    </div>
                  </div>
                </>
              )}

              {live?.frontend_dev_memory_mb != null && (
                <SettingsAlert variant="warning" title="Режим разработки">
                  Обнаружен Vite dev-сервер ({formatBytes(live.frontend_dev_memory_mb * 1024 * 1024)}). В production frontend раздаётся как
                  статика через backend.
                </SettingsAlert>
              )}

              {stats && (
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  <div className="rounded-lg border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
                    Backend CPU · {RANGE_LABELS[period]}: среднее{' '}
                    <span className="mono font-medium text-foreground">{stats.backendCpuAvg.toFixed(1)}%</span>, пик{' '}
                    <span className="mono font-medium text-foreground">{stats.backendCpuMax.toFixed(1)}%</span>
                  </div>
                  <div className="rounded-lg border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
                    Итого RAM панели · {RANGE_LABELS[period]}: среднее{' '}
                    <span className="mono font-medium text-foreground">{formatBytes(stats.totalMemAvg * 1024 * 1024)}</span>, пик{' '}
                    <span className="mono font-medium text-foreground">{formatBytes(stats.totalMemMax * 1024 * 1024)}</span>
                  </div>
                  {showHostCharts && (
                    <div className="rounded-lg border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
                      CPU хоста · {RANGE_LABELS[period]}: среднее{' '}
                      <span className="mono font-medium text-foreground">{stats.hostCpuAvg.toFixed(1)}%</span>, пик{' '}
                      <span className="mono font-medium text-foreground">{stats.hostCpuMax.toFixed(1)}%</span>
                    </div>
                  )}
                </div>
              )}

              {!history || chartData.length === 0 ? (
                <EmptyState
                  icon={Cpu}
                  title="История ресурсов панели пока пуста"
                  description="Снимки CPU/RAM backend и хоста собираются фоновым worker каждую минуту. Подождите несколько минут после запуска панели."
                  className="py-8"
                />
              ) : (
                <>
                  {showHostCharts && (
                    <div>
                      <p className="mb-2 text-sm font-medium">Хост контроллера: CPU / RAM / Диск (%)</p>
                      <PercentAreaChart
                        data={chartData}
                        height={240}
                        series={HOST_PERCENT_SERIES}
                        domain={[0, 100]}
                        showLegend
                      />
                    </div>
                  )}

                  <div>
                    <p className="mb-2 text-sm font-medium">Backend CPU (%)</p>
                    <PercentAreaChart
                      data={chartData}
                      height={220}
                      series={BACKEND_CPU_SERIES}
                    />
                  </div>

                  <div>
                    <p className="mb-2 text-sm font-medium">Память процессов панели</p>
                    <ChartResponsive height={240}>
                      {({ width, height }) => (
                    <AreaChart width={width} height={height} data={chartData} margin={CHART_MARGIN}>
                        <defs>
                          <linearGradient id="panelRam" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor={CHART_COLORS.ram} stopOpacity={0.3} />
                            <stop offset="95%" stopColor={CHART_COLORS.ram} stopOpacity={0.02} />
                          </linearGradient>
                          <linearGradient id="panelTotal" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor={CHART_COLORS.total} stopOpacity={0.2} />
                            <stop offset="95%" stopColor={CHART_COLORS.total} stopOpacity={0.02} />
                          </linearGradient>
                        </defs>
                        <CartesianGrid {...CHART_GRID} />
                        <TimeXAxis />
                        <YAxis tick={{ fontSize: 11 }} tickLine={false} axisLine={false} unit=" МБ" width={52} />
                        <Tooltip
                          formatter={(value, name) => {
                            const key = String(name)
                            return [
                              formatBytes(Number(value ?? 0) * 1024 * 1024),
                              MEMORY_SERIES_LABELS[key] ?? key,
                            ]
                          }}
                          labelFormatter={(label) => `Время: ${label}`}
                        />
                        <Legend
                          formatter={(value) => {
                            return MEMORY_SERIES_LABELS[value] ?? value
                          }}
                          labelStyle={MONITORING_LEGEND_LABEL_STYLE}
                        />
                        <Area
                          type="monotone"
                          dataKey="memory"
                          name="memory"
                          stroke={CHART_COLORS.ram}
                          fill="url(#panelRam)"
                          strokeWidth={2}
                        />
                        {showNginxChart && (
                          <Area
                            type="monotone"
                            dataKey="nginx"
                            name="nginx"
                            stroke={CHART_COLORS.nginx}
                            fill="none"
                            strokeWidth={2}
                            strokeDasharray="4 4"
                          />
                        )}
                        {showWatchdogChart && (
                          <Area
                            type="monotone"
                            dataKey="watchdog"
                            name="watchdog"
                            stroke={CHART_COLORS.watchdog}
                            fill="none"
                            strokeWidth={2}
                            strokeDasharray="4 4"
                          />
                        )}
                        {showViteChart && (
                          <Area
                            type="monotone"
                            dataKey="vite"
                            name="vite"
                            stroke={CHART_COLORS.vite}
                            fill="none"
                            strokeWidth={2}
                            strokeDasharray="4 4"
                          />
                        )}
                        <Area
                          type="monotone"
                          dataKey="total"
                          name="total"
                          stroke={CHART_COLORS.total}
                          fill="url(#panelTotal)"
                          strokeWidth={2}
                        />
                      </AreaChart>
                      )}
                    </ChartResponsive>
                  </div>

                  <div>
                    <p className="mb-2 text-sm font-medium">Workers uvicorn</p>
                    <ChartResponsive height={180}>
                      {({ width, height }) => (
                    <LineChart width={width} height={height} data={chartData} margin={CHART_MARGIN}>
                        <CartesianGrid {...CHART_GRID} />
                        <TimeXAxis />
                        <YAxis
                          allowDecimals={false}
                          tick={{ fontSize: 11 }}
                          tickLine={false}
                          axisLine={false}
                          width={36}
                        />
                        <Tooltip
                          formatter={(value) => [Number(value ?? 0), 'Workers']}
                          labelFormatter={(label) => `Время: ${label}`}
                        />
                        <Line
                          type="monotone"
                          dataKey="workers"
                          name="workers"
                          stroke={CHART_COLORS.load}
                          strokeWidth={2}
                          dot={false}
                        />
                      </LineChart>
                      )}
                    </ChartResponsive>
                  </div>
                </>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
