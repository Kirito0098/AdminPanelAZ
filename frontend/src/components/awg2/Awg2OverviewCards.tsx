import { Activity, Network, Shield, Users } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { pluralRu } from '@/lib/plural'
import type { Awg2HealthResponse, Awg2StatusResponse } from '@/types'
import { formatAwg2ClientCount, formatAwg2IfacePort } from './utils'

interface Awg2OverviewCardsProps {
  health: Awg2HealthResponse | null
  status: Awg2StatusResponse | null
  loading?: boolean
}

export default function Awg2OverviewCards({
  health,
  status,
  loading = false,
}: Awg2OverviewCardsProps) {
  const env = status?.services_env
  const azIfacePort = formatAwg2IfacePort(env?.AZ_IFACE, env?.AZ_PORT)
  const vpnIfacePort = formatAwg2IfacePort(env?.VPN_IFACE, env?.VPN_PORT)
  const missingCount = health?.missing_components?.length ?? 0
  const azSubnet = env?.AZ_SUBNET?.trim() || null
  const vpnSubnet = env?.VPN_SUBNET?.trim() || null

  if (loading && !health) {
    return (
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }).map((_, i) => (
          <Card key={i} className="border-l-4 border-l-muted">
            <CardHeader className="pb-2">
              <Skeleton className="h-4 w-24" />
            </CardHeader>
            <CardContent>
              <Skeleton className="h-8 w-20" />
              <Skeleton className="mt-2 h-3 w-32" />
            </CardContent>
          </Card>
        ))}
      </div>
    )
  }

  const stateAccent = health?.installed ? 'border-l-emerald-500' : health ? 'border-l-amber-500' : 'border-l-muted-foreground/30'
  const stateTone = health?.installed ? 'text-emerald-600 dark:text-emerald-400' : undefined

  const cards = [
    {
      key: 'state',
      title: 'Состояние',
      icon: Activity,
      value: !health ? '—' : health.installed ? 'Установлен' : 'Не установлен',
      sub:
        missingCount > 0
          ? pluralRu(missingCount, ['компонент', 'компонента', 'компонентов'])
          : azSubnet || vpnSubnet || 'слой AWG2',
      accent: stateAccent,
      tone: stateTone,
    },
    {
      key: 'clients',
      title: 'Клиенты',
      icon: Users,
      value: formatAwg2ClientCount(status),
      sub: 'Клиенты → AWG 2.0',
      accent: 'border-l-primary',
    },
    {
      key: 'antizapret',
      title: 'AntiZapret',
      icon: Shield,
      value: azIfacePort,
      sub: azSubnet || 'интерфейс · порт',
      accent: 'border-l-amber-500',
    },
    {
      key: 'vpn',
      title: 'VPN',
      icon: Network,
      value: vpnIfacePort,
      sub: vpnSubnet || 'интерфейс · порт',
      accent: 'border-l-sky-500',
    },
  ]

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {cards.map((card) => {
        const inner = (
          <>
            <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
              <CardTitle className="text-sm font-medium text-muted-foreground">{card.title}</CardTitle>
              <card.icon className="h-4 w-4 text-muted-foreground" />
            </CardHeader>
            <CardContent>
              <div className={`text-2xl font-bold tracking-tight ${card.tone ?? ''}`}>{card.value}</div>
              {card.sub && <p className="mt-1 text-xs text-muted-foreground">{card.sub}</p>}
            </CardContent>
          </>
        )
        const className = `h-full border-l-4 transition-colors ${card.accent}`
        if (card.key === 'clients') {
          return (
            <Link
              key={card.key}
              to="/"
              className="block h-full rounded-lg transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              title="Открыть Клиенты"
            >
              <Card className={className}>{inner}</Card>
            </Link>
          )
        }
        return (
          <Card key={card.key} className={className}>
            {inner}
          </Card>
        )
      })}
    </div>
  )
}
