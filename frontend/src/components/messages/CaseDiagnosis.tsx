import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { Activity, RefreshCw } from 'lucide-react'
import { ApiError, getMonitoring, getUserStats } from '@/api/client'
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet'
import { buildClientConnectionMap, isConfigConnected } from '@/lib/configCardUtils'
import { protocolLabel } from '@/lib/vpnTypes'
import { formatDateTime, parseTimestamp } from '@/lib/datetime'
import { formatBytes } from '@/lib/trafficFormat'
import type { MonitoringOverview, UserStatsResponse } from '@/types'
import type { Support } from './CaseTools'
import '@/components/dashboard/ClientDiagnosis.css'

function useConnections({ profile, monitoringEnabled }: Support, attempt = 0) {
  const [data, setData] = useState<MonitoringOverview>()
  const [error, setError] = useState('')
  useEffect(() => {
    let current = true
    if (!monitoringEnabled) return
    setData(undefined)
    setError('')
    getMonitoring('all', 'raw', { bypassCache: attempt > 0 })
      .then((result) => {
        if (current) setData(result)
      })
      .catch((e) => {
        if (current) setError(e instanceof ApiError ? e.message : 'Нет данных мониторинга')
      })
    return () => {
      current = false
    }
  }, [monitoringEnabled, attempt])
  const rows = useMemo(() => {
    const maps = new Map<number, ReturnType<typeof buildClientConnectionMap>>()
    return (
      profile.card?.configs.flatMap(({ name, nodes }) =>
        nodes.map((node) => {
          const id = node.node_id
          const summary = data?.nodes_summary?.find((row) => row.node_id === id)
          if (data && summary && !summary.error && summary.status === 'online' && !maps.has(id)) {
            maps.set(
              id,
              buildClientConnectionMap(
                data.openvpn_clients.filter((r) => r.node_id === id),
                data.wireguard_peers.filter((r) => r.node_id === id),
                data.amneziawg2_peers?.filter((r) => r.node_id === id),
              ),
            )
          }
          const online = isConfigConnected(name, node.vpn_type, maps.get(id))
          return {
            ...node,
            name,
            key: [name, id, node.vpn_type].join('/'),
            label: [name, node.node_label, protocolLabel(node.vpn_type)].join(' · '),
            status: node.blocked
              ? 'Заблокирован'
              : summary?.error || summary?.status === 'offline'
                ? 'Узел недоступен'
                : online == null
                  ? 'Статус неизвестен'
                  : online
                    ? 'Онлайн'
                    : 'Офлайн',
          }
        }),
      ) ?? []
    )
  }, [profile.card, data])
  return {
    rows,
    error: error || profile.error,
    loading: !profile.card || (monitoringEnabled && !data && !error),
  }
}

export function Connections({ support }: { support: Support }) {
  const { rows, error, loading } = useConnections(support)
  return (
    <>
      {error && <p role="status">{error}</p>}
      {loading && !error && <p>Проверяем подключения…</p>}
      {!loading && rows.length === 0 && <p>Конфигураций пока нет</p>}
      {rows.map((row) => (
        <article key={row.key}>
          <strong>
            {row.name} · {row.status}
          </strong>
          {row.node_label} · {protocolLabel(row.vpn_type)}
        </article>
      ))}
    </>
  )
}

export default function CaseDiagnosis({ support, close }: { support: Support; close: () => void }) {
  const [attempt, retry] = useState(0)
  const [key, select] = useState('')
  const [stats, setStats] = useState<UserStatsResponse>()
  const [unavailable, setUnavailable] = useState(false)
  const { rows, error, loading } = useConnections(support, attempt)
  const user = support.profile.card?.user
  const id = user?.id
  useEffect(() => {
    if (!id || !support.trafficEnabled) return
    let current = true
    setStats(undefined)
    setUnavailable(false)
    getUserStats(id, 30)
      .then((value) => {
        if (current) setStats(value)
      })
      .catch(() => {
        if (current) setUnavailable(true)
      })
    return () => {
      current = false
    }
  }, [id, attempt, support.trafficEnabled])
  const row = rows.find((item) => item.key === key) ?? rows[0]
  const traffic = stats?.rows.find(
    (item) =>
      item.node_id === row?.node_id && item.client_name === row?.name && item.vpn_type === row?.vpn_type,
  )
  const expired =
    user?.access_until && (parseTimestamp(user.access_until)?.getTime() ?? Infinity) < Date.now()
  const reason = user?.suspended_at
    ? 'Доступ приостановлен'
    : expired
      ? 'Срок доступа истёк'
      : user?.traffic_limit_blocked
        ? 'Лимит исчерпан'
        : row?.status
  return (
    <Sheet
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <SheetContent side="right" className="care-panel">
        <SheetTitle>
          <Activity size={19} />
          Диагностика клиента
        </SheetTitle>
        <h3>{support.username}</h3>
        <SheetDescription>Доступ, подключение и активность профиля</SheetDescription>
        {error && <p role="alert">{error}</p>}
        {loading && !error && <p role="status">Проверяем подключения…</p>}
        {!loading && !row && <p>Нет доступных конфигураций для проверки.</p>}
        {row && (
          <>
            <select
              className="my-4 w-full rounded-lg border bg-card p-2"
              aria-label="Конфигурация"
              value={row.key}
              onChange={(e) => select(e.target.value)}
            >
              {rows.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}
                </option>
              ))}
            </select>
            <strong data-tone={reason === 'Онлайн' ? 'good' : 'muted'}>{reason}</strong>
            <dl>
              <div>
                <dt>Подключение</dt>
                <dd>{row.status}</dd>
              </div>
              <div>
                <dt>Доступ до</dt>
                <dd>{user?.access_until ? formatDateTime(user.access_until) : 'Без срока'}</dd>
              </div>
              <div>
                <dt>Лимит абонента</dt>
                <dd>
                  {user?.traffic_limit_bytes == null ? 'Без лимита' : formatBytes(user.traffic_limit_bytes)}
                </dd>
              </div>
              {traffic && (
                <>
                  <div>
                    <dt>Трафик за 30 дней</dt>
                    <dd>{formatBytes(traffic.period_bytes)}</dd>
                  </div>
                  <div>
                    <dt>Последняя активность</dt>
                    <dd>{formatDateTime(traffic.last_seen_at)}</dd>
                  </div>
                </>
              )}
            </dl>
            {unavailable && <p>Статистика недоступна</p>}
            {stats && !traffic && <p>Нет данных об активности профиля.</p>}
          </>
        )}
        <footer>
          <button
            type="button"
            onClick={() => {
              retry((v) => v + 1)
              void support.profile.reload()
            }}
          >
            <RefreshCw />
            Обновить
          </button>
          {row && support.trafficEnabled && (
            <Link
              to={
                '/monitoring?' +
                new URLSearchParams({
                  tab: 'traffic',
                  client: row.name,
                  node: String(row.node_id),
                  protocol: row.vpn_type,
                })
              }
            >
              Трафик
            </Link>
          )}
        </footer>
      </SheetContent>
    </Sheet>
  )
}
