import { Fragment, Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  Activity,
  ArrowDownToLine,
  ArrowUpFromLine,
  ChevronDown,
  Clock,
  Database,
  HardDrive,
  Loader2,
  MoreHorizontal,
  RotateCcw,
  Search,
  TrendingUp,
  UserX,
  Users,
  Trash2,
} from 'lucide-react'
import {
  ApiError,
  deleteDeletedClientTraffic,
  getDeletedClientTraffic,
  getNeverConnectedClientTraffic,
  getTrafficChart,
  getTrafficActiveClients,
  getClientPolicies,
  getTrafficOverview,
  resetTraffic,
} from '@/api/client'
import { getRetentionSettings } from '@/api/settings'
import { formatHaBadgeLabel, haBadgeTitle } from '@/lib/haBadgeLabel'
import { formatBytes, formatPeriodBytes, protocolLabel, sumPeriodBytes } from '@/lib/trafficFormat'
import { triggerFileDownload } from '@/lib/triggerFileDownload'
import TrafficPeriodControls from '@/components/traffic/TrafficPeriodControls'
import TrafficUsersView from '@/components/traffic/TrafficUsersView'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import RowToggle from '@/components/shared/RowToggle'
import ShareBar from '@/components/shared/ShareBar'
import ViewModeToggle from '@/components/shared/ViewModeToggle'
import AutoRefreshControl from '@/components/noc/AutoRefreshControl'
import SettingsAlert from '@/components/settings/SettingsAlert'
import EmptyState from '@/components/ui/EmptyState'
import ResponsiveDataView from '@/components/shared/ResponsiveDataView'
import Spinner from '@/components/ui/Spinner'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { Badge } from '@/components/ui/badge'
import { ProtocolBadge } from '@/components/ui/protocol-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { formatDateTime } from '@/lib/datetime'
import { formatDurationShort } from '@/lib/formatTraffic'
import {
  isAppliedCustomValid,
  isTrafficPeriodHttpError,
  linkedOverviewPreset,
  CHART_PERIOD_PRESETS,
  OVERVIEW_PERIOD_PRESETS,
  presetFitsRetention,
  widestPresetForRetention,
  type TrafficPeriodPreset,
  type OverviewPreset,
  overviewPeriodSubtitle,
  parseLocalDate,
  validateCustomRange,
} from '@/lib/trafficPeriod'
import { TRAFFIC_DOWN, TRAFFIC_UP } from '@/lib/uiLabels'
import { cn } from '@/lib/utils'
import { groupTrafficRowsByUser } from '@/lib/userGrouping'
import {
  applyLiveActiveStatus,
  chartIsForClient,
  matchesTrafficScope,
  countActiveRows,
  countDistinctClients,
  resetWarnings,
} from '@/lib/trafficLive'
import type { TrafficUserGroup } from '@/lib/userGrouping'
import type { TrafficClientDetailsProps } from '@/components/traffic/TrafficClientDetails'
import type {
  ClientAccessPolicy,
  TrafficChartData,
  TrafficClientRow,
  TrafficNeverConnectedRow,
  TrafficOverview,
} from '@/types'

const REFRESH_INTERVAL = 60
const TRAFFIC_PAGE_SIZE = 50

const LazyTrafficClientDetails = lazy(() => import('@/components/traffic/TrafficClientDetails'))

function TrafficClientDetails(props: TrafficClientDetailsProps) {
  return (
    <Suspense fallback={<Spinner label="Загрузка графика..." className="py-8" />}>
      <LazyTrafficClientDetails {...props} />
    </Suspense>
  )
}

type TrafficResetScope = 'all' | 'openvpn' | 'wireguard' | 'amneziawg2'

function ResetScopeField({
  initial,
  awg2Enabled,
  onChange,
}: {
  initial: TrafficResetScope
  awg2Enabled: boolean
  onChange: (value: TrafficResetScope) => void
}) {
  const [value, setValue] = useState<TrafficResetScope>(initial)
  return (
    <div className="space-y-2">
      <Label htmlFor="traffic-reset-scope">Что сбросить</Label>
      <Select
        value={value}
        onValueChange={(next) => {
          const scope = next as TrafficResetScope
          setValue(scope)
          onChange(scope)
        }}
      >
        <SelectTrigger id="traffic-reset-scope" className="h-9 text-sm">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="all">Всю статистику (все протоколы)</SelectItem>
          <SelectItem value="openvpn">Только {protocolLabel('openvpn')}</SelectItem>
          <SelectItem value="wireguard">Только {protocolLabel('wireguard')}</SelectItem>
          {awg2Enabled && <SelectItem value="amneziawg2">Только {protocolLabel('amneziawg2')}</SelectItem>}
        </SelectContent>
      </Select>
    </div>
  )
}

function clampOverviewPreset(preset: OverviewPreset, retentionDays: number | null): OverviewPreset {
  if (retentionDays == null || presetFitsRetention(preset, retentionDays)) return preset
  return widestPresetForRetention(OVERVIEW_PERIOD_PRESETS, retentionDays)
}

function clampChartPreset(preset: TrafficPeriodPreset, retentionDays: number | null): TrafficPeriodPreset {
  if (retentionDays == null || presetFitsRetention(preset, retentionDays)) return preset
  return widestPresetForRetention(CHART_PERIOD_PRESETS, retentionDays)
}

type SortKey = 'total_bytes' | 'traffic_period' | 'period_received' | 'period_sent' | 'common_name'

type TrafficViewMode = 'configs' | 'users'
const VIEW_MODE_STORAGE_KEY = 'traffic-monitoring:view-mode'

function readStoredViewMode(): TrafficViewMode {
  if (typeof window === 'undefined') return 'configs'
  try {
    return window.localStorage.getItem(VIEW_MODE_STORAGE_KEY) === 'users' ? 'users' : 'configs'
  } catch {
    return 'configs'
  }
}

const SORT_LABELS: Record<SortKey, string> = {
  total_bytes: 'Общий объём',
  traffic_period: 'За период',
  period_received: TRAFFIC_UP,
  period_sent: TRAFFIC_DOWN,
  common_name: 'Имя клиента',
}

type TrafficClientCardProps = {
  row: TrafficClientRow
  totalBytes: number
  expanded: boolean
  onToggle: () => void
  periodLabel?: string
  children?: React.ReactNode
}

function TrafficClientCard({ row, totalBytes, expanded, onToggle, periodLabel, children }: TrafficClientCardProps) {
  return (
    <div className={cn('overflow-hidden rounded-lg border transition-colors', expanded && 'border-primary/50')}>
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={expanded}
        className={cn(
          'flow-mobile w-full p-4 text-left transition-colors hover:bg-muted/40',
          expanded && 'bg-primary/5',
        )}
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <ChevronDown
              size={16}
              className={cn('shrink-0 text-muted-foreground transition-transform', expanded && 'rotate-180')}
            />
            <div className="min-w-0">
              <p className="truncate font-medium">{row.common_name}</p>
              <p className="mt-0.5 text-xs text-muted-foreground">{formatDateTime(row.last_seen_at)}</p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <ProtocolBadge protocol={row.protocol_type} />
            <Badge variant={row.is_active ? 'success' : 'secondary'} className="text-[10px]">
              {row.is_active ? 'Онлайн' : 'Офлайн'}
            </Badge>
            {row.ha && (
              <Badge variant="outline" className="text-[10px]" title={haBadgeTitle(row.ha)}>
                {formatHaBadgeLabel(row.ha)}
              </Badge>
            )}
          </div>
        </div>
        <div className="flow-mobile-data">
          <span>
            За период · {periodLabel}
            <b>{formatPeriodBytes(row, row.traffic_period)}</b>
          </span>
          <span>
            За всё время<b>{formatBytes(row.total_bytes)}</b>
          </span>
          <span>
            {TRAFFIC_DOWN}
            <b>{formatPeriodBytes(row, row.period_sent)}</b>
          </span>
          <span>
            {TRAFFIC_UP}
            <b>{formatPeriodBytes(row, row.period_received)}</b>
          </span>
        </div>
        <div className="mt-3">
          <ShareBar value={row.total_bytes} max={totalBytes} />
        </div>
      </button>
      {expanded && children && <div className="border-t bg-muted/20 p-4">{children}</div>}
    </div>
  )
}

type NeverConnectedCardProps = {
  row: TrafficNeverConnectedRow
}

function NeverConnectedCard({ row }: NeverConnectedCardProps) {
  return (
    <div className="rounded-lg border border-border/80 bg-card p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="min-w-0 truncate font-medium">{row.common_name}</p>
        <ProtocolBadge protocol={row.protocol_type} />
      </div>
      <p className="mt-2 inline-flex items-center gap-1 text-xs text-muted-foreground">
        <Clock size={12} className="shrink-0" />
        Конфиг создан: {formatDateTime(row.created_at)}
      </p>
    </div>
  )
}

type DeletedTrafficCardProps = {
  row: {
    common_name: string
    protocol_type: string
    total_bytes: number
  }
  onDelete: () => void
  disabled: boolean
}

function DeletedTrafficCard({ row, onDelete, disabled }: DeletedTrafficCardProps) {
  return (
    <div className="rounded-lg border border-border/80 bg-card p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="truncate font-medium">{row.common_name}</p>
          <p className="mt-1 text-xs text-muted-foreground">{protocolLabel(row.protocol_type)}</p>
          <p className="mono mt-2 text-sm font-medium tabular-nums">{formatBytes(row.total_bytes)}</p>
        </div>
        <Button
          variant="ghost"
          size="sm"
          className="shrink-0 text-destructive"
          disabled={disabled}
          onClick={onDelete}
          aria-label={`Удалить статистику ${row.common_name}`}
        >
          <Trash2 size={14} />
        </Button>
      </div>
    </div>
  )
}

export default function TrafficPage() {
  const { activeNode, nodes: availableNodes, loading: nodeLoading } = useNode()
  const activeNodeId = activeNode?.id ?? null
  // Ответы запросов, начатых для прежнего активного узла, к текущему не применяются.
  const requests = useLatestRequest(activeNodeId)
  // Отдельный счётчик для графика: его запросы не должны отменять загрузку обзора.
  const chartRequests = useLatestRequest(activeNodeId)
  const deletedRequests = useLatestRequest(activeNodeId)
  const neverConnectedRequests = useLatestRequest(activeNodeId)
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const { isEnabled } = useFeatureModules()
  const awg2Enabled = isEnabled('awg2')
  const { success, error: notifyError, warning: notifyWarning } = useNotifications()
  const { startGlobal, doneGlobal, withInline } = useProgress()
  const haReplicaReadonly = useHaReplicaReadonly()
  const workNodeId = isAdmin && !nodeLoading && !haReplicaReadonly ? activeNodeId : null
  const { confirm, dialogProps } = useConfirmDialog(`${workNodeId}:${awg2Enabled}`)
  const [searchParams] = useSearchParams()
  const [data, setData] = useState<TrafficOverview | null>(null)
  const [chartData, setChartData] = useState<TrafficChartData | null>(null)
  const [selectedClient, setSelectedClient] = useState('')
  const linkedClient = searchParams.get('client')
  const linkedNode = searchParams.get('node')
  const linkedProtocol = searchParams.get('protocol')
  const [followLink, setFollowLink] = useState(!!linkedClient)
  const [selectedProtocol, setSelectedProtocol] = useState('')
  const [clientPolicy, setClientPolicy] = useState<ClientAccessPolicy | null>(null)
  const [policyLoading, setPolicyLoading] = useState(false)
  const [chartMode, setChartMode] = useState<'preset' | 'custom'>('preset')
  const linkedPreset = linkedOverviewPreset(searchParams.get('period'))
  const [chartPreset, setChartPreset] = useState<TrafficPeriodPreset>(linkedPreset)
  const [chartDraftFrom, setChartDraftFrom] = useState('')
  const [chartDraftTo, setChartDraftTo] = useState('')
  const [chartAppliedFrom, setChartAppliedFrom] = useState('')
  const [chartAppliedTo, setChartAppliedTo] = useState('')
  const [overviewPreset, setOverviewPreset] = useState<OverviewPreset>(linkedPreset)
  const [overviewMode, setOverviewMode] = useState<'preset' | 'custom'>('preset')
  const [draftFrom, setDraftFrom] = useState('')
  const [draftTo, setDraftTo] = useState('')
  const [appliedFrom, setAppliedFrom] = useState('')
  const [appliedTo, setAppliedTo] = useState('')
  const [retentionDays, setRetentionDays] = useState<number | null>(null)
  // Через ref: срок хранения приходит вместе с самим ответом и не должен запускать загрузку заново.
  const retentionDaysRef = useRef<number | null>(null)
  retentionDaysRef.current = retentionDays
  /** Узел, для которого срок хранения уже запрошен (undefined — ни для какого). */
  const [retentionSettledFor, setRetentionSettledFor] = useState<number | null | undefined>(undefined)
  const [loading, setLoading] = useState(true)
  const [liveLoading, setLiveLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [chartLoading, setChartLoading] = useState(false)
  const [chartError, setChartError] = useState<string | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  /** Период показанных цифр: выбранный кнопкой мог ещё не загрузиться. */
  const [loadedPeriod, setLoadedPeriod] = useState('')
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [refreshSeq, setRefreshSeq] = useState(0)
  const [visibleCount, setVisibleCount] = useState(TRAFFIC_PAGE_SIZE)
  // Ссылка на клиента сужает список до него: иначе он может оказаться за первыми 50 строками.
  const [search, setSearchValue] = useState(linkedClient ?? '')
  const [exactName, setExactName] = useState(!!linkedClient)
  const setSearch = (value: string) => {
    setExactName(false)
    setSearchValue(value)
    setFollowLink(false)
  }
  const linkRows = followLink && linkedClient
    ? (data?.rows ?? []).filter((r) => chartIsForClient(r.common_name, linkedClient))
    : []
  const [viewMode, setViewMode] = useState<TrafficViewMode>(() => readStoredViewMode())
  const [sortKey, setSortKey] = useState<SortKey>('traffic_period')
  const [resetting, setResetting] = useState(false)
  const [resetScope, setResetScope] = useState<TrafficResetScope>('all')
  const resetScopeRef = useRef<TrafficResetScope>('all')
  resetScopeRef.current = resetScope
  const [deletedRows, setDeletedRows] = useState<
    Array<{
      common_name: string
      protocol_type: string
      total_bytes: number
      last_seen_at?: string | null
    }>
  >([])
  const [deletedSummary, setDeletedSummary] = useState<{ users_count: number; total_bytes: number } | null>(null)
  const [neverConnectedRows, setNeverConnectedRows] = useState<TrafficNeverConnectedRow[]>([])
  const [neverConnectedSummary, setNeverConnectedSummary] = useState<{
    users_count: number
    rows_count: number
  } | null>(null)
  const [neverConnectedExpanded, setNeverConnectedExpanded] = useState(false)
  const [maintenanceLoading, setMaintenanceLoading] = useState(false)
  const prevRetentionDaysRef = useRef<number | null>(null)

  // Свой период без нажатого «Применить» ещё не действует: показываем прежний готовый.
  const usingCustom = overviewMode === 'custom' && Boolean(appliedFrom && appliedTo)

  const load = useCallback(
    async (initial = false, manual = false) => {
      const isCurrent = requests.begin()
      if (initial) {
        setLoading(true)
        startGlobal()
      }
      if (manual) setRefreshing(true)

      const fetchOverview = async (opts: { period?: OverviewPreset; from?: string; to?: string }) => {
        const overview = await getTrafficOverview(false, opts)
        if (!isCurrent()) return
        // Узел переключили из другой вкладки — ответ уже не про показанный узел.
        if (overview.node_id != null && activeNodeId != null && overview.node_id !== activeNodeId) {
          setLoadError('Активный узел сменился — обновите статистику')
          return
        }
        setData(overview)
        setLoadedPeriod(
          opts.period
            ? overviewPeriodSubtitle('preset', opts.period, '', '')
            : overviewPeriodSubtitle('custom', '30d', opts.from ?? '', opts.to ?? ''),
        )
        setRetentionDays(overview.retention_days)
        setLoadError(null)
        setSelectedClient((current) => {
          if (current && overview.rows.some((r) => r.common_name === current)) return current
          return ''
        })
        setRefreshSeq((n) => n + 1)

        if (!initial) setLiveLoading(true)
        void getTrafficActiveClients()
          .then((live) => {
            // Live-статус прошлого узла не должен менять «Онлайн/Офлайн» строк текущего.
            if (!isCurrent()) return
            if (live.node_id != null && activeNodeId != null && live.node_id !== activeNodeId) return
            setData((prev) => {
              if (!prev) return prev
              return { ...prev, rows: applyLiveActiveStatus(prev.rows, live) }
            })
          })
          .catch(() => {})
          .finally(() => {
            if (isCurrent()) setLiveLoading(false)
          })
      }

      const retentionDays = retentionDaysRef.current
      const effectiveOverviewPreset = clampOverviewPreset(overviewPreset, retentionDays)
      try {
        const opts = usingCustom ? { from: appliedFrom, to: appliedTo } : { period: effectiveOverviewPreset }
        await fetchOverview(opts)
      } catch (err) {
        // Ответ устаревшего запроса не должен гасить/показывать состояние живого.
        if (!isCurrent()) return
        let failure: unknown = err
        if (isTrafficPeriodHttpError(err) && usingCustom) {
          const fallback = clampOverviewPreset('30d', retentionDays)
          setAppliedFrom('')
          setAppliedTo('')
          setDraftFrom('')
          setDraftTo('')
          setOverviewMode('preset')
          setOverviewPreset(fallback)
          notifyWarning('Период сброшен: диапазон больше недоступен (срок хранения).')
          try {
            await fetchOverview({ period: fallback })
            return
          } catch (retryErr) {
            failure = retryErr
          }
        } else if (isTrafficPeriodHttpError(err)) {
          const fallback: OverviewPreset = retentionDays != null ? clampOverviewPreset('30d', retentionDays) : '1d'
          if (fallback !== effectiveOverviewPreset) {
            setOverviewPreset(fallback)
            notifyWarning('Период уменьшен: он больше срока хранения данных трафика.')
            try {
              await fetchOverview({ period: fallback })
              return
            } catch (retryErr) {
              failure = retryErr
            }
          }
        }
        const message =
          failure instanceof ApiError
            ? failure.message
            : failure instanceof Error
              ? failure.message
              : 'Ошибка загрузки трафика'
        setLoadError(message)
        notifyError(message)
      } finally {
        if (isCurrent()) {
          setLoading(false)
          setRefreshing(false)
        }
        // Счётчик прогресса парный к startGlobal выше: снимать его нужно всегда.
        if (initial) doneGlobal()
      }
    },
    [
      activeNodeId,
      requests,
      usingCustom,
      overviewPreset,
      appliedFrom,
      appliedTo,
      startGlobal,
      doneGlobal,
      notifyError,
      notifyWarning,
    ],
  )

  useEffect(() => {
    if (selectedClient) return
    setSelectedProtocol('')
  }, [selectedClient])

  const selectedRow = data?.rows.find((r) =>
    r.common_name === selectedClient && r.protocol_type === selectedProtocol &&
    (data.node_id == null || data.node_id === activeNodeId),
  )
  const hasSelection = Boolean(selectedRow)
  const selectedHa = selectedRow?.ha_aggregated

  useEffect(() => {
    if (!hasSelection) {
      setClientPolicy(null)
      return
    }
    let cancelled = false
    setPolicyLoading(true)
    void getClientPolicies(selectedClient)
      .then((policies) => {
        if (cancelled) return
        const entry = policies[selectedClient]
        if (!entry) {
          setClientPolicy(null)
          return
        }
        const proto = selectedProtocol.toLowerCase()
        if (proto === 'wireguard') {
          setClientPolicy(entry.wireguard ?? null)
        } else if (proto === 'amneziawg2') {
          setClientPolicy(entry.amneziawg2 ?? null)
        } else {
          setClientPolicy(entry.openvpn ?? null)
        }
      })
      .catch((err) => {
        if (cancelled) return
        setClientPolicy(null)
        notifyError(err instanceof ApiError ? err.message : 'Не удалось загрузить лимит и блокировку клиента')
      })
      .finally(() => {
        if (!cancelled) setPolicyLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [hasSelection, selectedClient, selectedProtocol, activeNodeId, notifyError])

  // Resolve URL deep links (?client=<name>) which carry only the name into a
  // concrete protocol so clients that exist for both OpenVPN and WireGuard
  // expand the correct row instead of an arbitrary first match.
  useEffect(() => {
    if (!followLink || !linkedClient || !data || nodeLoading || (data.node_id != null && data.node_id !== activeNodeId))
      return
    if (linkedNode && (linkedNode !== String(activeNodeId) || data.node_id !== activeNodeId)) return
    const matches = data.rows.filter(
      (r) => chartIsForClient(r.common_name, linkedClient) && (!linkedProtocol || r.protocol_type === linkedProtocol),
    )
    if (matches.length !== 1) return
    setSelectedClient(matches[0].common_name)
    setSelectedProtocol(matches[0].protocol_type)
    setFollowLink(false)
  }, [followLink, linkedClient, linkedNode, linkedProtocol, data, activeNodeId, nodeLoading])

  const loadChart = useCallback(async () => {
    // begin() и без клиента отменяет ответ запроса, начатого для прежнего выбора.
    const isCurrent = chartRequests.begin()
    setChartData(null)
    if (!hasSelection) {
      setChartLoading(false)
      return
    }
    setChartLoading(true)
    setChartError(null)
    const retentionDays = retentionDaysRef.current
    const fallbackPreset = clampChartPreset(chartPreset || '30d', retentionDays)
    // График строится по протоколу раскрытой строки: имя клиента бывает сразу в нескольких протоколах.
    const protocol = selectedProtocol
    const applyChart = (chart: TrafficChartData) => {
      if (!isCurrent()) return
      const expected = { common_name: selectedClient, protocol_type: protocol, ha_aggregated: selectedHa }
      if (!matchesTrafficScope(chart, expected, activeNodeId)) {
        setChartError('Ответ не соответствует выбранному клиенту, протоколу или узлу.')
        return
      }
      setChartData(chart)
      if (typeof chart.retention_days === 'number' && chart.retention_days >= 1) {
        setRetentionDays(chart.retention_days)
      }
    }
    try {
      const opts =
        chartMode === 'custom' && chartAppliedFrom && chartAppliedTo
          ? { from: chartAppliedFrom, to: chartAppliedTo, protocol }
          : { range: fallbackPreset, protocol }
      applyChart(await getTrafficChart(selectedClient, opts))
    } catch (err) {
      if (!isCurrent()) return
      let failure: unknown = err
      if (isTrafficPeriodHttpError(err) && chartMode === 'custom' && chartAppliedFrom && chartAppliedTo) {
        setChartAppliedFrom('')
        setChartAppliedTo('')
        setChartDraftFrom('')
        setChartDraftTo('')
        setChartMode('preset')
        setChartPreset(fallbackPreset)
        notifyWarning('Период графика сброшен: диапазон больше недоступен (срок хранения).')
        try {
          applyChart(await getTrafficChart(selectedClient, { range: fallbackPreset, protocol }))
          return
        } catch (retryErr) {
          failure = retryErr
        }
      } else if (isTrafficPeriodHttpError(err) && chartMode === 'preset') {
        const safe: TrafficPeriodPreset = retentionDays != null ? clampChartPreset('30d', retentionDays) : '1d'
        if (safe !== fallbackPreset) {
          setChartPreset(safe)
          notifyWarning('Период графика уменьшен: он больше срока хранения данных трафика.')
          try {
            applyChart(await getTrafficChart(selectedClient, { range: safe, protocol }))
            return
          } catch (retryErr) {
            failure = retryErr
          }
        }
      }
      if (!isCurrent()) return
      setChartData(null)
      setChartError(failure instanceof ApiError ? failure.message : 'Ошибка загрузки графика')
    } finally {
      if (isCurrent()) setChartLoading(false)
    }
  }, [
    chartRequests,
    activeNodeId,
    hasSelection,
    selectedHa,
    selectedClient,
    selectedProtocol,
    chartMode,
    chartPreset,
    chartAppliedFrom,
    chartAppliedTo,
    notifyWarning,
  ])

  const stateNodeIdRef = useRef(activeNodeId)
  // Смена активного узла: строки, сводка, срок хранения и мусорная статистика прежнего узла к новому не относятся.
  useEffect(() => {
    if (stateNodeIdRef.current === activeNodeId) return
    stateNodeIdRef.current = activeNodeId
    setSelectedClient('')
    setSelectedProtocol('')
    setData(null)
    setRetentionDays(null)
    retentionDaysRef.current = null
    setDeletedRows([])
    setDeletedSummary(null)
    setNeverConnectedRows([])
    setNeverConnectedSummary(null)
    setLiveLoading(false)
    setLoadError(null)
    setLoading(true)
  }, [activeNodeId])

  useEffect(() => {
    if (nodeLoading || (isAdmin && retentionSettledFor !== activeNodeId)) return
    load(true)
  }, [load, nodeLoading, isAdmin, activeNodeId, retentionSettledFor])

  // Seed retention before the first overview so the default preset fits the stored window.
  // Настройка доступна только администратору; остальным срок приходит вместе с обзором.
  useEffect(() => {
    if (nodeLoading || !isAdmin) return
    let cancelled = false
    void getRetentionSettings()
      .then((cfg) => {
        if (cancelled) return
        const days = Number(cfg.traffic_sample_retention_days)
        if (Number.isFinite(days) && days >= 1) {
          setRetentionDays((prev) => (prev == null ? days : prev))
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setRetentionSettledFor(activeNodeId)
      })
    return () => {
      cancelled = true
    }
  }, [nodeLoading, isAdmin, activeNodeId])

  const loadDeletedClients = useCallback(async () => {
    if (!isAdmin) return
    const isCurrent = deletedRequests.begin()
    try {
      const result = await getDeletedClientTraffic()
      if (!isCurrent()) return
      if (result.node_id != null && result.node_id !== activeNodeId) {
        setDeletedRows([])
        setDeletedSummary(null)
        return
      }
      setDeletedRows(result.rows)
      setDeletedSummary(result.summary)
    } catch {
      if (!isCurrent()) return
      setDeletedRows([])
      setDeletedSummary(null)
    }
  }, [isAdmin, deletedRequests, activeNodeId])

  const loadNeverConnectedClients = useCallback(async () => {
    const isCurrent = neverConnectedRequests.begin()
    try {
      const result = await getNeverConnectedClientTraffic()
      if (!isCurrent()) return
      setNeverConnectedRows(result.rows)
      setNeverConnectedSummary(result.summary)
    } catch {
      if (!isCurrent()) return
      setNeverConnectedRows([])
      setNeverConnectedSummary(null)
    }
  }, [neverConnectedRequests])

  useEffect(() => {
    if (nodeLoading) return
    void loadDeletedClients()
    void loadNeverConnectedClients()
  }, [loadDeletedClients, loadNeverConnectedClients, nodeLoading, activeNode?.id])

  useEffect(() => {
    loadChart()
  }, [loadChart])

  // When retention shrinks, drop applied custom ranges that no longer fit.
  useEffect(() => {
    if (retentionDays == null || retentionDays < 1) return
    const prev = prevRetentionDaysRef.current
    prevRetentionDaysRef.current = retentionDays
    if (prev === null || prev === retentionDays) return

    let didReset = false

    if (appliedFrom && appliedTo && !isAppliedCustomValid(appliedFrom, appliedTo, retentionDays)) {
      setAppliedFrom('')
      setAppliedTo('')
      setDraftFrom('')
      setDraftTo('')
      setOverviewMode('preset')
      setOverviewPreset(clampOverviewPreset('30d', retentionDays))
      didReset = true
    }

    if (chartAppliedFrom && chartAppliedTo && !isAppliedCustomValid(chartAppliedFrom, chartAppliedTo, retentionDays)) {
      setChartAppliedFrom('')
      setChartAppliedTo('')
      setChartDraftFrom('')
      setChartDraftTo('')
      setChartMode('preset')
      // Keep last chart preset; default to overview default if somehow empty.
      setChartPreset((p) => clampChartPreset(p || '30d', retentionDays))
      didReset = true
    }

    if (didReset) {
      notifyWarning('Период сброшен: изменился срок хранения данных трафика.')
    }
  }, [retentionDays, appliedFrom, appliedTo, chartAppliedFrom, chartAppliedTo, notifyWarning])

  // A preset deeper than the stored window would 400; widen the tab back to a valid one.
  useEffect(() => {
    if (retentionDays == null || retentionDays < 1) return
    if (!presetFitsRetention(overviewPreset, retentionDays)) {
      notifyWarning('Период уменьшен: он больше срока хранения данных трафика.')
    }
    setOverviewPreset((prev) => clampOverviewPreset(prev, retentionDays))
    setChartPreset((prev) => clampChartPreset(prev, retentionDays))
  }, [retentionDays, overviewPreset, notifyWarning])

  useEffect(() => {
    if (!awg2Enabled && resetScope === 'amneziawg2') {
      setResetScope('all')
    }
  }, [awg2Enabled, resetScope])

  const summary = data?.summary
  const nodeOffline = activeNode?.status === 'offline'
  const nodeUnknown = activeNode?.status === 'unknown'

  useEffect(() => {
    try {
      window.localStorage.setItem(VIEW_MODE_STORAGE_KEY, viewMode)
    } catch {
      /* ignore quota / privacy mode */
    }
  }, [viewMode])

  const [vpn, setVpn] = useState(linkedProtocol ?? '')
  const filteredRows = useMemo(() => {
    const q = search.trim().toLowerCase()
    const rows = (data?.rows ?? []).filter((r) => !vpn || r.protocol_type === vpn)
    const filtered = exactName
      ? rows.filter((row) => row.common_name.toLowerCase() === q)
      : q
      ? rows.filter(
          (r) =>
            r.common_name.toLowerCase().includes(q) ||
            protocolLabel(r.protocol_type).toLowerCase().includes(q) ||
            (r.owner_username || '').toLowerCase().includes(q) ||
            (r.owner_id != null && String(r.owner_id) === q),
        )
      : rows

    filtered.sort((a, b) => {
      if (sortKey === 'common_name') {
        return a.common_name.localeCompare(b.common_name, 'ru')
      }
      return (b[sortKey] as number) - (a[sortKey] as number)
    })
    return filtered
  }, [data?.rows, search, exactName, sortKey, vpn])

  const visibleRows = useMemo(() => filteredRows.slice(0, visibleCount), [filteredRows, visibleCount])

  useEffect(() => {
    setVisibleCount(TRAFFIC_PAGE_SIZE)
  }, [search, sortKey, viewMode, vpn])

  const userGroups = useMemo(
    () => (viewMode === 'users' ? groupTrafficRowsByUser(filteredRows) : []),
    [filteredRows, viewMode],
  )

  /** Copy table period into chart controls (open card / overview commit). */
  const applyOverviewPeriodToChart = useCallback(() => {
    if (overviewMode === 'custom' && appliedFrom && appliedTo) {
      setChartMode('custom')
      setChartPreset(overviewPreset)
      setChartDraftFrom(draftFrom || appliedFrom)
      setChartDraftTo(draftTo || appliedTo)
      setChartAppliedFrom(appliedFrom)
      setChartAppliedTo(appliedTo)
      return
    }
    if (overviewMode === 'custom') {
      // Custom UI open but not applied yet — mirror drafts; chart still uses preset until Apply.
      setChartMode('custom')
      setChartPreset(overviewPreset)
      setChartDraftFrom(draftFrom)
      setChartDraftTo(draftTo)
      setChartAppliedFrom('')
      setChartAppliedTo('')
      return
    }
    setChartMode('preset')
    setChartPreset(overviewPreset)
    setChartDraftFrom('')
    setChartDraftTo('')
    setChartAppliedFrom('')
    setChartAppliedTo('')
  }, [overviewMode, overviewPreset, draftFrom, draftTo, appliedFrom, appliedTo])

  const toggleClient = (name: string, protocol: string) => {
    setFollowLink(false)
    if (selectedClient === name && selectedProtocol === protocol) {
      setSelectedClient('')
      setSelectedProtocol('')
      return
    }
    applyOverviewPeriodToChart()
    setSelectedClient(name)
    setSelectedProtocol(protocol)
  }

  // Deep-link (?client=…) opens a card without toggleClient — seed chart from table period once.
  const seededChartFromUrlRef = useRef(false)
  useEffect(() => {
    if (!selectedClient || seededChartFromUrlRef.current) return
    seededChartFromUrlRef.current = true
    applyOverviewPeriodToChart()
  }, [selectedClient, applyOverviewPeriodToChart])

  const clientsCardRef = useRef<HTMLDivElement>(null)
  const scrolledFromUrlRef = useRef(!searchParams.get('client'))
  useEffect(() => {
    if (scrolledFromUrlRef.current || !selectedRow) return
    scrolledFromUrlRef.current = true
    clientsCardRef.current?.scrollIntoView?.({ block: 'start' })
  }, [selectedRow])

  const handleSearchKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (followLink) return
    if (event.key !== 'Enter' || filteredRows.length === 0) return
    toggleClient(filteredRows[0].common_name, filteredRows[0].protocol_type)
  }

  // Сводка и доли учитывают все отфильтрованные строки, включая ещё не загруженные на экран.
  const totalBytes = filteredRows.reduce((n, r) => n + r.total_bytes, 0) || 1
  const down = sumPeriodBytes(filteredRows, 'period_sent')
  const up = sumPeriodBytes(filteredRows, 'period_received')
  const volume = down + up
  const direction = volume ? Math.round((down * 100) / volume) : 0

  const topConsumer = useMemo(() => {
    if (!filteredRows.length) return null
    return filteredRows.filter((r) => r.has_period_samples !== false).sort((a, b) => b.traffic_period - a.traffic_period)[0]
  }, [filteredRows])

  const configsActiveCount = countActiveRows(filteredRows)
  const distinctClientsCount = countDistinctClients(filteredRows)

  const topUser =
    viewMode === 'users'
      ? userGroups.reduce<TrafficUserGroup | null>(
          (best, group) => group.rows.some((r) => r.has_period_samples !== false) &&
            (!best || group.trafficPeriod > best.trafficPeriod) ? group : best,
          null,
        )
      : null
  const topPeriod = viewMode === 'users' ? (topUser?.trafficPeriod ?? NaN) : (topConsumer?.traffic_period ?? NaN)
  const topName = viewMode === 'users' ? (topUser?.username ?? null) : (topConsumer?.common_name ?? null)

  const handleRefresh = () => load(false, true)

  const handleOverviewPresetChange = (preset: OverviewPreset) => {
    setOverviewPreset(preset)
    setOverviewMode('preset')
    setAppliedFrom('')
    setAppliedTo('')
    setDraftFrom('')
    setDraftTo('')
    // Keep an open card's chart in lockstep with the table period.
    setChartMode('preset')
    setChartPreset(preset)
    setChartAppliedFrom('')
    setChartAppliedTo('')
    setChartDraftFrom('')
    setChartDraftTo('')
  }

  const handleOverviewCustomChange = (from: string, to: string) => {
    // Entering custom: clear applied so fetch stays on last preset until Apply.
    if (overviewMode !== 'custom') {
      setAppliedFrom('')
      setAppliedTo('')
    }
    setOverviewMode('custom')
    setDraftFrom(from)
    setDraftTo(to)
  }

  const handleOverviewApplyCustom = () => {
    if (!draftFrom || !draftTo || retentionDays == null) {
      notifyError(retentionDays == null ? 'Срок хранения ещё не загружен.' : 'Выберите даты начала и конца периода.')
      return
    }
    const from = parseLocalDate(draftFrom)
    const to = parseLocalDate(draftTo)
    if (!from || !to) {
      notifyError('Некорректные даты периода.')
      return
    }
    const err = validateCustomRange(from, to, retentionDays)
    if (err) {
      notifyError(err)
      return
    }
    setAppliedFrom(draftFrom)
    setAppliedTo(draftTo)
    setOverviewMode('custom')
    // Mirror applied table range into an open (or next) chart.
    setChartMode('custom')
    setChartPreset(overviewPreset)
    setChartDraftFrom(draftFrom)
    setChartDraftTo(draftTo)
    setChartAppliedFrom(draftFrom)
    setChartAppliedTo(draftTo)
  }

  const handleChartPresetChange = (preset: TrafficPeriodPreset) => {
    setChartPreset(preset)
    setChartMode('preset')
    setChartAppliedFrom('')
    setChartAppliedTo('')
    setChartDraftFrom('')
    setChartDraftTo('')
  }

  const handleChartCustomChange = (from: string, to: string) => {
    if (chartMode !== 'custom') {
      setChartAppliedFrom('')
      setChartAppliedTo('')
    }
    setChartMode('custom')
    setChartDraftFrom(from)
    setChartDraftTo(to)
  }

  const handleChartApplyCustom = () => {
    if (!chartDraftFrom || !chartDraftTo || retentionDays == null) {
      notifyError(retentionDays == null ? 'Срок хранения ещё не загружен.' : 'Выберите даты начала и конца периода.')
      return
    }
    const from = parseLocalDate(chartDraftFrom)
    const to = parseLocalDate(chartDraftTo)
    if (!from || !to) {
      notifyError('Некорректные даты периода.')
      return
    }
    const err = validateCustomRange(from, to, retentionDays)
    if (err) {
      notifyError(err)
      return
    }
    setChartAppliedFrom(chartDraftFrom)
    setChartAppliedTo(chartDraftTo)
    setChartMode('custom')
  }

  const refreshAfterWrite = async (target: number) => {
    if (stateNodeIdRef.current !== target) return
    await load(false, true)
    if (stateNodeIdRef.current !== target) return
    await Promise.all([loadDeletedClients(), loadNeverConnectedClients()])
  }

  const runReset = async () => {
    if (workNodeId == null || stateNodeIdRef.current !== workNodeId) return
    const scope = resetScopeRef.current
    let warnings: string[] = []
    setResetting(true)
    try {
      await withInline(async () => {
        warnings = resetWarnings(await resetTraffic(scope, workNodeId))
        await refreshAfterWrite(workNodeId)
      }, 'Сброс статистики трафика...')
      if (warnings.length > 0) {
        notifyWarning(`Статистика сброшена не полностью: ${warnings.join('; ')}`)
      } else {
        success(`Статистика сброшена (${scope === 'all' ? 'всё' : protocolLabel(scope)})`)
      }
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка сброса')
    } finally {
      setResetting(false)
    }
  }

  // Сброс необратим (см. docs/traffic-monitoring.md) — подтверждаем через общий ConfirmDialog,
  // inline-прогресс стартует только после подтверждения.
  const handleReset = () => {
    if (workNodeId == null) return
    confirm({
      title: 'Сбросить статистику трафика?',
      description: `Будет удалена вся накопленная статистика узла «${activeNode?.name ?? 'не выбран'}» по протоколу, который выбран ниже. Если узел в группе HA, статистика сотрётся на всех её узлах.`,
      alert: {
        variant: 'danger',
        children: 'Отменить нельзя — восстановить старые цифры невозможно.',
      },
      confirmLabel: 'Сбросить',
      destructive: true,
      children: <ResetScopeField initial={resetScope} awg2Enabled={awg2Enabled} onChange={setResetScope} />,
      onConfirm: runReset,
    })
  }

  const runDeleteDeletedClient = async (clientName: string) => {
    if (workNodeId == null || stateNodeIdRef.current !== workNodeId) return
    setMaintenanceLoading(true)
    try {
      const warnings = resetWarnings(await deleteDeletedClientTraffic(clientName, workNodeId))
      if (warnings.length) notifyWarning(`Статистика удалена не полностью: ${warnings.join('; ')}`)
      else success(`Статистика «${clientName}» удалена`)
      await refreshAfterWrite(workNodeId)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Ошибка удаления')
    } finally {
      setMaintenanceLoading(false)
    }
  }

  // Удаление статистики осиротевшего профиля тоже необратимо — сначала подтверждение.
  const handleDeleteDeletedClient = (clientName: string) => {
    if (workNodeId == null) return
    confirm({
      title: 'Удалить статистику клиента?',
      description: `Статистика клиента «${clientName}» (конфиг уже удалён) будет стёрта на узле «${activeNode?.name}» (№${workNodeId}). Если узел в группе HA, удаление затронет всю группу.`,
      alert: {
        variant: 'danger',
        children: 'Отменить нельзя — восстановить старые цифры невозможно.',
      },
      confirmLabel: 'Удалить',
      destructive: true,
      onConfirm: () => runDeleteDeletedClient(clientName),
    })
  }

  const renderTrafficDetails = (row: TrafficClientRow) => (
    <TrafficClientDetails
      row={row}
      nodeId={activeNodeId}
      nodeName={data?.node_name ?? activeNode?.name}
      chartData={chartData}
      chartLoading={chartLoading}
      chartError={chartError}
      onChartRetry={() => void loadChart()}
      retentionDays={retentionDays}
      chartMode={chartMode}
      chartPreset={chartPreset}
      chartCustomFrom={chartDraftFrom}
      chartCustomTo={chartDraftTo}
      chartAppliedFrom={chartAppliedFrom}
      chartAppliedTo={chartAppliedTo}
      onChartPresetChange={handleChartPresetChange}
      onChartCustomChange={handleChartCustomChange}
      onChartApplyCustom={handleChartApplyCustom}
      onNotifyError={notifyError}
      policy={clientPolicy}
      policyLoading={policyLoading}
    />
  )

  if ((loading && !data) || stateNodeIdRef.current !== activeNodeId) {
    return <Spinner label="Загрузка статистики трафика..." className="py-8" />
  }

  const hasRows = (data?.rows?.length ?? 0) > 0
  const showTrafficMaintenance = isAdmin && deletedRows.length > 0
  const periodColumnSubtitle = loadedPeriod

  const exportRows = () => {
    if (!data) return
    const snapshot = {
      timestamp: data.timestamp,
      node_id: data.node_id,
      node_name: data.node_name,
      ha_context: data.ha_context ?? null,
      period: data.period ?? periodColumnSubtitle,
      from: data.from_date,
      to: data.to_date,
      retention_days: data.retention_days,
      filters: { search, exact_name: exactName, protocol: vpn || 'all' },
      rows: filteredRows.map((r) => ({
        common_name: r.common_name,
        protocol_type: r.protocol_type,
        owner_username: r.owner_username,
        traffic_period: r.has_period_samples === false ? null : r.traffic_period,
        period_sent: r.has_period_samples === false ? null : r.period_sent,
        period_received: r.has_period_samples === false ? null : r.period_received,
        total_bytes: r.total_bytes,
      })),
    }
    triggerFileDownload(JSON.stringify(snapshot, null, 2), 'traffic.json')
  }

  const headerActions = (
    <>
      <AutoRefreshControl
        enabled={autoRefresh && overviewMode === 'preset'}
        onToggle={() => setAutoRefresh((v) => !v)}
        intervalSec={REFRESH_INTERVAL}
        refreshing={refreshing}
        onManualRefresh={handleRefresh}
        onAutoRefresh={() => load()}
        onBecomeVisible={() => void load()}
        resetKey={refreshSeq}
      />
      <Button variant="outline" size="sm" disabled={loading || refreshing || !filteredRows.length} onClick={exportRows}>
        Скачать JSON
      </Button>
      {workNodeId != null && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="sm"
              className="gap-1.5 text-muted-foreground"
              disabled={resetting}
              aria-label="Дополнительные действия"
            >
              {resetting ? <Loader2 size={14} className="animate-spin" /> : <MoreHorizontal size={16} />}
              Ещё
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem className="text-destructive focus:text-destructive" onSelect={handleReset}>
              <RotateCcw size={14} /> Сброс статистики
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </>
  )

  return (
    <div className="flow space-y-4">
      <ConfirmDialogHost dialogProps={dialogProps} />
      <div className="flow-tools">
        <div className="flow-period">
          <TrafficPeriodControls
            retentionDays={retentionDays}
            mode={overviewMode}
            preset={overviewPreset}
            customFrom={draftFrom}
            customTo={draftTo}
            onPresetChange={(p) => {
              if (p === '1h') return
              handleOverviewPresetChange(p)
            }}
            onCustomChange={handleOverviewCustomChange}
            onApplyCustom={handleOverviewApplyCustom}
            onNotifyError={notifyError}
            disabled={refreshing}
          />
        </div>
        <div className="mr-auto flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          {data?.timestamp && <span>Обновлено {formatDateTime(data.timestamp)}</span>}
          {liveLoading && (
            <Badge variant="secondary" className="gap-1 text-[10px]">
              <Loader2 size={10} className="animate-spin" />
              Live-статус
            </Badge>
          )}
          {summary?.db_is_stale && (
            <Badge variant="warning" className="gap-1 text-[10px]">
              <Database size={10} />
              Данные не обновлялись {formatDurationShort(summary.db_age_seconds)}
            </Badge>
          )}
        </div>
        {headerActions}
      </div>

      {overviewPreset === 'retained' && !usingCustom && (
        <p className="text-xs text-muted-foreground">
          «За всё время» — накопленный счётчик. Для разбивки и графика доступны только сохранённые замеры
          {retentionDays != null ? ` за последние ${retentionDays} дн.` : '.'}
        </p>
      )}
      {data?.ha_context ? (
        <SettingsAlert variant="info" title="Суммарный трафик HA-группы">
          Активный узел входит в HA-группу <strong>{data.ha_context.group_name}</strong> (
          {data.ha_context.shared_domain}). Показан <strong>суммарный</strong> объём трафика клиентов по всем{' '}
          {data.ha_context.node_count} узлам группы. Лимиты трафика по-прежнему считаются по каждому узлу отдельно.
          Чтобы работать с другой HA-группой или одиночным узлом, выберите его в селекторе в шапке.
        </SettingsAlert>
      ) : (
        <details className="watch-source">
          <summary>Источник · {activeNode?.name ?? 'Активный узел'}</summary>
          <SettingsAlert variant="info" title="Данные активного узла">
            Статистика трафика собирается с <strong>{activeNode?.name ?? data?.node_name ?? 'активного узла'}</strong>
            {activeNode?.is_local ? ' (локальный controller)' : ' (удалённый node agent)'}. Коллектор обновляет БД
            каждые 30 с. Переключите узел в шапке или на странице «Узлы».
          </SettingsAlert>
        </details>
      )}

      {nodeOffline && (
        <SettingsAlert variant="warning" title="Узел офлайн">
          Активный узел недоступен. Статистика может быть устаревшей или не обновляться. Проверьте связь с node agent и
          повторите обновление.
        </SettingsAlert>
      )}

      {nodeUnknown && !nodeOffline && (
        <SettingsAlert variant="warning" title="Статус узла неизвестен">
          Связь с узлом не подтверждена. Данные трафика могут быть неактуальными — запустите проверку здоровья на
          странице «Узлы».
        </SettingsAlert>
      )}

      <InlineProgressBar active={refreshing} label={refreshing ? 'Обновление статистики...' : undefined} />

      {loadError && hasRows && (
        <SettingsAlert variant="danger" title="Не удалось обновить статистику">
          {loadError}. Ниже — прежние данные за {periodColumnSubtitle}.{' '}
          <Button variant="outline" size="sm" className="mt-2" onClick={handleRefresh} disabled={refreshing}>
            Повторить
          </Button>
        </SettingsAlert>
      )}

      {loadError && !hasRows ? (
        <Card>
          <CardContent>
            <EmptyState
              icon={HardDrive}
              title="Статистика недоступна"
              description={loadError}
              action={
                <Button onClick={handleRefresh} disabled={refreshing}>
                  {refreshing ? <Loader2 size={16} className="animate-spin" /> : <Activity size={16} />}
                  Повторить
                </Button>
              }
              className="py-8 [overflow-wrap:anywhere] [&>p]:max-w-full"
            />
          </CardContent>
        </Card>
      ) : (
        <>
          <section className="flow-stats" aria-label="Сводка трафика">
            <article>
              <div className="flow-volume">
                <span>Трафик · {periodColumnSubtitle}</span>
                <strong>{formatBytes(volume)}</strong>
              </div>
              <div className="flow-meter" aria-hidden>
                {volume > 0 && (
                  <>
                    <i style={{ width: direction + '%' }} />
                    <i style={{ width: 100 - direction + '%' }} />
                  </>
                )}
              </div>
              <div className="flow-pair">
                <div>
                  <span>
                    <ArrowDownToLine size={14} />
                    {TRAFFIC_DOWN}
                  </span>
                  <b>{formatBytes(down)}</b>
                </div>
                <div>
                  <span>
                    <ArrowUpFromLine size={14} />
                    {TRAFFIC_UP}
                  </span>
                  <b>{formatBytes(up)}</b>
                </div>
              </div>
            </article>
            <article>
              <span>
                <Users size={15} />
                {viewMode === 'users' ? 'Абоненты' : 'Клиенты'}
              </span>
              <strong>{viewMode === 'users' ? userGroups.length : distinctClientsCount}</strong>
              <small className="flow-online">
                <i className="flow-live" data-live={configsActiveCount > 0} />
                {viewMode === 'users'
                  ? userGroups.filter((g) => g.isActive).length
                  : new Set(filteredRows.filter((r) => r.is_active).map((r) => r.common_name)).size}{' '}
                онлайн
              </small>
            </article>
            <article>
              <span>
                <TrendingUp size={15} />
                Лидер
              </span>
              <strong>{formatBytes(topPeriod)}</strong>
              <small title={topName ?? ''}>{topName || 'Нет данных'}</small>
            </article>
          </section>
          <Card ref={clientsCardRef} className="flow-table scroll-mt-20">
            <CardHeader className="flow-head">
              {followLink && data && (
                <div role="status" className="text-sm">
                  {linkedNode && linkedNode !== String(activeNodeId) ? (
                    'Узел в ссылке · ' +
                    (availableNodes.find((n) => String(n.id) === linkedNode)?.name || 'не найден') +
                    '. Сейчас показан ' +
                    activeNode?.name +
                    '. Карточка не открыта.'
                  ) : linkRows.length > 1 && !linkedProtocol ? (
                    <>
                      Выберите протокол для {linkedClient} · {activeNode?.name}
                      <div className="flex flex-wrap gap-2 mt-2">
                        {linkRows.map((row) => (
                          <button
                            type="button"
                            className="rounded-md border px-3 py-2"
                            key={row.protocol_type}
                            onClick={() => toggleClient(row.common_name, row.protocol_type)}
                          >
                            {protocolLabel(row.protocol_type)}
                          </button>
                        ))}
                      </div>
                    </>
                  ) : (
                    'Конфигурация из ссылки не найдена на этом узле.'
                  )}
                </div>
              )}
              <div className="flow-title">
                <CardTitle>
                  Расход трафика{' '}
                  <small title="Число строк в выборке">
                    {viewMode === 'users' ? userGroups.length : filteredRows.length}
                  </small>
                </CardTitle>
                <ViewModeToggle
                  value={viewMode}
                  onChange={setViewMode}
                  ariaLabel="Группировка статистики трафика"
                  options={[
                    { value: 'configs', label: 'Конфиги', icon: HardDrive },
                    { value: 'users', label: 'Абоненты', icon: Users },
                  ]}
                />
              </div>
              {filteredRows.some((row) => row.has_period_samples === false) && (
                <CardDescription>Прочерк — нет замеров за период. В сумме учтены только доступные данные.</CardDescription>
              )}
              {summary?.latest_sample_at && (
                <CardDescription>Последний снимок · {formatDateTime(summary.latest_sample_at)}</CardDescription>
              )}
              <div className="flow-filter">
                <select
                  className="watch-protocol"
                  aria-label="Протокол трафика"
                  value={vpn}
                  onChange={(e) => {
                    setVpn(e.target.value)
                    setFollowLink(false)
                  }}
                >
                  <option value="">Все протоколы</option>
                  {vpn && !data?.rows.some((row) => row.protocol_type === vpn) && (
                    <option value={vpn}>{protocolLabel(vpn)}</option>
                  )}
                  {Array.from(new Set((data?.rows ?? []).map((row) => row.protocol_type))).map((id) => (
                    <option key={id} value={id}>
                      {protocolLabel(id)}
                    </option>
                  ))}
                </select>
                <div className="flow-search relative">
                  <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    onKeyDown={handleSearchKeyDown}
                    placeholder="Поиск по клиенту или абоненту"
                    aria-label="Поиск по клиенту или абоненту"
                    className="h-9 pl-9 text-xs"
                  />
                  {search && (
                    <button className="flow-clear" aria-label="Очистить поиск" onClick={() => setSearch('')}>
                      ×
                    </button>
                  )}
                </div>
                {viewMode === 'configs' && (
                  <Select value={sortKey} onValueChange={(v) => setSortKey(v as SortKey)}>
                    <SelectTrigger aria-label="Сортировка" className="h-9 w-full text-xs sm:w-44">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {(Object.keys(SORT_LABELS) as SortKey[]).map((key) => (
                        <SelectItem key={key} value={key}>
                          {SORT_LABELS[key]}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              </div>
            </CardHeader>
            <CardContent>
              {!hasRows ? (
                <EmptyState
                  icon={HardDrive}
                  title="Нет накопленной статистики"
                  description="Коллектор запускается автоматически каждые 30 с. Данные появятся после первых подключений клиентов."
                  className="py-8"
                />
              ) : filteredRows.length === 0 ? (
                <EmptyState
                  icon={Search}
                  title="Нет совпадений"
                  description="Измените поисковый запрос или сбросьте фильтр"
                  className="py-8"
                />
              ) : viewMode === 'users' ? (
                <TrafficUsersView
                  groups={userGroups}
                  totalBytes={totalBytes}
                  periodLabel={periodColumnSubtitle}
                  selectedClient={selectedClient}
                  selectedProtocol={selectedProtocol}
                  onToggleClient={toggleClient}
                  renderDetails={renderTrafficDetails}
                />
              ) : (
                <>
                  <ResponsiveDataView
                    mobile={visibleRows.map((r) => {
                      const expanded = selectedClient === r.common_name && selectedProtocol === r.protocol_type
                      return (
                        <TrafficClientCard
                          key={`${r.common_name}-${r.protocol_type}`}
                          row={r}
                          totalBytes={totalBytes}
                          expanded={expanded}
                          onToggle={() => toggleClient(r.common_name, r.protocol_type)}
                          periodLabel={periodColumnSubtitle}
                        >
                          {expanded && selectedRow && (
                            <TrafficClientDetails
                              row={selectedRow}
                              chartData={chartData}
                              chartLoading={chartLoading}
                              chartError={chartError}
                              onChartRetry={() => void loadChart()}
                              retentionDays={retentionDays}
                              chartMode={chartMode}
                              chartPreset={chartPreset}
                              chartCustomFrom={chartDraftFrom}
                              chartCustomTo={chartDraftTo}
                              chartAppliedFrom={chartAppliedFrom}
                              chartAppliedTo={chartAppliedTo}
                              onChartPresetChange={handleChartPresetChange}
                              onChartCustomChange={handleChartCustomChange}
                              onChartApplyCustom={handleChartApplyCustom}
                              onNotifyError={notifyError}
                              policy={clientPolicy}
                              policyLoading={policyLoading}
                            />
                          )}
                        </TrafficClientCard>
                      )
                    })}
                    desktop={
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead className="w-8" />

                            <TableHead>Клиент</TableHead>
                            <TableHead>Протокол</TableHead>
                            <TableHead className="text-right">За период · {periodColumnSubtitle}</TableHead>
                            <TableHead className="text-right">{TRAFFIC_DOWN}</TableHead>
                            <TableHead className="text-right">{TRAFFIC_UP}</TableHead>
                            <TableHead className="text-right">За всё время</TableHead>
                            <TableHead>Доля</TableHead>
                            <TableHead>Статус</TableHead>
                            <TableHead>Активность</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {visibleRows.map((r) => {
                            const expanded = selectedClient === r.common_name && selectedProtocol === r.protocol_type
                            return (
                              <Fragment key={`${r.common_name}-${r.protocol_type}`}>
                                <TableRow
                                  className={cn('cursor-pointer hover:bg-muted/50', expanded && 'bg-primary/5')}
                                  onClick={() => toggleClient(r.common_name, r.protocol_type)}
                                >
                                  <TableCell className="w-8 px-2">
                                    <ChevronDown
                                      size={16}
                                      className={cn(
                                        'text-muted-foreground transition-transform',
                                        expanded && 'rotate-180',
                                      )}
                                    />
                                  </TableCell>
                                  <TableCell className="font-medium">
                                    <RowToggle
                                      open={expanded}
                                      onToggle={() => toggleClient(r.common_name, r.protocol_type)}
                                    >
                                      {r.common_name}
                                    </RowToggle>
                                  </TableCell>
                                  <TableCell className="flow-network">
                                    <span>{protocolLabel(r.protocol_type)}</span>
                                  </TableCell>
                                  <TableCell className="flow-period-value">{formatPeriodBytes(r, r.traffic_period)}</TableCell>
                                  <TableCell className="flow-num">{formatPeriodBytes(r, r.period_sent)}</TableCell>
                                  <TableCell className="flow-num">{formatPeriodBytes(r, r.period_received)}</TableCell>
                                  <TableCell className="flow-num">{formatBytes(r.total_bytes)}</TableCell>
                                  <TableCell className="flow-share">
                                    <div title="Доля от общего трафика выборки">
                                      <ShareBar value={r.total_bytes} max={totalBytes} />
                                    </div>
                                  </TableCell>
                                  <TableCell>
                                    <span className="flow-status" data-live={r.is_active}>
                                      {r.is_active ? 'Онлайн' : 'Офлайн'}
                                    </span>
                                  </TableCell>
                                  <TableCell className="flow-time">{formatDateTime(r.last_seen_at)}</TableCell>
                                </TableRow>
                                {expanded && selectedRow && (
                                  <TableRow className="bg-muted/20 hover:bg-muted/20">
                                    <TableCell colSpan={10} className="p-0">
                                      <div className="border-t border-primary/20 p-4">
                                        <TrafficClientDetails
                                          row={selectedRow}
                                          chartData={chartData}
                                          chartLoading={chartLoading}
                                          chartError={chartError}
                                          onChartRetry={() => void loadChart()}
                                          retentionDays={retentionDays}
                                          chartMode={chartMode}
                                          chartPreset={chartPreset}
                                          chartCustomFrom={chartDraftFrom}
                                          chartCustomTo={chartDraftTo}
                                          chartAppliedFrom={chartAppliedFrom}
                                          chartAppliedTo={chartAppliedTo}
                                          onChartPresetChange={handleChartPresetChange}
                                          onChartCustomChange={handleChartCustomChange}
                                          onChartApplyCustom={handleChartApplyCustom}
                                          onNotifyError={notifyError}
                                          policy={clientPolicy}
                                          policyLoading={policyLoading}
                                        />
                                      </div>
                                    </TableCell>
                                  </TableRow>
                                )}
                              </Fragment>
                            )
                          })}
                        </TableBody>
                      </Table>
                    }
                    mobileClassName="space-y-3"
                    desktopClassName="overflow-x-auto rounded-md border"
                  />
                  {filteredRows.length > visibleRows.length && (
                    <div className="flex justify-center pt-3">
                      <Button variant="outline" size="sm" onClick={() => setVisibleCount((v) => v + TRAFFIC_PAGE_SIZE)}>
                        Показать ещё ({filteredRows.length - visibleRows.length})
                      </Button>
                    </div>
                  )}
                </>
              )}
            </CardContent>
          </Card>

          {neverConnectedRows.length > 0 && (
            <Card>
              <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                <div>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <UserX size={18} />
                    Есть конфиг, но никогда не подключался
                  </CardTitle>
                  <CardDescription>
                    {neverConnectedSummary?.rows_count ?? neverConnectedRows.length} конфигов ·{' '}
                    {neverConnectedSummary?.users_count ?? new Set(neverConnectedRows.map((r) => r.common_name)).size}{' '}
                    клиентов без записей в статистике трафика
                  </CardDescription>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-8 gap-1 shrink-0 text-xs"
                  onClick={() => setNeverConnectedExpanded((v) => !v)}
                >
                  {neverConnectedExpanded ? 'Свернуть' : 'Развернуть'}
                  <ChevronDown
                    size={14}
                    className={cn('transition-transform', neverConnectedExpanded && 'rotate-180')}
                  />
                </Button>
              </CardHeader>
              {neverConnectedExpanded && (
                <CardContent>
                  <ResponsiveDataView
                    mobile={neverConnectedRows.map((row) => (
                      <NeverConnectedCard
                        key={`${row.common_name}-${row.protocol_type}-${row.config_id ?? 'na'}`}
                        row={row}
                      />
                    ))}
                    desktop={
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Клиент</TableHead>
                            <TableHead>Протокол</TableHead>
                            <TableHead>Конфиг создан</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {neverConnectedRows.map((row) => (
                            <TableRow key={`${row.common_name}-${row.protocol_type}-${row.config_id ?? 'na'}`}>
                              <TableCell className="font-medium">{row.common_name}</TableCell>
                              <TableCell>
                                <ProtocolBadge protocol={row.protocol_type} />
                              </TableCell>
                              <TableCell className="text-xs text-muted-foreground">
                                <span className="inline-flex items-center gap-1">
                                  <Clock size={12} className="shrink-0" />
                                  {formatDateTime(row.created_at)}
                                </span>
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    }
                    mobileClassName="space-y-3"
                    desktopClassName="overflow-x-auto rounded-md border"
                  />
                </CardContent>
              )}
            </Card>
          )}

          {showTrafficMaintenance && (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Обслуживание БД трафика</CardTitle>
                <CardDescription>Статистика клиентов, у которых больше нет конфигов</CardDescription>
              </CardHeader>
              <CardContent className="space-y-6">
                <div>
                  <p className="mb-2 text-sm text-muted-foreground">
                    Клиенты без конфигов: <strong>{deletedSummary?.users_count ?? 0}</strong>, суммарный трафик:{' '}
                    <strong>{formatBytes(deletedSummary?.total_bytes ?? 0)}</strong>
                  </p>
                  {
                    <ResponsiveDataView
                      mobile={deletedRows.map((row) => (
                        <DeletedTrafficCard
                          key={`${row.common_name}-${row.protocol_type}`}
                          row={row}
                          disabled={maintenanceLoading || workNodeId == null}
                          onDelete={() => handleDeleteDeletedClient(row.common_name)}
                        />
                      ))}
                      desktop={
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>Клиент</TableHead>
                              <TableHead>Протокол</TableHead>
                              <TableHead className="text-right">Всего</TableHead>
                              <TableHead className="w-[100px]" />
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {deletedRows.map((row) => (
                              <TableRow key={`${row.common_name}-${row.protocol_type}`}>
                                <TableCell>{row.common_name}</TableCell>
                                <TableCell>{protocolLabel(row.protocol_type)}</TableCell>
                                <TableCell className="text-right font-mono text-xs">
                                  {formatBytes(row.total_bytes)}
                                </TableCell>
                                <TableCell>
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    className="text-destructive"
                                    aria-label={`Удалить статистику «${row.common_name}»`}
                                    disabled={maintenanceLoading || workNodeId == null}
                                    onClick={() => handleDeleteDeletedClient(row.common_name)}
                                  >
                                    <Trash2 size={14} />
                                  </Button>
                                </TableCell>
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      }
                      mobileClassName="space-y-3"
                      desktopClassName="overflow-x-auto rounded-md border"
                    />
                  }
                </div>
              </CardContent>
            </Card>
          )}
        </>
      )}
    </div>
  )
}
