import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Activity, CheckCircle2, ChevronRight, CircleHelp, RefreshCw, TriangleAlert } from 'lucide-react'
import { getAwg2Health, getAwg2Status, getMonitoring, getOpenVpnEvents, getTrafficClientSessions } from '@/api/client'
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNode } from '@/context/NodeContext'
import { accessTone, type ProtocolTab } from '@/lib/configCardUtils'
import { formatDate, formatDateTime, parseTimestamp } from '@/lib/datetime'
import { formatBytes } from '@/lib/trafficFormat'
import { protocolModuleLabel } from '@/lib/vpnTypes'
import { isWireGuardOnline } from '@/lib/wireguardStatus'
import type {
  Awg2StatusResponse,
  ClientAccessPolicy,
  MonitoringOverview,
  TrafficClientSessions,
  VpnConfig,
} from '@/types'
import './ClientDiagnosis.css'

interface Props {
  config: VpnConfig
  policy?: ClientAccessPolicy
  tab: ProtocolTab
  isOnline?: boolean | null
  localIp?: string | null
}

export default function ClientDiagnosis(props: Props) {
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const label = 'Диагностика · ' + props.config.client_name
  return (
    <>
      <button
        ref={trigger}
        type="button"
        className="care-trigger"
        title={label}
        aria-label={label}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={(event) => {
          event.stopPropagation()
          setOpen(true)
        }}
      >
        <Activity size={16} aria-hidden />
      </button>
      {open && (
        <Sheet open onOpenChange={setOpen}>
          <SheetContent
            side="right"
            className="care-panel"
            onClick={(event) => event.stopPropagation()}
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              trigger.current?.focus()
            }}
          >
            <DiagnosisPanel {...props} close={() => setOpen(false)} />
          </SheetContent>
        </Sheet>
      )}
    </>
  )
}

export function DiagnosisPanel({ close, ...props }: Props & { close: () => void }) {
  const { activeNode } = useNode()
  const { isEnabled } = useFeatureModules()
  const [initialNode] = useState(activeNode?.id)
  const [attempt, retry] = useState(0)
  const changed =
    !activeNode ||
    initialNode !== activeNode.id ||
    props.config.on_active_node === false ||
    (props.policy?.node_id != null && props.policy.node_id !== activeNode.id)
  return (
    <>
      <SheetTitle>
        <Activity size={19} aria-hidden />
        Диагностика клиента
      </SheetTitle>
      <h3>{props.config.client_name}</h3>
      <SheetDescription>
        {[props.config.owner_username, props.policy?.node_name || activeNode?.name, protocolModuleLabel(props.tab)]
          .filter(Boolean)
          .join(' · ')}
      </SheetDescription>
      {changed ? (
        <p role="status">Узел изменился или недоступен. Откройте карточку заново.</p>
      ) : (
        <Report
          key={[
            attempt,
            props.config.id,
            props.config.client_name,
            isEnabled('logs_dashboard'),
            isEnabled('traffic_sync'),
          ].join(':')}
          {...props}
          nodeId={activeNode.id}
          awg={isEnabled('awg2') && props.config.vpn_type === 'amneziawg2'}
          logs={isEnabled('logs_dashboard')}
          traffic={isEnabled('traffic_sync')}
          close={close}
          force={attempt > 0}
          refresh={() => retry((n) => n + 1)}
        />
      )}
    </>
  )
}

type ReportProps = Props & {
  nodeId: number
  awg: boolean
  logs: boolean
  traffic: boolean
  force: boolean
  refresh: () => void
  close: () => void
}

function Report({ config, policy, nodeId, isOnline, localIp, awg, logs, traffic, force, refresh, close }: ReportProps) {
  const [overview, setOverview] = useState<MonitoringOverview | null>()
  const [history, setHistory] = useState<TrafficClientSessions | null>()
  const [layer, setLayer] = useState<Awg2StatusResponse | null>()
  const name = config.client_name
  const vpn = config.vpn_type
  useEffect(() => {
    let current = true
    if (logs) {
      void getMonitoring('node', 'raw', { bypassCache: force })
        .then((data) => {
          if (current) setOverview(data.node_id == null || data.node_id === nodeId ? data : null)
        })
        .catch(() => {
          if (current) setOverview(null)
        })
    }
    if (awg) {
      void getAwg2Health()
        .then(async (health) => {
          if (!current || (health.node_id != null && health.node_id !== nodeId)) return null
          return health.installed ? getAwg2Status() : { installed: false, node_id: health.node_id }
        })
        .then((status) => {
          if (current) setLayer(status?.node_id == null || status.node_id === nodeId ? status : null)
        })
        .catch(() => {
          if (current) setLayer(null)
        })
    }
    if (traffic) {
      void getTrafficClientSessions(name, vpn)
        .then((data) => {
          if (current) setHistory(data.node_id == null || data.node_id === nodeId ? data : null)
        })
        .catch(() => {
          if (current) setHistory(null)
        })
    }
    return () => {
      current = false
    }
  }, [nodeId, name, vpn, awg, logs, traffic, force])

  const loading = (awg && layer === undefined) || (logs && overview === undefined) || (traffic && history === undefined)
  const prefix = vpn === 'openvpn' ? 'openvpn-server@' : vpn === 'wireguard' ? 'wg-quick@' : null
  const services = prefix ? (overview?.services.filter((service) => service.name.startsWith(prefix)) ?? []) : []
  const active = services.filter((service) => service.active).length
  const stopped = services.filter((service) => ['inactive', 'failed'].includes(service.status)).length
  const allDown = services.length > 0 && stopped === services.length
  const ovpn =
    vpn === 'openvpn'
      ? overview?.openvpn_clients.find((c) => c.common_name.toLowerCase() === name.toLowerCase())
      : undefined
  const peers =
    vpn === 'wireguard' ? overview?.wireguard_peers : vpn === 'amneziawg2' ? overview?.amneziawg2_peers : undefined
  const peer = peers?.find((p) => p.client_name?.toLowerCase() === name.toLowerCase() && isWireGuardOnline(p))
  const live = ovpn ?? peer
  const unavailable =
    !overview || (vpn === 'openvpn' && overview.openvpn_data_source === 'none') || (vpn === 'amneziawg2' && !peers)
  const until = [policy?.access_until, policy?.expires_at, config.expires_at, config.cert_expires_at]
    .map(parseTimestamp)
    .filter((v): v is Date => v !== null)
    .sort((a, b) => a.getTime() - b.getTime())[0]
  const exhausted =
    policy?.traffic_limit_exceeded ||
    policy?.block_reason === 'traffic_limit' ||
    (!!policy?.traffic_limit_bytes && policy.traffic_bytes_left === 0)
  const expired = accessTone(config, policy) === 'expired' || (until && until.getTime() <= Date.now())
  const problem = exhausted
    ? 'Лимит трафика исчерпан'
    : policy?.is_blocked
      ? 'Доступ заблокирован'
      : expired
        ? 'Срок доступа истёк'
        : layer?.installed === false
          ? 'AWG 2.0 не установлен на узле'
          : allDown
            ? 'Службы остановлены'
            : null
  const reason =
    problem ||
    (live
      ? 'Подключение активно'
      : logs && overview === undefined
        ? 'Проверяем подключение…'
        : unavailable
          ? 'Нет данных о подключении'
          : isOnline && config.ha
            ? 'В группе HA есть подключение, на этом узле сессии нет'
            : 'Нет активной сессии на узле')
  const Icon = problem ? TriangleAlert : live ? CheckCircle2 : CircleHelp
  const network = live?.geo_label || [live?.location_label || live?.city, live?.isp].filter(Boolean).join(' · ')
  const sources = [...(history?.by_source ?? [])].sort(
    (a, b) => (parseTimestamp(b.last_seen_at)?.getTime() ?? 0) - (parseTimestamp(a.last_seen_at)?.getTime() ?? 0),
  )
  const checks = [
    [
      'Мониторинг узла',
      !logs
        ? 'Отключён'
        : overview === null
          ? 'Недоступен'
          : overview?.served_from_cache
            ? 'Из кеша'
            : overview
              ? 'На связи'
              : 'Загрузка…',
    ],
    ...(prefix
      ? [['Службы VPN', !services.length ? 'Нет данных' : active + ' из ' + services.length + ' работают']]
      : []),
    ...(awg
      ? [
          [
            'AWG 2.0',
            layer === undefined
              ? 'Проверяем…'
              : !layer
                ? 'Нет данных'
                : layer.installed
                  ? 'Установлен'
                  : 'Не установлен',
          ],
        ]
      : []),
    [
      'Доступ',
      policy?.is_blocked
        ? 'Заблокирован'
        : expired
          ? 'Срок истёк'
          : until
            ? 'До ' + formatDate(until)
            : policy
              ? 'Без срока'
              : 'Нет данных',
    ],
    [
      'Остаток трафика',
      !policy
        ? 'Нет данных'
        : !policy.traffic_limit_bytes
          ? 'Без лимита'
          : policy.traffic_bytes_left_human ||
            (policy.traffic_bytes_left == null ? 'Нет данных' : formatBytes(Math.max(0, policy.traffic_bytes_left))),
    ],
    ['IP в VPN', config.local_ip || localIp || '—'],
    [
      live ? 'Внешний IP' : 'Последний IP профиля',
      live?.client_ip || live?.display_address || (!live && sources[0]?.client_ip) || '—',
    ],
    [
      'Сеть',
      network ||
        (!live && (sources[0]?.geo_label || [sources[0]?.city, sources[0]?.isp].filter(Boolean).join(' · '))) ||
        '—',
    ],
  ]
  const query = new URLSearchParams({ tab: 'traffic', client: name, protocol: vpn })
  return (
    <>
      <strong role="status" data-tone={problem ? 'bad' : live ? 'good' : 'muted'}>
        <Icon size={18} />
        {reason}
      </strong>
      {layer?.expiry_failure && (
        <section className="care-evidence">
          <b>Сбой очистки просроченных клиентов AWG 2.0</b>
          <p>
            {layer.expiry_failure.missing_profile === name
              ? 'В расписании есть этот клиент, но файл профиля отсутствует.'
              : 'На узле могла сохраниться часть просроченных доступов.'}
          </p>
          <Link to="/protocols/awg2" onClick={close}>
            Открыть AWG 2.0 <ChevronRight size={14} />
          </Link>
        </section>
      )}
      <dl>
        {checks.map(([key, value]) => (
          <div key={key}>
            <dt>{key}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {traffic && (
        <section>
          <h4>История подключений</h4>
          {history === undefined ? (
            <p>Загрузка…</p>
          ) : !history ? (
            <p>Не удалось загрузить историю.</p>
          ) : !history.by_source.length ? (
            <p>Истории пока нет.</p>
          ) : (
            <>
              <p>
                Последняя активность по IP для всех протоколов профиля{history.ha_aggregated ? ' на узлах HA' : ''}.
              </p>
              {sources.slice(0, 5).map((source) => (
                <div key={source.client_ip} className="care-event">
                  <time>
                    {formatDateTime(source.last_seen_at, {
                      day: '2-digit',
                      month: '2-digit',
                      hour: '2-digit',
                      minute: '2-digit',
                    })}
                  </time>
                  <div>
                    {source.client_ip}
                    <p>{source.geo_label || [source.city, source.isp].filter(Boolean).join(' · ')}</p>
                  </div>
                </div>
              ))}
            </>
          )}
        </section>
      )}
      {logs && vpn === 'openvpn' && <ClientEvents name={name} />}
      <footer>
        {logs && (
          <Link to="/monitoring?tab=services" state={{ fromMonitoring: true }} onClick={close}>
            Службы <ChevronRight />
          </Link>
        )}
        {traffic && (
          <Link to={'/monitoring?' + query} state={{ fromMonitoring: true }} onClick={close}>
            Трафик <ChevronRight />
          </Link>
        )}
        {logs && vpn === 'openvpn' && (
          <Link
            to={`/monitoring?tab=logs&log=openvpn-events&event=${encodeURIComponent(name)}`}
            state={{ fromMonitoring: true }}
            onClick={close}
          >
            События OpenVPN <ChevronRight />
          </Link>
        )}
        {(logs || traffic || awg) && (
          <button type="button" disabled={loading} onClick={refresh}>
            <RefreshCw />
            Обновить
          </button>
        )}
      </footer>
    </>
  )
}

// The management socket may strip timestamps, so this is a tail, never a timed error count.
function ClientEvents({ name }: { name: string }) {
  const [expanded, setExpanded] = useState(false)
  const [entries, setEntries] = useState<{ profile: string; line: string }[] | null>()
  useEffect(() => {
    if (!expanded) return
    let current = true
    void getOpenVpnEvents()
      .then(({ profiles }) => {
        if (!current) return
        const events = profiles.flatMap((profile) =>
          profile.recent_lines
            .filter((line) => line.split(/[^a-zA-Z0-9_-]+/).includes(name))
            .map((line) => ({ profile: profile.profile, line })),
        )
        setEntries(events)
      })
      .catch(() => {
        if (current) setEntries(null)
      })
    return () => {
      current = false
    }
  }, [expanded, name])
  return (
    <details className="care-events" onToggle={(event) => setExpanded(event.currentTarget.open)}>
      <summary>События OpenVPN для {name}</summary>
      {entries === undefined ? (
        <p>Проверяем журнал…</p>
      ) : entries === null ? (
        <p>Не удалось получить события.</p>
      ) : !entries.length ? (
        <p>В последних записях нет упоминаний клиента.</p>
      ) : (
        entries.map(({ profile, line }, index) => (
          <div key={index}>
            <b>{profile}</b>
            <p>{line}</p>
          </div>
        ))
      )}
    </details>
  )
}
