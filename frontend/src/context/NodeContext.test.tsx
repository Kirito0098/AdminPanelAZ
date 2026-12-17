// @vitest-environment jsdom
import { act, cleanup, render, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { NodeProvider, useNode } from './NodeContext'
import type { Node, NodeSyncGroup } from '@/types'

const api = vi.hoisted(() => ({
  ApiError: class ApiError extends Error {
    status: number
    constructor(message: string, status = 500) {
      super(message)
      this.name = 'ApiError'
      this.status = status
    }
  },
  getActiveNode: vi.fn(),
  getNodes: vi.fn(),
  getNodeSyncGroups: vi.fn(),
  activateNode: vi.fn(),
  deleteNode: vi.fn(),
}))

const authState = vi.hoisted(() => ({
  user: { id: 1, username: 'admin', role: 'admin' } as { id: number; role: string } | null,
}))

const interval = vi.hoisted(() => ({ mock: vi.fn() }))

vi.mock('@/api/client', () => api)
vi.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: authState.user }) }))
vi.mock('@/hooks/useIntervalWhenVisible', () => ({ useIntervalWhenVisible: interval.mock }))

function makeNode(id: number): Node {
  return {
    id,
    name: `node-${id}`,
    host: `10.0.0.${id}`,
    status: 'online',
    node_kind: 'vpn',
    is_local: false,
    transport: 'http',
    metadata: {},
  } as unknown as Node
}

function makeGroup(id: number): NodeSyncGroup {
  return {
    id,
    name: `group-${id}`,
    shared_domain: 'ovpn.example.com',
    primary_node_id: 10,
    replica_node_ids: [11],
    replica_node_names: ['node-11'],
    sync_mode: 'manual_full',
    sync_status: 'synced',
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
  }
}

let ctx: ReturnType<typeof useNode>

function Consumer() {
  ctx = useNode()
  return <div data-testid="nodes">{ctx.nodes.map((node) => node.id).join(',')}</div>
}

async function renderReady() {
  render(
    <NodeProvider>
      <Consumer />
    </NodeProvider>,
  )
  await waitFor(() => {
    expect(ctx.loading).toBe(false)
    expect(ctx.nodesLoading).toBe(false)
    expect(ctx.syncGroupsLoaded).toBe(true)
  })
}

beforeEach(() => {
  authState.user = { id: 1, role: 'admin' }
  vi.clearAllMocks()
  interval.mock.mockClear()
  api.getActiveNode.mockResolvedValue({ node: null, ha: null })
  api.getNodes.mockResolvedValue([])
  api.getNodeSyncGroups.mockResolvedValue([])
})

afterEach(cleanup)

describe('NodeContext: ошибка загрузки HA-групп', () => {
  it('сохраняет последние успешные группы, выставляет ошибку и сбрасывает loaded до повтора', async () => {
    api.getNodeSyncGroups.mockResolvedValue([makeGroup(1)])
    await renderReady()
    expect(ctx.syncGroups).toHaveLength(1)
    expect(ctx.syncGroupsError).toBeNull()

    api.getNodeSyncGroups.mockRejectedValue(new api.ApiError('Сервис недоступен', 503))
    await act(async () => {
      await expect(ctx.refreshSyncGroups()).rejects.toThrow('Сервис недоступен')
    })

    await waitFor(() => expect(ctx.syncGroupsError).toBe('Сервис недоступен'))
    expect(ctx.syncGroups).toHaveLength(1)
    expect(ctx.syncGroupsLoaded).toBe(false)

    api.getNodeSyncGroups.mockResolvedValue([makeGroup(2)])
    await act(async () => {
      await ctx.refreshSyncGroups()
    })

    await waitFor(() => expect(ctx.syncGroupsError).toBeNull())
    expect(ctx.syncGroupsLoaded).toBe(true)
    expect(ctx.syncGroups.map((group) => group.id)).toEqual([2])
  })

  it('при первой ошибке не сообщает, что список групп успешно загружен', async () => {
    api.getNodeSyncGroups.mockRejectedValue(new api.ApiError('Группы недоступны', 500))
    render(
      <NodeProvider>
        <Consumer />
      </NodeProvider>,
    )

    await waitFor(() => expect(ctx.syncGroupsError).toBe('Группы недоступны'))
    expect(ctx.syncGroupsLoaded).toBe(false)
    expect(ctx.syncGroups).toEqual([])
  })
})

describe('NodeContext: устаревшие ответы', () => {
  it('не применяет поздний ответ refreshNodes', async () => {
    await renderReady()
    let resolveFirst!: (value: Node[]) => void
    let resolveSecond!: (value: Node[]) => void
    api.getNodes
      .mockImplementationOnce(
        () =>
          new Promise<Node[]>((resolve) => {
            resolveFirst = resolve
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<Node[]>((resolve) => {
            resolveSecond = resolve
          }),
      )

    let first!: Promise<void>
    let second!: Promise<void>
    await act(async () => {
      first = ctx.refreshNodes()
      second = ctx.refreshNodes()
    })
    await act(async () => {
      resolveSecond([makeNode(2)])
      await second
    })
    expect(ctx.nodes.map((node) => node.id)).toEqual([2])

    await act(async () => {
      resolveFirst([makeNode(1)])
      await first
    })
    expect(ctx.nodes.map((node) => node.id)).toEqual([2])
  })

  it('не применяет поздний ответ refreshSyncGroups', async () => {
    api.getNodeSyncGroups.mockResolvedValue([makeGroup(1)])
    await renderReady()
    let resolveFirst!: (value: NodeSyncGroup[]) => void
    let resolveSecond!: (value: NodeSyncGroup[]) => void
    api.getNodeSyncGroups
      .mockImplementationOnce(
        () =>
          new Promise<NodeSyncGroup[]>((resolve) => {
            resolveFirst = resolve
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<NodeSyncGroup[]>((resolve) => {
            resolveSecond = resolve
          }),
      )

    let first!: Promise<void>
    let second!: Promise<void>
    await act(async () => {
      first = ctx.refreshSyncGroups()
      second = ctx.refreshSyncGroups()
    })
    await act(async () => {
      resolveSecond([makeGroup(2)])
      await second
    })
    expect(ctx.syncGroups.map((group) => group.id)).toEqual([2])

    await act(async () => {
      resolveFirst([makeGroup(1)])
      await first
    })
    expect(ctx.syncGroups.map((group) => group.id)).toEqual([2])
  })
})

describe('NodeContext: опрос и применение HA-групп', () => {
  it('applySyncGroups не перезапрашивает активный узел, когда группы не изменились', async () => {
    api.getNodeSyncGroups.mockResolvedValue([makeGroup(1)])
    await renderReady()
    api.getActiveNode.mockClear()

    await act(async () => {
      ctx.applySyncGroups([makeGroup(1)])
      await Promise.resolve()
    })
    expect(api.getActiveNode).not.toHaveBeenCalled()

    await act(async () => {
      ctx.applySyncGroups([{ ...makeGroup(1), sync_status: 'pending' }])
    })
    await waitFor(() => expect(api.getActiveNode).toHaveBeenCalledTimes(1))
  })

  it('45-секундный опрос не дозапрашивает группы при успешно загруженном списке', async () => {
    api.getNodeSyncGroups.mockResolvedValue([makeGroup(1)])
    await renderReady()
    const calls = interval.mock.mock.calls
    expect(calls.length).toBeGreaterThan(0)
    const tick = calls[calls.length - 1][0] as () => void
    api.getNodeSyncGroups.mockClear()

    await act(async () => {
      tick()
      await Promise.resolve()
      await Promise.resolve()
    })

    expect(api.getNodeSyncGroups).not.toHaveBeenCalled()
  })
})
