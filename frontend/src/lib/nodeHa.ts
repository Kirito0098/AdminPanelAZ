import type { Node, NodeSyncGroup } from '@/types'

type NodeHaMembership = {
  groupId: number
  groupName: string
}

export type NodeHaRole = 'primary' | 'replica'

export function sameSyncGroups(a: NodeSyncGroup[], b: NodeSyncGroup[]): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

export function findNodeHaMembership(
  nodeId: number,
  groups: NodeSyncGroup[],
): NodeHaMembership | null {
  for (const group of groups) {
    if (group.primary_node_id === nodeId) {
      return { groupId: group.id, groupName: group.name }
    }
    if (group.replica_node_ids.includes(nodeId)) {
      return { groupId: group.id, groupName: group.name }
    }
  }
  return null
}

export function getNodeHaRole(nodeId: number, groups: NodeSyncGroup[]): NodeHaRole | null {
  for (const group of groups) {
    if (group.primary_node_id === nodeId) return 'primary'
  }
  for (const group of groups) {
    if (group.replica_node_ids.includes(nodeId)) return 'replica'
  }
  return null
}

export function isNodeHaReplica(nodeId: number, groups: NodeSyncGroup[]): boolean {
  return getNodeHaRole(nodeId, groups) === 'replica'
}

export function nodeDeleteBlockedMessage(node: Pick<Node, 'name'>, membership: NodeHaMembership): string {
  return (
    `Узел «${node.name}» входит в HA-группу «${membership.groupName}». ` +
    'Сначала расформируйте группу в разделе «Группы синхронизации» на этой странице.'
  )
}

export function nodeHaDeleteBlockedHint(): string {
  return (
    'Пока узел в HA-группе, удалить его из панели нельзя — иначе нарушится синхронизация primary и replica. ' +
    'Расформируйте группу: узлы останутся, конфиги на серверах сохранятся, после этого удаление станет доступно.'
  )
}
