import { useEffect, useMemo, useState } from 'react'
import {
  Activity,
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  BarChart3,
  Clock,
  Gauge,
  Globe,
  Loader2,
  UserRound,
} from 'lucide-react'
import { Area, AreaChart, CartesianGrid, Legend, Tooltip, XAxis, YAxis } from 'recharts'
import { ChartResponsive } from '@/components/monitoring/ChartResponsive'
import { MONITORING_LEGEND_LABEL_STYLE, MONITORING_PROTOCOL_COLORS } from '@/components/monitoring/monitoringChartTheme'
import { getTrafficClientSessions, ApiError } from '@/api/client'
import { formatBytes, formatPeriodBytes } from '@/lib/trafficFormat'
import { matchesTrafficScope } from '@/lib/trafficLive'
import { protocolLabel } from '@/lib/vpnTypes'
import TrafficPeriodControls from '@/components/traffic/TrafficPeriodControls'
import { CHART_PERIOD_PRESETS, type TrafficPeriodPreset } from '@/lib/trafficPeriod'
import EmptyState from '@/components/ui/EmptyState'
import SettingsAlert from '@/components/settings/SettingsAlert'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { ProtocolBadge } from '@/components/ui/protocol-badge'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { PercentBar } from '@/components/ui/percent-bar'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { formatDate, formatDateTime, formatTime, parseTimestamp } from '@/lib/datetime'
import { formatHaBadgeLabel, haBadgeTitle } from '@/lib/haBadgeLabel'
import { COL_VPN_IP, TRAFFIC_DOWN, TRAFFIC_UP } from '@/lib/uiLabels'
import type { ClientAccessPolicy, TrafficChartData, TrafficClientRow, TrafficClientSessions } from '@/types'

// VPN/AntiZapret — классы трафика, не протоколы: нейтральная пара,
// чтобы не читались как OpenVPN/AWG 2.0.
const CHART_VPN = '#8A94A6'
const CHART_ANTIZAPRET = '#5D8AA8'

const RANGE_LABELS: Record<TrafficPeriodPreset, string> = {
  '1h': '1 час',
  '1d': '24 часа',
  '7d': '7 дней',
  '30d': '30 дней',
  '90d': '90 дней',
  retained: 'За срок хранения',
}

function formatTrafficChartLabel(ts: string | undefined, fallback: string, bucket: string) {
  if (!ts) return fallback
  if (bucket === 'minute5' || bucket === 'hour') {
    return formatTime(ts, { hour: '2-digit', minute: '2-digit' })
  }
  if (bucket === 'day') {
    return formatDate(ts, { day: '2-digit', month: '2-digit' })
  }
  return formatDate(ts, { year: 'numeric', month: '2-digit' })
}

function seriesLabel(key: string) {
  if (key === 'vpn') return 'VPN'
  if (key === 'antizapret') return 'AntiZapret'
  return protocolLabel(key)
}

type SourceSortKey = 'sessions' | 'last_seen'
type SourceSortDir = 'asc' | 'desc'

function lastSeenTs(value?: string | null) {
  return parseTimestamp(value)?.getTime() ?? 0
}

function SourceSortIcon({ active, dir }: { active: boolean; dir: SourceSortDir }) {
  if (!active) {
    return <ArrowUpDown size={12} className="opacity-45" aria-hidden />
  }
  return dir === 'desc' ? <ArrowDown size={12} aria-hidden /> : <ArrowUp size={12} aria-hidden />
}

function compareSources(
  a: TrafficClientSessions['by_source'][number],
  b: TrafficClientSessions['by_source'][number],
  sortKey: SourceSortKey,
  sortDir: SourceSortDir,
) {
  const diff =
    sortKey === 'sessions'
      ? a.sessions_count - b.sessions_count
      : lastSeenTs(a.last_seen_at) - lastSeenTs(b.last_seen_at)
  if (diff !== 0) return sortDir === 'asc' ? diff : -diff
  // Stable secondary key so equal primary values stay predictable.
  if (sortKey === 'sessions') {
    const byDate = lastSeenTs(b.last_seen_at) - lastSeenTs(a.last_seen_at)
    if (byDate !== 0) return byDate
  } else {
    const bySessions = b.sessions_count - a.sessions_count
    if (bySessions !== 0) return bySessions
  }
  return (a.client_ip || '').localeCompare(b.client_ip || '')
}

function sessionSummaryHint(sessions: TrafficClientSessions | null) {
  if (!sessions || sessions.total_sessions <= 0) return null
  const { total_sessions, unique_sources } = sessions
  if (unique_sources <= 1 && total_sessions > 1) {
    return 'Счётчик учитывает каждый реконнект; похоже, что это одно устройство с повторными подключениями.'
  }
  if (unique_sources > 0 && total_sessions / unique_sources >= 3) {
    const avg = Math.round(total_sessions / unique_sources)
    return `В среднем ~${avg} подключений на адрес — вероятны реконнекты.`
  }
  return null
}

type MetricTileProps = {
  label: string
  value: string
  sub?: string
}

function MetricTile({ label, value, sub }: MetricTileProps) {
  return (
    <div className="rounded-lg border bg-muted/30 p-3">
      <p className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className="mono mt-1 text-lg font-semibold tabular-nums">{value}</p>
      {sub && <p className="mt-0.5 text-[11px] text-muted-foreground">{sub}</p>}
    </div>
  )
}

type SplitBarProps = {
  label: string
  value: number
  total: number
  variant: 'vpn' | 'antizapret'
}

function SplitBar({ label, value, total, variant }: SplitBarProps) {
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-xs">
        <span className="text-muted-foreground">{label}</span>
        <span className="mono font-medium tabular-nums">{formatBytes(value)}</span>
      </div>
      <PercentBar
        value={value}
        max={total}
        className="h-2"
        barClassName={variant === 'vpn' ? 'fill-[#8A94A6]' : 'fill-[#5D8AA8]'}
      />
    </div>
  )
}

export type TrafficClientDetailsProps = {
  row: TrafficClientRow
  nodeId?: number | null
  nodeName?: string
  chartData: TrafficChartData | null
  chartLoading: boolean
  retentionDays: number | null
  chartError?: string | null
  onChartRetry?: () => void
  chartMode: 'preset' | 'custom'
  chartPreset: TrafficPeriodPreset
  chartCustomFrom?: string
  chartCustomTo?: string
  chartAppliedFrom?: string
  chartAppliedTo?: string
  onChartPresetChange: (preset: TrafficPeriodPreset) => void
  onChartCustomChange: (from: string, to: string) => void
  onChartApplyCustom: () => void
  onNotifyError?: (message: string) => void
  policy: ClientAccessPolicy | null
  policyLoading?: boolean
}

export default function TrafficClientDetails({
  row,
  nodeId,
  nodeName,
  chartData,
  chartLoading,
  chartError,
  onChartRetry,
  retentionDays,
  chartMode,
  chartPreset,
  chartCustomFrom,
  chartCustomTo,
  chartAppliedFrom,
  chartAppliedTo,
  onChartPresetChange,
  onChartCustomChange,
  onChartApplyCustom,
  onNotifyError,
  policy,
  policyLoading = false,
}: TrafficClientDetailsProps) {
  const { isEnabled } = useFeatureModules()
  const showAwg2 = isEnabled('awg2')
  const [showInactiveSources, setShowInactiveSources] = useState(false)
  const [sourceSortKey, setSourceSortKey] = useState<SourceSortKey>('last_seen')
  const [sourceSortDir, setSourceSortDir] = useState<SourceSortDir>('desc')
  const [sessions, setSessions] = useState<TrafficClientSessions | null>(null)
  const [sessionsLoading, setSessionsLoading] = useState(false)
  const [sessionsError, setSessionsError] = useState<string | null>(null)
  const [sessionsReloadKey, setSessionsReloadKey] = useState(0)

  const chartIdSuffix = row.common_name.replace(/[^a-zA-Z0-9]/g, '_')
  const { common_name, protocol_type, ha_aggregated } = row

  useEffect(() => {
    setShowInactiveSources(false)
    setSourceSortKey('last_seen')
    setSourceSortDir('desc')
    setSessionsLoading(true)
    setSessionsError(null)
    let cancelled = false
    setSessions(null)
    void getTrafficClientSessions(common_name, protocol_type)
      .then((value) => {
        if (cancelled) return
        if (!matchesTrafficScope(value, { common_name, protocol_type, ha_aggregated }, nodeId)) {
          setSessionsError('Ответ не соответствует выбранному клиенту, протоколу или узлу.')
          return
        }
        setSessions(value)
      })
      .catch((err) => {
        if (cancelled) return
        setSessions(null)
        setSessionsError(err instanceof ApiError ? err.message : 'Не удалось загрузить сессии')
      })
      .finally(() => {
        if (!cancelled) setSessionsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [common_name, protocol_type, ha_aggregated, nodeId, sessionsReloadKey])

  const toggleSourceSort = (key: SourceSortKey) => {
    if (key === sourceSortKey) {
      setSourceSortDir((prev) => (prev === 'desc' ? 'asc' : 'desc'))
      return
    }
    setSourceSortKey(key)
    setSourceSortDir('desc')
  }

  const sessionHint = useMemo(() => sessionSummaryHint(sessions), [sessions])

  // Active («Сейчас») always first; within each group sort by chosen column.
  const activeSources = useMemo(
    () =>
      [...(sessions?.by_source.filter((source) => source.is_active) ?? [])].sort((a, b) =>
        compareSources(a, b, sourceSortKey, sourceSortDir),
      ),
    [sessions, sourceSortKey, sourceSortDir],
  )
  const inactiveSources = useMemo(
    () =>
      [...(sessions?.by_source.filter((source) => !source.is_active) ?? [])].sort((a, b) =>
        compareSources(a, b, sourceSortKey, sourceSortDir),
      ),
    [sessions, sourceSortKey, sourceSortDir],
  )
  const visibleSources = showInactiveSources ? [...activeSources, ...inactiveSources] : activeSources

  const renderSourceRows = (sources: TrafficClientSessions['by_source']) =>
    sources.map((source) => (
      <TableRow key={source.client_ip} className={!source.is_active ? 'opacity-80' : undefined}>
        <TableCell>
          <div className="font-mono text-xs">{source.display_address || source.client_ip}</div>
          {source.geo_label ? (
            <div className="mt-0.5 text-[11px] text-muted-foreground">{source.geo_label}</div>
          ) : source.location_label || source.isp ? (
            <div className="mt-0.5 text-[11px] text-muted-foreground">
              {[source.location_label, source.isp].filter(Boolean).join(' · ')}
            </div>
          ) : null}
        </TableCell>
        <TableCell className="text-right font-mono text-xs tabular-nums">
          {source.sessions_count}
          {sessions && sessions.total_sessions > 0 && (
            <span className="ml-1 text-muted-foreground">
              ({Math.round((source.sessions_count / sessions.total_sessions) * 100)}%)
            </span>
          )}
        </TableCell>
        <TableCell className="text-right font-mono text-xs">{formatBytes(source.total_bytes)}</TableCell>
        <TableCell className="font-mono text-xs">{source.virtual_addresses.join(', ') || '—'}</TableCell>
        <TableCell className="text-xs text-muted-foreground">{formatDateTime(source.last_seen_at)}</TableCell>
        <TableCell>
          <Badge variant={source.is_active ? 'success' : 'secondary'} className="text-[10px]">
            {source.is_active ? 'Сейчас' : 'Был'}
          </Badge>
        </TableCell>
      </TableRow>
    ))

  const chartPoints = useMemo(() => {
    if (!chartData) return []
    const { bucket, timestamps, labels } = chartData
    const stepMinutes = bucket === 'minute5' ? 5 : bucket === 'hour' ? 60 : bucket === 'day' ? 1440 : 44640
    const points = []
    for (let i = 0; i < Math.max(timestamps?.length ?? 0, labels.length); i++) {
      const ts = timestamps?.[i]
      const current = parseTimestamp(ts)
      const previous = parseTimestamp(timestamps?.[i - 1])
      // Sparse samples: break the line, without inventing hourly zeroes or filling long gaps.
      if (current && previous && current.getTime() - previous.getTime() > stepMinutes * 1.5 * 60000) {
        points.push({ label: '…', vpn: null, antizapret: null, openvpn: null, wireguard: null, amneziawg2: null })
      }
      points.push({
        label: formatTrafficChartLabel(ts, labels[i] ?? '', bucket),
        vpn: chartData.vpn_bytes?.[i] ?? null,
        antizapret: chartData.antizapret_bytes?.[i] ?? null,
        openvpn: chartData.openvpn_bytes?.[i] ?? null,
        wireguard: chartData.wireguard_bytes?.[i] ?? null,
        amneziawg2: chartData.amneziawg2_bytes?.[i] ?? null,
      })
    }
    return points
  }, [chartData])

  const showProtocolSeries = showAwg2

  const limitPercent =
    policy?.traffic_limit_bytes && policy.traffic_limit_bytes > 0
      ? Math.min(((policy.traffic_consumed_bytes ?? 0) / policy.traffic_limit_bytes) * 100, 100)
      : null

  const chartRetentionDays = retentionDays ?? chartData?.retention_days ?? null
  const scopeLabel = row.ha_aggregated ? 'Сумма по HA-группе' : nodeName
  const chartPeriodLabel =
    chartMode === 'custom' && chartAppliedFrom && chartAppliedTo
      ? `${chartAppliedFrom} — ${chartAppliedTo}`
      : RANGE_LABELS[chartPreset]

  return (
    <div className="flow-detail space-y-6">
      <div className="flex flex-wrap items-center gap-2">
        <p className="flex items-center gap-2 text-sm font-medium text-muted-foreground">
          <UserRound size={16} />
          Мониторинг клиента
        </p>
        <ProtocolBadge protocol={row.protocol_type} />
        <Badge variant={row.is_active ? 'success' : 'secondary'}>{row.is_active ? 'Онлайн' : 'Офлайн'}</Badge>
        {policy?.traffic_limit_exceeded && !policyLoading && (
          <Badge variant="destructive" className="gap-1">
            <Gauge size={12} />
            Лимит превышен
          </Badge>
        )}
        {row.ha && (
          <Badge variant="outline" className="gap-1" title={haBadgeTitle(row.ha)}>
            {formatHaBadgeLabel(row.ha)}
          </Badge>
        )}
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <MetricTile
          label="Всего"
          value={formatBytes(row.total_bytes)}
          sub={`${TRAFFIC_DOWN} ${formatBytes(row.total_sent)} · ${TRAFFIC_UP} ${formatBytes(row.total_received)}`}
        />
        <MetricTile
          label="За период"
          value={chartLoading ? '…' : chartData && chartPoints.length ? formatBytes(chartData.total) : '—'}
          sub={chartPeriodLabel}
        />
      </div>

      {row.ha_aggregated && row.ha_node_breakdown && row.ha_node_breakdown.length > 0 && (
        <div className="space-y-3 rounded-lg border bg-background p-4">
          <p className="flex items-center gap-2 text-sm font-medium">
            <BarChart3 size={16} />
            По узлам HA-группы
          </p>
          <p className="text-xs text-muted-foreground">Итоговые цифры выше — сумма по всем узлам группы.</p>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Узел</TableHead>
                <TableHead className="text-right">Всего</TableHead>
                <TableHead className="text-right">За период</TableHead>
                <TableHead>Статус</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {row.ha_node_breakdown.map((node) => (
                <TableRow key={node.node_id}>
                  <TableCell className="text-sm">{node.node_name}</TableCell>
                  <TableCell className="text-right font-mono text-xs tabular-nums">
                    {formatBytes(node.total_bytes)}
                  </TableCell>
                  <TableCell className="text-right font-mono text-xs tabular-nums">
                    {formatPeriodBytes(node, node.traffic_period)}
                  </TableCell>
                  <TableCell>
                    <Badge variant={node.is_active ? 'success' : 'secondary'} className="text-[10px]">
                      {node.is_active ? 'Онлайн' : 'Офлайн'}
                    </Badge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="space-y-3 rounded-lg border bg-background p-4">
          <p className="text-sm font-medium">Разбивка VPN / AntiZapret</p>
          <SplitBar label="VPN" value={row.total_bytes_vpn} total={row.total_bytes} variant="vpn" />
          <SplitBar
            label="AntiZapret"
            value={row.total_bytes_antizapret}
            total={row.total_bytes}
            variant="antizapret"
          />
          <div className="flow-times">
            <span>
              Подключений: <strong className="text-foreground">{sessions?.total_sessions ?? row.total_sessions}</strong>
              {sessions && sessions.unique_sources > 0 && (
                <>
                  {' '}
                  · активных адресов: <strong className="text-foreground">{activeSources.length}</strong>
                  {inactiveSources.length > 0 && <> из {sessions.unique_sources}</>}
                </>
              )}
            </span>
            <span className="inline-flex items-center gap-1">
              <Clock size={12} />
              Последний раз: <strong className="text-foreground">{formatDateTime(row.last_seen_at)}</strong>
            </span>
            {row.first_seen_at && (
              <span className="col-span-2">
                Первое появление: <strong className="text-foreground">{formatDateTime(row.first_seen_at)}</strong>
              </span>
            )}
            {sessionHint && (
              <span className="col-span-2 text-[11px] text-amber-600 dark:text-amber-400">{sessionHint}</span>
            )}
          </div>
        </div>

        <div className="space-y-3 rounded-lg border bg-background p-4">
          <p className="flex items-center gap-2 text-sm font-medium">
            <Gauge size={16} />
            Лимит трафика
          </p>
          {policyLoading ? (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 size={14} className="animate-spin" />
              Загрузка политики...
            </div>
          ) : policy?.traffic_limit_human ? (
            <>
              <div className="flex items-center justify-between text-xs">
                <span className="text-muted-foreground">
                  {policy.traffic_consumed_human || '0 B'} / {policy.traffic_limit_human}
                  {policy.traffic_limit_period_label ? ` (${policy.traffic_limit_period_label})` : ''}
                </span>
                {policy.traffic_bytes_left_human && (
                  <span className="mono tabular-nums">осталось {policy.traffic_bytes_left_human}</span>
                )}
              </div>
              {limitPercent != null && (
                <PercentBar
                  value={limitPercent}
                  className="h-2"
                  barClassName={policy.traffic_limit_exceeded ? 'fill-destructive' : 'fill-primary'}
                />
              )}
              {policy.traffic_limit_unblock_label && (
                <p className="text-xs text-muted-foreground">Разблокировка: {policy.traffic_limit_unblock_label}</p>
              )}
            </>
          ) : (
            <p className="text-sm text-muted-foreground">
              Лимит не задан
              {policy?.traffic_consumed_human ? ` · использовано ${policy.traffic_consumed_human}` : ''}
            </p>
          )}
          {!policyLoading && policy?.is_blocked && (
            <Badge variant="destructive">Заблокирован ({policy.block_mode})</Badge>
          )}
        </div>
      </div>

      <div className="space-y-3 rounded-lg border bg-background p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="flex items-center gap-2 text-sm font-medium">
            <Globe size={16} />
            Подключения по адресам
          </p>
          {sessions && sessions.unique_virtual_addresses > 0 && (
            <span className="text-xs text-muted-foreground">VPN-адресов: {sessions.unique_virtual_addresses}</span>
          )}
        </div>
        <p className="break-all text-xs text-muted-foreground">
          {protocolLabel(row.protocol_type)} · {row.ha_aggregated ? 'Все узлы HA-группы' : nodeName} · Вся история сессий
        </p>
        {sessionsLoading ? (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 size={14} className="animate-spin" />
            Анализ сессий...
          </div>
        ) : sessionsError ? (
          <div className="space-y-3">
            <SettingsAlert variant="danger" title="Не удалось загрузить сессии">
              {sessionsError}
            </SettingsAlert>
            <Button
              variant="outline"
              size="sm"
              className="h-8 text-xs"
              onClick={() => setSessionsReloadKey((prev) => prev + 1)}
            >
              Повторить
            </Button>
          </div>
        ) : !sessions || sessions.by_source.length === 0 ? (
          <p className="text-sm text-muted-foreground">Нет сохранённых сессий для разбивки по адресам</p>
        ) : visibleSources.length === 0 ? (
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">Сейчас нет активных подключений</p>
            {inactiveSources.length > 0 && (
              <Button variant="outline" size="sm" className="h-8 text-xs" onClick={() => setShowInactiveSources(true)}>
                Показать историю ({inactiveSources.length})
              </Button>
            )}
          </div>
        ) : (
          <>
            <div className="overflow-x-auto rounded-md border">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Адрес клиента</TableHead>
                    <TableHead className="text-right">
                      <button
                        type="button"
                        className={
                          sourceSortKey === 'sessions'
                            ? 'inline-flex items-center justify-end gap-1 text-foreground underline-offset-2 transition-colors hover:underline'
                            : 'inline-flex items-center justify-end gap-1 text-muted-foreground underline-offset-2 transition-colors hover:text-foreground hover:underline'
                        }
                        onClick={() => toggleSourceSort('sessions')}
                        title="Сортировать по числу подключений"
                      >
                        Подключений
                        <SourceSortIcon active={sourceSortKey === 'sessions'} dir={sourceSortDir} />
                      </button>
                    </TableHead>
                    <TableHead className="text-right">Трафик</TableHead>
                    <TableHead>{COL_VPN_IP}</TableHead>
                    <TableHead>
                      <button
                        type="button"
                        className={
                          sourceSortKey === 'last_seen'
                            ? 'inline-flex items-center gap-1 text-foreground underline-offset-2 transition-colors hover:underline'
                            : 'inline-flex items-center gap-1 text-muted-foreground underline-offset-2 transition-colors hover:text-foreground hover:underline'
                        }
                        onClick={() => toggleSourceSort('last_seen')}
                        title="Сортировать по дате"
                      >
                        Последний раз
                        <SourceSortIcon active={sourceSortKey === 'last_seen'} dir={sourceSortDir} />
                      </button>
                    </TableHead>
                    <TableHead>Статус</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>{renderSourceRows(visibleSources)}</TableBody>
              </Table>
            </div>
            {sessions && sessions.sources_truncated > 0 && (
              <p className="text-xs text-muted-foreground">
                Показаны {sessions.by_source.length} из {sessions.sources_total} адресов; ещё{' '}
                {sessions.sources_truncated} не показано.
              </p>
            )}
            {inactiveSources.length > 0 && (
              <Button
                variant="ghost"
                size="sm"
                className="h-8 px-2 text-xs"
                onClick={() => setShowInactiveSources((v) => !v)}
              >
                {showInactiveSources ? 'Скрыть историю' : `Показать историю (${inactiveSources.length})`}
              </Button>
            )}
          </>
        )}
      </div>

      <div className="rounded-lg border bg-background">
        <div className="flex flex-col gap-3 border-b p-4 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <p className="flex items-center gap-2 text-sm font-medium">
              <Activity size={16} />
              График трафика клиента
            </p>
            <p className="break-all text-xs text-muted-foreground">
              {chartPeriodLabel} · {protocolLabel(row.protocol_type)} · {scopeLabel}
            </p>
          </div>
          <TrafficPeriodControls
            retentionDays={chartRetentionDays}
            mode={chartMode}
            preset={chartPreset}
            presets={CHART_PERIOD_PRESETS}
            customFrom={chartCustomFrom}
            customTo={chartCustomTo}
            onPresetChange={onChartPresetChange}
            onCustomChange={onChartCustomChange}
            onApplyCustom={onChartApplyCustom}
            onNotifyError={onNotifyError}
          />
        </div>
        <div className="p-4">
          {chartLoading ? (
            <Spinner label="Загрузка графика..." className="py-10" />
          ) : chartPoints.length > 0 ? (
            <ChartResponsive height={280}>
              {({ width, height }) => (
                <AreaChart
                  width={width}
                  height={height}
                  data={chartPoints}
                  margin={{ top: 8, right: 8, left: 0, bottom: 0 }}
                >
                  <defs>
                    {showProtocolSeries ? (
                      <>
                        <linearGradient id={`focusTrafficOvpn_${chartIdSuffix}`} x1="0" y1="0" x2="0" y2="1">
                          <stop offset="5%" stopColor={MONITORING_PROTOCOL_COLORS.openvpn} stopOpacity={0.35} />
                          <stop offset="95%" stopColor={MONITORING_PROTOCOL_COLORS.openvpn} stopOpacity={0.02} />
                        </linearGradient>
                        <linearGradient id={`focusTrafficWg_${chartIdSuffix}`} x1="0" y1="0" x2="0" y2="1">
                          <stop offset="5%" stopColor={MONITORING_PROTOCOL_COLORS.wireguard} stopOpacity={0.35} />
                          <stop offset="95%" stopColor={MONITORING_PROTOCOL_COLORS.wireguard} stopOpacity={0.02} />
                        </linearGradient>
                        <linearGradient id={`focusTrafficAwg2_${chartIdSuffix}`} x1="0" y1="0" x2="0" y2="1">
                          <stop offset="5%" stopColor={MONITORING_PROTOCOL_COLORS.amneziawg2} stopOpacity={0.35} />
                          <stop offset="95%" stopColor={MONITORING_PROTOCOL_COLORS.amneziawg2} stopOpacity={0.02} />
                        </linearGradient>
                      </>
                    ) : (
                      <>
                        <linearGradient id={`focusTrafficVpn_${chartIdSuffix}`} x1="0" y1="0" x2="0" y2="1">
                          <stop offset="5%" stopColor={CHART_VPN} stopOpacity={0.35} />
                          <stop offset="95%" stopColor={CHART_VPN} stopOpacity={0.02} />
                        </linearGradient>
                        <linearGradient id={`focusTrafficAz_${chartIdSuffix}`} x1="0" y1="0" x2="0" y2="1">
                          <stop offset="5%" stopColor={CHART_ANTIZAPRET} stopOpacity={0.35} />
                          <stop offset="95%" stopColor={CHART_ANTIZAPRET} stopOpacity={0.02} />
                        </linearGradient>
                      </>
                    )}
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.15} vertical={false} />
                  <XAxis
                    dataKey="label"
                    tick={{ fontSize: 11 }}
                    tickLine={false}
                    axisLine={false}
                    minTickGap={28}
                    interval="preserveStartEnd"
                  />
                  <YAxis
                    tickFormatter={(v) => formatBytes(v)}
                    tick={{ fontSize: 11 }}
                    tickLine={false}
                    axisLine={false}
                    width={64}
                  />
                  <Tooltip
                    formatter={(v, name) => {
                      const key = String(name)
                      return [v == null ? '—' : formatBytes(Number(v)), seriesLabel(key)]
                    }}
                    labelFormatter={(label) => `Период: ${label}`}
                  />
                  <Legend
                    formatter={(value) => seriesLabel(String(value))}
                    labelStyle={MONITORING_LEGEND_LABEL_STYLE}
                  />
                  {showProtocolSeries ? (
                    <>
                      {/* Unstacked: stacked areas put the top series stroke at the total
                          height, so a tiny AWG series looked like the only “strip” while
                          OpenVPN (hundreds of GB) was hidden underneath. */}
                      <Area
                        type="monotone"
                        dataKey="openvpn"
                        stroke={MONITORING_PROTOCOL_COLORS.openvpn}
                        fill={`url(#focusTrafficOvpn_${chartIdSuffix})`}
                        strokeWidth={2}
                        name="openvpn"
                        dot={false}
                      />
                      <Area
                        type="monotone"
                        dataKey="wireguard"
                        stroke={MONITORING_PROTOCOL_COLORS.wireguard}
                        fill={`url(#focusTrafficWg_${chartIdSuffix})`}
                        strokeWidth={2}
                        name="wireguard"
                        dot={false}
                      />
                      <Area
                        type="monotone"
                        dataKey="amneziawg2"
                        stroke={MONITORING_PROTOCOL_COLORS.amneziawg2}
                        fill={`url(#focusTrafficAwg2_${chartIdSuffix})`}
                        strokeWidth={2}
                        name="amneziawg2"
                        dot={false}
                      />
                    </>
                  ) : (
                    <>
                      <Area
                        type="monotone"
                        dataKey="vpn"
                        stackId="1"
                        stroke={CHART_VPN}
                        fill={`url(#focusTrafficVpn_${chartIdSuffix})`}
                        strokeWidth={2}
                        name="vpn"
                      />
                      <Area
                        type="monotone"
                        dataKey="antizapret"
                        stackId="1"
                        stroke={CHART_ANTIZAPRET}
                        fill={`url(#focusTrafficAz_${chartIdSuffix})`}
                        strokeWidth={2}
                        name="antizapret"
                      />
                    </>
                  )}
                </AreaChart>
              )}
            </ChartResponsive>
          ) : chartError ? (
            <EmptyState
              icon={BarChart3}
              title="График не загрузился"
              description={chartError}
              action={
                <Button variant="outline" onClick={onChartRetry}>
                  Повторить
                </Button>
              }
              className="py-8"
            />
          ) : (
            <EmptyState
              icon={BarChart3}
              title="Нет данных за период"
              description="Расширьте диапазон или дождитесь накопления статистики"
              className="py-8"
            />
          )}
        </div>
      </div>
    </div>
  )
}
