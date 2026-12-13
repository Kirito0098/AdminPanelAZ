import { describe, expect, it } from 'vitest'
import type { Node } from '@/types'
import { nodesMissingAwg2, protocolEnabled } from './userPlanHelpers'

const node = (id: number, awg2: boolean | undefined): Node =>
  ({ id, name: `n${id}`, awg2_installed: awg2 }) as Node

describe('nodesMissingAwg2', () => {
  it('returns only selected nodes without AWG 2.0', () => {
    const nodes = [node(1, true), node(2, false), node(3, undefined), node(4, true)]
    expect(nodesMissingAwg2(nodes, [1, 2, 3]).map((n) => n.id)).toEqual([2, 3])
    expect(nodesMissingAwg2(nodes, [1, 4])).toEqual([])
    expect(nodesMissingAwg2(nodes, [])).toEqual([])
  })
})

describe('protocolEnabled', () => {
  it('is enabled when any of the protocol feature keys is on', () => {
    expect(protocolEnabled((key) => key === 'awg2', ['wireguard', 'awg2'])).toBe(true)
    expect(protocolEnabled(() => false, ['wireguard'])).toBe(false)
    expect(protocolEnabled(() => true, [])).toBe(false)
  })
})
