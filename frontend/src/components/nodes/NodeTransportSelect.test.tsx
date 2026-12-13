// @vitest-environment jsdom
import { act, cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NodeTransportSelect from './NodeTransportSelect'
import type { Node } from '@/types'

const api = vi.hoisted(() => ({
  listNodeTransports: vi.fn(),
}))

vi.mock('@/api/nodes', () => api)

function node(): Node {
  return {
    id: 1,
    name: 'node-1',
    host: '10.0.0.1',
    status: 'online',
    node_kind: 'vpn',
    is_local: false,
    transport: 'http',
    metadata: {},
  } as unknown as Node
}

beforeEach(() => {
  api.listNodeTransports.mockReset()
})

afterEach(cleanup)

describe('NodeTransportSelect: список транспортов', () => {
  it('несколько селектов на странице делят один запрос', async () => {
    let resolve!: (value: { items: { id: string; label: string; available: boolean }[] }) => void
    api.listNodeTransports.mockReturnValue(
      new Promise((res) => {
        resolve = res
      }),
    )

    render(
      <div>
        <NodeTransportSelect node={node()} onChange={() => {}} />
        <NodeTransportSelect node={node()} onChange={() => {}} />
        <NodeTransportSelect node={node()} onChange={() => {}} />
      </div>,
    )

    expect(api.listNodeTransports).toHaveBeenCalledTimes(1)

    await act(async () => {
      resolve({ items: [{ id: 'http', label: 'HTTP', available: true }] })
    })
  })
})
