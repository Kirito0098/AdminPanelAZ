import { useEffect, useMemo, useState } from 'react'
import { BarChart3, TrendingUp } from 'lucide-react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { ChartResponsive } from '@/components/monitoring/ChartResponsive'
import { formatTime } from '@/lib/datetime'
import { protocolLabel } from '@/lib/vpnTypes'
import { isWireGuardOnline } from '@/lib/wireguardStatus'
import MonitoringChartCard, { MonitoringChartEmpty } from '@/components/monitoring/MonitoringChartCard'
import {
  MONITORING_CHART_HEIGHT,
  MONITORING_LEGEND_LABEL_STYLE,
  MONITORING_PROTOCOL_COLORS,
  getProtocolBarColor,
} from '@/components/monitoring/monitoringChartTheme'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { insertGaps } from '@/components/monitoring/resourceChartShared'
import type { ConnectionHistoryPoint, MonitoringOverview } from '@/types'

interface HistoryPoint {
  time: string
  connections?: number
  ovpn?: number
  wg?: number
  awg2?: number
}

interface MonitoringChartsProps {
  data: MonitoringOverview
  serverHistory?: ConnectionHistoryPoint[]
  serverGaps?: string[]
  historyPeriod?: '1h' | '6h' | '24h'
  onHistoryPeriodChange?: (period: '1h' | '6h' | '24h') => void
  historyLoading?: boolean
  historyError?: string | null
}

export default function MonitoringCharts({
  data,
  serverHistory,
  serverGaps,
  historyPeriod = '1h',
  onHistoryPeriodChange,
  historyLoading = false,
  historyError,
}: MonitoringChartsProps) {
  const { isEnabled } = useFeatureModules()
  const showAwg2 = isEnabled('awg2')
  const [liveTail, setLiveTail] = useState<HistoryPoint[]>([])

  useEffect(() => {
    const wgActive = data.wireguard_peers.filter(isWireGuardOnline).length
    const awg2Peers = data.amneziawg2_peers ?? []
    const awg2Active = awg2Peers.filter(isWireGuardOnline).length
    const point: HistoryPoint = {
      time: formatTime(data.timestamp, { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
      connections: data.openvpn_clients.length + wgActive + (showAwg2 ? awg2Active : 0),
      ovpn: data.openvpn_clients.length,
      wg: wgActive,
      awg2: awg2Active,
    }
    setLiveTail((prev) => {
      const last = prev[prev.length - 1]
      if (last && last.time === point.time) return prev
      return [...prev.slice(-4), point]
    })
  }, [data, showAwg2])

  const serverPoints: HistoryPoint[] = useMemo(() => {
    if (!serverHistory?.length) return []
    return insertGaps(serverHistory, serverGaps).map((p) => {
      const time = formatTime(p.timestamp, { hour: '2-digit', minute: '2-digit' })
      if (!('total' in p)) return { time }
      return {
        time,
        connections: p.total,
        ovpn: p.openvpn,
        wg: p.wireguard,
        awg2: p.amneziawg2 ?? 0,
      }
    })
  }, [serverHistory, serverGaps])
  const hasIncomplete = Boolean(serverHistory?.some((p) => p.nodes_silent))

  const history = serverPoints.length >= 2 ? serverPoints : liveTail

  const connectionsBar = useMemo(() => {
    const wgActive = data.wireguard_peers.filter(isWireGuardOnline).length
    const awg2Active = (data.amneziawg2_peers ?? []).filter(isWireGuardOnline).length
    const bars = [
      { id: 'openvpn', name: protocolLabel('openvpn'), count: data.openvpn_clients.length },
      { id: 'wireguard', name: protocolLabel('wireguard'), count: wgActive },
    ]
    if (showAwg2) {
      bars.push({ id: 'amneziawg2', name: protocolLabel('amneziawg2'), count: awg2Active })
    }
    return bars
  }, [data, showAwg2])

  return (
    <div className="grid min-w-0 gap-4 lg:grid-cols-2">
      <MonitoringChartCard
        title="Подключения во времени"
        description={
          serverPoints.length >= 2
            ? `Серверная история · ${historyPeriod}${
                hasIncomplete ? ' · часть времени отвечали не все узлы, сумма неполная' : ''
              }`
            : 'Локальный хвост (ожидание серверных точек)'
        }
        icon={TrendingUp}
        actions={
          onHistoryPeriodChange ? (
            <Select
              value={historyPeriod}
              onValueChange={(v) => onHistoryPeriodChange(v as '1h' | '6h' | '24h')}
            >
              <SelectTrigger aria-label="Период графика" className="h-7 w-[88px] text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="1h">1ч</SelectItem>
                <SelectItem value="6h">6ч</SelectItem>
                <SelectItem value="24h">24ч</SelectItem>
              </SelectContent>
            </Select>
          ) : undefined
        }
      >
        {historyLoading && serverPoints.length < 2 ? (
          <MonitoringChartEmpty>Загрузка истории...</MonitoringChartEmpty>
        ) : historyError && serverPoints.length < 2 ? (
          <MonitoringChartEmpty>{historyError}</MonitoringChartEmpty>
        ) : history.length < 2 ? (
          <MonitoringChartEmpty>Ожидание данных... (минимум 2 точки)</MonitoringChartEmpty>
        ) : (
          <ChartResponsive height={MONITORING_CHART_HEIGHT}>
            {({ width, height }) => (
              <LineChart width={width} height={height} data={history}>
                <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
                <XAxis dataKey="time" tick={{ fontSize: 11 }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend labelStyle={MONITORING_LEGEND_LABEL_STYLE} />
                <Line
                  type="monotone"
                  dataKey="ovpn"
                  name={protocolLabel('openvpn')}
                  stroke={MONITORING_PROTOCOL_COLORS.openvpn}
                  strokeWidth={2}
                  dot={false}
                />
                <Line
                  type="monotone"
                  dataKey="wg"
                  name={protocolLabel('wireguard')}
                  stroke={MONITORING_PROTOCOL_COLORS.wireguard}
                  strokeWidth={2}
                  dot={false}
                />
                {showAwg2 && (
                  <Line
                    type="monotone"
                    dataKey="awg2"
                    name={protocolLabel('amneziawg2')}
                    stroke={MONITORING_PROTOCOL_COLORS.amneziawg2}
                    strokeWidth={2}
                    dot={false}
                  />
                )}
                <Line
                  type="monotone"
                  dataKey="connections"
                  name="Всего"
                  stroke={MONITORING_PROTOCOL_COLORS.total}
                  strokeWidth={2}
                  dot={false}
                />
              </LineChart>
            )}
          </ChartResponsive>
        )}
      </MonitoringChartCard>

      <MonitoringChartCard title="Активные подключения" description="По протоколу" icon={BarChart3}>
        <ChartResponsive height={MONITORING_CHART_HEIGHT}>
          {({ width, height }) => (
            <BarChart width={width} height={height} data={connectionsBar}>
              <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
              <XAxis dataKey="name" tick={{ fontSize: 11 }} />
              <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
              <Tooltip />
              <Bar dataKey="count" name="Клиенты" radius={[4, 4, 0, 0]}>
                {connectionsBar.map((entry) => (
                  <Cell key={entry.id} fill={getProtocolBarColor(entry.id)} />
                ))}
              </Bar>
            </BarChart>
          )}
        </ChartResponsive>
      </MonitoringChartCard>
    </div>
  )
}
