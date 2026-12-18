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

describe('groupConnectionsByOwner sorting', () => {
  const rows = [
    row({ ownerId: 1, ownerName: 'zed', rx: 1, tx: 1, sortTime: 30, rxBps: 5, txBps: 5, durationSec: 10 }),
    row({ ownerId: 2, ownerName: 'amy', rx: 500, tx: 500, sortTime: 10, rxBps: 1, txBps: 1, durationSec: 900 }),
    row({ ownerId: 3, ownerName: 'kim', rx: 50, tx: 50, sortTime: 20, online: false, durationSec: 100 }),
  ]
  const names = (key: 'client' | 'traffic' | 'time' | 'rate' | 'duration', dir: 'asc' | 'desc') =>
    groupConnectionsByOwner(rows, { key, dir }).map((group) => group.ownerName)

  it('orders groups by client name', () => {
    expect(names('client', 'asc')).toEqual(['amy', 'kim', 'zed'])
    expect(names('client', 'desc')).toEqual(['zed', 'kim', 'amy'])
  })

  it('orders groups by traffic, rate, duration and time', () => {
    expect(names('traffic', 'desc')).toEqual(['amy', 'kim', 'zed'])
    expect(names('traffic', 'asc')).toEqual(['zed', 'kim', 'amy'])
    expect(names('rate', 'desc')).toEqual(['zed', 'amy', 'kim'])
    expect(names('duration', 'desc')).toEqual(['amy', 'kim', 'zed'])
    expect(names('time', 'desc')).toEqual(['zed', 'kim', 'amy'])
  })
})
