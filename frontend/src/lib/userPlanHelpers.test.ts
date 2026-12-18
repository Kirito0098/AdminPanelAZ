import { describe, expect, it } from 'vitest'
import type { Node } from '@/types'
import { nodesAwg2Unknown, nodesMissingAwg2, protocolEnabled } from './userPlanHelpers'

const node = (id: number, awg2: boolean | null | undefined): Node =>
  ({ id, name: `n${id}`, awg2_installed: awg2 }) as Node

describe('nodesMissingAwg2', () => {
  it('returns only selected nodes known to be without AWG 2.0', () => {
    const nodes = [node(1, true), node(2, false), node(3, undefined), node(4, true)]
    expect(nodesMissingAwg2(nodes, [1, 2, 3]).map((n) => n.id)).toEqual([2])
    expect(nodesMissingAwg2(nodes, [1, 4])).toEqual([])
    expect(nodesMissingAwg2(nodes, [])).toEqual([])
  })

  it('does not treat unknown awg2 status (undefined/null) as not installed', () => {
    const nodes = [node(1, true), node(2, false), node(3, undefined), node(4, null)]
    expect(nodesMissingAwg2(nodes, [1, 2, 3, 4]).map((n) => n.id)).toEqual([2])
  })
})

describe('nodesAwg2Unknown', () => {
  it('returns selected nodes whose awg2 status is unknown', () => {
    const nodes = [node(1, true), node(2, false), node(3, undefined), node(4, null)]
    expect(nodesAwg2Unknown(nodes, [1, 2, 3, 4]).map((n) => n.id)).toEqual([3, 4])
    expect(nodesAwg2Unknown(nodes, [])).toEqual([])
  })
})

describe('protocolEnabled', () => {
  it('is enabled when any of the protocol feature keys is on', () => {
    expect(protocolEnabled((key) => key === 'awg2', ['wireguard', 'awg2'])).toBe(true)
    expect(protocolEnabled(() => false, ['wireguard'])).toBe(false)
    expect(protocolEnabled(() => true, [])).toBe(false)
  })
})
