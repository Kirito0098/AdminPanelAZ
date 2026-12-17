import { describe, expect, it } from 'vitest'
import { pickDefaultRemotesNodeId, proxyLinkedToVpnNode } from './proxyLinkTarget'
import type { Node, NodeSyncGroup } from '@/types'

function node(id: number, name: string, kind: 'vpn' | 'proxy' = 'vpn'): Node {
  return { id, name, node_kind: kind } as unknown as Node
}

function proxy(id: number, linkedVpnNodeId: number | null): Node {
  return { ...node(id, `proxy-${id}`, 'proxy'), linked_vpn_node_id: linkedVpnNodeId } as Node
}

const groupEu: NodeSyncGroup = {
  id: 1,
  name: 'EU',
  primary_node_id: 10,
  replica_node_ids: [11],
} as unknown as NodeSyncGroup

const groupUs: NodeSyncGroup = {
  id: 2,
  name: 'US',
  primary_node_id: 20,
  replica_node_ids: [21],
} as unknown as NodeSyncGroup

const primary = node(10, 'primary')
const replica = node(11, 'replica')
const standalone = node(12, 'standalone')
const otherPrimary = node(20, 'other-primary')

describe('proxyLinkedToVpnNode', () => {
  it('считает прокси привязанным к любому узлу той же HA-группы', () => {
    expect(proxyLinkedToVpnNode(10, 11, [groupEu])).toBe(true)
    expect(proxyLinkedToVpnNode(11, 10, [groupEu])).toBe(true)
    expect(proxyLinkedToVpnNode(10, 10, [groupEu])).toBe(true)
  })

  it('не связывает узлы разных групп и standalone', () => {
    expect(proxyLinkedToVpnNode(10, 20, [groupEu, groupUs])).toBe(false)
    expect(proxyLinkedToVpnNode(10, 12, [groupEu])).toBe(false)
    expect(proxyLinkedToVpnNode(null, 10, [groupEu])).toBe(false)
    expect(proxyLinkedToVpnNode(10, null, [groupEu])).toBe(false)
  })
})

describe('pickDefaultRemotesNodeId', () => {
  const vpnNodes = [primary, replica, standalone, otherPrimary]

  it('на активной HA-реплике выбирает primary как редактируемый узел', () => {
    expect(pickDefaultRemotesNodeId(vpnNodes, [], replica, [groupEu])).toBe(primary.id)
  })

  it('оставляет активный standalone-узел и primary', () => {
    expect(pickDefaultRemotesNodeId(vpnNodes, [], standalone, [groupEu])).toBe(standalone.id)
    expect(pickDefaultRemotesNodeId(vpnNodes, [], primary, [groupEu])).toBe(primary.id)
  })

  it('без активного узла выбирает узел привязанного прокси', () => {
    expect(
      pickDefaultRemotesNodeId(vpnNodes, [proxy(100, primary.id)], null, [groupEu]),
    ).toBe(primary.id)
    expect(
      pickDefaultRemotesNodeId(vpnNodes, [proxy(100, standalone.id)], null, [groupEu]),
    ).toBe(standalone.id)
  })

  it('легаси-привязку к реплике резолвит в primary её группы', () => {
    expect(
      pickDefaultRemotesNodeId(vpnNodes, [proxy(100, replica.id)], null, [groupEu]),
    ).toBe(primary.id)
  })

  it('не оставляет реплику по умолчанию, когда primary есть в списке', () => {
    expect(
      pickDefaultRemotesNodeId([replica, primary], [], null, [groupEu]),
    ).toBe(primary.id)
  })
})
