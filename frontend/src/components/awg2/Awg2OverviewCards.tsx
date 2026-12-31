import { Activity, Network, Shield, Users } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useNode } from '@/context/NodeContext'
import { Server } from 'lucide-react'

import type { Awg2HealthResponse, Awg2StatusResponse } from '@/types'
import { formatAwg2IfacePort } from './utils'

interface Awg2OverviewCardsProps {
  health: Awg2HealthResponse | null
  status: Awg2StatusResponse | null
  loading?: boolean
}

export default function Awg2OverviewCards({ health, status, loading = false }: Awg2OverviewCardsProps) {
  const env = status?.services_env
  const azIfacePort = formatAwg2IfacePort(env?.AZ_IFACE, env?.AZ_PORT)
  const vpnIfacePort = formatAwg2IfacePort(env?.VPN_IFACE, env?.VPN_PORT)

  const { activeNode, activeNodeHa: ha } = useNode()
  const checks = [
    ['Утилита awg-client', health?.awg_client],
    ['Каталог AWG 2.0', health?.overlay_dir],
    ['Каталог AmneziaWG', health?.amnezia_dir],
  ] as const
  const sync = {
    unknown: 'Нет данных',
    synced: 'Синхронизировано',
    pending: 'Ожидание',
    failed: 'Ошибка',
    drift: 'Расхождение',
  }
  return (
    <div className="aw-desk" aria-busy={loading}>
      <div className="aw-line">
        <Link to="/?protocol=amneziawg2">
          <Users />
          Клиенты AWG 2.0 ↗
        </Link>
      </div>
      <div className="aw-nets">
        {[
          {
            title: 'AntiZapret',
            Icon: Shield,
            iface: azIfacePort,
            count: status?.client_counts?.antizapret,
            subnet: env?.AZ_SUBNET,
          },
          {
            title: 'Полный VPN',
            Icon: Network,
            iface: vpnIfacePort,
            count: status?.client_counts?.vpn,
            subnet: env?.VPN_SUBNET,
          },
        ].map(({ title, Icon, iface, count, subnet }) => (
          <section className="aw-box" key={title}>
            <header>
              <h2>
                <Icon />
                {title}
              </h2>
              <small>Клиентов · {count ?? '—'}</small>
            </header>
            <div className="aw-row">
              Интерфейс и порт <strong>{iface}</strong>
            </div>
            <div className="aw-row">
              Подсеть <code>{subnet || '—'}</code>
            </div>
          </section>
        ))}
        <section className="aw-box">
          <header>
            <h2>
              <Activity />
              Диагностика
            </h2>
          </header>
          {checks.map(([name, value]) => (
            <div key={name} className="aw-row">
              {name}
              <span className={value ? 'text-emerald-500' : value === false ? 'text-primary' : 'text-muted-foreground'}>
                {value ? 'Есть' : value === false ? 'Отсутствует' : 'Нет данных'}
              </span>
            </div>
          ))}
          {!!health?.missing_components?.length && <p>Отсутствуют {health.missing_components.join(', ')}</p>}
        </section>
        <section className="aw-box">
          <header>
            <h2>
              <Server />
              Узел и HA
            </h2>
            <Link to="/nodes">Инфраструктура ↗</Link>
          </header>
          <div className="aw-row">
            {activeNode?.name}
            <small>{activeNode?.is_local ? 'Локальный контроллер' : 'Удалённый агент'}</small>
          </div>
          {ha && (
            <>
              <div className="aw-row">
                {ha.group_name}
                <small>{ha.role === 'primary' ? 'Основной' : 'Реплика'}</small>
              </div>
              <div className="aw-row">
                Синхронизация <strong>{sync[ha.sync_status]}</strong>
              </div>
            </>
          )}
          <p>Базовую установку и перезагрузку узла выполняйте по SSH.</p>
        </section>
      </div>
    </div>
  )
}
