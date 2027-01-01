import { useEffect, useState } from 'react'
import { ArrowDown, ArrowUp } from 'lucide-react'
import { getAwg2Traffic, refreshAwg2ClientRoutes, type Awg2TunnelTraffic } from '@/api/client'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { formatBytes } from '@/lib/trafficFormat'
import { formatTime } from '@/lib/datetime'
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
  goRoutes: () => void
}

export default function Awg2OverviewCards({ health, status, goRoutes, loading = false }: Awg2OverviewCardsProps) {
  const env = status?.services_env
  const azIfacePort = formatAwg2IfacePort(env?.AZ_IFACE, env?.AZ_PORT)
  const vpnIfacePort = formatAwg2IfacePort(env?.VPN_IFACE, env?.VPN_PORT)

  const { activeNode, activeNodeHa: ha } = useNode()
  const { isEnabled } = useFeatureModules()
  const enabled = isEnabled('traffic_sync')
  const [traffic, setTraffic] = useState<Awaited<ReturnType<typeof getAwg2Traffic>> | null>()
  const [routeSummary, setSummary] = useState<string>()
  useEffect(() => {
    if (loading || !health?.installed) return
    let live = true
    if (enabled)
      getAwg2Traffic()
        .then((data) => {
          if (live) setTraffic(data.node_id === activeNode?.id ? data : null)
        })
        .catch(() => {
          if (live) setTraffic(null)
        })
    refreshAwg2ClientRoutes({ dry_run: true })
      .then((data) => {
        const changes = data.clients.filter((c) => c.changed && !c.error).length
        const failed = data.summary.failed
        if (live)
          setSummary(
            (changes
              ? 'Нужно обновить профили · ' + changes
              : failed
                ? 'Проверка завершилась с ошибками'
                : 'Маршруты актуальны') + (failed ? ' · Ошибок ' + failed : ''),
          )
      })
      .catch(() => {
        if (live) setSummary('Не удалось проверить маршруты')
      })
    return () => {
      live = false
    }
  }, [loading, activeNode?.id, enabled, health?.installed])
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
            series: traffic?.antizapret,
            Icon: Shield,
            iface: azIfacePort,
            count: status?.client_counts?.antizapret,
            subnet: env?.AZ_SUBNET,
          },
          {
            title: 'Полный VPN',
            series: traffic?.vpn,
            Icon: Network,
            iface: vpnIfacePort,
            count: status?.client_counts?.vpn,
            subnet: env?.VPN_SUBNET,
          },
        ].map(({ title, Icon, iface, count, subnet, series }) => (
          <section className="aw-box" key={title}>
            <header>
              <h2>
                <Icon />
                {title}
              </h2>
              <small>
                {enabled && series ? series.online + ' онлайн из ' : 'Клиентов · '}
                {count ?? '—'}
              </small>
            </header>
            <div className="aw-row">
              Интерфейс и порт <strong>{iface}</strong>
            </div>
            <div className="aw-row">
              Подсеть <code>{subnet || '—'}</code>
            </div>
            {enabled &&
              (traffic && series ? (
                <Plot start={traffic.start} series={series} />
              ) : (
                <p>{traffic === null ? 'Трафик недоступен' : 'Загрузка трафика…'}</p>
              ))}
          </section>
        ))}
        <div className="aw-line aw-remind col-span-full">
          <strong>{routeSummary || 'Проверяем маршруты…'}</strong>
          <button type="button" onClick={goRoutes}>
            Сравнить маршруты →
          </button>
        </div>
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

function Plot({ series, start }: { series: Awg2TunnelTraffic; start: string }) {
  const [focus, setFocus] = useState<number | null>(null)
  const { received, sent } = series
  const max = Math.max(1, ...received.map((n, i) => n + sent[i]))
  const time = (i: number) =>
    formatTime(new Date(Date.parse(start) + i * 3600000), { hour: '2-digit', minute: '2-digit' })
  const value = (numbers: number[]) => formatBytes(focus === null ? numbers.reduce((a, b) => a + b, 0) : numbers[focus])
  return (
    <>
      <div className="aw-vol">
        <span title="Получено узлом">
          <ArrowDown />
          {value(received)}
        </span>
        <span title="Отправлено узлом">
          <ArrowUp />
          {value(sent)}
        </span>
        <small>{focus === null ? '24 часа' : time(focus) + ' – ' + time(focus + 1)}</small>
      </div>
      <div
        className="aw-plot"
        role="group"
        aria-label="Трафик за 24 часа"
        onMouseLeave={() => setFocus(null)}
        onBlur={() => setFocus(null)}
      >
        {received.map((n, i) => {
          const total = n + sent[i]
          const label = time(i) + ' · получено ' + formatBytes(n) + ' · отправлено ' + formatBytes(sent[i])
          return (
            <button
              type="button"
              key={i}
              title={label}
              aria-label={label}
              onFocus={() => setFocus(i)}
              onClick={() => setFocus(i)}
              onMouseEnter={() => setFocus(i)}
              data-hot={focus === i}
              style={{
                height: Math.max(total ? 5 : 2, (100 * total) / max) + '%',
                background: total
                  ? 'linear-gradient(to top,#84acf0 ' + (100 * sent[i]) / total + '%,var(--accent) 0)'
                  : 'hsl(var(--border))',
              }}
            />
          )
        })}
      </div>
    </>
  )
}
