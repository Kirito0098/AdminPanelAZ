import { Activity, ArrowDown, ArrowUp, Globe, Network } from 'lucide-react'

import type { WarperHealthResponse, WarperStatusResponse } from '@/types'
import { formatBytes, formatOutboundMode, readWarperTraffic, type WarperTab } from './utils'

interface OverviewCardsProps {
  health: WarperHealthResponse | null
  status: WarperStatusResponse | null
  domainCount: number | null
  trafficToday: Record<string, unknown> | null
  loading?: boolean
  onNavigate?: (tab: WarperTab) => void
}

export default function OverviewCards({
  health,
  status,
  domainCount,
  trafficToday,
  loading = false,
  onNavigate,
}: OverviewCardsProps) {
  const statusData = status?.status ?? {}
  const outboundMode = typeof statusData.outbound_mode === 'string' ? statusData.outbound_mode : null
  const subnetBlock =
    statusData.subnet && typeof statusData.subnet === 'object' ? (statusData.subnet as Record<string, unknown>) : null
  const fakeSubnet =
    subnetBlock && typeof subnetBlock.fake === 'string'
      ? subnetBlock.fake
      : typeof statusData.fake_subnet === 'string'
        ? statusData.fake_subnet
        : null
  const traffic = readWarperTraffic(trafficToday)
  const tx = traffic.tx
  const rx = traffic.rx

  const cards: Array<{
    key: WarperTab
    title: string
    icon: typeof Activity
    value: string
    sub?: string
  }> = [
    {
      key: 'monitoring',
      title: 'Состояние',
      icon: Activity,
      value: !health ? '—' : health.installed ? (health.active ? 'Активен' : 'Выключен') : 'Не установлен',
      sub: health?.version ? `v${health.version}` : outboundMode ? formatOutboundMode(outboundMode) : undefined,
    },
    {
      key: 'domains',
      title: 'Домены',
      icon: Globe,
      value: domainCount == null ? '—' : String(domainCount),
      sub: 'в маршрутизации',
    },
    {
      key: 'monitoring',
      title: 'Отправлено сегодня',
      icon: ArrowUp,
      value: tx == null ? '—' : formatBytes(tx),
      sub: 'сегодня через WARP',
    },
    {
      key: 'monitoring',
      title: 'Получено сегодня',
      icon: ArrowDown,
      value: rx == null ? '—' : formatBytes(rx),
      sub: 'сегодня через WARP',
    },
  ]

  return (
    <div className="wp-facts" aria-busy={loading}>
      {cards.map(({ icon: Icon, title, value, key, sub }) => (
        <button type="button" key={title} title={sub} disabled={!onNavigate} onClick={() => onNavigate?.(key)}>
          <Icon size={15} />
          {title}
          <strong>{value}</strong>
        </button>
      ))}
      {fakeSubnet && (
        <span>
          <Network size={15} />
          Fake-подсеть <strong>{fakeSubnet}</strong>
        </span>
      )}
      {outboundMode && (
        <span>
          Выход <strong>{formatOutboundMode(outboundMode)}</strong>
        </span>
      )}
    </div>
  )
}
