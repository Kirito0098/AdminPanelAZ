import type { Node, NodeSyncGroup } from '@/types'
import { getNodeMeta } from './nodeHelpers'
import { isProxyNode } from './nodeKind'

export const fleetTabs = ['overview', 'nodes', 'proxy', 'ha', 'map', 'history', 'settings'] as const
export type FleetTab = (typeof fleetTabs)[number]

export function routeTarget(proxy: Node, vpn: Node[]) {
  // A monitoring link does not define packet forwarding. Shared IPs may be ambiguous.
  const ip = proxy.destination_ip?.trim()
  if (!ip) return null
  const targets = vpn.filter((n) => !isProxyNode(n) && (n.host === ip || getNodeMeta(n).serverIp === ip))
  return targets.length === 1 ? targets[0] : null
}

export function groupFor(node: Node, groups: NodeSyncGroup[]) {
  return groups.find((g) => g.primary_node_id === node.id || g.replica_node_ids.includes(node.id))
}

export function haState(g: NodeSyncGroup) {
  if (g.sync_status === 'pending') return 'Синхронизация…'
  if (g.sync_status === 'failed') return g.last_sync_error || 'Ошибка синхронизации'
  if (g.sync_status === 'drift' || (g.ready === false && !g.awaiting_first_sync))
    return g.last_verify_result?.summary || 'Группа не готова к переключению'
  if (g.awaiting_first_sync) return 'Нужна первая синхронизация'
  return g.sync_status === 'synced' ? 'Синхронизировано' : 'Статус неизвестен'
}

export function nodeIssue(node: Node, nodes: Node[]) {
  const meta = getNodeMeta(node)
  if (node.status !== 'online')
    return (
      meta.lastLinkError?.message ||
      meta.lastError ||
      (node.status === 'offline' ? 'Узел недоступен' : 'Нет данных о состоянии узла')
    )
  if (isProxyNode(node)) {
    if (!node.destination_ip) return 'Адрес назначения не задан'
    const target = routeTarget(node, nodes)
    if (!target) return 'Назначение вне списка VPN или адрес неоднозначен'
    if (target.status !== 'online') return 'Прокси в сети, связь с «' + target.name + '» не подтверждена'
  }
  const { services_active: active, services_total: total } = node.metadata ?? {}
  if (typeof active === 'number' && typeof total === 'number' && active < total)
    return 'Активно служб ' + active + ' из ' + total
  if (meta.tlsMismatch) return 'Настройки TLS панели и агента различаются'
  return null
}

export interface FleetProps {
  nodes: Node[]
  active: Node | null
  groups: NodeSyncGroup[]
  proxyEnabled: boolean
  open: (node: Node) => void
  setView: (key: FleetTab) => void
}
