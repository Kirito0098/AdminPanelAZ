import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Activity,
  ArrowDownToLine,
  ArrowUpFromLine,
  Clock,
  Cpu,
  Gauge,
  HardDrive,
  Loader2,
  MemoryStick,
  Network,
  RefreshCw,
  Server,
  Wifi,
  WifiOff,
} from 'lucide-react'
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { ChartResponsive } from '@/components/monitoring/ChartResponsive'
import { MONITORING_LEGEND_LABEL_STYLE } from '@/components/monitoring/monitoringChartTheme'
import ResourceHistoryCharts from '@/components/monitoring/ResourceHistoryCharts'
import PageSectionHeader from '@/components/shared/PageSectionHeader'
import { DOCS } from '@/lib/docsUrls'
import { Navigate } from 'react-router-dom'
import {
  ApiError,
  getBandwidthChart,
  getResourceHistory,
  getServerInterfaces,
  getServerMetrics,
  getStreamTicket,
} from '@/api/client'
import { NodeBadge } from '@/components/NodeSelector'
import SettingsAlert from '@/components/settings/SettingsAlert'
import EmptyState from '@/components/ui/EmptyState'
import Spinner from '@/components/ui/Spinner'
import { InlineProgressBar } from '@/components/ui/ProgressBar'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useAuth } from '@/context/AuthContext'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { useLatestRequest } from '@/hooks/useLatestRequest'
import { useNotifications } from '@/context/NotificationContext'
import { useProgress } from '@/context/ProgressContext'
import { PercentBar } from '@/components/ui/percent-bar'
import { formatDate, formatDateTime, formatTime } from '@/lib/datetime'
import { formatBytes } from '@/lib/trafficFormat'
import { cn } from '@/lib/utils'
import type { BandwidthChart, ResourceHistory, ServerMetrics } from '@/types'

import { buildServerMonitorWsUrl } from '@/lib/serverMonitorWs'

// RX/TX — нейтральная пара bandwidth, не цвета протоколов.
const CHART_RX = '#5D8AA8'
const CHART_TX = '#8A94A6'

const RANGE_LABELS: Record<'1d' | '7d' | '30d', string> = {
  '1d': '1 день',
  '7d': '7 дней',
  '30d': '30 дней',
}

const GROUP_LABELS: Record<string, string> = {
  main: 'Основной интернет',
  vpn: 'VPN',
  antizapret: 'AntiZapret',
  openvpn: 'OpenVPN',
  wireguard: 'WG/AWG 1.5',
}

function interfaceTransport(name: string): 'UDP' | 'TCP' | null {
  const lowered = name.toLowerCase()
  if (lowered.endsWith('-udp')) return 'UDP'
  if (lowered.endsWith('-tcp')) return 'TCP'
  return null
}

function interfaceScope(name: string): 'VPN' | 'AntiZapret' | null {
  const lowered = name.toLowerCase()
  if (lowered.includes('antizapret')) return 'AntiZapret'
  if (/(^|[-_])vpn([-_]|$)|wg|wireguard|awg|amnezia/.test(lowered)) return 'VPN'
  return null
}

function inferInterfaceProtocol(
  name: string,
  groups: Record<string, string[]> | undefined,
): 'openvpn' | 'wireguard' | null {
  const inOpenVpn = groups?.openvpn?.includes(name) ?? false
  const inWireguard = groups?.wireguard?.includes(name) ?? false
  if (inOpenVpn && !inWireguard) return 'openvpn'
  if (inWireguard && !inOpenVpn) return 'wireguard'
  if (inOpenVpn && inWireguard) {
    return interfaceTransport(name) ? 'openvpn' : 'wireguard'
  }

  const transport = interfaceTransport(name)
  if (transport) return 'openvpn'

  const lowered = name.toLowerCase()
  if (lowered === 'vpn' || lowered === 'antizapret') return 'wireguard'
  if (lowered.includes('antizapret') || lowered.includes('vpn')) return 'wireguard'
  return null
}

function formatInterfaceLabel(
  name: string,
  primaryInterface?: string | null,
  groups?: Record<string, string[]>,
) {
  if (primaryInterface && name === primaryInterface) {
    return `${name} · основной интернет`
  }

  const scope = interfaceScope(name)
  const protocol = inferInterfaceProtocol(name, groups)
  const transport = interfaceTransport(name)

  if (scope && protocol === 'openvpn') {
    const proto = transport ? `OpenVPN (${transport})` : 'OpenVPN'
    return `${scope} · ${proto} (${name})`
  }
  if (scope && protocol === 'wireguard') {
    return `${scope} · WG/AWG 1.5 (${name})`
  }
  if (protocol === 'openvpn') {
    const proto = transport ? `OpenVPN (${transport})` : 'OpenVPN'
    return `${proto} (${name})`
  }
  if (protocol === 'wireguard') {
    return `WG/AWG 1.5 (${name})`
  }
  return name
}

function getUsageBarColor(percent: number) {
  if (percent >= 80) return 'fill-destructive'
  if (percent >= 60) return 'fill-amber-500'
  return 'fill-emerald-500'
}

function getUsageTextColor(percent: number) {
  if (percent >= 80) return 'text-destructive'
  if (percent >= 60) return 'text-amber-500'
  return 'text-emerald-500'
}

function formatSize(bytes: number) {
  return formatBytes(bytes)
}

function getInterfaceGroups(
  iface: string,
  groups: Record<string, string[]> | undefined,
): string[] {
  if (!groups) return []
  return Object.entries(groups)
    .filter(([, list]) => list.includes(iface))
    .map(([key]) => GROUP_LABELS[key] ?? key)
}

type ResourceGaugeProps = {
  label: string
  value: number
  icon: typeof Cpu
  sub?: string
}

function ResourceGauge({ label, value, icon: Icon, sub }: ResourceGaugeProps) {
  const clamped = Math.min(Math.max(value, 0), 100)
  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2">
            <div className="rounded-md bg-muted p-2 text-muted-foreground">
              <Icon size={16} />
            </div>
            <div>
              <p className="text-sm font-medium">{label}</p>
              {sub && <p className="text-xs text-muted-foreground">{sub}</p>}
            </div>
          </div>
          <span className={cn('mono text-2xl font-bold tabular-nums', getUsageTextColor(clamped))}>
            {Number.isFinite(value) ? `${Math.round(value)}%` : '—'}
          </span>
        </div>
        <PercentBar
          value={clamped}
          className="h-2 transition-all duration-500"
          barClassName={getUsageBarColor(clamped)}
        />
      </CardContent>
    </Card>
  )
}

type LiveMetricProps = {
  label: string
  value: string
  icon: typeof Network
  direction: 'rx' | 'tx'
}

function LiveMetricCard({ label, value, icon: Icon, direction }: LiveMetricProps) {
  const accent = direction === 'rx' ? 'text-primary' : 'text-amber-500'
  const DirectionIcon = direction === 'rx' ? ArrowDownToLine : ArrowUpFromLine
  return (
    <Card>
      <CardContent className="p-4">
        <div className="flex items-start justify-between">
          <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</span>
          <div className={cn('rounded-md bg-muted p-2', accent)}>
            <Icon size={16} />
          </div>
        </div>
        <div className="mt-2 flex items-center gap-2">
          <DirectionIcon size={16} className={cn('shrink-0', accent)} />
          <span className="mono text-2xl font-bold tracking-tight tabular-nums">{value}</span>
        </div>
      </CardContent>
    </Card>
  )
}

type ServerMonitorPageProps = {
  /** Внутри «Наблюдения» (чип «Хост»): без своего заголовка, права проверяет родитель. */
  embedded?: boolean
}

type LiveHostSnapshot = {
  diskPercent: number | null
  memoryUsed: number | null
  memoryTotal: number | null
  loadAverage: Record<string, number> | null
  uptime: string | null
  timestamp: string | null
}

export default function ServerMonitorPage({ embedded = false }: ServerMonitorPageProps) {
  const { user } = useAuth()
  const canLoad = embedded || user?.role === 'admin'
  const { activeNode, loading: nodeLoading } = useNode()
  const { isEnabled } = useFeatureModules()
  const resourceCollectionEnabled = isEnabled('resource_monitor') && isEnabled('resource_metrics')
  const activeNodeId = activeNode?.id ?? null
  const { error: notifyError, success, warning } = useNotifications()
  const { startGlobal, doneGlobal, withInline } = useProgress()
  const [metrics, setMetrics] = useState<ServerMetrics | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [liveCpu, setLiveCpu] = useState<number | null>(null)
  const [liveRam, setLiveRam] = useState<number | null>(null)
  const [liveBw, setLiveBw] = useState<{ rx: number; tx: number } | null>(null)
  const [liveHost, setLiveHost] = useState<LiveHostSnapshot | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [bwLoading, setBwLoading] = useState(false)
  const [wsConnected, setWsConnected] = useState(false)
  const [wsError, setWsError] = useState<string | null>(null)
  const [iface, setIface] = useState('')
  const [ifaces, setIfaces] = useState<string[]>([])
  const [primaryInterface, setPrimaryInterface] = useState<string | null>(null)
  const [interfaceGroups, setInterfaceGroups] = useState<Record<string, string[]>>({})
  const [range, setRange] = useState<'1d' | '7d' | '30d'>('1d')
  const [resourceHistory, setResourceHistory] = useState<ResourceHistory | null>(null)
  const [resourceHistoryKey, setResourceHistoryKey] = useState<string | null>(null)
  const [resourceError, setResourceError] = useState<{ key: string; message: string } | null>(null)
  const [resourceLoading, setResourceLoading] = useState(false)
  const [resourcePeriod, setResourcePeriod] = useState<'1d' | '7d' | '30d'>('1d')
  const [bwChart, setBwChart] = useState<BandwidthChart | null>(null)
  const [bwChartKey, setBwChartKey] = useState<string | null>(null)
  const [bwError, setBwError] = useState<{ key: string; message: string } | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  // Ответы, начатые для прежнего узла/интерфейса/периода, к текущему экрану не относятся.
  const nodeRequests = useLatestRequest(activeNodeId)
  const bwRequests = useLatestRequest(`${activeNodeId}|${iface}|${range}`)
  const historyRequests = useLatestRequest(`${activeNodeId}|${resourcePeriod}`)

  const loadMetrics = useCallback(async () => {
    const isCurrent = nodeRequests.begin()
    try {
      const [m, ifData] = await Promise.all([getServerMetrics(), getServerInterfaces()])
      if (!isCurrent()) return true
      setMetrics(m)
      setLoadError(null)
      const list = ifData.interfaces || []
      setIfaces(list)
      setInterfaceGroups(ifData.groups || {})
      setPrimaryInterface(ifData.primary_interface ?? null)
      setIface((current) => {
        const preferred = ifData.primary_interface
        if (preferred && list.includes(preferred)) return preferred
        if (list.length && (!current || !list.includes(current))) return list[0]
        return current || list[0] || ''
      })
      return true
    } catch (err) {
      if (isCurrent()) {
        const message = err instanceof ApiError ? err.message : 'Ошибка загрузки метрик'
        setLoadError(message)
        notifyError(message)
      }
      return false
    }
  }, [notifyError, nodeRequests])

  const loadBandwidth = useCallback(
    async (targetIface: string, targetRange: '1d' | '7d' | '30d') => {
      if (!targetIface) return true
      const isCurrent = bwRequests.begin()
      const key = `${activeNodeId}|${targetIface}|${targetRange}`
      setBwLoading(true)
      try {
        const chart = await getBandwidthChart(targetIface, targetRange)
        if (isCurrent()) {
          setBwChart(chart)
          setBwChartKey(key)
          setBwError(null)
        }
        return true
      } catch (err) {
        if (isCurrent()) {
          const message = err instanceof ApiError ? err.message : 'Ошибка vnStat'
          setBwChart(null)
          setBwChartKey(key)
          setBwError({ key, message })
          notifyError(message)
        }
        return false
      } finally {
        if (isCurrent()) setBwLoading(false)
      }
    },
    [activeNodeId, notifyError, bwRequests],
  )

  const loadResourceHistory = useCallback(
    async (period: '1d' | '7d' | '30d') => {
      const isCurrent = historyRequests.begin()
      const key = `${activeNodeId}|${period}`
      setResourceLoading(true)
      try {
        const hist = await getResourceHistory(period)
        if (isCurrent()) {
          setResourceHistory(hist)
          setResourceHistoryKey(key)
          setResourceError(null)
        }
        return true
      } catch (err) {
        if (isCurrent()) {
          const message = err instanceof ApiError ? err.message : 'Ошибка загрузки истории ресурсов'
          setResourceHistory(null)
          setResourceHistoryKey(key)
          setResourceError({ key, message })
          notifyError(message)
        }
        return false
      } finally {
        if (isCurrent()) setResourceLoading(false)
      }
    },
    [activeNodeId, notifyError, historyRequests],
  )

  const stateNodeIdRef = useRef(activeNodeId)
  // Смена активного узла: метрики, график и история прежнего узла к новому не относятся.
  useEffect(() => {
    if (stateNodeIdRef.current === activeNodeId) return
    stateNodeIdRef.current = activeNodeId
    setMetrics(null)
    setBwChart(null)
    setBwChartKey(null)
    setBwError(null)
    setResourceHistory(null)
    setResourceHistoryKey(null)
    setResourceError(null)
    setLiveCpu(null)
    setLiveRam(null)
    setLiveBw(null)
    setLiveHost(null)
    setWsError(null)
    setLoadError(null)
    setLoading(true)
  }, [activeNodeId])

  useEffect(() => {
    if (!canLoad || nodeLoading) return
    startGlobal()
    const startedForNode = activeNodeId
    loadMetrics()
      .finally(() => {
        // Догоняющий ответ прежнего узла не должен гасить загрузку нового.
        if (stateNodeIdRef.current === startedForNode) setLoading(false)
        // Счётчик прогресса парный к startGlobal: снимать всегда.
        doneGlobal()
      })
  }, [canLoad, nodeLoading, loadMetrics, activeNodeId, startGlobal, doneGlobal])

  useEffect(() => {
    if (!canLoad || !iface) return
    loadBandwidth(iface, range)
  }, [canLoad, iface, range, loadBandwidth, activeNodeId])

  useEffect(() => {
    if (!canLoad || nodeLoading) return
    loadResourceHistory(resourcePeriod)
  }, [canLoad, nodeLoading, loadResourceHistory, resourcePeriod, activeNodeId])

  useEffect(() => {
    setLiveCpu(null)
    setLiveRam(null)
    setLiveBw(null)
    setLiveHost(null)
    setWsError(null)
    setWsConnected(false)
    if (!canLoad || !iface) return

    let ws: WebSocket | null = null
    let attempt = 0
    let reconnectTimer: number | null = null
    let disposed = false
    let lastNotified: string | null = null

    const reportError = (message: string) => {
      setWsError(message)
      if (lastNotified !== message) {
        lastNotified = message
        notifyError(message)
      }
    }

    const clearReconnect = () => {
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer)
        reconnectTimer = null
      }
    }

    const closeSocket = () => {
      const current = ws
      ws = null
      wsRef.current = null
      if (current) {
        current.onclose = null
        current.onerror = null
        current.close()
      }
    }

    const scheduleReconnect = () => {
      if (disposed || (typeof document !== 'undefined' && document.hidden)) return
      clearReconnect()
      const delay = Math.min(30_000, 1_000 * 2 ** Math.min(5, Math.max(0, attempt - 1)))
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null
        void connect()
      }, delay)
    }

    const connect = async () => {
      clearReconnect()
      closeSocket()
      if (disposed) return
      attempt += 1
      const current = attempt
      let ticket: string
      try {
        ticket = await getStreamTicket('server_monitor')
      } catch (err) {
        if (disposed || current !== attempt) return
        reportError(err instanceof ApiError ? err.message : 'Не удалось подключиться к потоку метрик')
        scheduleReconnect()
        return
      }
      if (disposed || current !== attempt) return
      const socket = new WebSocket(buildServerMonitorWsUrl({ ticket, iface }))
      ws = socket
      wsRef.current = socket

      socket.onopen = () => {
        attempt = 0
        setWsConnected(true)
      }
      socket.onclose = () => {
        setWsConnected(false)
        if (ws === socket) {
          ws = null
          wsRef.current = null
        }
        scheduleReconnect()
      }
      socket.onerror = () => setWsConnected(false)
      socket.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data)
          if (typeof data.error === 'string' && data.error) {
            setLiveCpu(null)
            setLiveRam(null)
            setLiveBw(null)
            setLiveHost(null)
            reportError(data.error)
            return
          }
          if (typeof data.cpu_percent === 'number') setLiveCpu(data.cpu_percent)
          if (typeof data.memory_percent === 'number') setLiveRam(data.memory_percent)
          if (data.bandwidth) {
            setLiveBw({ rx: data.bandwidth.rx_mbps_latest, tx: data.bandwidth.tx_mbps_latest })
          } else {
            setLiveBw(null)
          }
          const hasHostFields =
            typeof data.disk_percent === 'number' ||
            typeof data.memory_used === 'number' ||
            typeof data.memory_total === 'number' ||
            (data.load_average && typeof data.load_average === 'object') ||
            typeof data.uptime === 'string' ||
            typeof data.timestamp === 'string'
          if (hasHostFields) {
            setLiveHost((prev) => ({
              diskPercent: typeof data.disk_percent === 'number' ? data.disk_percent : (prev?.diskPercent ?? null),
              memoryUsed: typeof data.memory_used === 'number' ? data.memory_used : (prev?.memoryUsed ?? null),
              memoryTotal: typeof data.memory_total === 'number' ? data.memory_total : (prev?.memoryTotal ?? null),
              loadAverage:
                data.load_average && typeof data.load_average === 'object'
                  ? data.load_average
                  : (prev?.loadAverage ?? null),
              uptime: typeof data.uptime === 'string' ? data.uptime : (prev?.uptime ?? null),
              timestamp: typeof data.timestamp === 'string' ? data.timestamp : (prev?.timestamp ?? null),
            }))
          }
          setWsError(null)
          lastNotified = null
        } catch {
          reportError('Некорректный ответ потока метрик сервера')
        }
      }
    }

    const onVisibility = () => {
      if (document.hidden) {
        closeSocket()
        clearReconnect()
        setWsConnected(false)
        return
      }
      void connect()
    }

    if (typeof document === 'undefined' || !document.hidden) {
      void connect()
    }
    document.addEventListener('visibilitychange', onVisibility)

    return () => {
      disposed = true
      clearReconnect()
      closeSocket()
      setWsConnected(false)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [canLoad, iface, activeNode?.id, notifyError])

  const handleRefresh = async () => {
    setRefreshing(true)
    try {
      let allOk = true
      await withInline(async () => {
        const metricsOk = await loadMetrics()
        const bwOk = await loadBandwidth(iface, range)
        const historyOk = await loadResourceHistory(resourcePeriod)
        allOk = metricsOk && bwOk && historyOk
      }, 'Обновление метрик сервера...')
      if (allOk) success('Метрики сервера обновлены')
      else warning('Часть данных сервера обновить не удалось')
    } finally {
      setRefreshing(false)
    }
  }

  if (!embedded && user?.role !== 'admin') {
    return <Navigate to="/" replace />
  }

  if (loading) {
    return <Spinner label="Загрузка метрик сервера..." className={embedded ? 'py-8' : 'py-16'} />
  }

  const nodeOffline = activeNode?.status === 'offline'
  const nodeUnknown = activeNode?.status === 'unknown'
  const metricsUnavailable = !metrics && liveCpu === null && liveRam === null

  const cpu = liveCpu ?? metrics?.cpu_percent ?? 0
  const ram = liveRam ?? metrics?.memory_percent ?? 0
  const disk = liveHost?.diskPercent ?? metrics?.disk_percent ?? 0
  const memoryUsed = liveHost?.memoryUsed ?? metrics?.memory_used ?? null
  const memoryTotal = liveHost?.memoryTotal ?? metrics?.memory_total ?? null
  const ramSub =
    memoryUsed !== null && memoryTotal !== null
      ? `${formatSize(memoryUsed)} / ${formatSize(memoryTotal)}`
      : undefined
  const loadAverage = liveHost?.loadAverage ?? metrics?.load_average
  const uptime = liveHost?.uptime ?? metrics?.uptime
  const snapshotTimestamp = liveHost?.timestamp ?? metrics?.timestamp

  const bwKey = `${activeNodeId}|${iface}|${range}`
  const activeBwChart = bwChartKey === bwKey ? bwChart : null
  const activeBwError = bwError?.key === bwKey ? bwError.message : null
  const chartData =
    activeBwChart?.labels?.flatMap((label, i) => {
      const timestamp = activeBwChart.timestamps?.[i] ?? ''
      if (!label && !timestamp) return []
      return [
        {
          label: timestamp
            ? range === '1d'
              ? formatTime(timestamp, { hour: '2-digit', minute: '2-digit' })
              : formatDate(timestamp, { day: '2-digit', month: '2-digit' })
            : label,
          rx: activeBwChart.rx_mbps[i] ?? 0,
          tx: activeBwChart.tx_mbps[i] ?? 0,
        },
      ]
    }) ?? []
  const bandwidthAxisCaption =
    activeBwChart?.timestamps?.length && activeBwChart.time_base === 'node_local'
      ? `Ось: пояс профиля · данные vnStat собраны в TZ узла (${activeBwChart.node_timezone ?? 'UTC'})`
      : activeBwChart
        ? 'Ось: локальное время узла (TZ неизвестен)'
        : null

  const resourceKey = `${activeNodeId}|${resourcePeriod}`
  const activeResourceHistory = resourceHistoryKey === resourceKey ? resourceHistory : null
  const activeResourceError = resourceError?.key === resourceKey ? resourceError.message : null

  const interfaceList = ifaces.length ? ifaces : iface ? [iface] : []
  const selectedGroups = getInterfaceGroups(iface, interfaceGroups)
  const wsBadge = wsConnected ? (
    <Badge variant="success" className="gap-1 text-[10px]">
      <Wifi size={10} />
      Live
    </Badge>
  ) : (
    <Badge variant="secondary" className="gap-1 text-[10px]">
      <WifiOff size={10} />
      WS
    </Badge>
  )

  return (
    <div className={embedded ? 'space-y-4' : 'space-y-6'}>
      {embedded ? (
        <div className="flex flex-wrap items-center justify-end gap-2">
          {wsBadge}
          <Button variant="outline" size="sm" onClick={handleRefresh} disabled={refreshing}>
            <RefreshCw size={16} className={refreshing ? 'animate-spin' : ''} />
            Обновить
          </Button>
        </div>
      ) : (
        <PageSectionHeader
          card
          icon={Cpu}
          title="Сервер"
          titleAddon={
            <>
              <NodeBadge name={activeNode?.name ?? metrics?.node_name} status={activeNode?.status} />
              {wsBadge}
            </>
          }
          description={
            <>
              CPU, RAM, диск и трафик vnStat · Live RX/TX через WebSocket
              {metrics?.hostname ? ` · ${metrics.hostname}` : ''}
            </>
          }
          docsHref={DOCS.serverMonitor}
          actions={
            <Button variant="outline" className="w-full sm:w-auto" onClick={handleRefresh} disabled={refreshing}>
              <RefreshCw size={16} className={refreshing ? 'animate-spin' : ''} />
              Обновить
            </Button>
          }
        />
      )}

      <SettingsAlert variant="info" title="Данные активного узла">
        Метрики собираются с <strong>{activeNode?.name ?? metrics?.node_name ?? 'активного узла'}</strong>
        {activeNode?.is_local ? ' (локальный controller)' : ' (удалённый node agent)'}.
        Переключите узел в шапке или на странице «Узлы», чтобы смотреть другой сервер.
      </SettingsAlert>

      {nodeOffline && (
        <SettingsAlert variant="warning" title="Узел офлайн">
          Активный узел недоступен. Метрики могут быть устаревшими или отсутствовать. Проверьте связь с node
          agent и повторите обновление.
        </SettingsAlert>
      )}

      {nodeUnknown && !nodeOffline && (
        <SettingsAlert variant="warning" title="Статус узла неизвестен">
          Связь с узлом не подтверждена. Запустите проверку здоровья на странице «Узлы».
        </SettingsAlert>
      )}

      {loadError && !metricsUnavailable && (
        <SettingsAlert variant="warning" title="Не удалось обновить метрики">
          {loadError}
        </SettingsAlert>
      )}

      {wsError && (
        <SettingsAlert variant="warning" title="Поток метрик недоступен">
          {wsError}
        </SettingsAlert>
      )}

      {!resourceCollectionEnabled && (
        <SettingsAlert variant="info" title="Сбор метрик ресурсов отключён">
          История CPU/RAM/диска не пополняется: в настройках разделов выключен «Мониторинг нагрузки CPU/RAM» или
          «Метрики ресурсов VPN-узлов».
        </SettingsAlert>
      )}

      <InlineProgressBar
        active={refreshing || bwLoading || resourceLoading}
        label={
          refreshing
            ? 'Обновление метрик...'
            : bwLoading
              ? 'Загрузка графика vnStat...'
              : resourceLoading
                ? 'Загрузка истории ресурсов...'
                : undefined
        }
      />

      {metricsUnavailable ? (
        <Card>
          <CardContent>
            <EmptyState
              icon={Server}
              title="Метрики недоступны"
              description={
                loadError ??
                'Не удалось получить данные с активного узла. Убедитесь, что node agent запущен и узел в сети.'
              }
              action={
                <Button onClick={handleRefresh} disabled={refreshing}>
                  {refreshing ? <Loader2 size={16} className="animate-spin" /> : <RefreshCw size={16} />}
                  Повторить
                </Button>
              }
              className="py-8"
            />
          </CardContent>
        </Card>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
            <ResourceGauge label="CPU" value={cpu} icon={Cpu} sub="Загрузка процессора" />
            <ResourceGauge label="RAM" value={ram} icon={MemoryStick} sub={ramSub} />
            <ResourceGauge label="Диск" value={disk} icon={HardDrive} sub="Использование корневого раздела" />
          </div>

          <ResourceHistoryCharts
            data={activeResourceHistory}
            error={activeResourceError}
            loading={resourceLoading}
            period={resourcePeriod}
            onPeriodChange={setResourcePeriod}
            showLatestSummary={false}
            title="История CPU / RAM / Диск"
            description={`Снимки каждые ~60 с · ${RANGE_LABELS[resourcePeriod]}${
              activeResourceHistory && activeResourceHistory.sample_count > 0
                ? ` · ${activeResourceHistory.sample_count} точек`
                : ''
            }`}
          />

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
            <LiveMetricCard
              label="RX (live)"
              value={liveBw ? `${liveBw.rx} Mbps` : '—'}
              icon={Network}
              direction="rx"
            />
            <LiveMetricCard
              label="TX (live)"
              value={liveBw ? `${liveBw.tx} Mbps` : '—'}
              icon={Activity}
              direction="tx"
            />
            <Card>
              <CardContent className="p-4">
                <div className="flex items-start justify-between">
                  <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Uptime</span>
                  <div className="rounded-md bg-muted p-2 text-muted-foreground">
                    <Clock size={16} />
                  </div>
                </div>
                <div className="mono mt-2 text-2xl font-bold tracking-tight">{uptime || '—'}</div>
                {snapshotTimestamp && (
                  <p className="mt-1 text-xs text-muted-foreground">
                    Снимок: {formatDateTime(snapshotTimestamp)}
                  </p>
                )}
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Activity size={18} />
                  Трафик (vnStat)
                </CardTitle>
                <CardDescription>
                  История пропускной способности · {RANGE_LABELS[range]}
                  {selectedGroups.length > 0 && ` · ${selectedGroups.join(', ')}`}
                </CardDescription>
              </div>
              <div className="flex w-full flex-col gap-2 sm:w-auto sm:flex-row sm:flex-wrap sm:items-center">
                <Select value={iface} onValueChange={setIface}>
                  <SelectTrigger className="h-9 w-full text-xs sm:min-w-[220px] sm:max-w-[320px]">
                    <SelectValue placeholder="Интерфейс" />
                  </SelectTrigger>
                  <SelectContent>
                    {interfaceList.map((i) => (
                      <SelectItem key={i} value={i}>
                        {formatInterfaceLabel(i, primaryInterface, interfaceGroups)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <div className="grid grid-cols-3 gap-1 sm:flex sm:flex-wrap sm:items-center sm:gap-2">
                  {(['1d', '7d', '30d'] as const).map((r) => (
                    <Button key={r} size="sm" variant={range === r ? 'default' : 'outline'} onClick={() => setRange(r)}>
                      {RANGE_LABELS[r]}
                    </Button>
                  ))}
                </div>
              </div>
            </CardHeader>
            <CardContent>
              {bwLoading ? (
                <Spinner label="Загрузка графика..." className="py-12" />
              ) : activeBwError ? (
                <EmptyState
                  icon={Network}
                  title="Не удалось загрузить трафик"
                  description={activeBwError}
                  className="py-8"
                />
              ) : activeBwChart?.error ? (
                <EmptyState
                  icon={Network}
                  title="vnStat недоступен"
                  description={
                    activeBwChart.error.includes('vnstat не установлен')
                      ? `${activeNode?.is_local ? 'На этом сервере' : `На узле «${activeNode?.name ?? metrics?.node_name ?? 'удалённый'}»`} не установлен vnStat. Подключитесь по SSH к VPN-узлу и выполните: apt install -y vnstat && sudo ./scripts/setup-vnstat.sh`
                      : activeBwChart.error
                  }
                  className="py-8"
                />
              ) : chartData.length > 0 ? (
                <>
                  <ChartResponsive height={300}>
                    {({ width, height }) => (
                  <AreaChart width={width} height={height} data={chartData} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                    <defs>
                      <linearGradient id="bwRx" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor={CHART_RX} stopOpacity={0.35} />
                        <stop offset="95%" stopColor={CHART_RX} stopOpacity={0.02} />
                      </linearGradient>
                      <linearGradient id="bwTx" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor={CHART_TX} stopOpacity={0.35} />
                        <stop offset="95%" stopColor={CHART_TX} stopOpacity={0.02} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" opacity={0.15} vertical={false} />
                    <XAxis
                      dataKey="label"
                      tick={{ fontSize: 11 }}
                      tickLine={false}
                      axisLine={false}
                      interval="preserveStartEnd"
                    />
                    <YAxis
                      tick={{ fontSize: 11 }}
                      tickLine={false}
                      axisLine={false}
                      unit=" Mbps"
                      width={56}
                    />
                    <Tooltip
                      cursor={{ stroke: 'hsl(var(--muted-foreground))', strokeWidth: 1, strokeDasharray: '4 4' }}
                      formatter={(value, name) => [
                        `${Number(value ?? 0).toFixed(2)} Mbps`,
                        name === 'rx' ? 'Приём (RX)' : 'Передача (TX)',
                      ]}
                      labelFormatter={(label) => `Период: ${label}`}
                    />
                    <Legend formatter={(value) => (value === 'rx' ? 'Приём (RX)' : 'Передача (TX)')} labelStyle={MONITORING_LEGEND_LABEL_STYLE} />
                    <Area
                      type="monotone"
                      dataKey="rx"
                      name="rx"
                      stroke={CHART_RX}
                      fill="url(#bwRx)"
                      strokeWidth={2}
                      activeDot={{ r: 5, strokeWidth: 2, stroke: 'hsl(var(--background))' }}
                    />
                    <Area
                      type="monotone"
                      dataKey="tx"
                      name="tx"
                      stroke={CHART_TX}
                      fill="url(#bwTx)"
                      strokeWidth={2}
                      activeDot={{ r: 5, strokeWidth: 2, stroke: 'hsl(var(--background))' }}
                    />
                  </AreaChart>
                    )}
                  </ChartResponsive>
                  {bandwidthAxisCaption && <p className="mt-2 text-xs text-muted-foreground">{bandwidthAxisCaption}</p>}
                </>
              ) : (
                <EmptyState
                  icon={Network}
                  title="Нет данных vnStat"
                  description="Для выбранного интерфейса нет истории трафика. Проверьте, что vnStat установлен и интерфейс активен."
                  className="py-8"
                />
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <Gauge size={18} />
                Средняя загрузка
              </CardTitle>
              <CardDescription>Средняя загрузка системы за 1, 5 и 15 минут</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                {[
                  { key: 'load_1m', label: '1 мин' },
                  { key: 'load_5m', label: '5 мин' },
                  { key: 'load_15m', label: '15 мин' },
                ].map(({ key, label }) => {
                  const value = loadAverage?.[key]
                  return (
                    <div key={key} className="rounded-lg border bg-muted/30 px-4 py-3 text-center">
                      <p className="text-xs text-muted-foreground">{label}</p>
                      <p className="mono mt-1 text-xl font-semibold tabular-nums">
                        {value !== undefined ? value.toFixed(2) : '—'}
                      </p>
                    </div>
                  )
                })}
              </div>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  )
}
