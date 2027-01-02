import { useState, useLayoutEffect, useRef } from 'react'
import {
  Network,
  Server,
  Layers3,
  Waypoints,
  ArrowRight,
  ArrowDown,
  RefreshCw,
  Settings2,
  MonitorCog,
  ChevronRight,
  Users,
  Globe2,
} from 'lucide-react'

import type { Node, NodeSyncGroup } from '@/types'
import { statusLabels } from '@/components/NodeSelector'
import { isProxyNode } from './nodeKind'
import { groupFor, haState, nodeIssue, routeTarget, type FleetProps } from './infrastructure'

interface Branch {
  key: string
  ha?: NodeSyncGroup
  servers: Node[]
  proxies: Node[]
}

function branchesFor(nodes: Node[], groups: NodeSyncGroup[]) {
  const vpn = nodes.filter((n) => !isProxyNode(n))
  const branches = new Map<string, Branch>()
  for (const n of vpn) {
    const ha = groupFor(n, groups)
    const key = ha ? 'g' + ha.id : 'n' + n.id
    const branch = branches.get(key) ?? { key, ha, servers: [] as Node[], proxies: [] as Node[] }
    if (ha?.primary_node_id === n.id) branch.servers.unshift(n)
    else branch.servers.push(n)
    branches.set(key, branch)
  }
  const branchesList = [...branches.values()]
  const detached: Node[] = []
  for (const p of nodes.filter(isProxyNode)) {
    const target = routeTarget(p, vpn)
    const branch = target && branchesList.find((b) => b.servers.includes(target))
    if (branch) branch.proxies.push(p)
    else detached.push(p)
  }
  return { branches: branchesList, detached }
}

type Point = { x: number; y: number }

function SeparatePanel({ layout }: { layout: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const [lines, setLines] = useState<({ points: Point[]; path: string } | null)[]>([])
  useLayoutEffect(() => {
    const panel = ref.current
    const stage = panel?.parentElement
    if (!panel || !stage || typeof ResizeObserver === 'undefined') return
    const targets = Array.from(stage.querySelectorAll('.nt-unit,.nt-machine[data-proxy=true]'))
    const draw = () => {
      const base = stage.getBoundingClientRect()
      const server = panel.getBoundingClientRect()
      const y = server.top - base.top + server.height / 2
      const sides: Point[][] = [[], []]
      for (const target of targets) {
        const r = target.getBoundingClientRect()
        const right = r.left + r.width / 2 > base.left + base.width / 2 + 1
        sides[+right].push({ x: (right ? r.right : r.left) - base.left, y: r.top - base.top + r.height / 2 })
      }
      setLines(
        sides.map((points, i) => {
          if (!points.length) return null
          const rail = i ? base.width - 10 : 10
          const start = (i ? server.right : server.left) - base.left
          const end = Math.min(...points.map((p) => p.y))
          return {
            points,
            path:
              'M ' +
              start +
              ' ' +
              y +
              ' H ' +
              (rail + (i ? -7 : 7)) +
              ' Q ' +
              rail +
              ' ' +
              y +
              ' ' +
              rail +
              ' ' +
              (y - 7) +
              ' V ' +
              end +
              points.map((p) => ' M ' + rail + ' ' + p.y + ' H ' + p.x).join(''),
          }
        }),
      )
    }
    const observer = new ResizeObserver(draw)
    ;[stage, panel, ...targets].forEach((el) => observer.observe(el))
    draw()
    return () => observer.disconnect()
  }, [layout])
  return (
    <>
      <svg aria-hidden="true" className="nt-admin-links">
        {lines.map(
          (line, i) =>
            line && (
              <g key={i}>
                <path d={line.path} />
                {line.points.map((p, j) => (
                  <circle key={j} cx={p.x} cy={p.y} r="3" />
                ))}
              </g>
            ),
        )}
      </svg>
      <div className="nt-dedicated" ref={ref} role="status">
        <MonitorCog size={23} />
        <div>
          <b>Панель управления</b>
          <small>Отдельный сервер</small>
        </div>
      </div>
    </>
  )
}

function Machine({
  node: n,
  active,
  open,
  nodes,
  groups,
}: { node: Node } & Pick<FleetProps, 'open' | 'active' | 'nodes' | 'groups'>) {
  const proxy = isProxyNode(n)
  const group = groupFor(n, groups)
  const issue = nodeIssue(n, nodes)
  const state = n.status === 'offline' ? 'bad' : n.status === 'unknown' ? 'unknown' : issue ? 'warn' : 'ok'
  const Icon = proxy ? Waypoints : Server
  const role = proxy ? 'Прокси' : group ? (group.primary_node_id === n.id ? 'Основной' : 'Резервный') : 'VPN-узел'
  return (
    <button
      className="nt-machine"
      data-proxy={proxy}
      data-state={state}
      onClick={() => open(n)}
      aria-label={'Открыть узел ' + n.name}
    >
      <span className="nt-type">
        <Icon size={15} />
        {role}
        {n.id === active?.id && <em>Активный</em>}
      </span>
      <strong>
        {n.name}
        <ChevronRight size={15} />
      </strong>
      <span className="nt-host">
        {n.host}
        {n.is_local && (
          <span className="nt-badge">
            <MonitorCog size={13} />
            Панель
          </span>
        )}
      </span>
      <span className="nt-data">
        <span>
          <i />
          {statusLabels[n.status]}
        </span>
        {n.client_count != null && (
          <span title="Клиенты узла">
            <Users size={13} />
            {n.client_count}
          </span>
        )}
        {proxy && n.destination_ip && (
          <span title="Адрес назначения">
            <ArrowRight size={13} />
            {n.destination_ip}
          </span>
        )}
      </span>
      {issue && <span className="nt-note">{issue}</span>}
    </button>
  )
}

export function Topology({ nodes, active, open, setView, groups, proxyEnabled }: FleetProps) {
  const { branches, detached } = branchesFor(nodes, groups)
  const vpn = nodes.filter((n) => !isProxyNode(n))
  const host = vpn.find((n) => n.is_local)
  const [filter, setFilter] = useState('all')
  const shown = branches.filter((b) => filter === 'all' || (filter === 'ha' ? b.ha : b.proxies.length))

  const machine = (n: Node) => <Machine key={n.id} node={n} active={active} nodes={nodes} groups={groups} open={open} />
  const count = nodes.filter(isProxyNode).length
  const nHa = branches.filter((b) => b.ha).length
  const compact = shown.length > 2 || shown.some((b) => b.servers.length > 2 || b.proxies.length > 1)
  return (
    <section className="nt" aria-label="Схема инфраструктуры">
      <header>
        <h2>Маршруты подключения</h2>
        <div className="nt-switch">
          {[
            ['all', 'Все узлы', nodes.length],
            ['ha', 'HA', nHa],
            ['proxy', 'Прокси', count],
          ].map(
            ([k, t, c]) =>
              (proxyEnabled || k !== 'proxy') && (
                <button key={k} aria-pressed={filter === k} onClick={() => setFilter(String(k))}>
                  {t} <span>{c}</span>
                </button>
              ),
          )}
        </div>
      </header>
      <div className="nt-stage" data-stack={compact} data-dedicated={!host}>
        <div
          className="nt-branches"
          style={{ gridTemplateColumns: shown.map((b) => (b.ha ? '1.85fr' : '1fr')).join(' ') }}
        >
          {shown.map((b) => {
            const ha = b.ha
            const failed = ha?.sync_status === 'failed' || ha?.sync_status === 'drift' || ha?.ready === false
            return (
              <div key={b.key} className="nt-branch">
                <div className="nt-entry">
                  {b.proxies.length ? (
                    b.proxies.map((p) => {
                      const target = routeTarget(p, vpn)!
                      const link = vpn.find((n) => n.id === p.linked_vpn_node_id)
                      return (
                        <div className="nt-route" key={p.id}>
                          <div className="nt-source">
                            <Users size={15} />
                            Клиенты
                          </div>
                          <div className="nt-wire">
                            <ArrowDown size={16} />
                          </div>
                          {machine(p)}
                          {filter === 'proxy' && (
                            <small>Привязка · {link ? groupFor(link, groups)?.name || link.name : 'нет'}</small>
                          )}
                          <div className="nt-wire nt-to" data-down={target.status !== 'online'}>
                            <ArrowDown size={16} />
                            <span>{target.name}</span>
                          </div>
                        </div>
                      )
                    })
                  ) : (
                    <div className="nt-route">
                      <div className="nt-source">
                        <Users size={15} />
                        Клиенты
                      </div>
                      <div className="nt-wire">
                        <ArrowDown size={16} />
                      </div>
                    </div>
                  )}
                </div>
                <section className="nt-unit" data-ha={!!ha} data-failed={failed}>
                  {ha ? (
                    <button className="nt-group" onClick={() => setView('ha')} title="Настройки синхронизации">
                      <Layers3 size={17} />
                      <b>HA · {ha.name}</b>
                      <Settings2 size={15} />
                    </button>
                  ) : (
                    <div className="nt-group">
                      <Network size={16} />
                      Независимый узел
                    </div>
                  )}
                  <div className="nt-caption">
                    {ha ? (
                      <>
                        <Globe2 size={13} />
                        {ha.shared_domain}
                      </>
                    ) : (
                      'Без резервирования'
                    )}
                  </div>
                  {filter === 'proxy' ? (
                    <div className="nt-targets">
                      {b.servers.map((n) => (
                        <button key={n.id} onClick={() => open(n)}>
                          <span>
                            <Server size={15} />
                            {n.name}
                            {host?.id === n.id && <MonitorCog size={15} aria-label="Панель" />}
                          </span>
                          <small>{n.host}</small>
                        </button>
                      ))}
                    </div>
                  ) : (
                    <div className="nt-pair">
                      {b.servers.map((n, i) => (
                        <div key={n.id}>
                          {i > 0 && (
                            <div className="nt-sync" title="Синхронизация с основного узла">
                              <ArrowRight size={17} />
                            </div>
                          )}
                          {machine(n)}
                        </div>
                      ))}
                    </div>
                  )}
                  {ha && (
                    <div className="nt-state">
                      <RefreshCw size={13} />
                      {haState(ha)}
                    </div>
                  )}
                </section>
              </div>
            )
          })}
        </div>
        {!shown.length && (
          <p className="nt-empty">{filter === 'ha' ? 'HA-групп пока нет' : 'Нет связанных VPN-узлов'}</p>
        )}
        {filter !== 'ha' && !!detached.length && (
          <div className="nt-orphans">
            <h3>Прокси вне известных маршрутов</h3>
            {detached.map(machine)}
          </div>
        )}
        {!host && (
          <SeparatePanel
            layout={JSON.stringify([
              filter,
              shown.map((b) => [b.key, b.proxies.map((p) => p.id)]),
              detached.map((p) => p.id),
            ])}
          />
        )}
      </div>
      <footer>
        <span>Путь клиента</span>
        <span>Синхронизация HA</span>
        {!host && <span>Управление</span>}
      </footer>
      <div className="nt-management">
        <MonitorCog size={19} />
        <div>
          <b>Панель управления</b>
          <small>{host ? 'На узле · ' + host.name : 'Отдельный сервер'} · вне маршрута клиентов</small>
        </div>
      </div>
    </section>
  )
}
