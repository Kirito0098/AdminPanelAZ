import { describe, expect, it } from 'vitest'
import { groupConnectionsByOwner } from './connectionUserGroups'
import { UNOWNED_USER_KEY, userGroupKey } from './userGrouping'

const row = (overrides: Record<string, unknown>) => ({
  ownerId: 5,
  ownerName: 'ivan',
  protocol: 'openvpn',
  online: true,
  rx: 10,
  tx: 5,
  nodeName: 'vps1',
  activeNodeName: 'vps1',
  sortTime: 1,
  ...overrides,
})

describe('groupConnectionsByOwner', () => {
  it('uses the shared user group key', () => {
    const groups = groupConnectionsByOwner([row({})])
    expect(groups[0]?.key).toBe('user:5')
    expect(groups[0]?.key).toBe(userGroupKey(5))
  })

  it('groups rows without an owner under the shared unowned key', () => {
    const groups = groupConnectionsByOwner([row({ ownerId: null, ownerName: null })])
    expect(groups[0]?.key).toBe(UNOWNED_USER_KEY)
    expect(groups[0]?.key).toBe(userGroupKey(null))
  })

  it('aggregates connections of one owner', () => {
    const groups = groupConnectionsByOwner([
      row({ protocol: 'openvpn' }),
      row({ protocol: 'wireguard', nodeName: 'vps2', rx: 7, tx: 3 }),
    ])
    expect(groups).toHaveLength(1)
    expect(groups[0]?.connectionsCount).toBe(2)
    expect(groups[0]?.rx).toBe(17)
    expect(groups[0]?.tx).toBe(8)
    expect(groups[0]?.protocols.sort()).toEqual(['openvpn', 'wireguard'])
  })
})
