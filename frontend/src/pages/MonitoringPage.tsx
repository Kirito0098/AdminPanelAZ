import './MonitoringPage.css'
import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import {
  Activity,
  ChevronRight,
  Cpu,
  Globe,
  LayoutDashboard,
  Loader2,
  Network,
  Radio,
  ScrollText,
  Search,
  Server,
  Users,
  Wifi,
  WifiOff,
} from 'lucide-react'
import {
  ApiError,
  getConnectionHistory,
  getMonitoring,
  getNocIncidents,
  type IncidentTicket,
  getResourceHistory,
  openMonitoringStream,
  openvpnDisconnect,
  openvpnDisconnectSession,
  restartService,
  type StreamHandle,
} from '@/api/client'
import GeoRoutingHintBanner from '@/components/dashboard/GeoRoutingHintBanner'
import { formatBytes, totalTraffic } from '@/lib/trafficFormat'
import MonitoringConnectionsList, {
  buildMonitoringConnectionRows,
  type DeviceDisconnectTarget,
} from '@/components/monitoring/MonitoringConnectionsList'
import MonitoringUsersList from '@/components/monitoring/MonitoringUsersList'
import NodeSummaryCard from '@/components/monitoring/NodeSummaryCard'
import { HealthScoreBadge, ResourceMetricInline } from '@/components/monitoring/nodeSummaryMetrics'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import HaReplicaBanner from '@/components/dashboard/HaReplicaBanner'
import ViewModeToggle from '@/components/shared/ViewModeToggle'
import { DOCS } from '@/lib/docsUrls'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import ResponsiveDataView from '@/components/shared/ResponsiveDataView'
import { getConnectionDisplayAddress, getConnectionGeoLabel } from '@/components/monitoring/ConnectionAddress'
import AutoRefreshControl from '@/components/noc/AutoRefreshControl'
import NocConnectionFilters, {
  minDurationSeconds,
  NOC_FILTER_NONE,
  type MinDurationFilter,
  type NocSortDir,
  type NocSortKey,
} from '@/components/noc/NocConnectionFilters'
import NocDataFreshness from '@/components/noc/NocDataFreshness'
import RowToggle from '@/components/shared/RowToggle'
import NocIncidentFeed from '@/components/noc/NocIncidentFeed'
import ServiceMatrix from '@/components/noc/ServiceMatrix'
import { NodeBadge, NodeStatusBadge } from '@/components/NodeSelector'
import SettingsAlert from '@/components/settings/SettingsAlert'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { useHaReplicaReadonly } from '@/hooks/useHaReplicaReadonly'
import { useConnectionRates } from '@/hooks/useConnectionRates'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { usePageTab } from '@/hooks/usePageTab'
import { isDocumentHidden } from '@/hooks/useIntervalWhenVisible'
import { formatDateTime, parseTimestamp } from '@/lib/datetime'
import { groupConnectionsByOwner } from '@/lib/connectionUserGroups'
import { TRAFFIC_DOWN, TRAFFIC_UP } from '@/lib/uiLabels'
import { cn } from '@/lib/utils'
import { isWireGuardOnline } from '@/lib/wireguardStatus'
import { createStorage } from '@/lib/safeStorage'
import { protocolLabel } from '@/lib/vpnTypes'
import type {
  ConnectionHistoryResponse,
  MonitoringNodeSummary,
  MonitoringOverview,
  NodeStatus,
  NocIncidentItem,
  ResourceHistory,
} from '@/types'

// Тяжёлые вкладки и графики грузим отдельными чанками: иначе их код и recharts
// попадают в чанк MonitoringPage и оттуда в общие чанки соседних страниц
// (см. scripts/check-entry-chunks.mjs).
const TrafficPage = lazy(() => import('@/pages/TrafficPage'))
const LogsPage = lazy(() => import('@/pages/LogsPage'))
const ServerMonitorPage = lazy(() => import('@/pages/ServerMonitorPage'))
const MonitoringCharts = lazy(() => import('@/components/monitoring/MonitoringCharts'))
const MonitoringGeoSummary = lazy(() => import('@/components/monitoring/MonitoringGeoSummary'))
const ResourceHistoryCharts = lazy(() => import('@/components/monitoring/ResourceHistoryCharts'))
const PanelResourceHistoryCharts = lazy(() => import('@/components/monitoring/PanelResourceHistoryCharts'))

const REFRESH_INTERVAL = 10
const SERVICE_MAX_AGE_MS = REFRESH_INTERVAL * 2000

function focusServiceTarget(element: HTMLDivElement | null) {
  element?.focus()
}

function freshSnapshot(timestamp?: string) {
  const at = parseTimestamp(timestamp)?.getTime()
  return at != null && Math.abs(Date.now() - at) < SERVICE_MAX_AGE_MS
}
/** Один и тот же пустой список: новый на каждой перерисовке заставлял бы пересчитывать таблицу. */
const NO_ROWS: never[] = []

/** Incidents rebuild probes nodes; refresh far less often than SSE overview. */
const INCIDENTS_REFRESH_INTERVAL_MS = 60_000
const STORAGE_PREFIX = 'noc-monitoring'
const storage = createStorage(STORAGE_PREFIX)

function isStaleOverviewSnapshot(current?: string | null, incoming?: string | null) {
  if (!current || !incoming) return false
  const currentMs = parseTimestamp(current)?.getTime()
  const incomingMs = parseTimestamp(incoming)?.getTime()
  if (currentMs == null || incomingMs == null) return false
  return incomingMs < currentMs
}

type MonitoringScope = 'node' | 'all'
type ProtocolFilter = 'all' | 'openvpn' | 'wireguard' | 'amneziawg2'
type ConnectionsViewMode = 'configs' | 'users'
const PROTOCOL_FILTER_VALUES = ['all', 'openvpn', 'wireguard', 'amneziawg2'] as const

/** Вкладки «Наблюдения» (второй уровень после сайдбара). */
type MonitoringTab = 'connections' | 'services' | 'traffic' | 'resources' | 'logs'
/** Чипы-сегменты вкладки «Ресурсы»: что именно показываем. */
type ResourceScopeTab = 'node' | 'panel' | 'host'

const TAB_META: Record<MonitoringTab, { label: string; icon: typeof Server; docsHref: string; description: string }> = {
  connections: {
    label: 'Подключения',
    icon: Wifi,
    docsHref: DOCS.monitoring,
    description: `Активные VPN-подключения ${protocolLabel('openvpn')} и ${protocolLabel('wireguard')} в реальном времени`,
  },
  services: {
    label: 'Службы',
    icon: Server,
    docsHref: DOCS.monitoring,
    description: 'Матрица служб узла и их состояние',
  },
  traffic: {
    label: 'Трафик',
    icon: Network,
    docsHref: DOCS.traffic,
    description: 'Накопленная статистика трафика по клиентам VPN и AntiZapret',
  },
  resources: {
    label: 'Ресурсы',
    icon: Cpu,
    docsHref: DOCS.serverMonitor,
    description: 'История CPU, RAM и диска узла, панели и хоста',
  },
  logs: {
    label: 'Журналы',
    icon: ScrollText,
    docsHref: DOCS.logs,
    description: 'События OpenVPN, действия администраторов, сокеты и уведомления',
  },
}

type SegmentOption<T extends string> = {
  id: T
  label: string
  icon?: typeof Server
  /** Дополнительный бейдж, виден только у активного сегмента. */
  hint?: ReactNode
}

type SummaryCardProps = {
  label: string
  value: string
  icon: typeof Users
  sub?: string
  accent?: string
}

function SummaryCard({ label, value, icon: Icon, sub, accent }: SummaryCardProps) {
  return (
    <Card className="watch-kpi">
      <CardContent className="p-4">
        <div className="flex items-start justify-between">
          <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</span>
          <div className={cn('rounded-md bg-muted p-2', accent ?? 'text-muted-foreground')}>
            <Icon size={16} />
          </div>
        </div>
        <p className="mono mt-2 text-2xl font-bold tracking-tight tabular-nums">{value}</p>
        {sub && <p className="mt-1 text-xs text-muted-foreground">{sub}</p>}
      </CardContent>
    </Card>
  )
}

type ChipSegmentsProps<T extends string> = {
  value: T
  onChange: (value: T) => void
  options: SegmentOption<T>[]
  ariaLabel: string
}

/** Заглушка до подгрузки чанка с recharts: без неё графики тянут панель на первом кадре. */
function ChartFallback() {
  return (
    <Card>
      <CardContent className="p-4">
        <Skeleton className="h-4 w-40" />
        <Skeleton className="mt-4 h-56 w-full" />
      </CardContent>
    </Card>
  )
}

/** Чипы-сегменты третьего уровня: охват NOC и область «Ресурсов». */
function ChipSegments<T extends string>({ value, onChange, options, ariaLabel }: ChipSegmentsProps<T>) {
  return (
    <div role="group" aria-label={ariaLabel} className="watch-segments">
      {options.map((opt) => {
        const active = value === opt.id
        const Icon = opt.icon
        return (
          <button
            key={opt.id}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(opt.id)}
            className={cn(
              'inline-flex h-8 items-center gap-1.5 rounded-md px-3 text-xs font-medium transition-colors',
              active ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
            )}
          >
            {Icon && <Icon size={14} />}
            {opt.label}
            {active && opt.hint}
          </button>
        )
      })}
    </div>
  )
}

export default function MonitoringPage() {
  const { user } = useAuth()
  const { activeNode, nodes, loading: nodeLoading, nodesLoading, activate } = useNode()
  const { isEnabled, loading: modulesLoading } = useFeatureModules()
  const location = useLocation()
  const navigate = useNavigate()
  const awg2Enabled = isEnabled('awg2')
  const logsDashboardEnabled = isEnabled('logs_dashboard')
  const trafficSyncEnabled = isEnabled('traffic_sync')
  const serverMonitorEnabled = isEnabled('server_monitor')
  const actionLogsEnabled = isEnabled('action_logs')
  const isAdmin = user?.role === 'admin'
  const haReplicaReadonly = useHaReplicaReadonly()

  // Вкладки фильтруются по флагам: пустых не показываем. Роль user в панели
  // видит только «Трафик» (раньше у неё был отдельный маршрут /traffic).
  const availableTabs = useMemo<MonitoringTab[]>(() => {
    if (!isAdmin) return trafficSyncEnabled ? ['traffic'] : []
    const tabs: MonitoringTab[] = []
    if (logsDashboardEnabled) tabs.push('connections', 'services')
    if (trafficSyncEnabled) tabs.push('traffic')
    if (logsDashboardEnabled || serverMonitorEnabled) tabs.push('resources')
    if (logsDashboardEnabled || actionLogsEnabled) tabs.push('logs')
    return tabs
  }, [isAdmin, logsDashboardEnabled, trafficSyncEnabled, serverMonitorEnabled, actionLogsEnabled])

  const [tab, setTab] = usePageTab<MonitoringTab>({ tabs: availableTabs })

  const resourceChipOptions = useMemo<SegmentOption<ResourceScopeTab>[]>(() => {
    const options: SegmentOption<ResourceScopeTab>[] = []
    if (logsDashboardEnabled) {
      options.push({ id: 'node', label: 'Узел', icon: Server })
      options.push({ id: 'panel', label: 'Панель', icon: LayoutDashboard })
    }
    if (serverMonitorEnabled) options.push({ id: 'host', label: 'Хост', icon: Cpu })
    return options
  }, [logsDashboardEnabled, serverMonitorEnabled])

  const [resourceScope, setResourceScope] = usePageTab<ResourceScopeTab>({
    tabs: resourceChipOptions.map((option) => option.id),
    param: 'scope',
  })

  /** Подключения и «Службы» — это прежний NOC: данные, лента событий и шапка с автообновлением. */
  const nocActive = tab === 'connections' || tab === 'services'
  const { success, error: notifyError } = useNotifications()
  const { confirm, dialogProps } = useConfirmDialog()
  const { startGlobal, doneGlobal } = useProgress()
  const params = new URLSearchParams(location.search)
  const service = tab === 'services' ? params.get('service') : null
  const targetNode = service !== null && nodes.find(n => String(n.id) === params.get('node') && n.node_kind !== 'proxy')
  const wrongTarget = service !== null && (!service || !targetNode || targetNode.id !== activeNode?.id)
  const [preferredScope, setScope] = useState<MonitoringScope>(
    () => storage.readChoice('scope', ['node', 'all'] as const) ?? 'node',
  )
  const scope = service !== null ? 'node' : preferredScope
  const [scopeInitialized, setScopeInitialized] = useState(
    () => storage.readChoice('scope', ['node', 'all'] as const) != null,
  )
  const [haMode, setHaMode] = useState<'dedupe' | 'raw'>(
    () => storage.readChoice('haMode', ['dedupe', 'raw'] as const) ?? 'dedupe',
  )
  const [overviewState, setOverviewState] = useState<{ key: string; data: MonitoringOverview } | null>(null)
  const [incidents, setIncidents] = useState<NocIncidentItem[]>([])
  const [tickets, setTickets] = useState<Record<string, IncidentTicket>>({})
  const [incidentsFailed, setIncidentsFailed] = useState(false)
  const [connectionHistoryPeriod, setConnectionHistoryPeriod] = useState<'1h' | '6h' | '24h'>('1h')
  const [connectionHistoryState, setConnectionHistoryState] = useState<{
    key: string
    data: ConnectionHistoryResponse
  } | null>(null)
  const [connectionHistoryErrorState, setConnectionHistoryErrorState] = useState<{
    key: string
    message: string
  } | null>(null)
  const [connectionHistoryLoading, setConnectionHistoryLoading] = useState(false)
  const [liveLoading, setLiveLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [loadErrorState, setLoadErrorState] = useState<{ key: string; message: string } | null>(null)
  const [streamErrorState, setStreamErrorState] = useState<{ key: string; message: string } | null>(null)
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [search, setSearch] = useState('')
  const [connectionsView, setConnectionsView] = useState<ConnectionsViewMode>(
    () => storage.readChoice('connectionsView', ['configs', 'users'] as const) ?? 'configs',
  )
  const [onlineOnly, setOnlineOnly] = useState(
    () => storage.readChoice('onlineOnly', ['true', 'false'] as const) !== 'false',
  )
  const [protocolFilter, setProtocolFilter] = useState<ProtocolFilter>(
    () => storage.readChoice('protocol', PROTOCOL_FILTER_VALUES) ?? 'all',
  )
  const [filterNode, setFilterNode] = useState(() => storage.read('filterNode') || '')
  const [filterCity, setFilterCity] = useState(() => storage.read('filterCity') || '')
  const [filterIsp, setFilterIsp] = useState(() => storage.read('filterIsp') || '')
  const [minDuration, setMinDuration] = useState<MinDurationFilter>(
    () => storage.readChoice('minDuration', ['any', '15m', '1h', '4h'] as const) ?? 'any',
  )
  const [sortKey, setSortKey] = useState<NocSortKey>(
    () => storage.readChoice('sortKey', ['client', 'traffic', 'time', 'rate', 'duration'] as const) ?? 'traffic',
  )
  const [sortDir, setSortDir] = useState<NocSortDir>(
    () => storage.readChoice('sortDir', ['asc', 'desc'] as const) ?? 'desc',
  )
  const [restartingService, setRestartingService] = useState<string | null>(null)
  const [resourcePeriod, setResourcePeriod] = useState<'1d' | '7d' | '30d'>('1d')
  const [panelResourcePeriod, setPanelResourcePeriod] = useState<'1d' | '7d' | '30d'>('1d')
  const [resourceHistoryState, setResourceHistoryState] = useState<{
    key: string
    data: ResourceHistory
  } | null>(null)
  const [resourceErrorState, setResourceErrorState] = useState<{
    key: string
    message: string
  } | null>(null)
  const [resourceLoading, setResourceLoading] = useState(false)
  const overviewKey = `${activeNode?.id ?? 'none'}|${scope}|${haMode}`
  const connectionHistoryKey = `${overviewKey}|${connectionHistoryPeriod}`
  const resourceHistoryKey = `${activeNode?.id ?? 'none'}|${resourcePeriod}`
  const overviewStateRef = useRef<{ key: string; data: MonitoringOverview } | null>(null)
  const overviewKeyRef = useRef(overviewKey)
  overviewKeyRef.current = overviewKey
  const streamErrorRef = useRef<string | null>(null)
  const data = overviewState?.key === overviewKey ? overviewState.data : null
  const loadError = loadErrorState?.key === overviewKey ? loadErrorState.message : null
  const streamError = streamErrorState?.key === overviewKey ? streamErrorState.message : null
  const connectionHistory = connectionHistoryState?.key === connectionHistoryKey ? connectionHistoryState.data : null
  const connectionHistoryError =
    connectionHistoryErrorState?.key === connectionHistoryKey ? connectionHistoryErrorState.message : null
  const resourceHistory = resourceHistoryState?.key === resourceHistoryKey ? resourceHistoryState.data : null
  const resourceError = resourceErrorState?.key === resourceHistoryKey ? resourceErrorState.message : null
  const isFederated = scope === 'all'
  /** Когда по этому экрану последний раз пришли данные — потоком или запросом. */
  const liveAtRef = useRef(0)
  const loadRef = useRef<(opts?: { initial?: boolean; manual?: boolean }) => Promise<void>>()
  const lastIncidentsAtRef = useRef(0)
  const activeNodeIdRef = useRef(activeNode?.id)
  activeNodeIdRef.current = activeNode?.id
  // Drop late responses when the tab changes its working node.
  const incidentsNodeIdRef = useRef<number | undefined>(undefined)
  const incidentsInFlightRef = useRef<Promise<void> | null>(null)

  const refreshIncidents = useCallback((opts: { force?: boolean } = {}) => {
    const { force = false } = opts
    const nodeId = activeNodeIdRef.current
    const sameNode = incidentsNodeIdRef.current === nodeId
    if (!sameNode) {
      setIncidents([])
      setTickets({})
      setIncidentsFailed(false)
    }
    if (incidentsInFlightRef.current && sameNode) return incidentsInFlightRef.current
    const now = Date.now()
    if (!force && sameNode && now - lastIncidentsAtRef.current < INCIDENTS_REFRESH_INTERVAL_MS) {
      return Promise.resolve()
    }
    lastIncidentsAtRef.current = now
    incidentsNodeIdRef.current = nodeId
    const request: Promise<void> = getNocIncidents(100)
      .then(
        (resp) => {
          if (incidentsInFlightRef.current !== request || activeNodeIdRef.current !== nodeId) return
          setIncidents(resp.items)
          setTickets(resp.tickets ?? {})
          setIncidentsFailed(false)
        },
        () => {
          if (incidentsInFlightRef.current === request && activeNodeIdRef.current === nodeId) setIncidentsFailed(true)
        },
      )
      .finally(() => {
        if (incidentsInFlightRef.current === request) incidentsInFlightRef.current = null
      })
    incidentsInFlightRef.current = request
    return request
  }, [])

  useEffect(() => {
    if (isAdmin && logsDashboardEnabled && !nodeLoading && !nocActive) void refreshIncidents()
  }, [activeNode?.id, isAdmin, logsDashboardEnabled, nocActive, nodeLoading, refreshIncidents])

  const requests = useLatestRequest(overviewKey)
  const connectionHistoryRequests = useLatestRequest(connectionHistoryKey)
  const resourceHistoryRequests = useLatestRequest(resourceHistoryKey)

  const applyOverview = useCallback((incoming: MonitoringOverview, key: string) => {
    const current = overviewStateRef.current
    if (current && current.key === key && isStaleOverviewSnapshot(current.data.timestamp, incoming.timestamp)) {
      return false
    }
    overviewStateRef.current = { key, data: incoming }
    setOverviewState(overviewStateRef.current)
    return true
  }, [])

  const loadConnectionHistory = useCallback(
    async (period: '1h' | '6h' | '24h', historyScope: MonitoringScope, historyHaMode: 'dedupe' | 'raw') => {
      const isCurrent = connectionHistoryRequests.begin()
      setConnectionHistoryLoading(true)
      try {
        const history = await getConnectionHistory(period, historyScope, historyHaMode)
        if (!isCurrent()) return
        setConnectionHistoryState({ key: connectionHistoryKey, data: history })
        setConnectionHistoryErrorState(null)
      } catch (err) {
        if (!isCurrent()) return
        setConnectionHistoryState(null)
        const message = err instanceof ApiError ? err.message : 'Ошибка загрузки истории подключений'
        setConnectionHistoryErrorState({ key: connectionHistoryKey, message })
      } finally {
        if (isCurrent()) setConnectionHistoryLoading(false)
      }
    },
    [connectionHistoryRequests, connectionHistoryKey],
  )

  const load = useCallback(
    async (opts: { initial?: boolean; manual?: boolean } = {}) => {
      const { initial = false, manual = false } = opts
      const isCurrent = requests.begin()
      if (initial) {
        setLiveLoading(true)
        startGlobal()
      } else if (manual) {
        setRefreshing(true)
      }
      // Не после обзора: если он не загрузится, причину объяснит именно лента.
      void refreshIncidents({ force: manual })
      try {
        const overview = await getMonitoring(scope, haMode, { bypassCache: manual })
        if (!isCurrent()) return
        liveAtRef.current = Date.now()
        const applied = applyOverview(overview, overviewKey)
        setLoadErrorState(null)
        if (manual) {
          if (overview.served_from_cache) success('Данные мониторинга из кэша')
          else if (applied) success('Данные мониторинга обновлены')
        }
      } catch (err) {
        if (!isCurrent()) return
        const message = err instanceof ApiError ? err.message : 'Ошибка загрузки мониторинга'
        setLoadErrorState({ key: overviewKey, message })
        notifyError(message)
      } finally {
        // Ответ устаревшего запроса не должен гасить состояние живой загрузки.
        if (isCurrent()) {
          setLiveLoading(false)
          setRefreshing(false)
        }
        // Счётчик прогресса парный к startGlobal выше: снимать его нужно всегда.
        if (initial) doneGlobal()
      }
    },
    [
      startGlobal,
      doneGlobal,
      success,
      notifyError,
      scope,
      haMode,
      overviewKey,
      applyOverview,
      refreshIncidents,
      requests,
    ],
  )

  loadRef.current = load

  useEffect(() => {
    if (nodesLoading || scopeInitialized) return
    if (nodes.length > 1) setScope('all')
    setScopeInitialized(true)
  }, [nodesLoading, nodes.length, scopeInitialized])

  useEffect(() => {
    if (scopeInitialized) storage.write('scope', preferredScope)
  }, [preferredScope, scopeInitialized])

  useEffect(() => {
    storage.write('onlineOnly', String(onlineOnly))
  }, [onlineOnly])

  useEffect(() => {
    storage.write('protocol', protocolFilter)
  }, [protocolFilter])

  useEffect(() => {
    if (!awg2Enabled && protocolFilter === 'amneziawg2') {
      setProtocolFilter('all')
    }
  }, [awg2Enabled, protocolFilter])

  useEffect(() => {
    storage.write('haMode', haMode)
  }, [haMode])

  useEffect(() => {
    if (!isFederated && filterNode) setFilterNode('')
  }, [isFederated, filterNode])

  useEffect(() => {
    storage.write('filterNode', filterNode)
  }, [filterNode])

  useEffect(() => {
    storage.write('filterCity', filterCity)
  }, [filterCity])

  useEffect(() => {
    storage.write('filterIsp', filterIsp)
  }, [filterIsp])

  useEffect(() => {
    storage.write('minDuration', minDuration)
  }, [minDuration])

  useEffect(() => {
    storage.write('sortKey', sortKey)
  }, [sortKey])

  useEffect(() => {
    storage.write('sortDir', sortDir)
  }, [sortDir])

  const loadResourceHistory = useCallback(
    async (period: '1d' | '7d' | '30d') => {
      const isCurrent = resourceHistoryRequests.begin()
      setResourceLoading(true)
      try {
        const history = await getResourceHistory(period)
        if (!isCurrent()) return
        setResourceHistoryState({ key: resourceHistoryKey, data: history })
        setResourceErrorState(null)
      } catch (err) {
        if (!isCurrent()) return
        setResourceHistoryState(null)
        const message = err instanceof ApiError ? err.message : 'Ошибка загрузки истории ресурсов'
        setResourceErrorState({ key: resourceHistoryKey, message })
        notifyError(message)
      } finally {
        if (isCurrent()) setResourceLoading(false)
      }
    },
    [notifyError, resourceHistoryKey, resourceHistoryRequests],
  )

  const scopeReady = !nodeLoading && scopeInitialized && !wrongTarget

  useEffect(() => {
    if (overviewStateRef.current && overviewStateRef.current.key !== overviewKey) {
      overviewStateRef.current = null
      setOverviewState(null)
    }
  }, [overviewKey])

  useEffect(() => {
    if (!scopeReady || !nocActive) return
    load({ initial: true })
  }, [load, activeNode?.id, scope, haMode, scopeReady, nocActive])

  useEffect(() => {
    if (nodeLoading) return
    if (tab !== 'resources' || resourceScope !== 'node') return
    loadResourceHistory(resourcePeriod)
  }, [loadResourceHistory, nodeLoading, activeNode?.id, resourcePeriod, tab, resourceScope])

  useEffect(() => {
    if (!scopeReady || !nocActive) return
    void loadConnectionHistory(connectionHistoryPeriod, scope, haMode)
  }, [loadConnectionHistory, connectionHistoryPeriod, scope, haMode, scopeReady, activeNode?.id, nocActive])

  useEffect(() => {
    if (!autoRefresh || !scopeReady || !nocActive) return

    const streamKey = overviewKey
    let stream: StreamHandle | null = null

    const disconnect = () => {
      stream?.close()
      stream = null
    }

    const connect = () => {
      disconnect()
      stream = openMonitoringStream(
        (payload) => {
          if (overviewKeyRef.current !== streamKey) return
          liveAtRef.current = Date.now()
          applyOverview(payload, streamKey)
          setLoadErrorState(null)
          setStreamErrorState(null)
          streamErrorRef.current = null
          void refreshIncidents()
        },
        (message) => {
          setStreamErrorState({ key: streamKey, message })
          if (streamErrorRef.current !== message) {
            streamErrorRef.current = message
            notifyError(message)
          }
        },
        scope,
        haMode,
      )
    }

    const onVisibility = () => {
      if (isDocumentHidden()) {
        disconnect()
        return
      }
      connect()
    }

    if (typeof document === 'undefined' || !isDocumentHidden()) {
      connect()
    }
    document.addEventListener('visibilitychange', onVisibility)

    return () => {
      disconnect()
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [
    autoRefresh,
    scopeReady,
    scope,
    haMode,
    activeNode?.id,
    overviewKey,
    applyOverview,
    refreshIncidents,
    notifyError,
    nocActive,
  ])

  const showNodeColumn = isFederated
  const fleetStatus: NodeStatus | undefined =
    data?.nodes_online == null || !data.nodes_total
      ? undefined
      : data.nodes_online === 0
        ? 'offline'
        : data.nodes_online < data.nodes_total
          ? 'unknown'
          : 'online'
  const hasMultipleNodes = nodes.length > 1

  const nodeOffline = activeNode?.status === 'offline'
  const nodeUnknown = activeNode?.status === 'unknown'
  const [, checkAge] = useState(0)
  useEffect(() => {
    if (tab !== 'services' || !freshSnapshot(data?.timestamp)) return
    const expires = parseTimestamp(data?.timestamp)!.getTime() + SERVICE_MAX_AGE_MS
    const timer = window.setTimeout(() => checkAge(n => n + 1), Math.max(0, expires - Date.now()))
    return () => window.clearTimeout(timer)
  }, [data?.timestamp, tab])
  const servicesFresh = !loadError && freshSnapshot(data?.timestamp) && (isFederated || activeNode?.status === 'online')
  const servicesMatch = activeNode != null && data?.node_id === activeNode.id && data.scope !== 'all'
  const serviceRows = service === null ? data?.services ?? NO_ROWS : data?.services?.filter(s => s.name === service) ?? NO_ROWS
  const canRestart = tab === 'services' && !isFederated && !wrongTarget && servicesMatch && servicesFresh &&
    activeNode?.status === 'online' && !haReplicaReadonly && !nodeLoading
  const restartTarget = useRef<{ nodeId: number; timestamp: string; names: string[] } | null>(null)
  restartTarget.current = canRestart && data && activeNode
    ? { nodeId: activeNode.id, timestamp: data.timestamp, names: serviceRows.filter(s =>
      s.active ? s.status === 'active' : s.status === 'inactive' || s.status === 'failed').map(s => s.name) }
    : null

  const openvpnClients = data?.openvpn_clients ?? NO_ROWS
  const wireguardPeers = data?.wireguard_peers ?? NO_ROWS
  const amneziawg2Peers = awg2Enabled ? (data?.amneziawg2_peers ?? NO_ROWS) : NO_ROWS
  const wgActive = wireguardPeers.filter(isWireGuardOnline).length
  const awg2Active = amneziawg2Peers.filter(isWireGuardOnline).length
  const totalConnections = openvpnClients.length + wgActive + awg2Active
  const activeServices = isFederated
    ? (data?.nodes_summary?.reduce((sum, node) => sum + node.active_services, 0) ?? 0)
    : serviceRows.filter((s) => s.active).length
  const totalServices = isFederated
    ? (data?.nodes_summary?.reduce((sum, node) => sum + node.total_services, 0) ?? 0)
    : serviceRows.length

  const searchQuery = search.trim().toLowerCase()

  useEffect(() => {
    storage.write('connectionsView', connectionsView)
  }, [connectionsView])

  const matchesWgPeerSearch = useCallback(
    (p: (typeof wireguardPeers)[number]) => {
      if (!searchQuery) return true
      const name = (p.client_name ?? '').toLowerCase()
      const address = getConnectionDisplayAddress(p, 'endpoint').toLowerCase()
      const geo = (getConnectionGeoLabel(p) || '').toLowerCase()
      return (
        name.includes(searchQuery) ||
        address.includes(searchQuery) ||
        geo.includes(searchQuery) ||
        (p.owner_username ?? '').toLowerCase().includes(searchQuery) ||
        (p.endpoint ?? '').toLowerCase().includes(searchQuery) ||
        (p.allowed_ips ?? '').toLowerCase().includes(searchQuery) ||
        p.interface.toLowerCase().includes(searchQuery) ||
        p.public_key.toLowerCase().includes(searchQuery) ||
        (p.node_name || '').toLowerCase().includes(searchQuery) ||
        (p.ha?.shared_domain || '').toLowerCase().includes(searchQuery)
      )
    },
    [searchQuery],
  )

  const filteredOpenVpn = useMemo(() => {
    if (!searchQuery) return openvpnClients
    return openvpnClients.filter((c) => {
      const address = getConnectionDisplayAddress(c).toLowerCase()
      const geo = (getConnectionGeoLabel(c) || '').toLowerCase()
      return (
        c.common_name.toLowerCase().includes(searchQuery) ||
        address.includes(searchQuery) ||
        geo.includes(searchQuery) ||
        (c.owner_username ?? '').toLowerCase().includes(searchQuery) ||
        c.virtual_address.toLowerCase().includes(searchQuery) ||
        (c.node_name || '').toLowerCase().includes(searchQuery) ||
        (c.ha?.shared_domain || '').toLowerCase().includes(searchQuery)
      )
    })
  }, [openvpnClients, searchQuery])

  const filteredWireGuard = useMemo(() => {
    if (!searchQuery) return wireguardPeers
    return wireguardPeers.filter(matchesWgPeerSearch)
  }, [wireguardPeers, searchQuery, matchesWgPeerSearch])

  const filteredAmneziaWg2 = useMemo(() => {
    if (!searchQuery) return amneziawg2Peers
    return amneziawg2Peers.filter(matchesWgPeerSearch)
  }, [amneziawg2Peers, searchQuery, matchesWgPeerSearch])

  const visibleWireGuard = useMemo(() => {
    if (!onlineOnly) return filteredWireGuard
    return filteredWireGuard.filter(isWireGuardOnline)
  }, [filteredWireGuard, onlineOnly])

  const visibleAmneziaWg2 = useMemo(() => {
    if (!onlineOnly) return filteredAmneziaWg2
    return filteredAmneziaWg2.filter(isWireGuardOnline)
  }, [filteredAmneziaWg2, onlineOnly])

  const showOpenVpn = protocolFilter === 'all' || protocolFilter === 'openvpn'
  const showWireGuard = protocolFilter === 'all' || protocolFilter === 'wireguard'
  const showAmneziaWg2 = awg2Enabled && (protocolFilter === 'all' || protocolFilter === 'amneziawg2')
  const visibleOpenVpn = showOpenVpn ? filteredOpenVpn : NO_ROWS
  const visibleWireGuardList = showWireGuard ? visibleWireGuard : NO_ROWS
  const visibleAmneziaWg2List = showAmneziaWg2 ? visibleAmneziaWg2 : NO_ROWS
  const filteredTotalCount =
    (showOpenVpn ? filteredOpenVpn.length : 0) +
    (showWireGuard ? filteredWireGuard.length : 0) +
    (showAmneziaWg2 ? filteredAmneziaWg2.length : 0)
  const hasSourceConnections = openvpnClients.length + wireguardPeers.length + amneziawg2Peers.length > 0

  const baseConnectionRows = useMemo(
    () =>
      buildMonitoringConnectionRows(visibleOpenVpn, visibleWireGuardList, {
        showOpenVpn,
        showWireGuard,
        isWireGuardOnline,
        amneziawg2Peers: visibleAmneziaWg2List,
        showAmneziaWg2,
        isAwg2Online: isWireGuardOnline,
      }),
    [visibleOpenVpn, visibleWireGuardList, visibleAmneziaWg2List, showOpenVpn, showWireGuard, showAmneziaWg2],
  )
  const hasFilteredClients = baseConnectionRows.length > 0

  const rates = useConnectionRates(baseConnectionRows, data?.timestamp)

  const connectionRows = useMemo(() => {
    const minSec = minDurationSeconds(minDuration)
    return baseConnectionRows
      .map((row) => {
        const rate = rates.get(row.key)
        return {
          ...row,
          rxBps: rate?.rxBps ?? null,
          txBps: rate?.txBps ?? null,
          ratePending: rate?.pending ?? true,
        }
      })
      .filter((row) => {
        if (isFederated && filterNode) {
          const nodeLabel = row.activeNodeName || row.nodeName || ''
          if (nodeLabel !== filterNode) return false
        }
        if (filterCity === NOC_FILTER_NONE) {
          if (row.city) return false
        } else if (filterCity && (row.city || '') !== filterCity) {
          return false
        }
        if (filterIsp === NOC_FILTER_NONE) {
          if (row.isp) return false
        } else if (filterIsp && (row.isp || '') !== filterIsp) {
          return false
        }
        if (minSec != null && (row.durationSec == null || row.durationSec < minSec)) return false
        return true
      })
  }, [baseConnectionRows, rates, isFederated, filterNode, filterCity, filterIsp, minDuration])

  const connectionUserGroups = useMemo(
    () => (connectionsView === 'users' ? groupConnectionsByOwner(connectionRows) : []),
    [connectionsView, connectionRows],
  )
  const onlineUserGroupsCount = useMemo(
    () => connectionUserGroups.filter((group) => group.onlineCount > 0).length,
    [connectionUserGroups],
  )

  const nodeFilterOptions = useMemo(() => {
    const names = new Set<string>()
    for (const row of baseConnectionRows) {
      const name = row.activeNodeName || row.nodeName
      if (name) names.add(name)
    }
    for (const node of data?.nodes_summary ?? []) names.add(node.node_name)
    return [...names].sort((a, b) => a.localeCompare(b))
  }, [baseConnectionRows, data?.nodes_summary])

  const cityFilterOptions = useMemo(() => {
    const names = new Set<string>()
    for (const row of baseConnectionRows) {
      if (row.city) names.add(row.city)
    }
    return [...names].sort((a, b) => a.localeCompare(b))
  }, [baseConnectionRows])

  const ispFilterOptions = useMemo(() => {
    const names = new Set<string>()
    for (const row of baseConnectionRows) {
      if (row.isp) names.add(row.isp)
    }
    return [...names].sort((a, b) => a.localeCompare(b))
  }, [baseConnectionRows])

  const handleRefresh = () => {
    load({ manual: true })
    void loadConnectionHistory(connectionHistoryPeriod, scope, haMode)
  }

  // Данные приносит поток; запасной запрос нужен, только когда он сообщил об ошибке или замолчал.
  const handleAutoRefresh = () => {
    if (!streamError && Date.now() - liveAtRef.current < REFRESH_INTERVAL * 3000) return
    void load({ manual: false })
  }

  const handleDisconnectOpenVpn = (clientName: string, nodeId?: number | null) => {
    confirm({
      title: 'Отключить все устройства клиента?',
      description: `Клиент «${clientName}» будет отключён от VPN на всех устройствах.`,
      confirmLabel: 'Отключить',
      destructive: true,
      onConfirm: async () => {
        try {
          await openvpnDisconnect(clientName, nodeId)
          success(`Клиент ${clientName} отключён`)
          await load({ manual: false })
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка отключения')
        }
      },
    })
  }

  const handleDisconnectDevice = (target: DeviceDisconnectTarget, blockMinutes?: number) => {
    const blocking = blockMinutes != null
    const deviceLabel =
      target.address && target.address !== '—'
        ? `Устройство ${target.address}`
        : `Устройство (ID клиента ${target.clientId})`
    confirm({
      title: blocking ? `Отключить и заблокировать на ${blockMinutes} мин?` : 'Отключить одно устройство?',
      description: blocking
        ? `${deviceLabel} будет отключено, а клиент «${target.clientName}» заблокирован на ${blockMinutes} мин — все его устройства не смогут подключиться до истечения срока.`
        : `${deviceLabel} будет отключено. Остальные устройства клиента останутся на связи.`,
      confirmLabel: blocking ? 'Отключить и заблокировать' : 'Отключить устройство',
      destructive: true,
      onConfirm: async () => {
        try {
          await openvpnDisconnectSession(target.profile, target.clientId, target.nodeId, {
            clientName: target.clientName,
            blockMinutes,
          })
          success(
            blocking
              ? `${deviceLabel} отключено, «${target.clientName}» заблокирован на ${blockMinutes} мин`
              : `${deviceLabel} отключено`,
          )
          await load({ manual: false })
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка отключения устройства')
        }
      },
    })
  }

  const handleRestartService = (serviceName: string) => {
    if (!activeNode || !canRestart) return
    confirm({
      title: 'Перезапустить службу?',
      description: `Служба «${serviceName}» будет перезапущена на узле «${activeNode.name}» (№${activeNode.id}). Критические VPN-службы могут разорвать сессии клиентов.`,
      alert: {
        variant: 'warning',
        title: 'Возможен обрыв сессий',
        children: 'Подтвердите только если понимаете последствия.',
      },
      confirmLabel: 'Перезапустить',
      destructive: true,
      onConfirm: async () => {
        const target = restartTarget.current
        if (target?.nodeId !== activeNode.id || !freshSnapshot(target.timestamp) || !target.names.includes(serviceName)) {
          notifyError('Узел или данные службы изменились. Обновите мониторинг и проверьте цель.')
          return
        }
        setRestartingService(serviceName)
        try {
          const resp = await restartService(serviceName, target.nodeId)
          success(resp.message || `Служба ${serviceName} перезапущена`)
          if (activeNodeIdRef.current === target.nodeId) await loadRef.current?.({ manual: true })
        } catch (err) {
          notifyError(err instanceof ApiError ? err.message : 'Ошибка перезапуска')
        } finally {
          setRestartingService(null)
        }
      },
    })
  }

  const goToNode = useCallback(
    (nodeId: number, nodeName: string) => {
      const target = nodes.find((n) => n.id === nodeId)
      if (!target) {
        notifyError('Узел недоступен. Обновите список узлов.')
        return
      }
      if (target.id !== activeNode?.id) {
        void activate(nodeId)
          .then(() => {
            setScope('node')
            success(`Открыт узел: ${nodeName}`)
          })
          .catch((err) => notifyError(err instanceof ApiError ? err.message : 'Не удалось открыть узел'))
      } else {
        setScope('node')
      }
    },
    [nodes, activeNode?.id, activate, success, notifyError],
  )

  const sortedNodeSummary = useMemo(() => {
    const list = data?.nodes_summary ?? []
    const levelRank = (level?: string) => (level === 'critical' ? 0 : level === 'warn' ? 1 : level === 'ok' ? 2 : 3)
    const statusRank = (status: string) => (status === 'online' ? 2 : status === 'offline' ? 0 : 1)
    return [...list].sort((a, b) => {
      const byLevel = levelRank(a.health_level) - levelRank(b.health_level)
      if (byLevel !== 0) return byLevel
      const byStatus = statusRank(a.status) - statusRank(b.status)
      if (byStatus !== 0) return byStatus
      return a.node_name.localeCompare(b.node_name)
    })
  }, [data?.nodes_summary])

  const compareMetricRows = useMemo(
    () => [
      { key: 'status', label: 'Статус' },
      {
        key: 'vpn',
        label: awg2Enabled
          ? `Online ${protocolLabel('openvpn')} / ${protocolLabel('wireguard')} / ${protocolLabel('amneziawg2')}`
          : `Online ${protocolLabel('openvpn')} / ${protocolLabel('wireguard')}`,
      },
      { key: 'services', label: 'Службы (работают / всего)' },
      { key: 'cpu', label: 'CPU' },
      { key: 'ram', label: 'RAM' },
      { key: 'traffic', label: 'Трафик (всего)' },
      { key: 'cidr', label: 'CIDR маршруты' },
    ],
    [awg2Enabled],
  )

  if (availableTabs.length === 0) {
    return modulesLoading ? null : <Navigate to="/" replace />
  }

  // Ссылка могла прийти от администратора с другими правами и модулями.
  if (!modulesLoading && user && params.has('tab') && params.get('tab') !== tab) {
    params.set('tab', tab)
    return (
      <Navigate
        replace
        to={{ pathname: location.pathname, search: params.toString(), hash: location.hash }}
        state={location.state}
      />
    )
  }

  return (
    <div className="watch" data-view={tab}>
      <ConfirmDialogHost dialogProps={dialogProps} />
      <HaReplicaBanner />

      <PageSectionHeader
        icon={Radio}
        title="Наблюдение"
        docsHref={TAB_META[tab].docsHref}
        titleAddon={
          <NodeBadge
            name={
              tab === 'resources' && resourceScope === 'panel'
                ? 'Панель'
                : nocActive && isFederated
                  ? `Все узлы (${data?.nodes_online ?? 0}/${data?.nodes_total ?? nodes.length})`
                  : (activeNode?.name ?? data?.node_name)
            }
            status={
              tab === 'resources' && resourceScope === 'panel'
                ? undefined
                : nocActive && isFederated
                  ? fleetStatus
                  : activeNode?.status
            }
          />
        }
      />

      {location.state?.fromMonitoring && <button className="rounded-lg border px-3 py-2 text-sm" onClick={() => navigate(-1)}>
        ← Вернуться
      </button>}
      {isAdmin && logsDashboardEnabled && incidentsNodeIdRef.current === activeNode?.id && (
        <NocIncidentFeed
          key={activeNode?.id}
          items={incidents}
          tickets={tickets}
          failed={incidentsFailed}
          refresh={() => void refreshIncidents({ force: true })}
        />
      )}
      <Tabs value={tab} onValueChange={(next) => setTab(next as MonitoringTab)} className="space-y-4">
        {availableTabs.length > 1 && (
          <TabsList className="watch-nav" aria-label="Разделы наблюдения">
            {availableTabs.map((id) => {
              const meta = TAB_META[id]
              const Icon = meta.icon
              return (
                <TabsTrigger key={id} value={id} className="gap-1.5">
                  <Icon size={17} aria-hidden />
                  {id === 'connections' ? (
                    <>
                      <span className="watch-long">Подключения</span>
                      <span className="watch-short">Онлайн</span>
                    </>
                  ) : (
                    meta.label
                  )}
                </TabsTrigger>
              )
            })}
          </TabsList>
        )}

        {nocActive && (
          <TabsContent value={tab} className="flex flex-col gap-4">
            {service !== null && (
              <div role="status" className="space-y-2 break-all rounded-lg border p-3 text-sm"
                key={`${params.get('node')}:${service}`} tabIndex={-1} ref={focusServiceTarget}>
                <strong>{targetNode ? targetNode.name : `Узел №${params.get('node') ?? '—'}`} · {service || 'Служба не указана'}</strong>
                {wrongTarget && !nodesLoading && (
                  service && targetNode ? <>
                    <p>Сейчас открыт другой узел. Переключить рабочий узел этой вкладки?</p>
                    <Button onClick={() => void activate(targetNode.id).catch(err =>
                      notifyError(err instanceof ApiError ? err.message : 'Не удалось открыть узел'))}>
                      Открыть узел №{targetNode.id}
                    </Button>
                  </> : <p>Узел или служба недоступны. Проверьте ссылку и список узлов.</p>
                )}
                <button type="button" className="block text-primary hover:underline"
                  onClick={() => navigate('/monitoring?tab=services')}>Снять фильтр службы</button>
              </div>
            )}
            {!wrongTarget && <>
            <div className="watch-controls">
              {hasMultipleNodes && service === null && (
                <ChipSegments
                  ariaLabel="Охват мониторинга"
                  value={scope}
                  onChange={setScope}
                  options={[
                    { id: 'node', label: 'Активный узел', icon: Server },
                    {
                      id: 'all',
                      label: 'Все узлы',
                      icon: Globe,
                      hint: (
                        <span className="ml-0.5 rounded bg-primary/10 px-1 text-[10px] font-semibold tabular-nums text-primary">
                          {data?.nodes_online ?? 0}/{data?.nodes_total ?? nodes.length}
                        </span>
                      ),
                    },
                  ]}
                />
              )}
              <AutoRefreshControl
                enabled={autoRefresh}
                onToggle={() => setAutoRefresh((v) => !v)}
                intervalSec={REFRESH_INTERVAL}
                refreshing={refreshing}
                onManualRefresh={handleRefresh}
                onAutoRefresh={handleAutoRefresh}
                resetKey={data?.timestamp ?? null}
              />
            </div>

            {autoRefresh && streamError && (
              <SettingsAlert variant="warning" title="Поток мониторинга недоступен">
                {streamError}. Данные обновляются резервным запросом по таймеру.
              </SettingsAlert>
            )}

            <GeoRoutingHintBanner enabled={hasMultipleNodes} />

            {!isFederated && nodeOffline && (
              <SettingsAlert variant="warning" title="Узел офлайн">
                Активный узел недоступен. Данные подключений могут быть устаревшими или отсутствовать. Проверьте связь с
                node agent и повторите обновление.
              </SettingsAlert>
            )}

            {!isFederated && nodeUnknown && !nodeOffline && (
              <SettingsAlert variant="warning" title="Статус узла неизвестен">
                Связь с узлом не подтверждена. Запустите проверку здоровья на странице «Узлы».
              </SettingsAlert>
            )}

            <InlineProgressBar active={refreshing} label="Обновление данных мониторинга..." />

            {liveLoading && !data && !loadError ? (
              <div className="space-y-4">
                <div role="status" className="text-sm text-muted-foreground">
                  {isFederated ? 'Сводка по всем узлам' : 'Данные активного узла'}
                </div>
                <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
                  {Array.from({ length: 4 }).map((_, i) => (
                    <Card key={i}>
                      <CardContent className="p-4">
                        <div className="flex items-start justify-between">
                          <Skeleton className="h-3 w-24" />
                          <Skeleton className="h-8 w-8 rounded-md" />
                        </div>
                        <Skeleton className="mt-3 h-7 w-16" />
                        <Skeleton className="mt-2 h-3 w-28" />
                      </CardContent>
                    </Card>
                  ))}
                </div>
                <Card>
                  <CardContent className="p-4">
                    <Skeleton className="h-4 w-40" />
                    <Skeleton className="mt-4 h-48 w-full" />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="space-y-3 p-4">
                    {Array.from({ length: 4 }).map((_, i) => (
                      <Skeleton key={i} className="h-12 w-full" />
                    ))}
                  </CardContent>
                </Card>
              </div>
            ) : loadError && !data ? (
              <Card>
                <CardContent>
                  <EmptyState
                    icon={WifiOff}
                    title="Мониторинг недоступен"
                    description={loadError}
                    action={
                      <Button onClick={handleRefresh} disabled={refreshing}>
                        {refreshing ? <Loader2 size={16} className="animate-spin" /> : <Activity size={16} />}
                        Повторить
                      </Button>
                    }
                    className="py-8"
                  />
                </CardContent>
              </Card>
            ) : (
              data && (
                <>
                  {loadError && (
                    <SettingsAlert variant="danger" title="Ошибка обновления мониторинга">
                      {loadError}
                    </SettingsAlert>
                  )}

                  <div className="watch-line">
                    <details>
                      <summary>Источник данных</summary>
                      <div>
                        <SettingsAlert
                          variant="info"
                          title={isFederated ? 'Сводка по всем узлам' : 'Данные активного узла'}
                        >
                          {isFederated ? (
                            <>
                              Показаны подключения с <strong>{data?.nodes_total ?? nodes.length}</strong> узлов · online{' '}
                              <strong>{data?.nodes_online ?? 0}</strong>. Геолокация IP — приблизительный город и
                              провайдер.
                            </>
                          ) : (
                            <>
                              Мониторинг собирается с{' '}
                              <strong>{activeNode?.name ?? data?.node_name ?? 'активного узла'}</strong>
                              {activeNode?.is_local ? ' (локальный controller)' : ' (удалённый node agent)'}.
                              Автообновление каждые {REFRESH_INTERVAL} с. Переключите узел в шапке или на странице
                              «Узлы».
                            </>
                          )}
                        </SettingsAlert>
                        <NocDataFreshness
                          timestamp={data.timestamp}
                          refreshIntervalSec={REFRESH_INTERVAL}
                          geoipMode={data.geoip_mode}
                          dataSource={data.openvpn_data_source}
                          globalStats={data.openvpn_global_stats}
                          servedFromCache={data.served_from_cache}
                        />
                      </div>
                    </details>
                    <span>Снимок · {formatDateTime(data.timestamp)}</span>
                    {tab === 'services' && servicesFresh && (isFederated || servicesMatch) && totalServices > 0 && (
                      <span>
                        Работают {activeServices} из {totalServices}
                      </span>
                    )}
                    {data.server_ip && <span>{data.server_ip}</span>}
                    {isFederated && tab === 'connections' && (
                      <div className="ml-auto flex items-center gap-2">
                        <Switch
                          id="noc-ha-raw"
                          checked={haMode === 'raw'}
                          onCheckedChange={(checked) => setHaMode(checked ? 'raw' : 'dedupe')}
                        />
                        <Label htmlFor="noc-ha-raw" className="text-xs text-muted-foreground">
                          Показать по узлам
                        </Label>
                      </div>
                    )}
                  </div>

                  {tab === 'connections' && (
                    <>
                      {isFederated && (data.nodes_summary?.length ?? 0) > 0 && (
                        <details className="watch-nodes">
                          <summary>
                            Узлы и сравнение
                            <span>
                              {data.nodes_online} из {data.nodes_total} онлайн
                            </span>
                          </summary>
                          <div>
                            <Tabs defaultValue="summary" className="space-y-3">
                              <TabsList className="h-8">
                                <TabsTrigger value="summary" className="text-xs">
                                  Сводка
                                </TabsTrigger>
                                {hasMultipleNodes && (
                                  <TabsTrigger value="compare" className="text-xs">
                                    Сравнение
                                  </TabsTrigger>
                                )}
                              </TabsList>
                              <TabsContent value="summary" className="mt-0">
                                <ResponsiveDataView
                                  mobile={sortedNodeSummary.map((node: MonitoringNodeSummary) => (
                                    <NodeSummaryCard
                                      key={node.node_id}
                                      node={node}
                                      isActive={node.node_id === activeNode?.id}
                                      onSelect={() => goToNode(node.node_id, node.node_name)}
                                    />
                                  ))}
                                  desktop={
                                    <Table className="w-full table-fixed" containerClassName="w-full">
                                      <TableHeader>
                                        <TableRow className="hover:bg-transparent">
                                          <TableHead className="h-9 w-[18%] whitespace-nowrap px-3">Узел</TableHead>
                                          <TableHead className="h-9 w-[11%] whitespace-nowrap px-3">Статус</TableHead>
                                          <TableHead className="h-9 w-[7%] whitespace-nowrap px-3 text-center">
                                            Health
                                          </TableHead>
                                          <TableHead
                                            className="h-9 w-[6%] whitespace-nowrap px-3 text-right"
                                            title={protocolLabel('openvpn')}
                                            aria-label={protocolLabel('openvpn')}
                                          >
                                            OVPN
                                          </TableHead>
                                          <TableHead
                                            className="h-9 w-[6%] whitespace-nowrap px-3 text-right"
                                            title={protocolLabel('wireguard')}
                                            aria-label={protocolLabel('wireguard')}
                                          >
                                            WG
                                          </TableHead>
                                          {awg2Enabled && (
                                            <TableHead
                                              className="h-9 w-[7%] whitespace-nowrap px-3 text-right"
                                              title={protocolLabel('amneziawg2')}
                                              aria-label={protocolLabel('amneziawg2')}
                                            >
                                              AWG 2.0
                                            </TableHead>
                                          )}
                                          <TableHead className="h-9 w-[7%] whitespace-nowrap px-3 text-right">
                                            Службы
                                          </TableHead>
                                          <TableHead className="h-9 w-[15%] whitespace-nowrap px-3">CPU</TableHead>
                                          <TableHead className="h-9 w-[15%] whitespace-nowrap px-3">RAM</TableHead>
                                          <TableHead className="h-9 w-[9%] whitespace-nowrap px-3 text-right">
                                            Трафик
                                          </TableHead>
                                          <TableHead className="h-9 w-[6%] whitespace-nowrap px-3 text-right">
                                            CIDR
                                          </TableHead>
                                        </TableRow>
                                      </TableHeader>
                                      <TableBody>
                                        {sortedNodeSummary.map((node: MonitoringNodeSummary) => {
                                          const isActive = node.node_id === activeNode?.id
                                          const servicesIncomplete =
                                            node.total_services > 0 && node.active_services < node.total_services
                                          return (
                                            <TableRow
                                              key={node.node_id}
                                              onClick={() => goToNode(node.node_id, node.node_name)}
                                              className={cn(
                                                'group cursor-pointer transition-colors',
                                                node.status === 'offline' && 'bg-destructive/5 hover:bg-destructive/10',
                                                isActive && 'bg-primary/5',
                                              )}
                                            >
                                              <TableCell className="whitespace-nowrap px-3 py-2.5 font-medium">
                                                <span className="inline-flex min-w-0 max-w-full items-center gap-1.5">
                                                  <ChevronRight
                                                    size={14}
                                                    className="shrink-0 text-muted-foreground/50 transition-transform group-hover:translate-x-0.5 group-hover:text-foreground"
                                                  />
                                                  <RowToggle onToggle={() => goToNode(node.node_id, node.node_name)}>
                                                    {node.node_name}
                                                  </RowToggle>
                                                  {isActive && (
                                                    <span
                                                      className="size-1.5 shrink-0 rounded-full bg-primary"
                                                      title="Активный узел"
                                                      aria-label="Активный узел"
                                                    />
                                                  )}
                                                </span>
                                              </TableCell>
                                              <TableCell className="whitespace-nowrap px-3 py-2.5">
                                                <NodeStatusBadge status={node.status as NodeStatus} />
                                                {node.error && (
                                                  <p
                                                    className="mt-1 max-w-full truncate text-[11px] text-destructive"
                                                    title={node.error}
                                                  >
                                                    {node.error}
                                                  </p>
                                                )}
                                              </TableCell>
                                              <TableCell className="px-3 py-2.5 text-center">
                                                <HealthScoreBadge score={node.health_score} level={node.health_level} />
                                              </TableCell>
                                              <TableCell className="px-3 py-2.5 text-right font-mono text-xs tabular-nums">
                                                {node.error ? '—' : node.connected_openvpn}
                                              </TableCell>
                                              <TableCell className="px-3 py-2.5 text-right font-mono text-xs tabular-nums">
                                                {node.error ? '—' : node.connected_wireguard}
                                              </TableCell>
                                              {awg2Enabled && (
                                                <TableCell className="px-3 py-2.5 text-right font-mono text-xs tabular-nums">
                                                  {node.error ? '—' : (node.connected_amneziawg2 ?? 0)}
                                                </TableCell>
                                              )}
                                              <TableCell
                                                className={cn(
                                                  'px-3 py-2.5 text-right font-mono text-xs tabular-nums',
                                                  servicesIncomplete && 'text-amber-600 dark:text-amber-400',
                                                )}
                                              >
                                                {node.error ? (
                                                  '—'
                                                ) : (
                                                  <>
                                                    {node.active_services}
                                                    <span className="text-muted-foreground">
                                                      /{node.total_services}
                                                    </span>
                                                  </>
                                                )}
                                              </TableCell>
                                              <TableCell className="px-3 py-2.5">
                                                <ResourceMetricInline
                                                  value={node.cpu_percent}
                                                  label={`CPU ${node.node_name}`}
                                                  barClassName="w-full max-w-[9rem]"
                                                />
                                              </TableCell>
                                              <TableCell className="px-3 py-2.5">
                                                <ResourceMetricInline
                                                  value={node.memory_percent}
                                                  label={`RAM ${node.node_name}`}
                                                  barClassName="w-full max-w-[9rem]"
                                                />
                                              </TableCell>
                                              <TableCell className="whitespace-nowrap px-3 py-2.5 text-right font-mono text-xs tabular-nums">
                                                {node.total_traffic_bytes != null
                                                  ? formatBytes(node.total_traffic_bytes)
                                                  : '—'}
                                              </TableCell>
                                              <TableCell className="whitespace-nowrap px-3 py-2.5 text-right font-mono text-xs tabular-nums">
                                                {node.cidr_routes_count ?? '—'}
                                              </TableCell>
                                            </TableRow>
                                          )
                                        })}
                                      </TableBody>
                                    </Table>
                                  }
                                  mobileClassName="space-y-3"
                                  desktopClassName="w-full overflow-x-auto rounded-md border"
                                />
                              </TabsContent>
                              {hasMultipleNodes && (
                                <TabsContent value="compare" className="mt-0">
                                  <div className="w-full overflow-x-auto rounded-md border">
                                    <Table className="w-full" containerClassName="w-full">
                                      <TableHeader>
                                        <TableRow>
                                          <TableHead className="w-[20%] whitespace-nowrap px-3">Метрика</TableHead>
                                          {sortedNodeSummary.map((node) => (
                                            <TableHead
                                              key={node.node_id}
                                              className="whitespace-nowrap px-3 text-center"
                                            >
                                              <div className="flex flex-col items-center gap-1">
                                                <span className="font-medium">{node.node_name}</span>
                                                <NodeStatusBadge status={node.status as NodeStatus} showLabel={false} />
                                              </div>
                                            </TableHead>
                                          ))}
                                        </TableRow>
                                      </TableHeader>
                                      <TableBody>
                                        {compareMetricRows.map((metric) => (
                                          <TableRow key={metric.key}>
                                            <TableCell className="px-3 py-2.5 text-xs font-medium text-muted-foreground">
                                              {metric.label}
                                            </TableCell>
                                            {sortedNodeSummary.map((node) => (
                                              <TableCell
                                                key={`${metric.key}-${node.node_id}`}
                                                className="px-3 py-2.5 text-center"
                                              >
                                                {metric.key === 'status' ? (
                                                  <NodeStatusBadge status={node.status as NodeStatus} />
                                                ) : metric.key === 'vpn' ? (
                                                  <span className="font-mono text-xs">
                                                    {node.error
                                                      ? '—'
                                                      : awg2Enabled
                                                        ? `${node.connected_openvpn} / ${node.connected_wireguard} / ${node.connected_amneziawg2 ?? 0}`
                                                        : `${node.connected_openvpn} / ${node.connected_wireguard}`}
                                                  </span>
                                                ) : metric.key === 'services' ? (
                                                  <span className="font-mono text-xs">
                                                    {node.error
                                                      ? '—'
                                                      : `${node.active_services}/${node.total_services}`}
                                                  </span>
                                                ) : metric.key === 'cpu' ? (
                                                  <div className="mx-auto max-w-[12rem]">
                                                    <ResourceMetricInline
                                                      value={node.cpu_percent}
                                                      label={`CPU ${node.node_name}`}
                                                      barClassName="w-full"
                                                      className="justify-center"
                                                    />
                                                  </div>
                                                ) : metric.key === 'ram' ? (
                                                  <div className="mx-auto max-w-[12rem]">
                                                    <ResourceMetricInline
                                                      value={node.memory_percent}
                                                      label={`RAM ${node.node_name}`}
                                                      barClassName="w-full"
                                                      className="justify-center"
                                                    />
                                                  </div>
                                                ) : metric.key === 'traffic' ? (
                                                  <span className="font-mono text-xs">
                                                    {node.total_traffic_bytes != null
                                                      ? formatBytes(node.total_traffic_bytes)
                                                      : '—'}
                                                  </span>
                                                ) : (
                                                  <span className="font-mono text-xs">
                                                    {node.cidr_routes_count ?? '—'}
                                                  </span>
                                                )}
                                              </TableCell>
                                            ))}
                                          </TableRow>
                                        ))}
                                      </TableBody>
                                    </Table>
                                  </div>
                                </TabsContent>
                              )}
                            </Tabs>
                          </div>
                        </details>
                      )}
                      <div className={cn('watch-kpis', !awg2Enabled && 'watch-kpis-four')}>
                        <SummaryCard
                          label="OpenVPN онлайн"
                          value={String(
                            isFederated
                              ? (data.total_connected_openvpn ?? openvpnClients.length)
                              : openvpnClients.length,
                          )}
                          icon={Wifi}
                          accent="text-[#EA7E20]"
                          sub="активных сессий"
                        />
                        <SummaryCard
                          label={`${protocolLabel('wireguard')} онлайн`}
                          value={String(isFederated ? (data.total_connected_wireguard ?? wgActive) : wgActive)}
                          icon={Radio}
                          accent="text-[#D14343]"
                          sub={`из ${wireguardPeers.length} пиров`}
                        />
                        {awg2Enabled && (
                          <SummaryCard
                            label={`${protocolLabel('amneziawg2')} онлайн`}
                            value={String(isFederated ? (data.total_connected_amneziawg2 ?? awg2Active) : awg2Active)}
                            icon={Radio}
                            accent="text-[#4F7FBF]"
                            sub={`из ${amneziawg2Peers.length} пиров`}
                          />
                        )}
                        <SummaryCard
                          label="Всего подключено"
                          value={String(totalConnections)}
                          icon={Users}
                          sub={
                            awg2Enabled
                              ? `${protocolLabel('openvpn')} ${openvpnClients.length} · ${protocolLabel('wireguard')} ${wgActive} · ${protocolLabel('amneziawg2')} ${awg2Active}`
                              : `${protocolLabel('openvpn')} ${openvpnClients.length} · ${protocolLabel('wireguard')} ${wgActive}`
                          }
                        />
                        <SummaryCard
                          label="Трафик сессий"
                          value={formatBytes(totalTraffic(data))}
                          icon={Activity}
                          sub={`${TRAFFIC_UP} ${formatBytes(
                            openvpnClients.reduce((s, c) => s + c.bytes_received, 0) +
                              wireguardPeers.reduce((s, p) => s + p.transfer_rx, 0) +
                              amneziawg2Peers.reduce((s, p) => s + p.transfer_rx, 0),
                          )} · ${TRAFFIC_DOWN} ${formatBytes(
                            openvpnClients.reduce((s, c) => s + c.bytes_sent, 0) +
                              wireguardPeers.reduce((s, p) => s + p.transfer_tx, 0) +
                              amneziawg2Peers.reduce((s, p) => s + p.transfer_tx, 0),
                          )}`}
                        />
                      </div>

                      {/* На телефоне первым нужен список «кто подключён», графики — после него. */}
                      <div className="order-last min-w-0 space-y-4 lg:order-none">
                        <Suspense fallback={<ChartFallback />}>
                          <MonitoringCharts
                            data={data}
                            serverHistory={connectionHistory?.points}
                            serverGaps={connectionHistory?.gaps}
                            historyPeriod={connectionHistoryPeriod}
                            onHistoryPeriodChange={setConnectionHistoryPeriod}
                            historyLoading={connectionHistoryLoading}
                            historyError={connectionHistoryError}
                          />
                        </Suspense>
                        {hasFilteredClients && (
                          <Suspense fallback={<ChartFallback />}>
                            <MonitoringGeoSummary
                              openvpnClients={visibleOpenVpn}
                              wireguardPeers={visibleWireGuardList}
                              showOpenVpn={showOpenVpn}
                              showWireGuard={showWireGuard}
                              isWireGuardOnline={isWireGuardOnline}
                              onlineOnly={onlineOnly}
                              amneziawg2Peers={visibleAmneziaWg2List}
                              showAmneziaWg2={showAmneziaWg2}
                            />
                          </Suspense>
                        )}
                      </div>
                    </>
                  )}

                  {tab === 'connections' ? (
                    <Card className="watch-clients">
                      <CardHeader className="watch-client-head">
                        <div className="shrink-0">
                          <CardTitle className="flex items-center gap-2 text-base">
                            <Users size={18} />
                            VPN-клиенты
                          </CardTitle>
                          <CardDescription>
                            {!hasSourceConnections
                              ? 'Нет активных подключений'
                              : connectionsView === 'users'
                                ? `${connectionUserGroups.length} пользователей · ${onlineUserGroupsCount} онлайн · ${connectionRows.length} подключений`
                                : onlineOnly
                                  ? `${connectionRows.length} онлайн${filteredTotalCount > connectionRows.length ? ` из ${filteredTotalCount}` : ''}`
                                  : `${connectionRows.length} из ${filteredTotalCount} записей`}
                          </CardDescription>
                        </div>
                        <div className="flex w-full flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center lg:w-auto lg:justify-end">
                          <ViewModeToggle
                            value={connectionsView}
                            onChange={setConnectionsView}
                            ariaLabel="Группировка VPN-подключений"
                            options={[
                              { value: 'configs', label: 'Конфиги', icon: Server },
                              { value: 'users', label: 'Абоненты', icon: Users },
                            ]}
                          />
                          <div className="relative w-full sm:w-56">
                            <Search
                              size={14}
                              className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground"
                            />
                            <Input
                              value={search}
                              onChange={(e) => setSearch(e.target.value)}
                              placeholder="Поиск: имя, IP, город"
                              className="h-9 pl-9 text-xs"
                            />
                          </div>
                          <Select value={protocolFilter} onValueChange={(v) => setProtocolFilter(v as ProtocolFilter)}>
                            <SelectTrigger aria-label="Протокол" className="h-9 w-full text-xs sm:w-40">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="all">Все протоколы</SelectItem>
                              <SelectItem value="openvpn">{protocolLabel('openvpn')}</SelectItem>
                              <SelectItem value="wireguard">{protocolLabel('wireguard')}</SelectItem>
                              {awg2Enabled && <SelectItem value="amneziawg2">{protocolLabel('amneziawg2')}</SelectItem>}
                            </SelectContent>
                          </Select>
                          <div className="flex h-9 shrink-0 items-center gap-2">
                            <Switch id="monitoring-online-only" checked={onlineOnly} onCheckedChange={setOnlineOnly} />
                            <Label htmlFor="monitoring-online-only" className="text-xs text-muted-foreground">
                              Только онлайн
                            </Label>
                          </div>
                        </div>
                      </CardHeader>
                      <CardContent className="space-y-4">
                        <details
                          className="watch-more"
                          open={!!(filterNode || filterCity || filterIsp || minDuration !== 'any')}
                        >
                          <summary>Фильтры и сортировка</summary>
                          <NocConnectionFilters
                            className="watch-filters"
                            showNodeFilter={isFederated}
                            filterNode={filterNode}
                            filterCity={filterCity}
                            filterIsp={filterIsp}
                            minDuration={minDuration}
                            sortKey={sortKey}
                            sortDir={sortDir}
                            nodeOptions={nodeFilterOptions}
                            cityOptions={cityFilterOptions}
                            ispOptions={ispFilterOptions}
                            onFilterNode={setFilterNode}
                            onFilterCity={setFilterCity}
                            onFilterIsp={setFilterIsp}
                            onMinDuration={setMinDuration}
                            onSortKey={(key) => {
                              setSortKey(key)
                              setSortDir(key === 'client' ? 'asc' : 'desc')
                            }}
                            onSortDirChange={setSortDir}
                          />
                        </details>
                        {(search ||
                          filterNode ||
                          filterCity ||
                          filterIsp ||
                          minDuration !== 'any' ||
                          protocolFilter !== 'all') && (
                          <button
                            className="watch-clear"
                            onClick={() => {
                              setSearch('')
                              setProtocolFilter('all')
                              setFilterCity('')
                              setFilterNode('')
                              setFilterIsp('')
                              setMinDuration('any')
                            }}
                          >
                            Сбросить фильтры ×
                          </button>
                        )}
                        {!hasSourceConnections ? (
                          <EmptyState
                            icon={WifiOff}
                            title="Нет подключённых клиентов"
                            description="Активные VPN-сессии появятся здесь после подключения пользователей"
                            className="py-8"
                          />
                        ) : !hasFilteredClients ? (
                          <EmptyState
                            icon={Search}
                            title="Нет совпадений"
                            description={
                              onlineOnly && filteredTotalCount > 0
                                ? 'Снимите фильтр «Только онлайн» или измените поисковый запрос'
                                : 'Измените поисковый запрос или сбросьте фильтр протокола'
                            }
                            className="py-8"
                          />
                        ) : connectionRows.length === 0 ? (
                          <EmptyState
                            icon={Search}
                            title="Нет совпадений"
                            description="Измените фильтры узла, города, провайдера или длительности"
                            className="py-8"
                          />
                        ) : connectionsView === 'users' ? (
                          <MonitoringUsersList
                            rows={connectionRows}
                            showNodeColumn={showNodeColumn}
                            sortKey={sortKey}
                            sortDir={sortDir}
                            onSortChange={(key, dir) => {
                              setSortKey(key)
                              setSortDir(dir)
                            }}
                            onDisconnectOpenVpn={haReplicaReadonly ? undefined : handleDisconnectOpenVpn}
                            onDisconnectDevice={haReplicaReadonly ? undefined : handleDisconnectDevice}
                          />
                        ) : (
                          <MonitoringConnectionsList
                            rows={connectionRows}
                            showNodeColumn={showNodeColumn}
                            sortKey={sortKey}
                            sortDir={sortDir}
                            onSortChange={(key, dir) => {
                              setSortKey(key)
                              setSortDir(dir)
                            }}
                            onDisconnectOpenVpn={haReplicaReadonly ? undefined : handleDisconnectOpenVpn}
                            onDisconnectDevice={haReplicaReadonly ? undefined : handleDisconnectDevice}
                          />
                        )}
                      </CardContent>
                    </Card>
                  ) : (
                    <Card>
                      <CardHeader>
                        <CardTitle className="flex items-center gap-2 text-base">
                          <Server size={18} />
                          {isFederated ? 'Службы по узлам' : 'Матрица служб'}
                        </CardTitle>
                        <CardDescription>
                          {!servicesFresh
                            ? 'Нет свежих данных. Обновите снимок для проверки служб.'
                            : isFederated
                            ? 'Выберите узел для подробной проверки'
                            : servicesMatch && totalServices
                              ? `Работают ${activeServices} из ${totalServices} служб`
                              : 'Статус служб неизвестен'}
                          {!isFederated && data?.server_ip && <> · IP {data.server_ip}</>}
                        </CardDescription>
                      </CardHeader>
                      <CardContent>
                        {!servicesFresh || (!isFederated && !servicesMatch) ? (
                          <p role="status">Актуальное состояние служб не подтверждено. Перезапуск недоступен.</p>
                        ) : isFederated ? (
                          (data.nodes_summary?.length ?? 0) === 0 ? (
                            <EmptyState
                              icon={Server}
                              title="Нет данных по узлам"
                              description="Список узлов появится после успешного опроса"
                              className="py-8"
                            />
                          ) : (
                            <div className="watch-services">
                              {sortedNodeSummary.map((n) => (
                                <button key={n.node_id} onClick={() => goToNode(n.node_id, n.node_name)}>
                                  <strong>{n.node_name} ↗</strong>
                                  <small>{n.server_ip}</small>
                                  <div>
                                    <NodeStatusBadge status={n.status as NodeStatus} />{' '}
                                    {n.error || (n.status !== 'online' ? 'Нет свежих данных' :
                                      (n.total_services > 0
                                        ? `Работают ${n.active_services} из ${n.total_services}`
                                        : 'Нет данных о службах'))}
                                  </div>
                                  {n.total_services > 0 && !n.error && n.status === 'online' && (
                                    <p>
                                      Не подтверждена работа
                                      <span data-ok={n.active_services === n.total_services}>
                                        {n.total_services - n.active_services}
                                      </span>
                                    </p>
                                  )}
                                </button>
                              ))}
                            </div>
                          )
                        ) : !activeNode || totalServices === 0 ? (
                          <EmptyState
                            icon={Server}
                            title={service ? 'Служба отсутствует в снимке' : 'Нет данных о службах'}
                            description="Проверьте настройки узла и повторите опрос."
                            className="py-8"
                          />
                        ) : (
                          <ServiceMatrix
                            allowLogs={actionLogsEnabled}
                            services={serviceRows}
                            nodeId={activeNode.id}
                            restartable={restartTarget.current?.names ?? []}
                            onRestart={handleRestartService}
                            restartingName={restartingService}
                          />
                        )}
                      </CardContent>
                    </Card>
                  )}
                </>
              )
            )}
            </>}
          </TabsContent>
        )}

        {availableTabs.includes('traffic') && (
          <TabsContent value="traffic" className="space-y-4">
            <Suspense fallback={<Spinner label="Загрузка статистики трафика..." className="py-16" />}>
              <TrafficPage key={location.search} />
            </Suspense>
          </TabsContent>
        )}

        {availableTabs.includes('resources') && (
          <TabsContent value="resources" className="space-y-4">
            {resourceChipOptions.length > 1 && (
              <ChipSegments
                ariaLabel="Область ресурсов"
                value={resourceScope}
                onChange={setResourceScope}
                options={resourceChipOptions}
              />
            )}
            {resourceScope === 'node' && (
              <>
                <details className="watch-source">
                  <summary>Источник · {activeNode?.name} · VPN-узел</summary>
                  <SettingsAlert variant="info" title="Ресурсы VPN-узла, не панели">
                    История CPU/RAM/диска относится к серверу AntiZapret (VPN, маршрутизация, службы), с которого
                    собираются данные. Снимки пишет панель с активного узла{' '}
                    <strong>{activeNode?.name ?? data?.node_name ?? '—'}</strong> каждые ~60 с. Текущие значения — на
                    вкладке «Хост».
                  </SettingsAlert>
                </details>
                <Suspense fallback={<ChartFallback />}>
                  <ResourceHistoryCharts
                    data={resourceHistory}
                    loading={resourceLoading}
                    period={resourcePeriod}
                    onPeriodChange={setResourcePeriod}
                    error={resourceError}
                    onRetry={() => void loadResourceHistory(resourcePeriod)}
                  />
                </Suspense>
              </>
            )}
            {resourceScope === 'panel' && (
              <Suspense fallback={<ChartFallback />}>
                <PanelResourceHistoryCharts period={panelResourcePeriod} onPeriodChange={setPanelResourcePeriod} />
              </Suspense>
            )}
            {resourceScope === 'host' && (
              <Suspense fallback={<Spinner label="Загрузка метрик сервера..." className="py-16" />}>
                <ServerMonitorPage />
              </Suspense>
            )}
          </TabsContent>
        )}

        {availableTabs.includes('logs') && (
          <TabsContent value="logs" className="space-y-4">
            <Suspense fallback={<Spinner label="Загрузка журналов..." className="py-16" />}>
              <LogsPage key={location.search} />
            </Suspense>
          </TabsContent>
        )}
      </Tabs>
    </div>
  )
}
