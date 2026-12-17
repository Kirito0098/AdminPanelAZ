import { formatDateTime } from '@/lib/datetime'
import type { Node, NodeTransportId } from '@/types'
import { isProxyNode } from './nodeKind'

export function getSelectedNodes(nodes: Node[], selectedNodeIds: number[]) {
  const idSet = new Set(selectedNodeIds)
  return nodes.filter((node) => idSet.has(node.id))
}

export function getNodeMeta(node: Node) {
  const meta = node.metadata ?? {}
  const servicesActive = typeof meta.services_active === 'number' ? meta.services_active : null
  const servicesTotal = typeof meta.services_total === 'number' ? meta.services_total : null
  const lastLinkError =
    meta.last_link_error && typeof meta.last_link_error === 'object'
      ? (meta.last_link_error as { code?: string; message?: string; hint?: string; at?: string })
      : null
  return {
    serverIp: typeof meta.server_ip === 'string' ? meta.server_ip : null,
    servicesLabel:
      servicesActive !== null && servicesTotal !== null ? `${servicesActive}/${servicesTotal}` : null,
    agentVersion: typeof meta.agent_version === 'string' ? meta.agent_version : null,
    lastError: typeof meta.last_error === 'string' ? meta.last_error : null,
    lastHealthOkAt: typeof meta.last_health_ok_at === 'string' ? meta.last_health_ok_at : null,
    uptimeSec: typeof meta.uptime_sec === 'number' ? meta.uptime_sec : null,
    listenTls: typeof meta.listen_tls === 'boolean' ? meta.listen_tls : null,
    expectedTls: typeof meta.expected_tls === 'boolean' ? meta.expected_tls : null,
    tlsMismatch: Boolean(meta.tls_mismatch),
    lastLinkError,
  }
}

export function formatLastSeen(lastSeen?: string | null) {
  if (!lastSeen) return null
  return formatDateTime(lastSeen)
}

export function isWrongVersionSslError(error: string) {
  return /WRONG_VERSION_NUMBER|wrong version number/i.test(error)
}

export function nodeTransportId(node: Node): NodeTransportId {
  const raw = (node.transport || (node.mtls_enabled ? 'mtls' : 'http')).toLowerCase()
  if (raw === 'mtls' || raw === 'ssh') return raw
  return 'http'
}

export function nodeUsesInsecureHttp(node: Node): boolean {
  return !node.is_local && nodeTransportId(node) === 'http'
}

export function mtlsSwitchCandidates(nodes: Node[]): Node[] {
  return nodes.filter(
    (node) => !node.is_local && !isProxyNode(node) && nodeTransportId(node) === 'http',
  )
}

export function rollingUpdateCandidates(nodes: Node[]): Node[] {
  return nodes.filter((node) => !node.is_local && !isProxyNode(node))
}

/** Зеркало backend/app/routers/node_sync.py::_is_bare_host: значение уходит в OPENVPN_HOST/WIREGUARD_HOST. */
export function isBareHost(value: string): boolean {
  const host = value.trim()
  if (!host || host.length > 253 || host.startsWith('.') || host.endsWith('.') || host.includes('..')) {
    return false
  }
  if (/\s/.test(host) || /[/:@?#]/.test(host)) return false
  return host.split('.').every((label) => label && !label.startsWith('-') && !label.endsWith('-'))
}

/**
 * Ошибка формата домена HA-группы или null.
 * Значение, равное сохранённому, разрешено: легаси-группу иначе нельзя было бы переименовать.
 */
export function sharedDomainError(value: string, previous?: string | null): string | null {
  const host = value.trim()
  if (!host) return null
  if (previous != null && host === previous.trim()) return null
  if (isBareHost(host)) return null
  return 'Домен должен быть именем хоста или IPv4 без схемы, порта и пути (например ovpn.example.com или 10.0.0.5)'
}
