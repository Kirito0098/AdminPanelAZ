import { useMemo } from 'react'
import { Activity, Cpu, HardDrive, MemoryStick } from 'lucide-react'
import { CartesianGrid, Line, LineChart, Tooltip, YAxis } from 'recharts'
import { ChartResponsive } from '@/components/monitoring/ChartResponsive'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { formatDateTime } from '@/lib/datetime'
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
import type { ResourceHistory, ResourceHistoryPoint } from '@/types'

const NODE_RESOURCE_COLORS = {
  cpu: '#2563EB',
  ram: '#16A34A',
  disk: '#9333EA',
} as const

// Имена серий — подписи легенды: Recharts сортирует легенду по value,
// поэтому порядок «CPU → RAM → Диск» задан самими именами.
const PERCENT_SERIES: PercentAreaSeries[] = [
  { key: 'cpu', color: NODE_RESOURCE_COLORS.cpu, name: 'CPU', gradientId: 'resCpu' },
  { key: 'memory', color: NODE_RESOURCE_COLORS.ram, name: 'RAM', gradientId: 'resRam' },
  { key: 'disk', color: NODE_RESOURCE_COLORS.disk, name: 'Диск', gradientId: 'resDisk' },
]

type ResourceHistoryChartsProps = {
  data: ResourceHistory | null
  loading: boolean
  period: ResourceChartPeriod
  onPeriodChange: (period: ResourceChartPeriod) => void
  error?: string | null
  onRetry?: () => void
  showLatestSummary?: boolean
  title?: string
  description?: string
}

function buildChartRows(points: ResourceHistoryPoint[], gaps: string[] | undefined, period: ResourceChartPeriod) {
  return insertGaps(points, gaps).map((p) => ({
    label: formatChartLabel(p.timestamp, period),
    ...('cpu_percent' in p ? chartValues(p) : {}),
  }))
}

function chartValues(p: ResourceHistoryPoint) {
  return {
    cpu: p.cpu_percent,
    memory: p.memory_percent,
    disk: p.disk_percent,
    load_1: p.load_1 ?? null,
  }
}

function latestPoint(points: ResourceHistoryPoint[]) {
  if (!points.length) return null
  return points[points.length - 1]
}

export default function ResourceHistoryCharts({
  data,
  loading,
  period,
  onPeriodChange,
  error,
  onRetry,
  showLatestSummary = true,
  title = 'Ресурсы VPN-сервера',
  description,
}: ResourceHistoryChartsProps) {
  const chartData = useMemo(() => buildChartRows(data?.points ?? [], data?.gaps, period), [data, period])
  const latest = latestPoint(data?.points ?? [])
  // Сбор мог остановиться: «сейчас» обещало бы лишнее.
  const latestTime = formatDateTime(latest?.timestamp, {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
  const cardDescription =
    description ??
    `CPU, RAM и диск узла AntiZapret (OpenVPN, WireGuard, маршрутизация) · ${RANGE_LABELS[period]}${
      data && data.sample_count > 0 ? ` · ${data.sample_count} снимков` : ''
    }`

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle className="flex items-center gap-2 text-base">
              <Activity size={18} />
              {title}
            </CardTitle>
            <CardDescription>{cardDescription}</CardDescription>
          </div>
          <div className="grid w-full grid-cols-3 gap-1 sm:flex sm:w-auto sm:flex-wrap sm:items-center sm:gap-2">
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
        <CardContent>
          {loading ? (
            <Spinner label="Загрузка истории ресурсов..." className="py-12" />
          ) : error ? (
            <EmptyState
              icon={Cpu}
              title="Ошибка загрузки истории ресурсов"
              description={error}
              action={
                onRetry && (
                  <Button variant="outline" onClick={onRetry}>
                    Повторить
                  </Button>
                )
              }
              className="py-8"
            />
          ) : !data || chartData.length === 0 ? (
            <EmptyState
              icon={Cpu}
              title="История ресурсов пока пуста"
              description="Снимки CPU/RAM/диска собираются фоновым worker панели каждую минуту. Подождите несколько минут после запуска панели или проверьте доступность узла."
              className="py-8"
            />
          ) : (
            <div className="space-y-6">
              {showLatestSummary && latest && (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
                  <div className="rounded-lg border p-3">
                    <div className="flex items-center gap-2 text-xs text-muted-foreground">
                      <Cpu size={14} />
                      CPU в {latestTime}
                    </div>
                    <p className="mono mt-1 text-xl font-bold tabular-nums">{Math.round(latest.cpu_percent)}%</p>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="flex items-center gap-2 text-xs text-muted-foreground">
                      <MemoryStick size={14} />
                      RAM в {latestTime}
                    </div>
                    <p className="mono mt-1 text-xl font-bold tabular-nums">
                      {Math.round(latest.memory_percent)}%
                      <span className="ml-1 text-sm font-normal text-muted-foreground">
                        ({formatBytes(latest.memory_used_mb * 1024 * 1024)} /{' '}
                        {formatBytes(latest.memory_total_mb * 1024 * 1024)})
                      </span>
                    </p>
                  </div>
                  <div className="rounded-lg border p-3">
                    <div className="flex items-center gap-2 text-xs text-muted-foreground">
                      <HardDrive size={14} />
                      Диск в {latestTime}
                    </div>
                    <p className="mono mt-1 text-xl font-bold tabular-nums">{Math.round(latest.disk_percent)}%</p>
                  </div>
                </div>
              )}

              <div>
                <p className="mb-2 text-sm font-medium">Загрузка CPU / RAM / Диск (%)</p>
                <div className="[&_.recharts-legend-item-text]:text-[13px]">
                  <PercentAreaChart
                    data={chartData}
                    height={280}
                    series={PERCENT_SERIES}
                    domain={[0, 100]}
                    showLegend
                    hoverHighlight
                  />
                </div>
              </div>

              {data.points.some((p) => p.load_1 != null) && (
                <div>
                  <p className="mb-2 text-sm font-medium">Средняя загрузка за 1 минуту</p>
                  <ChartResponsive height={180}>
                    {({ width, height }) => (
                  <LineChart width={width} height={height} data={chartData} margin={CHART_MARGIN}>
                      <CartesianGrid {...CHART_GRID} />
                      <TimeXAxis />
                      <YAxis tick={{ fontSize: 11 }} tickLine={false} axisLine={false} width={44} />
                      <Tooltip
                        cursor={{ stroke: 'hsl(var(--muted-foreground))', strokeWidth: 1, strokeDasharray: '4 4' }}
                        formatter={(value) => [Number(value ?? 0).toFixed(2), 'Средняя загрузка']}
                        labelFormatter={(label) => `Время: ${label}`}
                      />
                      <Line
                        type="monotone"
                        dataKey="load_1"
                        name="load_1"
                        stroke={CHART_COLORS.load}
                        strokeWidth={2}
                        dot={false}
                        activeDot={{ r: 5, strokeWidth: 2, stroke: 'hsl(var(--background))' }}
                      />
                    </LineChart>
                    )}
                  </ChartResponsive>
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
