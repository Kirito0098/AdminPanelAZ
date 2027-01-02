import { useState } from 'react'
import {
  LayoutDashboard,
  Layers,
  Waypoints,
  ArrowRight,
  Server,
  Network,
  History,
  Settings2,
  Activity,
  type LucideIcon,
} from 'lucide-react'
import { ApiError, checkNodeHealth, getProxyNodeStatus } from '@/api/client'
import AppDialog from '@/components/shared/AppDialog'
import { Button } from '@/components/ui/button'
import { statusLabels } from '@/components/NodeSelector'
import { isProxyNode } from './nodeKind'
import { linkReason, type RouteReport } from './routeReports'
export type { RouteReport } from './routeReports'
import { groupFor, haState, nodeIssue, routeTarget, fleetTabs, type FleetProps, type FleetTab } from './infrastructure'
import type { Node } from '@/types'

const tabs: Record<FleetTab, [string, LucideIcon]> = {
  overview: ['Обзор', LayoutDashboard],
  nodes: ['VPN-узлы', Server],
  proxy: ['Прокси', Waypoints],
  ha: ['HA-группы', Layers],
  map: ['Схема', Network],
  history: ['История', History],
  settings: ['Настройки', Settings2],
}
export function FleetNav({
  view,
  setView,
  proxyEnabled,
  historyEnabled,
}: {
  view: FleetTab
  setView: FleetProps['setView']
  proxyEnabled: boolean
  historyEnabled: boolean
}) {
  return (
    <nav className="fl-nav" aria-label="Инфраструктура">
      {fleetTabs
        .filter((key) => (key !== 'proxy' || proxyEnabled) && (key !== 'history' || historyEnabled))
        .map((key) => {
          const [title, Icon] = tabs[key]
          return (
            <button key={key} aria-pressed={view === key} onClick={() => setView(key)}>
              <Icon size={16} />
              {title}
            </button>
          )
        })}
    </nav>
  )
}

const online = (list: Node[]) => list.filter((n) => n.status === 'online').length + ' из ' + list.length + ' в сети'

export function FleetOverview({
  nodes,
  active,
  groups,
  proxyEnabled,
  open,
  setView,
  diagnose,
  groupsKnown,
}: { diagnose: () => void; groupsKnown: boolean } & FleetProps) {
  const vpn = nodes.filter((n) => !isProxyNode(n))
  const proxies = nodes.filter(isProxyNode)
  const alerts = nodes.filter((n) => nodeIssue(n, nodes))
  const failures = groups.filter(
    (g) => g.sync_status === 'failed' || g.sync_status === 'drift' || g.ready === false || g.awaiting_first_sync,
  )
  function link(n: Node) {
    const Icon = isProxyNode(n) ? Waypoints : Server
    return (
      <button key={n.id} onClick={() => open(n)}>
        <Icon size={15} />
        {n.name}
        <small data-status={n.status}>{statusLabels[n.status]}</small>
      </button>
    )
  }
  return (
    <>
      <div className="fl-info">
        <span>
          <i data-warn={!!(alerts.length + failures.length)} />
          {online(nodes)}
        </span>
        <span>Активный узел · {active?.name || 'не выбран'}</span>
      </div>
      <div className="fi-summary">
        {(['nodes', 'proxy', 'ha'] as const).map((key) => {
          if (key === 'proxy' && !proxyEnabled) return null
          const [title, Icon] = tabs[key]
          return (
            <button key={key} onClick={() => setView(key)}>
              <Icon size={18} />
              <b>{title}</b>
              <ArrowRight size={15} />
              <span>
                {key === 'ha'
                  ? !groupsKnown
                    ? 'Статус неизвестен'
                    : 'Синхронизировано · ' +
                      groups.filter((g) => g.sync_status === 'synced' && g.ready !== false && !g.awaiting_first_sync)
                        .length +
                      ' из ' +
                      groups.length
                  : online(key === 'nodes' ? vpn : proxies)}
              </span>
            </button>
          )
        })}
      </div>
      {!!(alerts.length + failures.length) && (
        <section className="fl-box fi-alert">
          <h2>Требуют внимания · {alerts.length + failures.length}</h2>
          {failures.map((g) => (
            <button key={g.id} onClick={() => setView('ha')}>
              <b>HA · {g.name}</b>
              <span>{haState(g)}</span>
              <ArrowRight size={15} />
            </button>
          ))}
          {alerts.map((n) => (
            <button key={n.id} onClick={() => open(n)}>
              <b>{n.name}</b>
              <span>{nodeIssue(n, nodes)}</span>
              <ArrowRight size={15} />
            </button>
          ))}
        </section>
      )}
      <section className="fl-box fi-routes">
        <header>
          <h2>Маршруты подключения</h2>
          <Button variant="outline" size="sm" onClick={diagnose} disabled={!nodes.length}>
            <Activity size={15} />
            Проверить маршрут
          </Button>
        </header>
        {vpn.map((n) => {
          const matches = proxies.filter((p) => routeTarget(p, vpn)?.id === n.id)
          const group = groupFor(n, groups)
          return (
            <div key={n.id}>
              <div>
                {matches.length ? (
                  matches.map(link)
                ) : (
                  <small>{proxyEnabled ? 'Нет привязанного маршрута' : 'Клиенты'}</small>
                )}
              </div>
              <ArrowRight size={15} />
              {link(n)}
              {group && (
                <button onClick={() => setView('ha')}>
                  HA · {group.primary_node_id === n.id ? 'Основной' : 'Резервный'}
                </button>
              )}
            </div>
          )
        })}
        {proxies
          .filter((p) => !routeTarget(p, vpn))
          .map((p) => (
            <div key={p.id}>
              {link(p)}
              <ArrowRight size={15} />
              <small>{p.destination_ip || 'Адрес не задан'}</small>
            </div>
          ))}
        {!nodes.length && <p>Добавьте первый VPN-узел.</p>}
      </section>
    </>
  )
}

function requestFailure(error: unknown) {
  return error instanceof ApiError
    ? `${linkReason(error.payload, 'Ошибка запроса')} · HTTP ${error.status}`
    : 'Ошибка связи с агентом'
}

export function ReportLines({ checks }: Pick<RouteReport, 'checks'>) {
  return (
    <div role="status">
      {checks.map(({ name, snapshot, result }, i) => (
        <div key={i} className="fi-report-line" data-result={result}>
          <strong>{name}</strong>
          <p>{snapshot}</p>
        </div>
      ))}
    </div>
  )
}

export function RouteCheck({
  nodes,
  active,
  groups,
  close,
  refresh,
  onReport,
  groupsKnown,
}: {
  close: () => void
  refresh: () => Promise<void>
  onReport: (report: RouteReport) => void
  groupsKnown: boolean
} & Pick<FleetProps, 'nodes' | 'groups' | 'active'>) {
  const [id, setId] = useState(nodes.find(isProxyNode)?.id ?? active?.id ?? nodes[0]?.id)
  const [lines, setLines] = useState<RouteReport['checks']>([])
  const [busy, setBusy] = useState(false)
  const start = nodes.find((n) => n.id === id)
  async function check() {
    if (!start || busy) return
    setBusy(true)
    setLines([])
    const checks: RouteReport['checks'] = []
    let path = start.name
    try {
      let target: Node | null = start
      if (isProxyNode(start)) {
        const status = await getProxyNodeStatus(start.id)
        target = routeTarget({ ...start, destination_ip: status.destination_ip }, nodes)
        const destination = status.destination_ip
        const snapshot = [
          status.installed ? 'Прокси установлен' : 'Прокси не установлен',
          destination && /^\d{1,3}(\.\d{1,3}){3}$/.test(destination) ? destination : null,
          !destination ? 'Адрес не задан' : !target && 'Внешний или неоднозначный адрес назначения',
          status.warn && 'Предупреждение агента прокси',
        ].filter(Boolean).join(' · ')
        checks.push({
          name: 'Прокси · ' + start.name,
          snapshot,
          result: !status.installed || status.warn || !status.destination_ip ? 'error' : target ? 'ok' : 'unknown',
          detail: snapshot,
        })
        if (target) path += ' → ' + target.name
      }
      if (target) {
        const group = groupFor(target, groups)
        const members = [
          target,
          ...nodes.filter(
            (n) =>
              group && n.id !== target?.id && (group.primary_node_id === n.id || group.replica_node_ids.includes(n.id)),
          ),
        ]
        for (const node of members) {
          const name =
            (node === target ? 'VPN · ' : group?.primary_node_id === node.id ? 'Основной · ' : 'Резервный · ') +
            node.name
          try {
            const result = await checkNodeHealth(node.id)
            const health = result.health
            const status = health.status === 'busy' ? 'unknown' : result.status
            const issue = nodeIssue({ ...node, status, metadata: health }, nodes)
            const reason = linkReason(health, linkReason(health.link_error ?? health.last_link_error, statusLabels[status]))
            const snapshot = status === 'online' && issue ? `${reason} · ${issue}` : reason
            checks.push({
              name,
              snapshot,
              detail: status !== 'online' && health.last_error ? `${reason} · ${issue}` : snapshot,
              result: status === 'unknown' ? 'unknown' : issue ? 'error' : 'ok',
            })
          } catch (error) {
            checks.push({
              name,
              detail: requestFailure(error),
              snapshot: requestFailure(error),
              result: 'error',
            })
          }
        }
        if (!groupsKnown)
          checks.push({
            name: 'HA',
            snapshot: 'Состав групп недоступен. Резервирование не проверено.',
            detail: 'Состав групп недоступен. Резервирование не проверено.',
            result: 'unknown',
          })
        else if (group) {
          const missing = members.length !== group.replica_node_ids.length + 1
          const issue = group.sync_status === 'failed' || group.sync_status === 'drift' || group.ready === false
          const state = haState({ ...group, last_sync_error: null, last_verify_result: null })
          const replicas = group.last_verify_result?.replicas ?? []
          const snapshot = [
            'Последний статус · ' + state,
            missing && 'Нет данных обо всех участниках',
            replicas.some((r) => !r.online) && 'При сверке не было связи с резервом',
            replicas.some((r) => r.mismatches.some((m) =>
              ['antizapret_settings', 'replica_change', 'host_settings'].includes(m.kind),
            )) && 'При сверке различались настройки',
          ].filter(Boolean).join(' · ')
          checks.push({
            name: 'HA · ' + group.name,
            snapshot,
            detail: snapshot,
            result: issue
              ? 'error'
              : missing || group.sync_status !== 'synced' || group.awaiting_first_sync
                ? 'unknown'
                : 'ok',
          })
        }
      }
    } catch (error) {
      checks.push({
        name: start.name,
        detail: requestFailure(error),
        snapshot: requestFailure(error),
        result: 'error',
      })
    } finally {
      setLines(checks)
      onReport({ at: new Date().toISOString(), nodeId: start.id, createdAt: start.created_at, node: start.name, path, checks })
      setBusy(false)
      void refresh()
    }
  }
  return (
    <AppDialog
      open
      onOpenChange={(v) => {
        if (!v) close()
      }}
      title="Проверка маршрута"
      description="Проверяется связь панели с агентами и назначение прокси. Прохождение клиентского трафика нужно проверять отдельно."
      size="md"
    >
      <div className="space-y-4">
        <label className="block text-sm">
          Точка входа
          <select
            className="mt-2 h-11 w-full rounded-lg border bg-background px-3"
            value={id ?? ''}
            disabled={busy}
            onChange={(e) => {
              setId(Number(e.target.value))
              setLines([])
            }}
          >
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {isProxyNode(n) ? 'Прокси' : 'VPN'} · {n.name}
              </option>
            ))}
          </select>
        </label>
        <ReportLines checks={lines} />
        <Button disabled={!start || busy} onClick={() => void check()}>
          {busy ? 'Проверяем…' : 'Проверить'}
        </Button>
      </div>
    </AppDialog>
  )
}
