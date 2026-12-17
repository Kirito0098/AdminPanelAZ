import { buildHaSelectorOptions, type HaSelectorOption } from '@/lib/haNodeScope'
import { findNodeHaMembership } from '@/lib/nodeHa'
import type { Node, NodeSyncGroup } from '@/types'

export const PROXY_LINK_NONE = 'none'

type ProxyLinkTarget = {
  kind: 'ha' | 'vpn' | 'missing'
  /** e.g. HA «Europe» or vpn-eu-1 */
  label: string
  /** Group or node name without prefix */
  shortLabel: string
  vpnNodeId: number
  vpnNodeName?: string
  haGroupId?: number
  haGroupName?: string
}

export function resolveProxyLinkTarget(
  linkedVpnNodeId: number | null | undefined,
  nodes: Node[],
  syncGroups: NodeSyncGroup[],
): ProxyLinkTarget | null {
  if (linkedVpnNodeId == null) return null

  const vpn = nodes.find((node) => node.id === linkedVpnNodeId)
  const membership = findNodeHaMembership(linkedVpnNodeId, syncGroups)

  if (membership) {
    return {
      kind: 'ha',
      label: `HA «${membership.groupName}»`,
      shortLabel: membership.groupName,
      vpnNodeId: linkedVpnNodeId,
      vpnNodeName: vpn?.name,
      haGroupId: membership.groupId,
      haGroupName: membership.groupName,
    }
  }

  if (vpn) {
    return {
      kind: 'vpn',
      label: vpn.name,
      shortLabel: vpn.name,
      vpnNodeId: linkedVpnNodeId,
      vpnNodeName: vpn.name,
    }
  }

  return {
    kind: 'missing',
    label: `узел #${linkedVpnNodeId} (не найден)`,
    shortLabel: `#${linkedVpnNodeId}`,
    vpnNodeId: linkedVpnNodeId,
  }
}

/** Select value for create/edit forms (`none` | `group:id` | `node:id`). */
export function resolveProxyLinkSelectorValue(
  linkedVpnNodeId: number | null | undefined,
  nodes: Node[],
  syncGroups: NodeSyncGroup[],
): string {
  if (linkedVpnNodeId == null) return PROXY_LINK_NONE

  const membership = findNodeHaMembership(linkedVpnNodeId, syncGroups)
  if (membership) {
    return `group:${membership.groupId}`
  }

  if (nodes.some((node) => node.id === linkedVpnNodeId)) {
    return `node:${linkedVpnNodeId}`
  }

  // Orphan link: keep a node: key so the select can show a fallback item
  return `node:${linkedVpnNodeId}`
}

export function linkedVpnNodeIdFromSelectorValue(
  value: string,
  options: HaSelectorOption[],
): number | null {
  if (!value || value === PROXY_LINK_NONE) return null

  if (value.startsWith('group:')) {
    const groupId = Number(value.slice('group:'.length))
    const option = options.find((item) => item.type === 'group' && item.groupId === groupId)
    return option && option.type === 'group' ? option.primaryNodeId : null
  }

  if (value.startsWith('node:')) {
    const nodeId = Number(value.slice('node:'.length))
    return Number.isFinite(nodeId) && nodeId > 0 ? nodeId : null
  }

  return null
}

export function proxyLinkSelectorOptions(nodes: Node[], syncGroups: NodeSyncGroup[]): HaSelectorOption[] {
  return buildHaSelectorOptions(nodes, syncGroups)
}

export function proxyLinkedToVpnNode(
  linkedVpnNodeId: number | null | undefined,
  vpnNodeId: number | null | undefined,
  syncGroups: NodeSyncGroup[],
): boolean {
  if (linkedVpnNodeId == null || vpnNodeId == null) return false
  if (linkedVpnNodeId === vpnNodeId) return true
  const linkedMembership = findNodeHaMembership(linkedVpnNodeId, syncGroups)
  const nodeMembership = findNodeHaMembership(vpnNodeId, syncGroups)
  return Boolean(
    linkedMembership && nodeMembership && linkedMembership.groupId === nodeMembership.groupId,
  )
}

function editableVpnNodeId(
  node: Node,
  vpnNodes: Node[],
  syncGroups: NodeSyncGroup[],
): number {
  const membership = findNodeHaMembership(node.id, syncGroups)
  if (!membership) return node.id
  const group = syncGroups.find((item) => item.id === membership.groupId)
  if (
    group &&
    group.primary_node_id !== node.id &&
    vpnNodes.some((item) => item.id === group.primary_node_id)
  ) {
    return group.primary_node_id
  }
  return node.id
}

export function pickDefaultRemotesNodeId(
  vpnNodes: Node[],
  proxyNodes: Node[],
  activeNode: Node | null,
  syncGroups: NodeSyncGroup[],
): number | null {
  if (vpnNodes.length === 0) return null
  if (activeNode) {
    const activeVpn = vpnNodes.find((node) => node.id === activeNode.id)
    if (activeVpn) return editableVpnNodeId(activeVpn, vpnNodes, syncGroups)
  }
  for (const proxy of proxyNodes) {
    const linkedId = proxy.linked_vpn_node_id
    if (linkedId == null) continue
    const linkedVpn = vpnNodes.find((node) => node.id === linkedId)
    if (linkedVpn) return editableVpnNodeId(linkedVpn, vpnNodes, syncGroups)
    const membership = findNodeHaMembership(linkedId, syncGroups)
    if (membership) {
      const group = syncGroups.find((item) => item.id === membership.groupId)
      const primary = group
        ? vpnNodes.find((node) => node.id === group.primary_node_id)
        : undefined
      if (primary) return primary.id
    }
  }
  return editableVpnNodeId(vpnNodes[0], vpnNodes, syncGroups)
}
