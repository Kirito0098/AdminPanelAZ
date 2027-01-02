import { describe, expect, it } from 'vitest'
import type { TrafficClientRow } from '@/types'
import {
  applyLiveActiveStatus,
  chartIsForClient,
  countActiveRows,
  countDistinctClients,
  matchesTrafficScope,
  resetWarnings,
} from './trafficLive'

function row(name: string, protocol: string, active = false): TrafficClientRow {
  return { common_name: name, protocol_type: protocol, is_active: active } as TrafficClientRow
}

describe('applyLiveActiveStatus', () => {
  const rows = [row('Alice', 'openvpn', true), row('alice', 'wireguard', true), row('bob', 'openvpn')]

  it('marks a row online only in the protocol where the name is active (case-insensitive)', () => {
    const result = applyLiveActiveStatus(rows, {
      active_clients: ['alice'],
      active_clients_by_protocol: { openvpn: [], wireguard: ['ALICE'], amneziawg2: [] },
    })
    expect(result.map((r) => r.is_active)).toEqual([false, true, false])
  })

  it('treats a missing protocol key as offline', () => {
    const result = applyLiveActiveStatus(rows, {
      active_clients: ['bob'],
      active_clients_by_protocol: { openvpn: ['bob'] } as never,
    })
    expect(result.map((r) => r.is_active)).toEqual([false, false, true])
  })

  it('falls back to name-only matching without active_clients_by_protocol', () => {
    const result = applyLiveActiveStatus(rows, { active_clients: ['ALICE'] })
    expect(result.map((r) => r.is_active)).toEqual([true, true, false])
  })

  it('does not mutate input rows', () => {
    applyLiveActiveStatus(rows, { active_clients: [] })
    expect(rows[0].is_active).toBe(true)
  })
})

describe('row counters', () => {
  const rows = [row('a', 'openvpn', true), row('A', 'wireguard', true), row('b', 'openvpn')]
  it('counts active rows', () => {
    expect(countActiveRows(rows)).toBe(2)
  })
  it('counts distinct client names', () => {
    expect(countDistinctClients(rows)).toBe(2)
    expect(countDistinctClients([])).toBe(0)
  })
})

describe('resetWarnings', () => {
  it('returns warnings from detail', () => {
    expect(resetWarnings({ message: 'ok', detail: { warnings: ['node1: fail', ' ', 5] } })).toEqual([
      'node1: fail',
    ])
  })
  it('returns empty for missing or malformed detail', () => {
    expect(resetWarnings(null)).toEqual([])
    expect(resetWarnings({})).toEqual([])
    expect(resetWarnings({ detail: 'text' })).toEqual([])
    expect(resetWarnings({ detail: { warnings: 'x' } })).toEqual([])
  })
})

describe('chartIsForClient', () => {
  it.each([
    [{ node_id: 1, protocol_filter: 'openvpn' }, true],
    [{ node_id: 2, protocol_filter: 'openvpn' }, false],
    [{ node_id: 1, protocol_filter: 'wireguard' }, false],
    [{ node_id: 1, ha_aggregated: true }, false],
  ] as const)('checks the response scope %j', (scope, accepted) => {
    expect(matchesTrafficScope({ client: 'alice', ...scope }, row('Alice', 'openvpn'), 1)).toBe(accepted)
  })

  it('compares case-insensitively', () => {
    expect(chartIsForClient('Alice', 'alice')).toBe(true)
    expect(chartIsForClient('bob', 'alice')).toBe(false)
    expect(chartIsForClient(undefined, 'alice')).toBe(false)
  })
})
