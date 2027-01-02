import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  CalendarClock, CalendarX, ChevronRight, Gauge, Inbox, MessageSquare, Plus, Server, UserPlus,
  Users, type LucideIcon,
} from 'lucide-react'
import { ApiError } from '@/api/client'
import { formatDateTime } from '@/lib/datetime'
import { getTgAdminOverview, type TgAdminOverview } from '@/tg-mini/api'
import MiniLoadError from '@/tg-mini/components/MiniLoadError'
import MiniPageHeader from '@/tg-mini/components/MiniPageHeader'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { featureEnabledProtocols } from '@/tg-mini/lib/vpnVisibility'
import '../styles/overview.css'

function QueueLink({ to, label, count, icon: Icon }: {
  to: string; label: string; count: number; icon: LucideIcon
}) {
  return (
    <Link to={to} className="mini-overview-row">
      <Icon aria-hidden size={17} />
      <span>{label}</span>
      <strong className={count ? 'mini-overview-count' : 'tg-mini-muted'}>{count}</strong>
      <ChevronRight size={16} aria-hidden />
    </Link>
  )
}

export default function Overview() {
  const { features, featuresReady } = useTgAuth()
  const [data, setData] = useState<TgAdminOverview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const request = useRef(0)
  const load = useCallback(async () => {
    const id = ++request.current
    setLoading(true)
    setError(null)
    try {
      const result = await getTgAdminOverview()
      if (request.current === id) setData(result)
    } catch (err) {
      if (request.current === id) {
        setData(null)
        setError(err instanceof ApiError ? err.message : 'Не удалось обновить обзор')
      }
    } finally {
      if (request.current === id) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()

  }, [load])

  const subscribers = features.user_management && data?.subscribers
  const nodes = features.nodes && data?.nodes
  const pending = features.user_provisioning ? data?.pending : null
  const unread = features.user_messaging ? data?.unread : null
  const createConfig = featuresReady && featureEnabledProtocols(features).length > 0
  const createSubscriber = features.user_management && features.user_provisioning
  return (
    <div className="tg-mini-dashboard space-y-3">
      <MiniPageHeader
        title="Обзор"
        subtitle={data ? 'Обновлено · ' + formatDateTime(data.updated_at) : undefined}
        onRefresh={() => void load()}
        refreshing={loading}
      />
      {error && <MiniLoadError error={error} onRetry={() => void load()} retrying={loading} />}
      {!error && (!featuresReady || (!data && loading)) && (
        <p role="status" className="tg-mini-muted text-sm">Загружаем сводку…</p>
      )}
      {(subscribers || nodes) && (
        <div className="mini-overview-grid">
          {subscribers && (
            <Link className="mini-overview-box" to={subscribers.online == null ? '/clients' : '/clients?filter=online'}>
              <span><Users size={17} aria-hidden />Абоненты</span>
              <strong>{subscribers.online ?? subscribers.total}
                {subscribers.online != null && <small> из {subscribers.total}</small>}
              </strong>
              <span>{subscribers.online == null ? 'Всего' : 'Онлайн за 5 мин'}</span>
            </Link>
          )}
          {nodes && (
            <Link className="mini-overview-box" to="/configs">
              <span><Server size={17} aria-hidden />Узлы</span>
              <strong>{nodes.online}<small> из {nodes.total}</small></strong>
              <span>В сети</span>
            </Link>
          )}
        </div>
      )}
      {(createConfig || createSubscriber) && (
        <div className="mini-overview-grid">
          {createConfig && <Link className="mini-overview-action" to="/configs?create=1"><Plus size={17} />Создать конфиг</Link>}
          {createSubscriber && <Link className="mini-overview-action" to="/clients?create=1"><UserPlus size={17} />Добавить абонента</Link>}
        </div>
      )}
      {nodes && nodes.problems.length > 0 && (
        <section className="mini-overview-box">
          <h2>Проверить узлы · {nodes.problems.length}</h2>
          {nodes.problems.map((node) => (
            <div className="mini-overview-node" key={node.name}>
              <b>{node.name}</b>
              <span>{node.status === 'offline' ? 'Недоступен' : 'Нет данных'}</span>
              {node.last_seen_at && <small>Последняя связь · {formatDateTime(node.last_seen_at)}</small>}
            </div>
          ))}
          <Link className="mini-overview-row" to="/configs">К выбору узла <ChevronRight size={16} /></Link>
        </section>
      )}
      {(subscribers || pending != null || unread != null) && (
        <section className="mini-overview-box">
          <h2>Задачи</h2>
          {pending != null && <QueueLink to="/requests" label="Заявки на рассмотрении" count={pending} icon={Inbox} />}
          {unread != null && <QueueLink to="/messages?filter=unread" label="Непрочитанные сообщения" count={unread} icon={MessageSquare} />}
          {subscribers && (
            <>
              <QueueLink to="/clients?filter=expiring" label="Срок истекает в ближайшие 7 дней" count={subscribers.expiring} icon={CalendarClock} />
              <QueueLink to="/clients?filter=expired" label="Доступ истёк" count={subscribers.expired} icon={CalendarX} />
              <QueueLink to="/clients?filter=limit" label="Блокировка по трафику" count={subscribers.blocked} icon={Gauge} />
            </>
          )}
        </section>
      )}
      {data && featuresReady && !subscribers && !nodes && pending == null && unread == null && (
        <p className="tg-mini-muted text-sm">Для включённых модулей нет показателей.</p>
      )}
    </div>
  )
}
